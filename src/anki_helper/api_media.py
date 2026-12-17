"""Media management and byte-range responses for the editor and preview."""

from __future__ import annotations

import hashlib
import mimetypes
import re
import secrets
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .api_workspace import BackendState, Workspace
from .media import (
    _media_is_available,
    _read_media_bytes,
    import_media,
    media_health,
    media_items,
    media_references_for,
    rename_media,
)
from .models import DeckPackage
from .package_io import _check_source_revision

router = APIRouter()


_byte_range = re.compile(r"bytes=(?P<start>\d*)-(?P<end>\d*)$")


def _media_response(
    package: DeckPackage, stored_name: str, *, filename: str, range_header: str | None = None
) -> Response:
    """Serve stable media bytes, including the single ranges used by players.

    Previously, every audio range request was served from a new temporary file.
    Its changing ETag/mtime made one MP3 look like different resources to the
    WebView decoder, causing metallic clicks at the start or end of some files.
    Stable decoded bytes, validators, and explicit ranges fixed that issue; the
    no-store policy also prevents /api/media/0 cache reuse across APKG files.
    """
    data = _read_media_bytes(package, stored_name)
    immutable = package.source_revision is not None and stored_name not in package.pending_media
    etag = package.media_etags.get(stored_name) if immutable else None
    if etag is None:
        etag = f'"{hashlib.sha256(data).hexdigest()}"'
        if immutable:
            package.media_etags[stored_name] = etag
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    size = len(data)
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "ETag": etag,
    }
    if not range_header:
        return Response(data, media_type=media_type, headers=headers)

    match = _byte_range.fullmatch(range_header.strip())
    if match is None or size == 0:
        headers["Content-Range"] = f"bytes */{size}"
        return Response(status_code=416, headers=headers)

    start_text, end_text = match.group("start"), match.group("end")
    if not start_text and not end_text:
        headers["Content-Range"] = f"bytes */{size}"
        return Response(status_code=416, headers=headers)
    if start_text:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
    else:
        suffix_length = int(end_text)
        if suffix_length <= 0:
            headers["Content-Range"] = f"bytes */{size}"
            return Response(status_code=416, headers=headers)
        start, end = max(size - suffix_length, 0), size - 1
    if start >= size or end < start:
        headers["Content-Range"] = f"bytes */{size}"
        return Response(status_code=416, headers=headers)
    end = min(end, size - 1)
    headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return Response(data[start : end + 1], status_code=206, media_type=media_type, headers=headers)


class MediaImportRequest(BaseModel):
    paths: list[str]
    template_asset: bool = False


class MediaRenameRequest(BaseModel):
    name: str
    expected_name: str | None = None


class MediaDeleteRequest(BaseModel):
    stored_names: list[str]
    force: bool = False
    expected_names: dict[str, str] | None = None


class MediaHistoryRequest(BaseModel):
    direction: Literal["undo", "redo"]
    token: str


def _current_media_package(state: BackendState) -> DeckPackage:
    package = state.require_package()
    try:
        _check_source_revision(package)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=409, detail="원본 APKG가 변경되었습니다. 파일을 다시 열어 주세요.") from exc
    return package


def _media_name(package: DeckPackage, stored_name: str) -> str:
    if stored_name not in package.media or not _media_is_available(package, stored_name):
        raise HTTPException(status_code=404, detail="미디어 파일을 찾지 못했습니다.")
    return package.media[stored_name]


@router.get("/api/media")
def list_media(state: Workspace) -> list[dict]:
    return media_items(_current_media_package(state))


@router.get("/api/media/health")
def inspect_media_health(state: Workspace) -> dict:
    return media_health(_current_media_package(state))


@router.post("/api/media/import")
def add_media(state: Workspace, payload: MediaImportRequest) -> dict:
    package = state.require_package()
    if not payload.paths:
        raise HTTPException(status_code=400, detail="추가할 미디어 파일을 선택해주세요.")
    try:
        added = import_media(package, payload.paths, template_asset=payload.template_asset)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.media_history.redo.clear()
    return {"workspace": state.data(), "items": added}


def _check_media_identity(package: DeckPackage, stored_name: str, expected_name: str | None) -> None:
    if expected_name is not None and package.media.get(stored_name) != expected_name:
        raise HTTPException(status_code=409, detail="저장 후 미디어 목록이 바뀌었습니다. 파일을 다시 선택해 주세요.")


