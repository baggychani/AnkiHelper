"""Local API used by the Tauri desktop shell.

The API intentionally binds to loopback only.  It is a private bridge between
the installed desktop UI and the existing APKG parsing/export domain code.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
import asyncio
import os
import tempfile
import base64
import hashlib
import html
import json
import mimetypes
import re
import secrets
import sqlite3
import zipfile
from dataclasses import asdict, dataclass, field as dataclass_field
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, StrictInt
from starlette.background import BackgroundTask
from starlette.middleware.base import BaseHTTPMiddleware

from .card_generation import cloze_card_ordinal, cloze_numbers
from .card_sync import card_counts
from .anki_package import (
    ApkgReadError,
    CardRemovalRequired,
    DeckPackage,
    Field,
    NoteType,
    TablePreview,
    Template,
    SCRIPT_CONTENT,
    SCRIPT_STRING,
    _file_revision,
    _check_source_revision,
    _media_is_available,
    _read_media_bytes,
    ankidesign_media_conflicts,
    apply_ankidesign,
    design_media_lists,
    export_ankidesign,
    export_design,
    export_media,
    export_project,
    export_tsv,
    cloze_ordinals,
    field_content_kind,
    import_project,
    import_media,
    inspect_table_source,
    media_health,
    media_items,
    media_reference_filename,
    media_references_for,
    move_note_field_contents,
    move_notes_between_types,
    read_ankidesign,
    read_apkg,
    remove_media,
    remove_media_files,
    remove_note_type,
    rename_media,
    render_template,
    reorder_field,
    rewrite_template_fields,
    validate_field_name,
    write_apkg_snapshot,
    save_as_note_type,
    split_field_content,
    template_field_names,
    create_package_from_table,
    decode_media_payload,
)


@dataclass(slots=True)
class BackendState:
    """Mutable workspace owned by one desktop-app instance."""

    package: DeckPackage | None = None
    selected_note_type_id: str | None = None
    requires_save_as: bool = False
    preview_token: str = dataclass_field(default_factory=lambda: secrets.token_urlsafe(32))


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Release staged files belonging to this app instance on shutdown."""
    try:
        yield
    finally:
        state: BackendState = application.state.workspace
        _cleanup_ephemeral_package(state.package)
        state.package = None
        state.selected_note_type_id = None
        state.requires_save_as = False


app = FastAPI(title="Anki Helper local engine", docs_url=None, redoc_url=None, lifespan=lifespan)
app.state.workspace = BackendState()

API_TOKEN_ENV = "ANKI_HELPER_API_TOKEN"
API_TOKEN_HEADER = "x-anki-helper-token"


def _configured_api_token() -> str:
    return os.environ.get(API_TOKEN_ENV, "").strip()


def _provided_api_token(request: Request) -> str:
    header = request.headers.get(API_TOKEN_HEADER, "").strip()
    query = request.query_params.get("access_token", "").strip()
    return header or query


def _is_public_local_path(path: str) -> bool:
    return path in {"/health", "/api/health"} or path.startswith("/api/preview-media/")


class LocalApiTokenMiddleware(BaseHTTPMiddleware):
    """Lock the loopback API when the desktop shell issued a session token.

    Preview media keeps its own capability token in the URL so the sandboxed
    card iframe can load images without this header. Added before CORS so a
    401 still gets Access-Control-Allow-Origin.
    """

    async def dispatch(self, request: Request, call_next):
        expected = _configured_api_token()
        if not expected or _is_public_local_path(request.url.path):
            return await call_next(request)
        provided = _provided_api_token(request)
        if not provided or not secrets.compare_digest(provided, expected):
            return JSONResponse({"detail": "로컬 API 토큰이 필요합니다."}, status_code=401)
        return await call_next(request)


_workspace_lock = asyncio.Lock()


class SerializeWorkspaceAccessMiddleware(BaseHTTPMiddleware):
    """Process one request against the shared workspace at a time.

    Route handlers below are plain ``def`` functions, so Starlette runs each
    one in a worker thread rather than the event loop.  With exactly one
    ``BackendState`` per app instance, two of those threads -- an in-flight
    preview poll and a field edit landing at the same time, or two edits
    fired back to back -- can genuinely run concurrently and race on the
    same in-memory package (or worse, on a save that swaps it out from under
    a request that started before the save did).  A local, single-user
    desktop app has no real need for that concurrency, so trading a little
    latency for removing the race entirely is the right call.
    """

    async def dispatch(self, request: Request, call_next):
        async with _workspace_lock:
            return await call_next(request)


