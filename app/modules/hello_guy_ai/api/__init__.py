"""Combined API router for hello_guy_ai."""

from fastapi import APIRouter

from app.modules.hello_guy_ai.api.call_router import router as call_router
from app.modules.hello_guy_ai.api.chat_router import router as chat_router
from app.modules.hello_guy_ai.api.console_router import router as console_router

router = APIRouter()
router.include_router(chat_router)
router.include_router(call_router)
router.include_router(console_router)
