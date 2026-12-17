"""Note type, field and cell operations for the local editor."""

from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StrictInt

from .api_workspace import Workspace
from .card_sync import plans
from .note_editing import (
    CardRemovalRequired,
    append_field,
    move_note_field_contents,
    move_notes_between_types,
    remove_field,
    remove_note_type,
    rename_field,
    reorder_field,
    save_as_note_type,
    set_note_field,
    summarize_field,
)
from .organization import deck_names
from .templates import validate_field_name

router = APIRouter()


class TemplatePatch(BaseModel):
    front: str | None = None
    back: str | None = None


class CssPatch(BaseModel):
    css: str


class FieldPatch(BaseModel):
    name: str


class FieldCreate(BaseModel):
    name: str


class NoteFieldPatch(BaseModel):
    value: str


class NoteTypeClone(BaseModel):
    name: str
    move_cards: bool = True


class NoteTypeMoveNotes(BaseModel):
    destination_id: str
    mapping: dict[str, StrictInt] | None = None
    confirmation_token: str | None = None


class FieldMove(BaseModel):
    destination_order: int
    mode: Literal["text", "media", "all"] = "all"


class FieldReorder(BaseModel):
    new_order: int


@router.patch("/api/note-types/{note_type_id}/templates/{template_index}")
def update_template(state: Workspace, note_type_id: str, template_index: int, patch: TemplatePatch) -> dict:
    note_type = state.note_type(note_type_id)
    if not 0 <= template_index < len(note_type.templates):
        raise HTTPException(status_code=404, detail="카드 템플릿을 찾지 못했습니다.")
    template = note_type.templates[template_index]
    if patch.front is not None:
        template.front = patch.front
    if patch.back is not None:
        template.back = patch.back
    return state.data() or {}


@router.patch("/api/note-types/{note_type_id}/css")
def update_css(state: Workspace, note_type_id: str, patch: CssPatch) -> dict:
    state.note_type(note_type_id).css = patch.css
    return state.data() or {}


