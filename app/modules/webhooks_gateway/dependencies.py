"""FastAPI Depends() wiring for webhooks_gateway."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import CipherDep, EventBusDep, SettingsDep, UnitOfWorkDep
from app.modules.channels.models.channel_models import ChannelAccount
from app.modules.channels.repositories.channel_repository import (
    ChannelAccountRepository,
    ChannelConfigRepository,
)
from app.modules.webhooks_gateway.repositories.webhook_repository import (
    OutboundWebhookRepository,
    WebhookEventRepository,
)
from app.modules.webhooks_gateway.services.gateway_service import WebhookGatewayService

_META_PLATFORMS = ("whatsapp", "instagram", "facebook")


def get_webhook_gateway_service(
    uow: UnitOfWorkDep, bus: EventBusDep, cipher: CipherDep, settings: SettingsDep
) -> WebhookGatewayService:
    configs = ChannelConfigRepository(uow.session)
    accounts = ChannelAccountRepository(uow.session)

    async def _account(platforms: tuple[str, ...], account_ref: str) -> ChannelAccount | None:
        for plat in platforms:
            acct = await accounts.get_by_external(plat, account_ref)
            if acct is not None:
                return acct
        return None

    def _webhook_secret(acct: ChannelAccount | None) -> str:
        if acct is None or not acct.webhook_secret_encrypted:
            return ""
        return cipher.decrypt(acct.webhook_secret_encrypted)

    async def _secret_lookup(provider: str, account_ref: str) -> tuple[str, str]:
        provider = provider.lower()
        if provider == "telegram":
            # Only the bot's own secret counts; never fall back to another platform's secret.
            # Django kept the Telegram secret token in verify_token, so accept that too.
            acct = await _account(("telegram",), account_ref) if account_ref else None
            return "", _webhook_secret(acct) or (acct.verify_token if acct else "")
        cfg = await configs.get_singleton()
        app_secret = cipher.decrypt(cfg.app_secret_encrypted) if cfg.app_secret_encrypted else ""
        if provider == "meta" and account_ref:
            app_secret = _webhook_secret(await _account(_META_PLATFORMS, account_ref)) or app_secret
        return cfg.verify_token, app_secret

    async def _verify_tokens_lookup(provider: str, account_ref: str) -> list[str]:
        verify_token, _ = await _secret_lookup(provider, account_ref)
        tokens: list[str] = [verify_token] if verify_token else []
        if provider.lower() == "meta":
            for custom in await accounts.list_active_verify_tokens(_META_PLATFORMS):
                if custom not in tokens:
                    tokens.append(custom)
        return tokens

    async def _on_signature_failure(_provider: str) -> None:
        await configs.increment_signature_failures()

    return WebhookGatewayService(
        uow=uow,
        logs=WebhookEventRepository(uow.session),
        outbound=OutboundWebhookRepository(uow.session),
        event_bus=bus,
        cipher=cipher,
        secret_lookup=_secret_lookup,
        verify_tokens_lookup=_verify_tokens_lookup,
        on_signature_failure=_on_signature_failure,
        require_signature=settings.app_env == "production",
    )


WebhookGatewayDep = Annotated[WebhookGatewayService, Depends(get_webhook_gateway_service)]