@router.patch("/api/media/{stored_name}")
def rename_media_file(state: Workspace, stored_name: str, payload: MediaRenameRequest) -> dict:
    package = _current_media_package(state)
    if stored_name not in package.media:
        raise HTTPException(status_code=404, detail="미디어 파일을 찾지 못했습니다.")
    _check_media_identity(package, stored_name, payload.expected_name)
    old_name = package.media[stored_name]
    try:
        item = rename_media(package, stored_name, payload.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if old_name != item["name"]:
        state.media_history.redo.clear()
    return {
        "workspace": state.data(),
        "item": item,
        "old_name": old_name,
        "new_name": item["name"],
    }


@router.post("/api/media/delete")
def delete_media_files(state: Workspace, payload: MediaDeleteRequest) -> dict:
    """Delete several media files after a single shared reference scan."""
    package = _current_media_package(state)
    if not payload.stored_names:
        raise HTTPException(status_code=400, detail="삭제할 미디어 파일을 선택해주세요.")
    if payload.expected_names is not None:
        for stored_name in payload.stored_names:
            if stored_name not in payload.expected_names:
                raise HTTPException(status_code=400, detail="선택한 파일 이름이 누락되었습니다.")
            _check_media_identity(package, stored_name, payload.expected_names[stored_name])
    names = {key: _media_name(package, key) for key in payload.stored_names}
    all_references = media_health(package)["references"]
    references = {stored_name: all_references.get(names[stored_name], []) for stored_name in payload.stored_names}
    used = [stored_name for stored_name, entries in references.items() if entries]
    if used and not payload.force:
        preview = ", ".join(names[stored_name] for stored_name in used[:3])
        extra = f" 외 {len(used) - 3}개" if len(used) > 3 else ""
        raise HTTPException(
            status_code=409, detail=f"{preview}{extra}은(는) 카드·디자인에서 사용 중입니다. 강제로 삭제할 수 있습니다."
        )
    state.media_history.delete(package, names, references)
    return {"workspace": state.data(), "references": references}


@router.delete("/api/media/{stored_name}")
def delete_media(state: Workspace, stored_name: str, force: bool = False, expected_name: str | None = None) -> dict:
    package = _current_media_package(state)
    name = _media_name(package, stored_name)
    _check_media_identity(package, stored_name, expected_name)
    references = media_references_for(package, name)
    if references and not force:
        locations = ", ".join(reference["location"] for reference in references[:3])
        extra = f" 외 {len(references) - 3}곳" if len(references) > 3 else ""
        raise HTTPException(
            status_code=409, detail=f"이 미디어는 {locations}{extra}에서 사용 중입니다. 강제로 삭제할 수 있습니다."
        )
    state.media_history.delete(package, {stored_name: name}, {stored_name: references})
    return {"workspace": state.data(), "references": references}


@router.post("/api/media/history")
def change_media_history(state: Workspace, payload: MediaHistoryRequest) -> dict:
    package = _current_media_package(state)
    try:
        state.media_history.change(package, payload.direction, payload.token)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"workspace": state.data(), "items": media_items(package)}


@router.get("/api/media/{stored_name}")
def download_media(state: Workspace, stored_name: str, request: Request, expected_name: str | None = None) -> Response:
    package = _current_media_package(state)
    name = _media_name(package, stored_name)
    _check_media_identity(package, stored_name, expected_name)
    return _media_response(package, stored_name, filename=name, range_header=request.headers.get("range"))


@router.get("/api/preview-media/{token}/{stored_name}")
def download_preview_media(state: Workspace, token: str, stored_name: str, request: Request) -> Response:
    """Serve a capability-scoped media byte stream to an opaque preview iframe."""
    package = state.package
    if package is None or not secrets.compare_digest(token, state.preview_token):
        raise HTTPException(status_code=404, detail="미리보기 미디어를 찾지 못했습니다.")
    name = _media_name(_current_media_package(state), stored_name)
    response = _media_response(package, stored_name, filename=name, range_header=request.headers.get("range"))
    if request.headers.get("origin") == "null":
        response.headers["Access-Control-Allow-Origin"] = "null"
        response.headers["Vary"] = "Origin"
    return response