app.add_middleware(SerializeWorkspaceAccessMiddleware)
app.add_middleware(LocalApiTokenMiddleware)
app.add_middleware(
    CORSMiddleware,
    # Tauri 2's Windows WebView uses http://tauri.localhost.  The backend is
    # loopback-only, so allowing the desktop shell and development origins is
    # safe and prevents browser-level "Failed to fetch" errors on APKG open.
    allow_origins=[
        "http://localhost:1420",
        "http://127.0.0.1:1420",
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _backend_state() -> BackendState:
    return app.state.workspace


def _rotate_preview_token(state: BackendState) -> None:
    """Invalidate preview-only media URLs when the active package changes."""
    state.preview_token = secrets.token_urlsafe(32)


_sound_marker = re.compile(
    r"<span class=(?P<class_quote>[\"'])sound(?P=class_quote)\s+"
    r"(?:(?:data-anki-autoplay=(?P<autoplay_quote>[\"'])(?P<autoplay>.*?)(?P=autoplay_quote))\s+)?"
    r"data-sound=(?P<value_quote>[\"'])(?P<filename>.*?)(?P=value_quote)>.*?</span>",
    re.DOTALL,
)
_tts_marker = re.compile(
    r"<span class=(?P<class_quote>[\"'])tts(?P=class_quote)\s+"
    r"data-tts=(?P<value_quote>[\"'])(?P<spoken>.*?)(?P=value_quote)></span>",
    re.DOTALL,
)
# Anki Desktop / AnkiDroid replay control markup (reviewer.scss defaults).
_replay_svg = (
    "<svg class='playImage' viewBox='0 0 64 64' version='1.1' aria-hidden='true'>"
    "<circle cx='32' cy='32' r='29'/>"
    "<path d='M56.502,32.301l-37.502,20.101l0.329,-40.804l37.173,20.703Z'/>"
    "</svg>"
)
_replay_button_css = (
    ".replay-button{text-decoration:none;display:inline-flex;vertical-align:middle;margin:3px;"
    "cursor:pointer;border:none;background:none;padding:0;font:inherit}"
    ".replay-button span{display:inline-flex;vertical-align:middle;padding:5px}"
    ".replay-button svg{display:inline;width:1em;height:1em;min-width:32px;min-height:32px}"
    ".replay-button svg circle{fill:#fff;stroke:#414141}"
    ".replay-button svg path{fill:#414141}"
    ".replay-button.playing svg circle{fill:#414141;stroke:#414141}"
    ".replay-button.playing svg path{fill:#fff}"
    ".replay-button:disabled{opacity:.5;cursor:default}"
)
_preview_url_attribute = re.compile(
    r"(?P<prefix>(?<![\w.])(?:src|poster|href)\s*=\s*)(?:(?P<quote>[\"'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)
_css_url = re.compile(
    r"url\(\s*(?:(?P<quote>[\"'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^)\s]+))\s*\)",
    re.IGNORECASE,
)
_css_import = re.compile(r"(?P<prefix>@import\s+)(?P<quote>[\"'])(?P<url>.*?)(?P=quote)", re.IGNORECASE)
_srcset_attribute = re.compile(
    r"(?P<prefix>(?<![\w.])srcset\s*=\s*)(?:(?P<quote>[\"'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)
_byte_range = re.compile(r"bytes=(?P<start>\d*)-(?P<end>\d*)$")


def _temporary_file_response(path: Path, *, filename: str, media_type: str) -> FileResponse:
    """Stream a generated download and remove its staging file afterwards."""
    return FileResponse(
        path,
        filename=filename,
        media_type=media_type,
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


def _media_response(package: DeckPackage, stored_name: str, *, filename: str, range_header: str | None = None) -> Response:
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
    return Response(data[start:end + 1], status_code=206, media_type=media_type, headers=headers)


def _cleanup_ephemeral_package(package: DeckPackage | None) -> None:
    """Remove only package copies that this process staged in the temp directory."""
    if package is None:
        return
    for staged_path in package.pending_media.values():
        staged_path.unlink(missing_ok=True)
    package.pending_media.clear()
    if not package.owns_temporary_source:
        return
    source = package.source
    try:
        temporary_root = Path(tempfile.gettempdir()).resolve()
        if source.is_file() and temporary_root in source.resolve().parents:
            source.unlink(missing_ok=True)
    except OSError:
        pass


class OpenPackageRequest(BaseModel):
    path: str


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


class SelectedNoteType(BaseModel):
    note_type_id: str


class FieldMove(BaseModel):
    destination_order: int
    mode: Literal["text", "media", "all"] = "all"


class FieldReorder(BaseModel):
    new_order: int


class SavePackageRequest(BaseModel):
    path: str | None = None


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


class ImportProjectRequest(BaseModel):
    path: str


class AnkiDesignInspectRequest(BaseModel):
    path: str


class AnkiDesignApplyRequest(BaseModel):
    path: str
    field_mapping: dict[str, str] = {}
    overwrite_media: bool = False
    confirmation_token: str | None = None


class TableInspectRequest(BaseModel):
    path: str
    sheet_name: str | None = None


class TableCreateRequest(BaseModel):
    path: str
    source_revision: str | None = None
    sheet_name: str | None = None
    first_row_is_header: bool = False
    field_names: list[str]
    deck_name: str = "새 덱"
    note_type_name: str = "기본"
    front_field: StrictInt = 0
    back_field: StrictInt = 1
    template_source_path: str | None = None
    template_source_revision: str | None = None
    template_note_type_id: str | None = None
    field_mapping: dict[str, StrictInt] | None = None
    included_columns: list[StrictInt] | None = None


class NoteTypeSourceRequest(BaseModel):
    path: str


def _note_type_data(note_type: NoteType, package: DeckPackage) -> dict:
    total, blank = card_counts(package, note_type)
    return {
        "is_cloze": note_type.is_cloze,
        "card_count": total,
        "blank_card_count": blank,
        "id": note_type.id,
        "name": note_type.name,
        "fields": [field.public() for field in note_type.fields],
        "templates": [asdict(template) for template in note_type.templates],
        "css": note_type.css,
        "notes": note_type.notes,
    }


def _workspace_data(state: BackendState | None = None, *, recovery_path: Path | None = None) -> dict | None:
    state = state or _backend_state()
    package = state.package
    if package is None:
        return None
    return {
        "source": str(package.source),
        "source_name": package.display_name or package.source.name,
        "media_count": len(package.media),
        "note_types": [_note_type_data(note_type, package) for note_type in package.note_types],
        "recovery_path": str(recovery_path) if recovery_path else None,
        "selected_note_type_id": state.selected_note_type_id,
        "requires_save_as": state.requires_save_as,
    }


def _read_note_type_source(path: str | Path) -> tuple[DeckPackage, Path | None]:
    """Read an APKG or an exported Anki Helper project as a reusable design source."""
    source = Path(path)
    if source.suffix.lower() != ".zip":
        return read_apkg(source), None
    try:
        with zipfile.ZipFile(source) as archive:
            if "source/original.apkg" not in archive.namelist():
                raise ValueError("노트 유형 원본으로는 APKG 또는 Anki Helper 편집 프로젝트 ZIP을 선택해 주세요.")
            temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-note-type-source-", suffix=".apkg", delete=False)
            temporary.write(archive.read("source/original.apkg"))
            temporary.close()
    except zipfile.BadZipFile as exc:
        raise ValueError("읽을 수 없는 노트 유형 원본 파일입니다.") from exc
    package = read_apkg(temporary.name)
    import_project(package, source)
    return package, Path(temporary.name)


def _get_note_type(note_type_id: str, state: BackendState | None = None) -> NoteType:
    package = (state or _backend_state()).package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    for note_type in package.note_types:
        if note_type.id == note_type_id:
            return note_type
    raise HTTPException(status_code=404, detail="노트 타입을 찾지 못했습니다.")


def _embed_preview_media(
    markup: str,
    media_base_url: str = "http://127.0.0.1:8765",
    package: DeckPackage | None = None,
) -> str:
    """Resolve referenced APKG assets inside the isolated preview iframe.

    Card previews live in an ``srcDoc`` iframe, where a template reference such
    as ``<img src="_logo.svg">`` has no APKG media directory to resolve from.
    Absolute local API URLs work for pending files too, without copying large
    images, videos, or fonts into every preview response. The runtime resolver
    also handles template JavaScript such as ``image.src = "_logo.svg"``.
    """
    state = _backend_state()
    package = package or state.package
    if package is None:
        return markup

    media_by_name = {
        filename: stored_name
        for stored_name, original_name in package.media.items()
        if (filename := media_reference_filename(original_name)) is not None
    }
    stylesheet_urls: dict[str, str | None] = {}
    stylesheet_stack: set[str] = set()
    archive: zipfile.ZipFile | None = None

    def media_url(value: str) -> str | None:
        filename = media_reference_filename(value)
        stored_name = media_by_name.get(filename or "")
        if stored_name is None:
            return None
        return f"{media_base_url.rstrip('/')}/api/preview-media/{state.preview_token}/{quote(stored_name, safe='')}"

    def stylesheet_url(value: str) -> str | None:
        """Inline local CSS after rewriting its own local asset references."""
        filename = media_reference_filename(value)
        if filename is None or not filename.casefold().endswith(".css"):
            return None
        if filename in stylesheet_urls:
            return stylesheet_urls[filename]
        if filename in stylesheet_stack:
            return None
        stored_name = media_by_name.get(filename)
        if stored_name is None:
            stylesheet_urls[filename] = None
            return None
        stylesheet_stack.add(filename)
        try:
            staged_path = package.pending_media.get(stored_name)
            if staged_path and staged_path.is_file():
                payload = staged_path.read_bytes()
            else:
                nonlocal archive
                if stored_name not in package.archive_entries:
                    stylesheet_urls[filename] = None
                    return None
                if archive is None:
                    archive = zipfile.ZipFile(package.source)
                payload = decode_media_payload(archive.read(stored_name))
            stylesheet = payload.decode("utf-8-sig")
            stylesheet = _css_import.sub(replace_css_import, stylesheet)
            stylesheet = _css_url.sub(replace_css_url, stylesheet)
            result = f"data:text/css;base64,{base64.b64encode(stylesheet.encode('utf-8')).decode('ascii')}"
            stylesheet_urls[filename] = result
            return result
        except (OSError, UnicodeDecodeError, KeyError, zipfile.BadZipFile):
            stylesheet_urls[filename] = None
            return None
        finally:
            stylesheet_stack.discard(filename)

    def replace_src(match: re.Match[str]) -> str:
        raw = match.group("quoted") or match.group("bare")
        value = stylesheet_url(raw) if "href" in match.group("prefix").casefold() else None
        value = value or media_url(raw)
        return f'{match.group("prefix")}"{value}"' if value else match.group(0)

    def replace_css_url(match: re.Match[str]) -> str:
        value = media_url(match.group("quoted") or match.group("bare"))
        return f'url("{value}")' if value else match.group(0)

    def replace_css_import(match: re.Match[str]) -> str:
        value = stylesheet_url(match.group("url")) or media_url(match.group("url"))
        return f'{match.group("prefix")}"{value}"' if value else match.group(0)

    def replace_srcset(match: re.Match[str]) -> str:
        raw = match.group("quoted") or match.group("bare")
        values = []
        for candidate in raw.split(","):
            parts = candidate.strip().split(maxsplit=1)
            if not parts:
                continue
            value = media_url(parts[0]) or parts[0]
            values.append(" ".join((value, *parts[1:])))
        return f'{match.group("prefix")}"{", ".join(values)}"'

    def replace_script_strings(text: str) -> str:
        """Rewrite media filenames inside template scripts before they assign img.src."""

        def script_replacer(match: re.Match[str]) -> str:
            body = match.group("body")

            def string_replacer(string_match: re.Match[str]) -> str:
                quote_char = string_match.group("quote")
                raw = string_match.group("value")
                value = stylesheet_url(raw) or media_url(raw)
                if value is None:
                    return string_match.group(0)
                escaped = value.replace("\\", "\\\\").replace(quote_char, f"\\{quote_char}")
                return f"{quote_char}{escaped}{quote_char}"

            new_body = SCRIPT_STRING.sub(string_replacer, body)
            return match.group(0) if new_body == body else match.group(0).replace(body, new_body, 1)

        return SCRIPT_CONTENT.sub(script_replacer, text)

    def replace_tts(match: re.Match[str]) -> str:
        # Anki synthesizes {{tts}} on demand; keep the control's footprint and
        # say plainly that the Helper cannot speak it.
        spoken = html.unescape(match.group("spoken")).strip()
        label = f"TTS 자리: {spoken}" if spoken else "TTS 자리"
        return (
            "<button type='button' class='replay-button soundLink anki-tts' disabled "
            f"title='미리보기에서는 TTS를 재생하지 않습니다.' aria-label='{html.escape(label, quote=True)}'>"
            f"<span>{_replay_svg}</span></button>"
        )

    def replace_sound(match: re.Match[str]) -> str:
        filename = html.unescape(match.group("filename"))
        value = media_url(filename)
        if value is None:
            return f"<span class='sound'>🔊 {html.escape(filename)}</span>"
        autoplay = " data-autoplay='false'" if match.group("autoplay") == "false" else ""
        return (
            "<button type='button' class='replay-button anki-audio sound' "
            f"data-audio='{value}'{autoplay} aria-pressed='false' aria-label='음성 재생'><span>{_replay_svg}</span></button>"
        )

    def runtime_resolver(scope: str | None) -> str:
        """Map dynamic DOM media assignments before template scripts execute.

        A template script can build a filename at runtime, so a card that has
        one gets the whole media map.  Cards without a script only ever touch
        the names written in their own markup, and a deck with thousands of
        media files should not ship all of them into every preview.
        """
        selected = media_by_name
        if scope is not None:
            selected = {
                filename: stored_name
                for filename, stored_name in media_by_name.items()
                # Markup can spell a name plainly or percent-encoded.
                if filename in scope or quote(filename) in scope or quote(filename, safe="") in scope
            }
        urls = {
            filename: f"{media_base_url.rstrip('/')}/api/preview-media/{state.preview_token}/{quote(stored_name, safe='')}"
            for filename, stored_name in selected.items()
        }
        for filename in selected:
            if filename.casefold().endswith(".css"):
                urls[filename] = stylesheet_url(filename) or urls[filename]
        serialized = json.dumps(urls, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
        return f"""<script>(function(){{
let assets={serialized};
// The same iframe survives a flip. Keep one set of DOM hooks and one observer,
// and replace the lookup table before the new card's own scripts execute.
if(window.__ankiHelperUpdateAssets){{
  window.__ankiHelperUpdateAssets(assets);
  return;
}}
// Anki keeps Storage on the reviewer window while only #qa is replaced.
// Reuse the same buckets when this script is injected again on a flip.
const cardState=window.__ankiHelperCardState||(window.__ankiHelperCardState={{session:Object.create(null),local:Object.create(null)}});
const storageFor=bucket=>({{
  get length(){{return Object.keys(bucket).length;}},
  key:index=>Object.keys(bucket)[index]??null,
  getItem:key=>{{const value=bucket[String(key)];return value===undefined?null:value;}},
  setItem:(key,value)=>{{bucket[String(key)]=String(value);}},
  removeItem:key=>{{delete bucket[String(key)];}},
  clear:()=>{{for(const key of Object.keys(bucket))delete bucket[key];}},
}});
try{{
  Object.defineProperty(window,"sessionStorage",{{configurable:true,value:storageFor(cardState.session)}});
  Object.defineProperty(window,"localStorage",{{configurable:true,value:storageFor(cardState.local)}});
}}catch(_error){{}}
try{{
  Object.defineProperty(Document.prototype,"baseURI",{{configurable:true,get:()=>"https://preview.invalid/"}});
}}catch(_error){{}}
const leaf=value=>{{
  const plain=String(value).split(/[?#]/,1)[0].replace(/\\\\/g,"/");
  const name=plain.split("/").filter(Boolean).pop()||plain;
  try{{return decodeURIComponent(name);}}catch(_error){{return name;}}
}};
const resolve=value=>{{
  if(typeof value!=="string")return value;
  if(assets[value])return assets[value];
  const plain=value.split(/[?#]/,1)[0];
  if(assets[plain])return assets[plain];
  let filename=leaf(plain);
  try{{filename=decodeURIComponent(new URL(plain,"https://preview.invalid/").pathname.split("/").filter(Boolean).pop()||filename);}}catch(_error){{}}
  return assets[filename]||assets[leaf(plain)]||value;
}};
const resolveSrcset=value=>typeof value==="string"?value.split(",").map(candidate=>{{const parts=candidate.trim().split(/\\s+/,2);return [resolve(parts[0]),parts[1]].filter(Boolean).join(" ");}}).join(", "):value;
const resolveCss=value=>typeof value==="string"?value.replace(/url\\((['\\"]?)(.*?)\\1\\)/g,(_match,quote,url)=>`url(${{quote}}${{resolve(url)}}${{quote}})`):value;
const patch=(prototype,property,map=resolve)=>{{
  try{{
    let descriptor,target=prototype;
    while(target&&target!==Object.prototype){{
      descriptor=Object.getOwnPropertyDescriptor(target,property);
      if(descriptor)break;
      target=Object.getPrototypeOf(target);
    }}
    if(!descriptor||typeof descriptor.get!=="function"||typeof descriptor.set!=="function")return;
    Object.defineProperty(prototype,property,{{configurable:true,enumerable:!!descriptor.enumerable,get:descriptor.get,set(value){{descriptor.set.call(this,map(value));}}}});
  }}catch(_error){{}}
}};
patch(HTMLImageElement.prototype,"src");
patch(HTMLAudioElement.prototype,"src");
patch(HTMLVideoElement.prototype,"src");
patch(HTMLSourceElement.prototype,"src");
patch(HTMLImageElement.prototype,"srcset",resolveSrcset);
patch(HTMLVideoElement.prototype,"poster");
patch(HTMLLinkElement.prototype,"href");
for(const property of ["background","backgroundImage","borderImage","content","cursor","listStyle","mask","maskImage"])
  patch(CSSStyleDeclaration.prototype,property,resolveCss);
try{{
  const nativeSetProperty=CSSStyleDeclaration.prototype.setProperty;
  CSSStyleDeclaration.prototype.setProperty=function(name,value,priority){{
    return nativeSetProperty.call(this,name,resolveCss(value),priority);
  }};
}}catch(_error){{}}
try{{
  const setAttribute=Element.prototype.setAttribute;
  Element.prototype.setAttribute=function(name,value){{
    const attribute=String(name).toLowerCase();
    const next=attribute==="srcset"?resolveSrcset(value):["src","poster","href"].includes(attribute)?resolve(value):attribute==="style"?resolveCss(value):value;
    return setAttribute.call(this,name,next);
  }};
}}catch(_error){{}}
const rewriteElement=element=>{{
  if(!(element instanceof Element))return;
  for(const name of ["src","srcset","poster","href"]){{
    if(element.hasAttribute(name)){{const current=element.getAttribute(name);const next=name==="srcset"?resolveSrcset(current):resolve(current);if(next!==current)element.setAttribute(name,next);}}
  }}
  if(element.hasAttribute("style")){{const current=element.getAttribute("style");const next=resolveCss(current);if(next!==current)element.setAttribute("style",next);}}
  if(element instanceof HTMLStyleElement){{const next=resolveCss(element.textContent);if(next!==element.textContent)element.textContent=next;}}
}};
const rewriteTree=element=>{{
  if(!(element instanceof Element))return;
  rewriteElement(element);
  element.querySelectorAll("[src],[srcset],[poster],[href],[style],style").forEach(rewriteElement);
}};
try{{
  new MutationObserver(records=>records.forEach(record=>{{
    if(record.type==="attributes")rewriteElement(record.target);
    else if(record.target instanceof HTMLStyleElement)rewriteElement(record.target);
    else record.addedNodes.forEach(rewriteTree);
  }})).observe(document.documentElement,{{childList:true,subtree:true,attributes:true,attributeFilter:["src","srcset","poster","href","style"]}});
}}catch(_error){{}}
try{{rewriteTree(document.documentElement);}}catch(_error){{}}
try{{
  const originalFetch=window.fetch.bind(window);
  window.fetch=(input,...rest)=>originalFetch(typeof input==="string"?resolve(input):input instanceof URL?new URL(resolve(input.href)):input,...rest);
}}catch(_error){{}}
window.__ankiHelperResolveMediaUrl=resolve;
window.__ankiHelperUpdateAssets=next=>{{
  assets=next;
  rewriteTree(document.getElementById("qa"));
}};
}})();</script>"""

    try:
        scope = None if SCRIPT_CONTENT.search(markup) else markup
        markup = _sound_marker.sub(replace_sound, markup)
        markup = _tts_marker.sub(replace_tts, markup)
        markup = _preview_url_attribute.sub(replace_src, markup)
        markup = _srcset_attribute.sub(replace_srcset, markup)
        markup = _css_import.sub(replace_css_import, markup)
        markup = replace_script_strings(markup)
        return runtime_resolver(scope) + _css_url.sub(replace_css_url, markup)
    finally:
        if archive is not None:
            archive.close()


@app.get("/api/health")
@app.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/api/workspace")
def workspace() -> dict | None:
    return _workspace_data()


@app.put("/api/workspace/selected-note-type")
def select_note_type(payload: SelectedNoteType) -> dict:
    state = _backend_state()
    _get_note_type(payload.note_type_id, state)
    state.selected_note_type_id = payload.note_type_id
    return _workspace_data(state) or {}


@app.post("/api/packages/open")
def open_package(payload: OpenPackageRequest) -> dict:
    state = _backend_state()
    source = Path(payload.path)
    if not source.is_file():
        raise HTTPException(status_code=400, detail="선택한 파일을 찾을 수 없습니다.")
    previous_package = state.package
    staged_source: Path | None = None
    try:
        if source.suffix.lower() == ".zip":
            with zipfile.ZipFile(source) as archive:
                if "source/original.apkg" not in archive.namelist():
                    raise ApkgReadError("이 편집 프로젝트에는 원본 APKG가 포함되어 있지 않습니다. 새로 내보낸 편집 프로젝트를 사용해 주세요.")
                temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-project-", suffix=".apkg", delete=False)
                temporary.write(archive.read("source/original.apkg"))
                temporary.close()
                staged_source = Path(temporary.name)
            package = read_apkg(staged_source)
            package.owns_temporary_source = True
            import_project(package, source)
            package.display_name = f"{source.stem}.apkg" if source.stem.strip() else "Anki.apkg"
            requires_save_as = True
        else:
            package = read_apkg(source)
            requires_save_as = False
    except (ApkgReadError, ValueError, zipfile.BadZipFile) as exc:
        if staged_source:
            staged_source.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.package = package
    state.requires_save_as = requires_save_as
    _rotate_preview_token(state)
    _cleanup_ephemeral_package(previous_package)
    state.selected_note_type_id = package.note_types[0].id if package.note_types else None
    return _workspace_data(state) or {}


@contextmanager
def _import_revision(source: Path, label: str, expected: str | None = None) -> Iterator[str]:
    """Check both ends of the read, including for a project ZIP before extraction."""
    revision = _file_revision(source)
    # Keep large file IDs and nanosecond timestamps out of JavaScript numbers.
    token = ":".join(map(str, revision))
    message = f"{label} 파일이 변경되었습니다. 파일을 다시 열어 열 연결을 확인해 주세요."
    if expected is not None and token != expected:
        raise HTTPException(status_code=409, detail=message)
    yield token
    if _file_revision(source) != revision:
        raise HTTPException(status_code=409, detail=message)


def _requested_table(source: Path, sheet_name: str | None) -> TablePreview:
    table = inspect_table_source(source, sheet_name)
    if sheet_name is not None and sheet_name != table.selected_sheet:
        raise ValueError("선택한 시트를 찾지 못했습니다. 파일을 다시 열어 시트를 확인해 주세요.")
    return table


@app.post("/api/tables/inspect")
def inspect_table(payload: TableInspectRequest) -> dict:
    source = Path(payload.path)
    if not source.is_file():
        raise HTTPException(status_code=400, detail="선택한 파일을 찾을 수 없습니다.")
    try:
        with _import_revision(source, "표 원본") as revision:
            table = _requested_table(source, payload.sheet_name)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "source_name": table.source_name,
        "source_revision": revision,
        "kind": table.kind,
        "sheet_names": table.sheet_names,
        "selected_sheet": table.selected_sheet,
        "row_count": len(table.rows),
        "column_count": max((len(row) for row in table.rows), default=0),
        "omitted_empty_columns": table.omitted_empty_columns,
        "sample_rows": table.rows[:10],
    }


@app.post("/api/note-types/source")
def inspect_note_type_source(payload: NoteTypeSourceRequest) -> dict:
    source = Path(payload.path)
    if not source.is_file():
        raise HTTPException(status_code=400, detail="선택한 파일을 찾을 수 없습니다.")
    temporary: Path | None = None
    try:
        with _import_revision(source, "노트 유형 원본") as revision:
            package, temporary = _read_note_type_source(source)
        return {
            "source_name": source.name,
            "source_revision": revision,
            "note_types": [
                {
                    "id": item.id,
                    "name": item.name,
                    "fields": [field.public() for field in sorted(item.fields, key=lambda f: f.order)],
                    "template_count": len(item.templates),
                }
                for item in package.note_types
            ],
        }
    except (OSError, ValueError, zipfile.BadZipFile, ApkgReadError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def _table_field_mapping(raw: dict[str, int] | None, width: int, field_count: int) -> dict[int, int]:
    if not raw:
        raise ValueError("엑셀 열과 노트 유형 필드를 하나 이상 연결해 주세요.")
    mapping: dict[int, int] = {}
    for key, target in raw.items():
        # JSON object keys are strings. Reject aliases such as "01" and "1".
        if not re.fullmatch(r"0|[1-9][0-9]*", key):
            raise ValueError("엑셀 열 번호가 올바르지 않습니다.")
        column = int(key)
        if column >= width or not 0 <= target < field_count:
            raise ValueError("시트 또는 노트 유형에 없는 열이나 필드가 연결되어 있습니다.")
        mapping[column] = target
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("여러 열을 같은 필드에 연결할 수 없습니다. 필드마다 사용할 열을 하나만 선택해 주세요.")
    return mapping


@app.post("/api/tables/create")
def create_from_table(payload: TableCreateRequest) -> dict:
    state = _backend_state()
    source = Path(payload.path)
    if not source.is_file():
        raise HTTPException(status_code=400, detail="선택한 파일을 찾을 수 없습니다.")
    template_temporary: Path | None = None
    previous_package = state.package
    try:
        with _import_revision(source, "표 원본", payload.source_revision):
            table = _requested_table(source, payload.sheet_name)
        # Column numbers refer to the preview after completely empty columns were dropped.
        width = max((len(row) for row in table.rows), default=0)
        rows = table.rows[1:] if payload.first_row_is_header else table.rows
        if not width or not rows:
            raise ValueError("선택한 시트에 가져올 데이터가 없습니다.")
        if any(value is not None for value in (
            payload.template_source_path, payload.template_source_revision, payload.template_note_type_id, payload.field_mapping,
        )):
            if not payload.template_source_path or not payload.template_note_type_id:
                raise ValueError("연결할 노트 유형 원본 파일과 노트 유형을 모두 선택해 주세요.")
            if payload.included_columns is not None:
                raise ValueError("기존 노트 유형을 사용할 때는 필드 연결로 가져올 열을 지정해 주세요.")
            if len(payload.field_names) != width:
                raise ValueError("시트의 열 수가 미리보기와 다릅니다. 파일을 다시 열어 열 연결을 확인해 주세요.")
            template_source = Path(payload.template_source_path)
            with _import_revision(template_source, "노트 유형 원본", payload.template_source_revision):
                template_package, template_temporary = _read_note_type_source(template_source)
            template = next((item for item in template_package.note_types if item.id == payload.template_note_type_id), None)
            if template is None:
                raise ValueError("선택한 노트 유형을 원본 파일에서 찾지 못했습니다.")
            # Legacy models can list fields in a different order from their ord values.
            fields = sorted(template.fields, key=lambda field: field.order)
            if any(field.order != index for index, field in enumerate(fields)):
                raise ValueError("원본 노트 유형의 필드 순서가 올바르지 않습니다.")
            mapping = _table_field_mapping(payload.field_mapping, width, len(fields))
            mapped_rows = []
            for row in rows:
                mapped = [""] * len(template.fields)
                for source_order, destination_order in mapping.items():
                    mapped[destination_order] = row[source_order]
                mapped_rows.append(mapped)
            package = create_package_from_table(
                [field.name for field in fields],
                mapped_rows,
                deck_name=payload.deck_name,
                note_type_name=template.name,
                front_field=0,
                back_field=min(1, len(template.fields) - 1),
                template=template,
                template_package=template_package,
            )
        else:
            selected_columns = payload.included_columns
            if selected_columns is not None:
                if not selected_columns or len(set(selected_columns)) != len(selected_columns):
                    raise ValueError("가져올 열을 중복 없이 하나 이상 선택해 주세요.")
                if any(not 0 <= column < width for column in selected_columns):
                    raise ValueError("선택한 시트에 없는 열입니다. 열 선택을 다시 확인해 주세요.")
            if len(payload.field_names) != (len(selected_columns) if selected_columns is not None else width):
                raise ValueError("가져올 열 수와 필드 이름 수가 다릅니다. 열 선택을 다시 확인해 주세요.")
            if selected_columns is not None:
                rows = [[row[column] for column in selected_columns] for row in rows]
            package = create_package_from_table(
                payload.field_names,
                rows,
                deck_name=payload.deck_name,
                note_type_name=payload.note_type_name,
                front_field=payload.front_field,
                back_field=payload.back_field,
            )
    except (OSError, ValueError, sqlite3.DatabaseError, zipfile.BadZipFile, ApkgReadError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if template_temporary:
            template_temporary.unlink(missing_ok=True)
    package.owns_temporary_source = True
    state.package = package
    state.requires_save_as = True
    _rotate_preview_token(state)
    _cleanup_ephemeral_package(previous_package)
    state.selected_note_type_id = package.note_types[0].id
    return _workspace_data(state) or {}


def _validate_copy_path(package: DeckPackage, destination: Path) -> None:
    if destination.suffix.lower() != ".apkg":
        raise HTTPException(status_code=400, detail="APKG 형식으로만 저장할 수 있습니다.")
    if destination.resolve() == package.source.resolve() or (destination.exists() and destination.samefile(package.source)):
        raise HTTPException(status_code=409, detail="열린 APKG를 덮어쓸 수 없습니다. 사본을 저장할 다른 경로를 선택해 주세요.")


@app.post("/api/packages/copy")
def copy_package(payload: SavePackageRequest) -> dict:
    package = _backend_state().package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    if not payload.path:
        raise HTTPException(status_code=400, detail="사본을 저장할 경로를 선택해 주세요.")
    destination = Path(payload.path)
    try:
        _validate_copy_path(package, destination)
        write_apkg_snapshot(package, destination)
    except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile, ApkgReadError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"APKG 사본을 저장하지 못했습니다: {exc}") from exc
    return {"saved_to": str(destination)}


@app.post("/api/packages/save")
def save_package(payload: SavePackageRequest) -> dict:
    state = _backend_state()
    package = state.package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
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
        state.package = saved_package
        state.requires_save_as = False
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile, ApkgReadError) as exc:
        raise HTTPException(status_code=500, detail=f"APKG 저장에 실패했습니다: {exc}") from exc
    _cleanup_ephemeral_package(package)
    _rotate_preview_token(state)
    state.selected_note_type_id = saved_package.note_types[selected_index].id if saved_package.note_types else None
    return {"workspace": _workspace_data(state), "saved_to": str(destination), "backup": str(backup) if backup else None}


def _current_media_package() -> DeckPackage:
    package = _backend_state().package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    try:
        _check_source_revision(package)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=409, detail="원본 APKG가 변경되었습니다. 파일을 다시 열어 주세요.") from exc
    return package


def _media_name(package: DeckPackage, stored_name: str) -> str:
    if stored_name not in package.media or not _media_is_available(package, stored_name):
        raise HTTPException(status_code=404, detail="미디어 파일을 찾지 못했습니다.")
    return package.media[stored_name]


@app.get("/api/media")
def list_media() -> list[dict]:
    return media_items(_current_media_package())


@app.get("/api/media/health")
def inspect_media_health() -> dict:
    return media_health(_current_media_package())


@app.post("/api/media/import")
def add_media(payload: MediaImportRequest) -> dict:
    state = _backend_state()
    package = state.package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    if not payload.paths:
        raise HTTPException(status_code=400, detail="추가할 미디어 파일을 선택해주세요.")
    try:
        added = import_media(package, payload.paths, template_asset=payload.template_asset)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace": _workspace_data(state), "items": added}


def _check_media_identity(package: DeckPackage, stored_name: str, expected_name: str | None) -> None:
    if expected_name is not None and package.media.get(stored_name) != expected_name:
        raise HTTPException(status_code=409, detail="저장 후 미디어 목록이 바뀌었습니다. 파일을 다시 선택해 주세요.")


@app.patch("/api/media/{stored_name}")
def rename_media_file(stored_name: str, payload: MediaRenameRequest) -> dict:
    state = _backend_state()
    package = _current_media_package()
    if stored_name not in package.media:
        raise HTTPException(status_code=404, detail="미디어 파일을 찾지 못했습니다.")
    _check_media_identity(package, stored_name, payload.expected_name)
    old_name = package.media[stored_name]
    try:
        item = rename_media(package, stored_name, payload.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "workspace": _workspace_data(state),
        "item": item,
        "old_name": old_name,
        "new_name": item["name"],
    }


@app.post("/api/media/delete")
def delete_media_files(payload: MediaDeleteRequest) -> dict:
    """Delete several media files after a single shared reference scan."""
    state = _backend_state()
    package = _current_media_package()
    if not payload.stored_names:
        raise HTTPException(status_code=400, detail="삭제할 미디어 파일을 선택해주세요.")
    if payload.expected_names is not None:
        for stored_name in payload.stored_names:
            if stored_name not in payload.expected_names:
                raise HTTPException(status_code=400, detail="선택한 파일 이름이 누락되었습니다.")
            _check_media_identity(package, stored_name, payload.expected_names[stored_name])
    names = {key: _media_name(package, key) for key in payload.stored_names}
    all_references = media_health(package)["references"]
    references = {
        stored_name: all_references.get(names[stored_name], [])
        for stored_name in payload.stored_names
    }
    used = [stored_name for stored_name, entries in references.items() if entries]
    if used and not payload.force:
        preview = ", ".join(names[stored_name] for stored_name in used[:3])
        extra = f" 외 {len(used) - 3}개" if len(used) > 3 else ""
        raise HTTPException(status_code=409, detail=f"{preview}{extra}은(는) 카드·디자인에서 사용 중입니다. 강제로 삭제할 수 있습니다.")
    try:
        remove_media_files(package, list(payload.stored_names))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"workspace": _workspace_data(state), "references": references}


@app.delete("/api/media/{stored_name}")
def delete_media(stored_name: str, force: bool = False, expected_name: str | None = None) -> dict:
    state = _backend_state()
    package = _current_media_package()
    name = _media_name(package, stored_name)
    _check_media_identity(package, stored_name, expected_name)
    references = media_references_for(package, name)
    if references and not force:
        locations = ", ".join(reference["location"] for reference in references[:3])
        extra = f" 외 {len(references) - 3}곳" if len(references) > 3 else ""
        raise HTTPException(status_code=409, detail=f"이 미디어는 {locations}{extra}에서 사용 중입니다. 강제로 삭제할 수 있습니다.")
    try:
        remove_media(package, stored_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"workspace": _workspace_data(state), "references": references}


@app.get("/api/media/{stored_name}")
def download_media(stored_name: str, request: Request, expected_name: str | None = None) -> Response:
    package = _current_media_package()
    name = _media_name(package, stored_name)
    _check_media_identity(package, stored_name, expected_name)
    return _media_response(package, stored_name, filename=name, range_header=request.headers.get("range"))


@app.get("/api/preview-media/{token}/{stored_name}")
def download_preview_media(token: str, stored_name: str, request: Request) -> Response:
    """Serve a capability-scoped media byte stream to an opaque preview iframe."""
    state = _backend_state()
    package = state.package
    if package is None or not secrets.compare_digest(token, state.preview_token):
        raise HTTPException(status_code=404, detail="미리보기 미디어를 찾지 못했습니다.")
    name = _media_name(_current_media_package(), stored_name)
    response = _media_response(package, stored_name, filename=name, range_header=request.headers.get("range"))
    if request.headers.get("origin") == "null":
        response.headers["Access-Control-Allow-Origin"] = "null"
        response.headers["Vary"] = "Origin"
    return response


@app.post("/api/projects/import")
def import_edit_project(payload: ImportProjectRequest) -> dict:
    state = _backend_state()
    package = state.package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    try:
        note_type = import_project(package, payload.path)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.requires_save_as = True
    return {"workspace": _workspace_data(state), "note_type_id": note_type.id}


@app.patch("/api/note-types/{note_type_id}/templates/{template_index}")
def update_template(note_type_id: str, template_index: int, patch: TemplatePatch) -> dict:
    note_type = _get_note_type(note_type_id)
    if not 0 <= template_index < len(note_type.templates):
        raise HTTPException(status_code=404, detail="카드 템플릿을 찾지 못했습니다.")
    template = note_type.templates[template_index]
    if patch.front is not None:
        template.front = patch.front
    if patch.back is not None:
        template.back = patch.back
    return _workspace_data() or {}


@app.patch("/api/note-types/{note_type_id}/css")
def update_css(note_type_id: str, patch: CssPatch) -> dict:
    _get_note_type(note_type_id).css = patch.css
    return _workspace_data() or {}


def _validated_field_name(name: str) -> str:
    try:
        return validate_field_name(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/note-types/{note_type_id}/fields/{field_order}")
def update_field(note_type_id: str, field_order: int, patch: FieldPatch) -> dict:
    note_type = _get_note_type(note_type_id)
    name = _validated_field_name(patch.name)
    field = next((item for item in note_type.fields if item.order == field_order), None)
    if field is None:
        raise HTTPException(status_code=404, detail="필드를 찾지 못했습니다.")
    if any(item is not field and item.name.casefold() == name.casefold() for item in note_type.fields):
        raise HTTPException(status_code=400, detail="같은 이름의 필드가 이미 있습니다.")
    old_name = field.name
    field.name = name
    for template in note_type.templates:
        template.front = rewrite_template_fields(template.front, {old_name: name})
        template.back = rewrite_template_fields(template.back, {old_name: name})
    return _workspace_data() or {}


@app.post("/api/note-types/{note_type_id}/fields")
def add_field(note_type_id: str, payload: FieldCreate) -> dict:
    note_type = _get_note_type(note_type_id)
    name = _validated_field_name(payload.name)
    if any(item.name.casefold() == name.casefold() for item in note_type.fields):
        raise HTTPException(status_code=400, detail="같은 이름의 필드가 이미 있습니다.")
    note_type.fields.append(Field(name=name, order=len(note_type.fields)))
    for values in note_type.notes:
        values.append("")
    return _workspace_data() or {}


@app.delete("/api/note-types/{note_type_id}/fields/{field_order}")
def delete_field(note_type_id: str, field_order: int, expected_name: str | None = None) -> dict:
    note_type = _get_note_type(note_type_id)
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
    del note_type.fields[field_index]
    if note_type.sort_field == field_index:
        note_type.sort_field = 0
    elif note_type.sort_field > field_index:
        note_type.sort_field -= 1
    for index, field in enumerate(note_type.fields):
        field.order = index
    for values in note_type.notes:
        if field_index < len(values):
            del values[field_index]
    for template in note_type.templates:
        template.front = rewrite_template_fields(template.front, {old_name: None})
        template.back = rewrite_template_fields(template.back, {old_name: None})
    return _workspace_data() or {}


@app.get("/api/note-types/{note_type_id}/fields/{field_order}/content-summary")
def field_content_summary(note_type_id: str, field_order: int) -> dict:
    note_type = _get_note_type(note_type_id)
    if not 0 <= field_order < len(note_type.fields):
        raise HTTPException(status_code=404, detail="필드를 찾지 못했습니다.")
    filled = 0
    text_only = 0
    media_only = 0
    mixed = 0
    destination_filled = {field.order: 0 for field in note_type.fields if field.order != field_order}
    for values in note_type.notes:
        while len(values) < len(note_type.fields):
            values.append("")
        kind = field_content_kind(values[field_order])
        if kind != "empty":
            filled += 1
        if kind == "text":
            text_only += 1
        elif kind == "media":
            media_only += 1
        elif kind == "mixed":
            mixed += 1
        for order in destination_filled:
            if values[order].strip():
                destination_filled[order] += 1
    sample = next((values[field_order] for values in note_type.notes if values[field_order].strip()), "")
    sample_text, sample_media = split_field_content(sample)
    return {
        "field_order": field_order,
        "filled": filled,
        "text_only": text_only,
        "media_only": media_only,
        "mixed": mixed,
        "has_mixed": mixed > 0,
        "destination_filled": destination_filled,
        "sample_text": sample_text[:80],
        "sample_media": sample_media[:120],
    }


@app.post("/api/note-types/{note_type_id}/fields/{field_order}/move")
def move_field_contents(note_type_id: str, field_order: int, payload: FieldMove) -> dict:
    note_type = _get_note_type(note_type_id)
    try:
        changed = move_note_field_contents(note_type, field_order, payload.destination_order, payload.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    workspace = _workspace_data() or {}
    return {"workspace": workspace, "changed": changed}


@app.post("/api/note-types/{note_type_id}/fields/{field_order}/reorder")
def reorder_note_field(note_type_id: str, field_order: int, payload: FieldReorder) -> dict:
    note_type = _get_note_type(note_type_id)
    try:
        reorder_field(note_type, field_order, payload.new_order)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _workspace_data() or {}


@app.patch("/api/note-types/{note_type_id}/notes/{note_index}/fields/{field_order}")
def update_note_field(
    note_type_id: str, note_index: int, field_order: int, patch: NoteFieldPatch, compact: bool = False,
) -> dict:
    state = _backend_state()
    note_type = _get_note_type(note_type_id, state)
    if not 0 <= note_index < len(note_type.notes):
        raise HTTPException(status_code=404, detail="노트를 찾지 못했습니다.")
    if not 0 <= field_order < len(note_type.fields):
        raise HTTPException(status_code=404, detail="필드를 찾지 못했습니다.")
    if "\x1f" in patch.value:
        raise HTTPException(status_code=400, detail="Anki 필드 구분 문자는 입력할 수 없습니다.")
    previous = note_type.notes[note_index]
    updated = previous + [""] * (len(note_type.fields) - len(previous))
    updated[field_order] = patch.value
    if not compact:
        note_type.notes[note_index] = updated
        return _workspace_data(state) or {}

    package = state.package
    assert package is not None  # _get_note_type checks the active workspace.
    before, blank_before = card_counts(package, note_type, only_row=note_index)
    note_type.notes[note_index] = updated
    try:
        after, blank_after = card_counts(package, note_type, only_row=note_index)
    except Exception:
        note_type.notes[note_index] = previous
        raise
    return {
        "note_type_id": note_type_id,
        "note_index": note_index,
        "field_order": field_order,
        "value": patch.value,
        "card_delta": after - before,
        "blank_delta": blank_after - blank_before,
    }


@app.post("/api/note-types/{note_type_id}/clone")
def clone_note_type(note_type_id: str, payload: NoteTypeClone) -> dict:
    state = _backend_state()
    package = state.package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="노트 유형 이름을 입력해 주세요.")
    if any(item.name.casefold() == name.casefold() for item in package.note_types):
        raise HTTPException(status_code=400, detail="같은 이름의 노트 유형이 이미 있습니다.")
    source = _get_note_type(note_type_id)
    copied = save_as_note_type(package, source, name, move_cards=payload.move_cards)
    state.selected_note_type_id = copied.id
    return _workspace_data(state) or {}


@app.delete("/api/note-types/{note_type_id}")
def delete_note_type(note_type_id: str) -> dict:
    state = _backend_state()
    package = state.package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    try:
        remove_note_type(package, note_type_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if state.selected_note_type_id == note_type_id:
        state.selected_note_type_id = package.note_types[0].id if package.note_types else None
    return _workspace_data(state) or {}


@app.post("/api/note-types/{note_type_id}/move-notes")
def move_notes(note_type_id: str, payload: NoteTypeMoveNotes) -> dict:
    state = _backend_state()
    package = state.package
    if package is None:
        raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
    source = _get_note_type(note_type_id)
    destination = _get_note_type(payload.destination_id)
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
            package, source, destination, mapping, confirmation_token=payload.confirmation_token,
        )
    except CardRemovalRequired as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state.selected_note_type_id = destination.id
    recovery = package.recovery_path if package.recovery_path != previous else None
    return {"workspace": _workspace_data(state, recovery_path=recovery), "moved": moved}


@app.get("/api/note-types/{note_type_id}/preview")
def preview_card(
    request: Request,
    note_type_id: str,
    template_index: int = 0,
    side: Literal["front", "back"] = "front",
    note_index: int = 0,
    cloze_ordinal: int = 0,
) -> dict:
    note_type = _get_note_type(note_type_id)
    if not 0 <= template_index < len(note_type.templates):
        raise HTTPException(status_code=404, detail="카드 템플릿을 찾지 못했습니다.")
    resolved_index = note_index % len(note_type.notes) if note_type.notes else 0
    values = note_type.notes[resolved_index] if note_type.notes else [""] * len(note_type.fields)
    template = note_type.templates[template_index]
    ordinals = cloze_numbers(values) if note_type.is_cloze else cloze_ordinals(template, note_type.fields, values)
    active_ordinal = cloze_ordinal if cloze_ordinal in ordinals else (ordinals[0] if ordinals else 1)
    card_ordinal = cloze_card_ordinal(active_ordinal) if note_type.is_cloze else template_index
    special_values = _special_field_values(note_type, template, resolved_index, card_ordinal)
    render = partial(
        render_template,
        fields=note_type.fields,
        values=values,
        special_values=special_values,
        cloze_ordinal=active_ordinal,
    )
    front = render(template.front)
    body = front if side == "front" else render(template.back, front_html=front, is_answer=True)
    helper_css = (
        f"{_replay_button_css}"
        ".anki-audio:not(.replay-button){display:inline-grid;place-items:center;width:36px;height:36px;"
        "margin:0 0 0 10px;border:1px solid #f4b183;border-radius:999px;background:#fff7ef;color:#d44709;"
        "font:700 16px/1 system-ui,sans-serif;cursor:pointer}"
        ".anki-audio.playing:not(.replay-button){background:#d44709;color:#fff}"
    )
    markup = f"<style>{helper_css}{note_type.css}</style>{body}"
    return {
        "html": _embed_preview_media(
            markup,
            str(request.base_url).rstrip("/"),
            _backend_state().package,
        ),
        "cloze_ordinals": ordinals,
        "cloze_ordinal": active_ordinal if ordinals else 0,
    }


def _special_field_values(note_type: NoteType, template: Template, note_index: int, ordinal: int = 0) -> dict[str, str]:
    """Use the previewed card's deck and flag, including after moving its note."""
    package = _backend_state().package
    deck = (package.deck_name if package else None) or "기본"
    tags = ""
    flag = 0
    if package:
        stored = package.note_tags.get(note_type.id, [])
        if note_index < len(stored):
            tags = stored[note_index]
        ids = package.note_ids.get(note_type.id, [])
        nid = ids[note_index] if note_index < len(ids) else None
        siblings = package.card_index.by_note.get(nid, []) if nid is not None else []
        card = next((c for c in siblings if c.ordinal == ordinal), None)
        if card:
            flag = card.flags & 7
            deck = package.card_index.decks.get(card.did, deck)
        else:
            home = min(siblings, key=lambda c: c.ordinal).home if siblings else note_type.copy_decks.get(note_index)
            if not note_type.is_cloze and note_type.deck_overrides.get(ordinal) in package.card_index.decks:
                home = note_type.deck_overrides[ordinal]
            deck = package.card_index.decks.get(home, deck)
    return {
        "Type": note_type.name,
        "Card": template.name,
        "Deck": deck,
        "Subdeck": deck.split("::")[-1],
        "Tags": html.escape(tags),
        "CardFlag": f"flag{flag}",
    }


_MEDIA_TYPE_LABELS = {
    "audio": "음성",
    "image": "이미지",
    "video": "영상",
    "font": "폰트",
    "other": "기타",
}


@app.get("/api/note-types/{note_type_id}/ankidesign/preview")
def preview_ankidesign(note_type_id: str) -> dict:
    package = _backend_state().package
    note_type = _get_note_type(note_type_id)
    if package is None:
        raise HTTPException(status_code=404, detail="패키지를 찾지 못했습니다.")
    media, missing = design_media_lists(package, note_type)
    return {"missing": missing, "media": media}


@app.get("/api/note-types/{note_type_id}/ankidesign")
def download_ankidesign(note_type_id: str) -> FileResponse:
    package = _backend_state().package
    note_type = _get_note_type(note_type_id)
    if package is None:
        raise HTTPException(status_code=404, detail="패키지를 찾지 못했습니다.")
    temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-", suffix=".ankidesign", delete=False)
    temporary.close()
    target = Path(temporary.name)
    try:
        export_ankidesign(package, note_type, target)
    except ValueError as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _temporary_file_response(target, filename=f"{note_type.name}.ankidesign", media_type="application/octet-stream")


@app.post("/api/note-types/{note_type_id}/ankidesign/inspect")
def inspect_ankidesign(note_type_id: str, payload: AnkiDesignInspectRequest) -> dict:
    package = _backend_state().package
    note_type = _get_note_type(note_type_id)
    if package is None:
        raise HTTPException(status_code=404, detail="패키지를 찾지 못했습니다.")
    try:
        design = read_ankidesign(payload.path)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    markups = [design.css, *(side for template in design.templates for side in (template.front, template.back))]
    return {
        "templates": [{"name": template.name, "front": template.front, "back": template.back} for template in design.templates],
        "css": design.css,
        "fields": template_field_names(*markups),
        "media": list(design.media),
        "conflicts": ankidesign_media_conflicts(package, design),
        "current_fields": [field.name for field in note_type.fields],
    }


@app.post("/api/note-types/{note_type_id}/ankidesign")
def import_ankidesign(note_type_id: str, payload: AnkiDesignApplyRequest) -> dict:
    state = _backend_state()
    package = state.package
    note_type = _get_note_type(note_type_id, state)
    if package is None:
        raise HTTPException(status_code=404, detail="패키지를 찾지 못했습니다.")
    previous = package.recovery_path
    try:
        design = read_ankidesign(payload.path)
        apply_ankidesign(
            package, note_type, design, payload.field_mapping,
            overwrite_media=payload.overwrite_media, confirmation_token=payload.confirmation_token,
        )
    except CardRemovalRequired as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    recovery = package.recovery_path if package.recovery_path != previous else None
    return _workspace_data(state, recovery_path=recovery) or {}


@app.get("/api/note-types/{note_type_id}/export/{kind}")
def download_export(
    note_type_id: str,
    kind: Literal["tsv", "design", "bundle", "media", "project"],
    media_type: Literal["audio", "image", "video", "font", "other"] | None = None,
    names: list[str] | None = Query(default=None),
) -> FileResponse:
    package = _backend_state().package
    note_type = _get_note_type(note_type_id)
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
            if package is None:
                raise HTTPException(status_code=404, detail="패키지를 찾지 못했습니다.")
            export_media(package, target, media_type, set(names) if names else None)
        elif kind == "project":
            if package is None:
                raise HTTPException(status_code=404, detail="패키지를 찾지 못했습니다.")
            export_project(package, note_type, target)
        else:
            if package is None:  # Protected by _get_note_type; keep type check explicit.
                raise HTTPException(status_code=404, detail="패키지를 찾지 못했습니다.")
            write_apkg_snapshot(package, target)
    except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile, ApkgReadError, ValueError) as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _temporary_file_response(target, filename=filename, media_type="application/octet-stream")


def main() -> None:
    """Run the local engine directly, useful for browser-only development."""
    import uvicorn

    uvicorn.run(
        "anki_helper.backend:app",
        host="127.0.0.1",
        port=8765,
        reload=False,
        log_config=None,
        access_log=False,
    )
