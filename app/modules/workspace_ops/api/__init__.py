"""Combined API router for workspace_ops."""

from fastapi import APIRouter

from app.modules.workspace_ops.api.briefs_router import router as briefs_router
from app.modules.workspace_ops.api.followups_router import router as followups_router
from app.modules.workspace_ops.api.notifications_router import router as notifications_router
from app.modules.workspace_ops.api.ops_router import router as ops_router
from app.modules.workspace_ops.api.portal_router import router as portal_router

router = APIRouter()
router.include_router(portal_router)
router.include_router(notifications_router)
router.include_router(followups_router)
router.include_router(briefs_router)
router.include_router(ops_router)
