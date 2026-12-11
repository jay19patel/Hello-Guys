"""Creative Studio service & REST router."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update

from app.core.dependencies import UnitOfWorkDep
from app.core.exceptions import ConflictError, NotFoundError
from app.modules.auth_identity.dependencies import CurrentPrincipalDep, StaffPrincipalDep
from app.modules.creative_studio.models.studio_models import (
    ContentIdea,
    CreativeAsset,
    MusicTrack,
    StudioSkill,
    StudioVoice,
)


class CreativeStudioService:
    """Manages content ideas, assets, scripts, review loops, voices, music, and skills."""

    def __init__(self, uow: UnitOfWorkDep) -> None:
        self._uow = uow
        self._session = uow.session

    async def create_idea(
        self,
        *,
        title: str,
        angle: str = "",
        origin: str = "manual",
        sources: list[str] | None = None,
    ) -> ContentIdea:
        idea = ContentIdea(
            title=title.strip(),
            angle=angle.strip(),
            origin=origin,
            sources_json=sources or [],
        )
        self._session.add(idea)
        await self._uow.commit()
        return idea

    async def list_ideas(self) -> list[ContentIdea]:
        stmt = select(ContentIdea).order_by(ContentIdea.created_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def approve_idea_to_asset(
        self, *, idea_id: int, kind: str = "video", fmt: str = "portrait"
    ) -> CreativeAsset:
        idea = await self._session.get(ContentIdea, idea_id)
        if idea is None:
            raise NotFoundError(f"ContentIdea {idea_id} not found.", code="studio.idea_not_found")
        if idea.asset_id is not None:
            raise ConflictError(
                f"ContentIdea {idea_id} already has asset {idea.asset_id}.",
                code="studio.idea_already_approved",
            )
        idea.status = "approved"
        asset = CreativeAsset(
            title=idea.title,
            kind=kind,
            format=fmt,
            status="draft",
            script_json={"hook": idea.title, "angle": idea.angle, "scenes": []},
        )
        self._session.add(asset)
        await self._session.flush()
        idea.asset_id = asset.id
        await self._uow.commit()
        return asset

    async def create_asset(
        self,
        *,
        title: str,
        kind: str = "video",
        fmt: str = "portrait",
        script: dict[str, Any] | None = None,
    ) -> CreativeAsset:
        asset = CreativeAsset(
            title=title.strip(),
            kind=kind,
            format=fmt,
            status="draft",
            script_json=script or {"hook": title, "scenes": []},
        )
        self._session.add(asset)
        await self._uow.commit()
        return asset

    async def list_assets(self) -> list[CreativeAsset]:
        stmt = select(CreativeAsset).order_by(CreativeAsset.created_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def review_asset(
        self, *, asset_id: int, decision: str, feedback: str = ""
    ) -> CreativeAsset:
        asset = await self._session.get(CreativeAsset, asset_id)
        if asset is None:
            raise NotFoundError(
                f"CreativeAsset {asset_id} not found.", code="studio.asset_not_found"
            )
        asset.review = decision
        asset.feedback = feedback
        if decision == "approved":
            asset.status = "done"
        elif decision == "rework":
            asset.status = "draft"
        await self._uow.commit()
        return asset

    async def add_voice(
        self, *, name: str, provider: str, voice_id: str, is_default: bool = False
    ) -> StudioVoice:
        if is_default:
            await self._session.execute(update(StudioVoice).values(is_default=False))
        v = StudioVoice(name=name, provider=provider, voice_id=voice_id, is_default=is_default)
        self._session.add(v)
        await self._uow.commit()
        return v

    async def add_music(self, *, name: str, file_path: str, is_default: bool = False) -> MusicTrack:
        if is_default:
            await self._session.execute(update(MusicTrack).values(is_default=False))
        m = MusicTrack(name=name, file_path=file_path, is_default=is_default)
        self._session.add(m)
        await self._uow.commit()
        return m

    async def upsert_skill(self, *, name: str, markdown_body: str) -> StudioSkill:
        stmt = select(StudioSkill).where(StudioSkill.name == name.strip())
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            existing.markdown_body = markdown_body
            await self._uow.commit()
            return existing
        skill = StudioSkill(name=name.strip(), markdown_body=markdown_body)
        self._session.add(skill)
        await self._uow.commit()
        return skill

    async def list_skills(self) -> list[StudioSkill]:
        return list((await self._session.execute(select(StudioSkill))).scalars().all())


def get_studio_service(uow: UnitOfWorkDep) -> CreativeStudioService:
    return CreativeStudioService(uow)


StudioDep = Annotated[CreativeStudioService, Depends(get_studio_service)]


class IdeaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=240)
    angle: str = ""
    sources: list[str] = Field(default_factory=list)


class IdeaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    angle: str
    origin: str
    status: str
    asset_id: int | None
    created_at: datetime


AssetKind = Literal["video", "product", "image", "pdf"]
AssetFormat = Literal["story", "portrait", "square", "landscape", "a4"]


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=220)
    kind: AssetKind = "video"
    format: AssetFormat = "portrait"
    script: dict[str, Any] = Field(default_factory=dict)


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    kind: str
    format: str
    status: str
    script_json: dict[str, Any]
    review: str
    feedback: str
    created_at: datetime


class AssetReviewRequest(BaseModel):
    decision: Literal["approved", "rework"]
    feedback: str = ""


class SkillUpsert(BaseModel):
    name: str = Field(min_length=1, max_length=140)
    markdown_body: str


class SkillRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    markdown_body: str
    is_active: bool


router = APIRouter(prefix="/studio", tags=["Creative Studio"])


@router.get("/ideas", response_model=list[IdeaRead])
async def list_ideas(_p: CurrentPrincipalDep, svc: StudioDep) -> list[IdeaRead]:
    return [IdeaRead.model_validate(i) for i in await svc.list_ideas()]


@router.post("/ideas", response_model=IdeaRead, status_code=status.HTTP_201_CREATED)
async def create_idea(payload: IdeaCreate, _s: StaffPrincipalDep, svc: StudioDep) -> IdeaRead:
    idea = await svc.create_idea(title=payload.title, angle=payload.angle, sources=payload.sources)
    return IdeaRead.model_validate(idea)


@router.post("/ideas/{idea_id}/approve", response_model=AssetRead)
async def approve_idea(
    idea_id: int,
    _s: StaffPrincipalDep,
    svc: StudioDep,
    kind: AssetKind = "video",
    fmt: AssetFormat = "portrait",
) -> AssetRead:
    return AssetRead.model_validate(
        await svc.approve_idea_to_asset(idea_id=idea_id, kind=kind, fmt=fmt)
    )


@router.get("/assets", response_model=list[AssetRead])
async def list_assets(_p: CurrentPrincipalDep, svc: StudioDep) -> list[AssetRead]:
    return [AssetRead.model_validate(a) for a in await svc.list_assets()]


@router.post("/assets", response_model=AssetRead, status_code=status.HTTP_201_CREATED)
async def create_asset(payload: AssetCreate, _s: StaffPrincipalDep, svc: StudioDep) -> AssetRead:
    return AssetRead.model_validate(
        await svc.create_asset(
            title=payload.title, kind=payload.kind, fmt=payload.format, script=payload.script
        )
    )


@router.post("/assets/{asset_id}/review", response_model=AssetRead)
async def review_asset(
    asset_id: int, payload: AssetReviewRequest, _s: StaffPrincipalDep, svc: StudioDep
) -> AssetRead:
    return AssetRead.model_validate(
        await svc.review_asset(
            asset_id=asset_id, decision=payload.decision, feedback=payload.feedback
        )
    )


@router.get("/skills", response_model=list[SkillRead])
async def list_skills(_p: CurrentPrincipalDep, svc: StudioDep) -> list[SkillRead]:
    return [SkillRead.model_validate(sk) for sk in await svc.list_skills()]


@router.put("/skills", response_model=SkillRead)
async def upsert_skill(payload: SkillUpsert, _s: StaffPrincipalDep, svc: StudioDep) -> SkillRead:
    return SkillRead.model_validate(
        await svc.upsert_skill(name=payload.name, markdown_body=payload.markdown_body)
    )