def _validated_field_name(name: str) -> str:
    try:
        return validate_field_name(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/note-types/{note_type_id}/fields/{field_order}")
def update_field(state: Workspace, note_type_id: str, field_order: int, patch: FieldPatch) -> dict:
    note_type = state.note_type(note_type_id)
    name = _validated_field_name(patch.name)
    field = next((item for item in note_type.fields if item.order == field_order), None)
    if field is None:
        raise HTTPException(status_code=404, detail="필드를 찾지 못했습니다.")
    if any(item is not field and item.name.casefold() == name.casefold() for item in note_type.fields):
        raise HTTPException(status_code=400, detail="같은 이름의 필드가 이미 있습니다.")
    rename_field(note_type, field, name)
    return state.data() or {}


@router.post("/api/note-types/{note_type_id}/fields")
def add_field(state: Workspace, note_type_id: str, payload: FieldCreate) -> dict:
    note_type = state.note_type(note_type_id)
    name = _validated_field_name(payload.name)
    if any(item.name.casefold() == name.casefold() for item in note_type.fields):
        raise HTTPException(status_code=400, detail="같은 이름의 필드가 이미 있습니다.")
    append_field(note_type, name)
    return state.data() or {}


@router.delete("/api/note-types/{note_type_id}/fields/{field_order}")
def delete_field(state: Workspace, note_type_id: str, field_order: int, expected_name: str | None = None) -> dict:
    note_type = state.note_type(note_type_id)
    if len(note_type.fields) <= 1:
        raise HTTPException(status_code=400, detail="필드는 하나 이상 남겨야 합니다.")
    field_index = next((index for index, item in enumerate(note_type.fields) if item.order == field_order), None)
    if field_index is None:
        raise HTTPException(status_code=404, detail="필드를 찾지 못했습니다.")
    old_name = note_type.fields[field_index].name
    if expected_name is not None and old_name != expected_name:
        raise HTTPException(status_code=409, detail="필드 순서가 변경되었습니다. 삭제할 필드를 다시 선택해 주세요.")
    if note_type.fields[field_index].protected:
        raise HTTPException(status_code=400, detail="Anki에서 삭제를 제한한 필드입니다.")
    remove_field(note_type, field_index)
    return state.data() or {}


@router.get("/api/note-types/{note_type_id}/fields/{field_order}/content-summary")
def field_content_summary(state: Workspace, note_type_id: str, field_order: int) -> dict:
    note_type = state.note_type(note_type_id)
    if not 0 <= field_order < len(note_type.fields):
        raise HTTPException(status_code=404, detail="필드를 찾지 못했습니다.")
    return summarize_field(note_type, field_order)


@router.post("/api/note-types/{note_type_id}/fields/{field_order}/move")
def move_field_contents(state: Workspace, note_type_id: str, field_order: int, payload: FieldMove) -> dict:
    note_type = state.note_type(note_type_id)
    try:
        changed = move_note_field_contents(note_type, field_order, payload.destination_order, payload.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    workspace = state.data() or {}
    return {"workspace": workspace, "changed": changed}


@router.post("/api/note-types/{note_type_id}/fields/{field_order}/reorder")
def reorder_note_field(state: Workspace, note_type_id: str, field_order: int, payload: FieldReorder) -> dict:
    note_type = state.note_type(note_type_id)
    try:
        reorder_field(note_type, field_order, payload.new_order)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return state.data() or {}


@router.patch("/api/note-types/{note_type_id}/notes/{note_index}/fields/{field_order}")
def update_note_field(
    state: Workspace,
    note_type_id: str,
    note_index: int,
    field_order: int,
    patch: NoteFieldPatch,
    compact: bool = False,
) -> dict:
    note_type = state.note_type(note_type_id)
    if not 0 <= note_index < len(note_type.notes):
        raise HTTPException(status_code=404, detail="노트를 찾지 못했습니다.")
    if not 0 <= field_order < len(note_type.fields):
        raise HTTPException(status_code=404, detail="필드를 찾지 못했습니다.")
    if "\x1f" in patch.value:
        raise HTTPException(status_code=400, detail="Anki 필드 구분 문자는 입력할 수 없습니다.")
    package = state.require_package()
    previous = note_type.notes[note_index]
    deltas = set_note_field(
        package,
        note_type,
        note_index,
        field_order,
        patch.value,
        calculate_deltas=compact,
    )
    state.bulk.record_cell(package, note_type, note_index, previous)
    if deltas is None:
        return state.data() or {}

    card_delta, blank_delta = deltas
    # A conditional sibling may have its own deck. Keep active deck filters in sync.
    extra = {}
    if note_type.deck_overrides:
        plan = next(plans(package, note_type, only_row=note_index))
        extra["row_decks"] = deck_names(package, note_type, plan)
    return {
        **extra,
        "note_type_id": note_type_id,
        "note_index": note_index,
        "field_order": field_order,
        "value": patch.value,
        "card_delta": card_delta,
        "blank_delta": blank_delta,
    }


@router.post("/api/note-types/{note_type_id}/clone")
def clone_note_type(state: Workspace, note_type_id: str, payload: NoteTypeClone) -> dict:
    package = state.require_package()
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="노트 유형 이름을 입력해 주세요.")
    if any(item.name.casefold() == name.casefold() for item in package.note_types):
        raise HTTPException(status_code=400, detail="같은 이름의 노트 유형이 이미 있습니다.")
    source = state.note_type(note_type_id)
    copied = save_as_note_type(package, source, name, move_cards=payload.move_cards)
    state.selected_note_type_id = copied.id
    return state.data() or {}


@router.delete("/api/note-types/{note_type_id}")
def delete_note_type(state: Workspace, note_type_id: str) -> dict:
    package = state.require_package()
    try:
        remove_note_type(package, note_type_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if state.selected_note_type_id == note_type_id:
        state.selected_note_type_id = package.note_types[0].id if package.note_types else None
    return state.data() or {}


@router.post("/api/note-types/{note_type_id}/move-notes")
def move_notes(state: Workspace, note_type_id: str, payload: NoteTypeMoveNotes) -> dict:
    package = state.require_package()
    source = state.note_type(note_type_id)
    destination = state.note_type(payload.destination_id)
    mapping = None
    if payload.mapping is not None:
        try:
            if any(not re.fullmatch(r"0|[1-9][0-9]*", key) for key in payload.mapping):
                raise ValueError("잘못된 필드 번호입니다.")
            mapping = {int(key): value for key, value in payload.mapping.items()}
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="필드 대응 정보가 올바르지 않습니다.") from exc
    previous = package.recovery_path
    try:
        moved = move_notes_between_types(
            package,
            source,
            destination,
            mapping,
            confirmation_token=payload.confirmation_token,
        )
    except CardRemovalRequired as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.selected_note_type_id = destination.id
    recovery = package.recovery_path if package.recovery_path != previous else None
    return {"workspace": state.data(recovery_path=recovery), "moved": moved}
