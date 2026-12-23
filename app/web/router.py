"""Top-level SSR Web UI router combining Auth, Workspace, Agency, and AI/Ops."""

from fastapi import APIRouter

from app.web.legacy import router as legacy_router
from app.web.routes_agency import router as agency_router
from app.web.routes_ai_ops import router as ai_ops_router
from app.web.routes_auth import router as auth_router
from app.web.routes_expenses import router as expenses_router
from app.web.routes_files import router as files_router

web_router = APIRouter(include_in_schema=False)
web_router.include_router(auth_router)
web_router.include_router(agency_router)
web_router.include_router(expenses_router)
web_router.include_router(ai_ops_router)
web_router.include_router(files_router)
web_router.include_router(legacy_router)
