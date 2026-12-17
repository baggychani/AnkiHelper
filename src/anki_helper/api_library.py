"""Review and confirm media changes against the same source and workspace."""

from __future__ import annotations

import secrets
from typing import Literal
from zipfile import BadZipFile

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from .api_media import _current_media_package
from .api_workspace import Workspace
from .edit_history import BulkHistory
from .library import apply_library, inspect_library, plan_library
from .media import media_items

router = APIRouter(prefix="/api/library")


class LibraryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["rename", "replace", "merge"]
    names: dict[str, str]
    targets: dict[str, str]


class ConfirmedRequest(LibraryRequest):
    token: str


@router.post("/inspect")
def inspect(state: Workspace) -> dict:
    try:
        return inspect_library(_current_media_package(state))
    except (OSError, BadZipFile, ValueError, KeyError) as exc:
        raise HTTPException(400, detail=f"미디어를 검사하지 못했습니다. {exc}") from exc


@router.post("/preview")
def preview(state: Workspace, payload: LibraryRequest) -> dict:
    try:
        plan = plan_library(_current_media_package(state), payload.action, payload.names, payload.targets)
    except (OSError, BadZipFile, ValueError, KeyError) as exc:
        raise HTTPException(400, detail=f"변경 내용을 확인하지 못했습니다. {exc}") from exc
    return {"token": plan.token, "changes": plan.changes}


@router.post("/apply")
def apply(state: Workspace, payload: ConfirmedRequest) -> dict:
    package = _current_media_package(state)
    try:
        plan = plan_library(package, payload.action, payload.names, payload.targets)
        if not secrets.compare_digest(payload.token.encode(), plan.token.encode()):
            raise ValueError("파일이나 작업본이 달라졌습니다. 변경 내용을 다시 확인해 주세요.")
        apply_library(package, plan)
    except (OSError, BadZipFile, ValueError, KeyError) as exc:
        raise HTTPException(409, detail=f"미디어를 변경하지 못했습니다. {exc}") from exc
    state.media_history.redo.clear()
    if payload.action != "replace":
        # Older cell and row edits can contain obsolete filenames.
        state.bulk = BulkHistory()
    return {"workspace": state.data(), "items": media_items(package)}
