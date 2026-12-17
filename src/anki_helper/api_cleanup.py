"""Review data quality per note type and submit only reviewed corrections."""

from __future__ import annotations

import secrets
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, StrictInt

from .api_workspace import Workspace
from .bulk_edit import PendingEdit, Planner
from .cleanup import MergeDelete, clean, inspect, merge
from .note_editing import CardRemovalRequired
from .row_editing import plan_rows

router = APIRouter(prefix="/api/note-types/{note_type_id}/cleanup")


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[StrictInt]


class Identity(Selection):
    keys: list[StrictInt]
    trim: bool = False
    ignore_case: bool = False


class Scan(Identity):
    required: list[StrictInt]


class Merge(Identity):
    revision: str
    keep: StrictInt
    sources: list[StrictInt]
    remove: list[StrictInt] = []


class Transformation(Selection):
    mode: Literal["trim", "spaces", "breaks", "html", "regex", "join", "split"]
    fields: list[StrictInt]
    targets: list[StrictInt] = []
    separator: str = ""
    overwrite: bool = False
    pattern: str = ""
    replacement: str = ""


class Approval(BaseModel):
    token: str
    confirmation_token: str


@router.post("/inspect")
def inspect_notes(state: Workspace, note_type_id: str, payload: Scan) -> dict:
    item = state.note_type(note_type_id)
    try:
        return inspect(state.require_package(), item, **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("/preview")
def preview_cleanup(state: Workspace, note_type_id: str, payload: Merge | Transformation) -> dict:
    state.bulk.pending = None
    item = state.note_type(note_type_id)
    try:
        planner = Planner(state.require_package(), item, None)
        if isinstance(payload, Merge):
            edit, info = merge(planner, **payload.model_dump())
        else:
            info = clean(planner, **payload.model_dump())
            edit = planner.edit
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    state.bulk.pending = PendingEdit(edit)
    return {**info, "token": state.bulk.pending.token}


@router.post("/merge-delete")
def confirm_merge(state: Workspace, note_type_id: str, payload: Approval) -> dict:
    """A normal bulk apply cannot authorize deletion, even with a valid preview token."""
    plan = state.bulk.pending
    if not plan or not isinstance(plan.edit, MergeDelete) or not secrets.compare_digest(
        plan.token.encode(), payload.token.encode()
    ):
        raise HTTPException(409, detail="합치기 미리보기를 다시 확인해 주세요.")
    item = state.note_type(note_type_id)
    package = state.require_package()
    previous = package.recovery_path
    edit = plan.edit
    if not edit.matches(package, item, False):
        raise HTTPException(409, detail="노트가 변경되었습니다. 다시 검사해 주세요.")
    try:
        edit.deletion = plan_rows(package, item, "delete", edit.donors, None, None, payload.confirmation_token)
        state.bulk.change(package, item, "apply", edit)
    except CardRemovalRequired as exc:
        raise HTTPException(409, detail="노트 삭제를 다시 확인해 주세요.") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    state.selected_note_type_id = item.id
    recovery = package.recovery_path if previous != package.recovery_path else None
    return state.data(recovery_path=recovery) or {}
