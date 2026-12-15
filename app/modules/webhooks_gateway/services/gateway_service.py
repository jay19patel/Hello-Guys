"""Webhook ingress, verification, idempotency, replay, and domain event dispatch."""

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.core.base_service import BaseService
from app.core.events import DomainEvent, EventBus
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.webhooks_gateway.exceptions import (
    UnsupportedWebhookProviderError,
    WebhookLogNotFoundError,
    WebhookNotConfiguredError,
    WebhookPayloadError,
    WebhookSignatureError,
)
from app.modules.webhooks_gateway.models.webhook_models import (
    OutboundWebhookEndpoint,
    WebhookEventLog,
)
from app.modules.webhooks_gateway.providers.adapters import (
    NormalizedWebhookEvent,
    WebhookProviderAdapter,
    default_webhook_adapters,
)
from app.modules.webhooks_gateway.repositories.webhook_repository import (
    OutboundWebhookRepository,
    WebhookEventRepository,
)
from app.shared.schemas import Page, PageParams


@dataclass(frozen=True, kw_only=True)
class WebhookNormalizedDomainEvent(DomainEvent):
    """Domain event dispatched onto EventBus when an inbound webhook event is normalized."""

    normalized: NormalizedWebhookEvent


_SENSITIVE_HEADER_WORDS = ("secret", "authorization", "cookie", "signature", "token", "api-key")

SecretLookupFn = Callable[[str, str], Awaitable[tuple[str, str]]]
VerifyTokensLookupFn = Callable[[str, str], Awaitable[list[str]]]
SignatureFailureFn = Callable[[str], Awaitable[None]]


