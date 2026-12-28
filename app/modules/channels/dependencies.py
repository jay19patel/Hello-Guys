"""FastAPI Depends() wiring for channels."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import (
    CacheDep,
    CipherDep,
    HttpClientDep,
    RealtimeHubDep,
    SettingsDep,
    UnitOfWorkDep,
)
from app.modules.channels.providers.senders import build_channel_senders
from app.modules.channels.repositories.channel_repository import (
    AutoReplyRepository,
    ChannelAccountRepository,
    ChannelConfigRepository,
    ChannelContactRepository,
    ChannelMessageRepository,
    PendingAIReplyRepository,
)
from app.modules.channels.services.channel_service import ChannelService
from app.modules.channels.services.meta_inspector import MetaChannelInspector
from app.modules.google_workspace.repositories.google_repository import GoogleAccountRepository
from app.modules.google_workspace.services.chat_service import GoogleChatService
from app.modules.google_workspace.services.gmail_service import GmailService
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService


def get_channel_service(
    uow: UnitOfWorkDep,
    http: HttpClientDep,
    cipher: CipherDep,
    cache: CacheDep,
    settings: SettingsDep,
    realtime: RealtimeHubDep,
) -> ChannelService:
    oauth = GoogleOAuthService(
        uow=uow,
        repo=GoogleAccountRepository(uow.session),
        cipher=cipher,
        cache=cache,
        http=http,
        settings=settings,
    )
    gmail = GmailService(oauth=oauth, http=http)
    gchat = GoogleChatService(oauth=oauth, http=http)
    return ChannelService(
        uow=uow,
        configs=ChannelConfigRepository(uow.session),
        accounts=ChannelAccountRepository(uow.session),
        contacts=ChannelContactRepository(uow.session),
        messages=ChannelMessageRepository(uow.session),
        pending=PendingAIReplyRepository(uow.session),
        autorules=AutoReplyRepository(uow.session),
        senders=build_channel_senders(http, email_sender=gmail, google_chat_sender=gchat),
        cipher=cipher,
        realtime=realtime,
        inspector=MetaChannelInspector(http=http),
    )


ChannelServiceDep = Annotated[ChannelService, Depends(get_channel_service)]
