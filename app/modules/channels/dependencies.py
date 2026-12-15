"""FastAPI Depends() wiring for channels."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import (
    CipherDep,
    HttpClientDep,
    RealtimeHubDep,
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


def get_channel_service(
    uow: UnitOfWorkDep,
    http: HttpClientDep,
    cipher: CipherDep,
    realtime: RealtimeHubDep,
) -> ChannelService:
    return ChannelService(
        uow=uow,
        configs=ChannelConfigRepository(uow.session),
        accounts=ChannelAccountRepository(uow.session),
        contacts=ChannelContactRepository(uow.session),
        messages=ChannelMessageRepository(uow.session),
        pending=PendingAIReplyRepository(uow.session),
        autorules=AutoReplyRepository(uow.session),
        senders=build_channel_senders(http),
        cipher=cipher,
        realtime=realtime,
        inspector=MetaChannelInspector(http=http),
    )


ChannelServiceDep = Annotated[ChannelService, Depends(get_channel_service)]
