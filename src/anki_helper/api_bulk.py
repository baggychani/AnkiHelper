"""One reviewed, single-use plan per workspace for Excel merges and grid paste."""

from __future__ import annotations

import csv
import secrets
from pathlib import Path
from typing import Literal
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, StrictInt

from .api_tables import _import_revision, _requested_table
from .api_workspace import Workspace
from .bulk_edit import MatchOptions, PendingEdit, Planner
from .linked_xlsx import export_linked_xlsx, read_linked_xlsx
from .note_editing import CardRemovalRequired
from .organization import plan_organization
from .row_editing import plan_rows

router = APIRouter(prefix="/api/note-types/{note_type_id}/bulk")


class Paste(BaseModel):
    text: str
    rows: list[StrictInt]
    column: StrictInt
    allow_append: bool


class PasteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paste: Paste
    deck_id: str | None = None


class Replacement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[StrictInt]
    column: StrictInt
    find: str
    replacement: str
    mode: Literal["contains", "prefix", "suffix", "exact"]
    case_sensitive: bool = True


class ReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replace: Replacement


class Organization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[StrictInt]
    deck: str = ""
    add_tags: list[str] = []
    remove_tags: list[str] = []


class OrganizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organize: Organization


class MergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    source_revision: str
    sheet_name: str
    first_row_is_header: bool
    mapping: dict[int, StrictInt]
    keys: list[StrictInt]
    fill_only: list[StrictInt]
    allow_add: bool
    allow_update: bool
    clear_blanks: bool
    deck_id: str | None = None


class Approval(BaseModel):
    token: str


class Destination(BaseModel):
    path: str


class RowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["add", "duplicate", "delete"]
    rows: list[StrictInt]
    values: list[str] | None = None
    deck_id: str | None = None
    confirmation_token: str | None = None


def _plan_table(planner: Planner, source: Path, payload: MergeRequest) -> None:
    options = MatchOptions(
        payload.mapping, payload.keys, payload.fill_only, payload.allow_add, payload.allow_update, payload.clear_blanks
    )
    with _import_revision(source, "표 원본", payload.source_revision):
        linked = read_linked_xlsx(source, payload.sheet_name, planner.item)
        if linked is not None:
            rows, original = linked
            planner.merge(rows, options, first_row=2, baseline=original)
        else:
            table = _requested_table(source, payload.sheet_name)
            start = int(payload.first_row_is_header)
            planner.merge(table.rows[start:], options, first_row=start + 1)


@router.post("/preview")
def preview(
    state: Workspace, note_type_id: str, payload: MergeRequest | PasteRequest | ReplaceRequest | OrganizeRequest,
) -> dict:
    state.bulk.pending = None
    item = state.note_type(note_type_id)
    try:
        package = state.require_package()
        if isinstance(payload, OrganizeRequest):
            edit, info = plan_organization(package, item, **payload.organize.model_dump())
            state.bulk.pending = PendingEdit(edit)
            return {**info, "token": state.bulk.pending.token}
        planner = Planner(package, item, None if isinstance(payload, ReplaceRequest) else payload.deck_id)
        pending = PendingEdit(planner.edit)
        if isinstance(payload, PasteRequest):
            planner.paste(**payload.paste.model_dump())
        elif isinstance(payload, ReplaceRequest):
            planner.replace(**payload.replace.model_dump())
        else:
            pending.source = Path(payload.path)
            pending.revision = payload.source_revision
            _plan_table(planner, pending.source, payload)
        info = planner.summary()
    except (OSError, ValueError, BadZipFile, csv.Error, ParseError, KeyError) as exc:
        raise HTTPException(400, detail=f"변경 내용을 확인하지 못했습니다. {exc}") from exc
    state.bulk.pending = pending
    return {**info, "token": pending.token}


@router.post("/apply")
def apply(state: Workspace, note_type_id: str, payload: Approval) -> dict:
    plan = state.bulk.pending
    if not plan or not secrets.compare_digest(plan.token.encode(), payload.token.encode()):
        raise HTTPException(409, detail="미리보기가 만료되었습니다. 변경 내용을 다시 확인해 주세요.")
    try:
        if plan.source is not None:
            with _import_revision(plan.source, "표 원본", plan.revision):
                pass
        item = state.note_type(note_type_id)
        state.bulk.change(state.require_package(), item, "apply", plan.edit)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, detail=f"변경을 반영하지 못했습니다. {exc}") from exc
    state.selected_note_type_id = item.id
    return state.data() or {}


@router.post("/export")
def export(state: Workspace, note_type_id: str, payload: Destination) -> dict:
    item = state.note_type(note_type_id)
    try:
        export_linked_xlsx(state.require_package(), item, Path(payload.path))
    except (OSError, ValueError) as exc:
        raise HTTPException(400, detail=f"편집용 엑셀을 만들지 못했습니다. {exc}") from exc
    return {"saved_to": payload.path}


@router.post("/rows")
def edit_rows(state: Workspace, note_type_id: str, payload: RowRequest) -> dict:
    package = state.require_package()
    item = state.note_type(note_type_id)
    previous = package.recovery_path
    try:
        edit = plan_rows(package, item, **payload.model_dump())
        state.bulk.change(package, item, "apply", edit)
    except CardRemovalRequired as exc:
        raise HTTPException(409, detail=exc.detail) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    state.selected_note_type_id = item.id
    recovery = package.recovery_path if package.recovery_path != previous else None
    return state.data(recovery_path=recovery) or {}


@router.post("/{direction}")
def history(state: Workspace, note_type_id: str, direction: Literal["undo", "redo"]) -> dict:
    item = state.note_type(note_type_id)
    try:
        state.bulk.change(state.require_package(), item, direction)
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    state.selected_note_type_id = item.id
    return state.data() or {}
