from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.models import User
from app.routers.admin_users import require_admin
from app.worker_runtime_manifest import compute_worker_runtime_revision
from app.worker_update_settings import (
    get_published_worker_version,
    get_worker_update_url,
    load_worker_update_settings,
    save_worker_update_settings,
)


router = APIRouter(tags=["workers"])


def _default_worker_revision() -> str:
    return compute_worker_runtime_revision(__file__)


def _serialize() -> dict:
    settings = load_worker_update_settings()
    return {
        "published_version": settings["published_version"],
        "effective_version": get_published_worker_version(_default_worker_revision),
        "update_url": get_worker_update_url(),
    }


class WorkerVersionIn(BaseModel):
    published_version: str = Field(default="", max_length=255)
    update_url: str = Field(default="", max_length=2048)


@router.get("/worker/version")
async def get_worker_version():
    return _serialize()


@router.post("/admin/worker/version")
async def set_worker_version(
    payload: WorkerVersionIn,
    _: User = Depends(require_admin),
):
    save_worker_update_settings(
        published_version=payload.published_version,
        update_url=payload.update_url,
    )
    return _serialize()