class WebhookGatewayService(BaseService):
    """Unified front door for all inbound/outbound SaaS, messaging, and payment webhooks."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        logs: WebhookEventRepository,
        outbound: OutboundWebhookRepository,
        event_bus: EventBus,
        cipher: CipherService,
        adapters: dict[str, WebhookProviderAdapter] | None = None,
        secret_lookup: SecretLookupFn | None = None,
        verify_tokens_lookup: VerifyTokensLookupFn | None = None,
        on_signature_failure: SignatureFailureFn | None = None,
        require_signature: bool = False,
    ) -> None:
        self._uow = uow
        self._logs = logs
        self._outbound = outbound
        self._bus = event_bus
        self._cipher = cipher
        self._adapters = adapters or default_webhook_adapters()
        self._secret_lookup = secret_lookup
        self._verify_tokens_lookup = verify_tokens_lookup
        self._on_signature_failure = on_signature_failure
        # Production must never accept unsigned events: forged ones would trigger real replies.
        self._require_signature = require_signature

    def get_adapter(self, provider: str) -> WebhookProviderAdapter:
        adapter = self._adapters.get(provider.lower())
        if adapter is None:
            raise UnsupportedWebhookProviderError(f"Unsupported webhook provider '{provider}'.")
        return adapter

    async def handle_challenge(
        self, *, provider: str, account_ref: str, query_params: Mapping[str, str]
    ) -> str:
        adapter = self.get_adapter(provider)
        candidates: list[str] = []
        if self._verify_tokens_lookup is not None:
            candidates.extend(await self._verify_tokens_lookup(provider, account_ref))
        elif self._secret_lookup is not None:
            verify_token, _secret = await self._secret_lookup(provider, account_ref)
            if verify_token:
                candidates.append(verify_token)
        for token in candidates:
            challenge = adapter.verify_challenge(query_params, token)
            if challenge is not None:
                return challenge
        raise WebhookSignatureError("Webhook challenge verification failed.")

    async def ingest(
        self,
        *,
        provider: str,
        account_ref: str,
        headers: Mapping[str, str],
        raw_body: bytes,
    ) -> tuple[WebhookEventLog, bool]:
        adapter = self.get_adapter(provider)
        _verify_token, secret = (
            await self._secret_lookup(provider, account_ref)
            if self._secret_lookup is not None
            else ("", "")
        )
        if not secret and self._require_signature:
            raise WebhookNotConfiguredError(f"No webhook secret configured for '{provider}'.")
        if not adapter.verify_signature(headers, raw_body, secret):
            if self._on_signature_failure is not None:
                await self._on_signature_failure(adapter.provider_slug)
                await self._uow.commit()  # keep the counter although the request fails
            raise WebhookSignatureError(f"Invalid webhook signature for provider '{provider}'.")

        try:
            payload = json.loads(raw_body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError) as exc:
            raise WebhookPayloadError("Webhook body is not valid JSON.") from exc
        if not isinstance(payload, dict):
            raise WebhookPayloadError("Webhook body must be a JSON object.")
        idemp_key = adapter.extract_idempotency_key(raw_body, payload)
        if account_ref:  # e.g. Telegram update_ids restart per bot: scope keys to the account
            idemp_key = f"{account_ref}:{idemp_key}"

        log_entry = WebhookEventLog(
            provider=adapter.provider_slug,
            account_ref=account_ref,
            idempotency_key=idemp_key,
            status="received",
            headers_json={
                str(k).lower(): str(v)
                for k, v in headers.items()
                if not any(word in str(k).lower() for word in _SENSITIVE_HEADER_WORDS)
            },
            payload_json=payload,
        )
        recorded, created = await self._logs.record_once(log_entry)
        await self._uow.commit()
        if not created:
            return recorded, False

        await self._process_entry(adapter, recorded)
        await self._uow.commit()
        return recorded, True

    async def replay_log(self, log_id: int) -> WebhookEventLog:
        entry = await self._logs.get_by_id(log_id)
        if entry is None:
            raise WebhookLogNotFoundError(f"WebhookEventLog {log_id} not found.")
        adapter = self.get_adapter(entry.provider)
        entry.attempts += 1
        await self._process_entry(adapter, entry)
        await self._uow.commit()
        return entry

    async def _process_entry(self, adapter: WebhookProviderAdapter, entry: WebhookEventLog) -> None:
        try:
            events = adapter.normalize(entry.payload_json, account_ref=entry.account_ref)
            for ev in events:
                # raise so a failed handler marks the log 'failed' and replay can recover it
                await self._bus.publish(
                    WebhookNormalizedDomainEvent(normalized=ev), raise_errors=True
                )
            entry.status = "processed"
            entry.error_message = ""
        except Exception as exc:
            entry.status = "failed"
            entry.error_message = str(exc)

    async def list_logs(
        self,
        *,
        provider: str | None = None,
        status: str | None = None,
        query: str | None = None,
        params: PageParams,
    ) -> Page[WebhookEventLog]:
        items, total = await self._logs.list_logs(
            provider=provider,
            status=status,
            query=query,
            offset=params.offset,
            limit=params.page_size,
        )
        return self.paginate(list(items), total, params)

    def describe_log(
        self,
        entry: WebhookEventLog,
        *,
        accounts_lookup: Mapping[tuple[str, str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Extract sender, receiver account, event summary, and pretty JSON for one log."""
        events: list[NormalizedWebhookEvent] = []
        try:
            adapter = self.get_adapter(entry.provider)
            events = adapter.normalize(entry.payload_json or {}, account_ref=entry.account_ref)
        except (UnsupportedWebhookProviderError, KeyError, TypeError, ValueError, AttributeError):
            events = []

        first = events[0] if events else None
        platform = first.platform if first and first.platform else entry.provider
        receiver_id = (
            (first.external_account_id if first else "") or entry.account_ref or ""
        ).strip()
        lookup = accounts_lookup or {}
        acct = lookup.get((platform, receiver_id)) or lookup.get(("", receiver_id))

        sender = "—"
        summary = "Webhook event"
        kind_label = "Webhook"
        if first is not None:
            if first.event_kind == "channel.status":
                kind_label = "Delivery Receipt"
                sender = "Meta Status"
                target_user = first.external_user_id or "contact"
                summary = f"Delivery -> {first.text or 'updated'} (to {target_user})"
            elif first.event_kind == "channel.comment":
                kind_label = "Comment"
                sender = f"@{first.sender_name}" if first.sender_name else first.external_user_id
                summary = first.text or "[comment]"
            else:
                kind_label = "Message"
                if first.sender_name and first.external_user_id:
                    sender = f"{first.sender_name} ({first.external_user_id})"
                else:
                    sender = first.sender_name or first.external_user_id or "External user"
                summary = first.text or f"[{first.message_type or 'attachment'}]"

        return {
            "id": entry.id,
            "provider": entry.provider,
            "platform": platform,
            "status": entry.status,
            "attempts": entry.attempts,
            "error_message": entry.error_message,
            "created_at": entry.created_at,
            "kind_label": kind_label,
            "sender": sender,
            "receiver_id": receiver_id,
            "account": acct,
            "summary": summary,
            "event_count": len(events),
            "payload_pretty": json.dumps(entry.payload_json or {}, indent=2, ensure_ascii=False),
        }

    async def create_outbound_endpoint(
        self, *, name: str, url: str, secret: str, subscribed_events: list[str]
    ) -> OutboundWebhookEndpoint:
        ep = OutboundWebhookEndpoint(
            name=name.strip(),
            url=url.strip(),
            secret_encrypted=self._cipher.encrypt(secret.strip()) if secret else "",
            subscribed_events_json=subscribed_events,
        )
        await self._outbound.add(ep)
        await self._uow.commit()
        return ep

    async def list_outbound_endpoints(self) -> list[OutboundWebhookEndpoint]:
        return list(await self._outbound.list(limit=100))
