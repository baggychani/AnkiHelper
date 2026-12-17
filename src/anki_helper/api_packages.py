"""Open, save, copy and select the current package or edit project."""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .api_workspace import Workspace
from .apkg_codec import ApkgReadError
from .models import DeckPackage
from .package_io import read_apkg, write_apkg_snapshot
from .project import import_project, open_project

router = APIRouter()


class OpenPackageRequest(BaseModel):
    path: str


class SelectedNoteType(BaseModel):
    note_type_id: str


class SavePackageRequest(BaseModel):
    path: str | None = None


class ImportProjectRequest(BaseModel):
    path: str


@router.get("/api/workspace")
def workspace(state: Workspace) -> dict | None:
    return state.data()


@router.put("/api/workspace/selected-note-type")
def select_note_type(state: Workspace, payload: SelectedNoteType) -> dict:
    state.note_type(payload.note_type_id)
    state.selected_note_type_id = payload.note_type_id
    return state.data() or {}


@router.post("/api/packages/open")
def open_package(state: Workspace, payload: OpenPackageRequest) -> dict:
    source = Path(payload.path)
    if not source.is_file():
        raise HTTPException(status_code=400, detail="선택한 파일을 찾을 수 없습니다.")
    project = source.suffix.lower() == ".zip"
    try:
        package = open_project(source) if project else read_apkg(source)
    except (ApkgReadError, ValueError, OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.activate(package, requires_save_as=project)
    return state.data() or {}


def _validate_copy_path(package: DeckPackage, destination: Path) -> None:
    if destination.suffix.lower() != ".apkg":
        raise HTTPException(status_code=400, detail="APKG 형식으로만 저장할 수 있습니다.")
    if destination.resolve() == package.source.resolve() or (
        destination.exists() and destination.samefile(package.source)
    ):
        raise HTTPException(
            status_code=409, detail="열린 APKG를 덮어쓸 수 없습니다. 사본을 저장할 다른 경로를 선택해 주세요."
        )


@router.post("/api/packages/copy")
def copy_package(state: Workspace, payload: SavePackageRequest) -> dict:
    package = state.require_package()
    if not payload.path:
        raise HTTPException(status_code=400, detail="사본을 저장할 경로를 선택해 주세요.")
    destination = Path(payload.path)
    try:
        _validate_copy_path(package, destination)
        write_apkg_snapshot(package, destination)
    except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile, ApkgReadError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"APKG 사본을 저장하지 못했습니다: {exc}") from exc
    return {"saved_to": str(destination)}


@router.post("/api/packages/save")
def save_package(state: Workspace, payload: SavePackageRequest) -> dict:
    package = state.require_package()
    destination = Path(payload.path) if payload.path else package.source
    if state.requires_save_as and not payload.path:
        raise HTTPException(status_code=400, detail="편집 프로젝트는 처음 저장할 APKG 위치를 선택해야 합니다.")
    if destination.suffix.lower() != ".apkg":
        raise HTTPException(status_code=400, detail="APKG 형식으로만 저장할 수 있습니다.")
    selected_index = next((i for i, item in enumerate(package.note_types) if item.id == state.selected_note_type_id), 0)
    try:
        if state.requires_save_as:
            _validate_copy_path(package, destination)
        saved_package, backup = write_apkg_snapshot(package, destination, backup=not state.requires_save_as)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile, ApkgReadError) as exc:
        raise HTTPException(status_code=500, detail=f"APKG 저장에 실패했습니다: {exc}") from exc
    state.activate(saved_package, requires_save_as=False, selected_index=selected_index)
    return {"workspace": state.data(), "saved_to": str(destination), "backup": str(backup) if backup else None}


@router.post("/api/projects/import")
def import_edit_project(state: Workspace, payload: ImportProjectRequest) -> dict:
    package = state.require_package()
    try:
        note_type = import_project(package, payload.path)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.requires_save_as = True
    return {"workspace": state.data(), "note_type_id": note_type.id}
