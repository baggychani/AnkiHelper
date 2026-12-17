"""Preview cards, exchange designs and export the selected deck or note type."""

from __future__ import annotations

import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import preview
from .api_workspace import Workspace
from .apkg_codec import ApkgReadError
from .design import (
    ankidesign_media_conflicts,
    apply_ankidesign,
    design_media_lists,
    export_ankidesign,
    export_design,
    read_ankidesign,
)
from .media import export_media
from .note_editing import CardRemovalRequired
from .package_io import write_apkg_snapshot
from .project import export_project, export_tsv
from .templates import template_field_names

router = APIRouter()


class AnkiDesignInspectRequest(BaseModel):
    path: str


class AnkiDesignApplyRequest(BaseModel):
    path: str
    field_mapping: dict[str, str] = {}
    overwrite_media: bool = False
    confirmation_token: str | None = None


def _temporary_file_response(path: Path, *, filename: str, media_type: str) -> FileResponse:
    """Stream a generated download and remove its staging file afterwards."""
    return FileResponse(
        path,
        filename=filename,
        media_type=media_type,
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


@router.get("/api/note-types/{note_type_id}/preview")
def preview_card(
    state: Workspace,
    request: Request,
    note_type_id: str,
    template_index: int = 0,
    side: Literal["front", "back"] = "front",
    note_index: int = 0,
    cloze_ordinal: int = 0,
) -> dict:
    note_type = state.note_type(note_type_id)
    if not 0 <= template_index < len(note_type.templates):
        raise HTTPException(status_code=404, detail="카드 템플릿을 찾지 못했습니다.")
    return preview.render_card_preview(
        note_type,
        package=state.package,
        media_base_url=str(request.base_url).rstrip("/"),
        preview_token=state.preview_token,
        template_index=template_index,
        side=side,
        note_index=note_index,
        cloze_ordinal=cloze_ordinal,
    )


_MEDIA_TYPE_LABELS = {
    "audio": "음성",
    "image": "이미지",
    "video": "영상",
    "font": "폰트",
    "other": "기타",
}


@router.get("/api/note-types/{note_type_id}/ankidesign/preview")
def preview_ankidesign(state: Workspace, note_type_id: str) -> dict:
    package = state.require_package()
    note_type = state.note_type(note_type_id)
    media, missing = design_media_lists(package, note_type)
    return {"missing": missing, "media": media}


@router.get("/api/note-types/{note_type_id}/ankidesign")
def download_ankidesign(state: Workspace, note_type_id: str) -> FileResponse:
    package = state.require_package()
    note_type = state.note_type(note_type_id)
    temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-", suffix=".ankidesign", delete=False)
    temporary.close()
    target = Path(temporary.name)
    try:
        export_ankidesign(package, note_type, target)
    except ValueError as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _temporary_file_response(
        target, filename=f"{note_type.name}.ankidesign", media_type="application/octet-stream"
    )


@router.post("/api/note-types/{note_type_id}/ankidesign/inspect")
def inspect_ankidesign(state: Workspace, note_type_id: str, payload: AnkiDesignInspectRequest) -> dict:
    package = state.require_package()
    note_type = state.note_type(note_type_id)
    try:
        design = read_ankidesign(payload.path)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    markups = [design.css, *(side for template in design.templates for side in (template.front, template.back))]
    return {
        "templates": [
            {"name": template.name, "front": template.front, "back": template.back} for template in design.templates
        ],
        "css": design.css,
        "fields": template_field_names(*markups),
        "media": list(design.media),
        "conflicts": ankidesign_media_conflicts(package, design),
        "current_fields": [field.name for field in note_type.fields],
    }


@router.post("/api/note-types/{note_type_id}/ankidesign")
def import_ankidesign(state: Workspace, note_type_id: str, payload: AnkiDesignApplyRequest) -> dict:
    package = state.require_package()
    note_type = state.note_type(note_type_id)
    previous = package.recovery_path
    try:
        design = read_ankidesign(payload.path)
        apply_ankidesign(
            package,
            note_type,
            design,
            payload.field_mapping,
            overwrite_media=payload.overwrite_media,
            confirmation_token=payload.confirmation_token,
        )
    except CardRemovalRequired as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    recovery = package.recovery_path if package.recovery_path != previous else None
    state.media_history.redo.clear()
    return state.data(recovery_path=recovery) or {}


@router.get("/api/note-types/{note_type_id}/export/{kind}")
def download_export(
    state: Workspace,
    note_type_id: str,
    kind: Literal["tsv", "design", "bundle", "media", "project"],
    media_type: Literal["audio", "image", "video", "font", "other"] | None = None,
    names: list[str] | None = Query(default=None),
) -> FileResponse:
    package = state.require_package()
    note_type = state.note_type(note_type_id)
    media_label = f"_{_MEDIA_TYPE_LABELS[media_type]}" if kind == "media" and media_type else ""
    suffix, filename = {
        "tsv": (".tsv", f"{note_type.name}_input.tsv"),
        "design": (".json", f"{note_type.name}_design.json"),
        "bundle": (".apkg", f"{note_type.name}_수정본.apkg"),
        "media": (".zip", f"{note_type.name}_미디어{media_label}.zip"),
        "project": (".zip", f"{note_type.name}_편집프로젝트.zip"),
    }[kind]
    temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-", suffix=suffix, delete=False)
    temporary.close()
    target = Path(temporary.name)
    try:
        if kind == "tsv":
            export_tsv(note_type, target)
        elif kind == "design":
            export_design(note_type, target)
        elif kind == "media":
            export_media(package, target, media_type, set(names) if names else None)
        elif kind == "project":
            export_project(package, note_type, target)
        else:
            write_apkg_snapshot(package, target)
    except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile, ApkgReadError, ValueError) as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _temporary_file_response(target, filename=filename, media_type="application/octet-stream")
