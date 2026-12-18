"""Token-bound media jobs. Preview and retry preparation never call Azure."""

from __future__ import annotations

import base64
import secrets
import zipfile
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .api_workspace import Workspace
from .attachments import Options, prepare, speech_sample
from .edit_history import stamp

router = APIRouter(prefix="/api/note-types/{note_type_id}/attachments")


class Approval(BaseModel):
    token: str
    allow_partial: bool = False


class ListenRequest(BaseModel):
    token: str
    name: str


@router.post("/sample")
def sample(state: Workspace, note_type_id: str, payload: Options) -> dict:
    try:
        return speech_sample(state.require_package(), state.note_type(note_type_id), payload)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("/listen")
def listen(state: Workspace, note_type_id: str, payload: ListenRequest) -> dict:
    plan = state.attachments.plan
    if not plan or plan.note_type != note_type_id or not secrets.compare_digest(plan.token.encode(), payload.token.encode()):
        raise HTTPException(409, detail="음성 작업이 만료되었습니다.")
    task = next((t for t in plan.tasks.values() if t.name == payload.name and t.source is None), None)
    if not task or not task.ready:
        raise HTTPException(404, detail="생성된 음성을 찾을 수 없습니다.")
    try:
        return {"audio": base64.b64encode(task.ready.read_bytes()).decode("ascii")}
    except OSError as exc:
        raise HTTPException(404, detail="음성을 재생할 수 없습니다.") from exc


@router.post("/preview")
def preview(state: Workspace, note_type_id: str, payload: Options) -> dict:
    session = state.attachments
    if session.plan and session.plan.cursor:
        raise HTTPException(409, detail="진행 중인 파일 작업을 반영하거나 취소해 주세요.")
    try:
        session.plan = prepare(state.require_package(), state.note_type(note_type_id), payload)
        return session.plan.preview()
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("/{action}")
def process(
    state: Workspace, note_type_id: str, action: Literal["step", "apply", "cancel", "retry"], payload: Approval,
) -> dict:
    session = state.attachments
    plan = session.plan
    if not plan or plan.note_type != note_type_id or not secrets.compare_digest(plan.token.encode(), payload.token.encode()):
        raise HTTPException(409, detail="파일 작업이 만료되었습니다. 다시 비교해 주세요.")
    try:
        if action == "cancel":
            session.discard()
            return {"cancelled": True}
        item = state.note_type(note_type_id)
        package = state.require_package()
        if action != "step" or not plan.cursor:
            if plan.before != stamp(package, item) or plan.media != package.media:
                raise ValueError("노트나 미디어가 변경되었습니다. 작업을 취소하고 다시 비교하세요.")
        if action == "apply":
            edit = plan.edit(item, payload.allow_partial)
            state.bulk.change(package, item, "apply", edit)
            if edit.files:
                state.media_history.redo.clear()
            state.selected_note_type_id = item.id
            session.plan = None
            return state.data() or {}
        if action == "retry":
            plan.retry()
        else:
            plan.step(session.directory())
        return plan.progress()
    except (OSError, ValueError) as exc:
        raise HTTPException(409, detail=str(exc)) from exc
