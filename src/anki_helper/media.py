"""Manage staged media, cached bytes, exports and usage reports for an open deck."""

from __future__ import annotations

import re
import shutil
import tempfile
import unicodedata
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from .apkg_codec import decode_media_payload
from .media_references import (
    MEDIA_FILE_EXTENSIONS,
    _design_reference_names,
    _markup_media_values,
    _rewrite_media_name_in_markup,
    media_reference_filename,
)
from .models import DeckPackage
from .package_io import _check_source_revision

WINDOWS_RESERVED_FILENAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
WINDOWS_ILLEGAL_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_MEDIA_FILENAME_BYTES = 180


@dataclass(slots=True, frozen=True)
class MediaReference:
    filename: str
    location: str
    source: Literal["field", "template", "css", "script"]
    card: str | None = None
    side: Literal["front", "back"] | None = None


def _available_stored_media(package: DeckPackage, filename: str) -> str | None:
    for stored_name, name in package.media.items():
        if name == filename and _media_is_available(package, stored_name):
            return stored_name
    return None


def _read_media_bytes(package: DeckPackage, stored_name: str) -> bytes:
    staged_path = package.pending_media.get(stored_name)
    if staged_path:
        return staged_path.read_bytes()
    _check_source_revision(package)
    cache = package.media_payloads
    if stored_name in cache:
        return cache[stored_name]
    with zipfile.ZipFile(package.source) as archive:
        payload = decode_media_payload(archive.read(stored_name))
    # Media range requests and repeated previews often read the same file.
    # Keep the cache bounded and owned by this workspace and source revision.
    limit = 32 * 1024 * 1024
    if package.source_revision is not None and len(payload) <= limit:
        while cache and (len(cache) >= 64 or sum(map(len, cache.values())) + len(payload) > limit):
            del cache[next(iter(cache))]
        cache[stored_name] = payload
    return payload


def _media_type(name: str) -> Literal["audio", "image", "video", "font", "other"]:
    suffix = Path(name).suffix.lower()
    if suffix in {".mp3", ".wav", ".ogg", ".oga", ".m4a", ".flac", ".opus", ".aac", ".aiff", ".aif", ".wma"}:
        return "audio"
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp", ".ico", ".apng"}:
        return "image"
    if suffix in {".mp4", ".m4v", ".webm", ".ogv", ".mov", ".avi"}:
        return "video"
    if suffix in {".woff", ".woff2", ".ttf", ".otf", ".eot"}:
        return "font"
    return "other"


def _media_item(package: DeckPackage, stored_name: str, original_name: str) -> dict[str, Any] | None:
    if stored_name in package.removed_media:
        return None
    staged_path = package.pending_media.get(stored_name)
    if staged_path:
        if not staged_path.is_file():
            return None
        size = staged_path.stat().st_size
    else:
        if stored_name not in package.archive_entries or stored_name not in package.media_sizes:
            return None
        size = package.media_sizes[stored_name]
    return {"name": original_name, "stored_name": stored_name, "size": size, "type": _media_type(original_name)}


def _media_bytes(package: DeckPackage, stored_name: str, archive: zipfile.ZipFile) -> bytes:
    staged_path = package.pending_media.get(stored_name)
    return staged_path.read_bytes() if staged_path else decode_media_payload(archive.read(stored_name))


def media_items(package: DeckPackage) -> list[dict[str, Any]]:
    _check_source_revision(package)
    if not package.media_sizes and package.media.keys() & package.archive_entries:
        # Support packages constructed directly from an already-open database.
        with zipfile.ZipFile(package.source) as archive:
            package.media_sizes = {
                item.filename: item.file_size for item in archive.infolist() if item.filename.isdigit()
            }
    order = package.media_order
    if len(order) != len(package.media) or any(package.media.get(key) != name for key, name in order):
        package.media_order = sorted(package.media.items(), key=lambda pair: pair[1].casefold())
    return [item for key, name in package.media_order if (item := _media_item(package, key, name))]


def _safe_media_name(name: str) -> str:
    """Return an Anki-sync-safe basename without changing ordinary filenames."""
    clean = PurePosixPath(name.replace("\\", "/")).name.strip()
    clean = unicodedata.normalize("NFC", clean)
    clean = WINDOWS_ILLEGAL_FILENAME_CHARS.sub("_", clean).rstrip(". ")
    if not clean or clean in {".", ".."}:
        raise ValueError("미디어 파일 이름을 확인할 수 없습니다.")
    stem, suffix = Path(clean).stem, Path(clean).suffix
    if stem.upper() in WINDOWS_RESERVED_FILENAMES:
        clean = f"_{stem}{suffix}"
        stem = Path(clean).stem
    while len(clean.encode("utf-8")) > MAX_MEDIA_FILENAME_BYTES and stem:
        stem = stem[:-1]
        clean = f"{stem}{suffix}"
    if not stem:
        raise ValueError("미디어 파일 이름이 너무 짧거나 사용할 수 없는 문자만 포함합니다.")
    return clean


def _unique_media_name(name: str, used: set[str]) -> str:
    return _unused_media_name(name, {item.casefold() for item in used})


def _unused_media_name(name: str, used_casefolded: set[str]) -> str:
    if name.casefold() not in used_casefolded:
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    counter = 2
    while True:
        ending = f"-{counter}{suffix}"
        while stem and len((stem + ending).encode("utf-8")) > MAX_MEDIA_FILENAME_BYTES:
            stem = stem[:-1]
        if not stem:
            raise ValueError("파일 이름에 중복 번호를 붙일 수 없습니다.")
        candidate = stem + ending
        if candidate.casefold() not in used_casefolded:
            return candidate
        counter += 1


def _exportable_media_items(
    package: DeckPackage,
    media_type: Literal["audio", "image", "video", "font", "other"] | None = None,
    stored_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return media items that can be represented safely in a Windows ZIP extraction.

    Existing APKGs can contain arbitrary media-map names, unlike names added
    through this app.  Do not silently rewrite those names during export: the
    project and bundle templates would keep their old references.  Instead,
    reject unsafe or colliding names before creating an archive so the user can
    rename the media explicitly.
    """
    items = [item for item in media_items(package) if media_type is None or item["type"] == media_type]
    if stored_names is not None:
        items = [item for item in items if item["stored_name"] in stored_names]
    seen_names: set[str] = set()
    for item in items:
        name = item["name"]
        try:
            safe_name = _safe_media_name(name)
        except ValueError as exc:
            raise ValueError(f"내보낼 수 없는 미디어 파일 이름입니다: {name}") from exc
        if name != safe_name:
            raise ValueError(f"내보낼 수 없는 미디어 파일 이름입니다: {name}")
        key = safe_name.casefold()
        if key in seen_names:
            raise ValueError(f"겹치는 미디어 파일 이름이 있어 내보낼 수 없습니다: {name}")
        seen_names.add(key)
    return items


def _next_media_stored_name(package: DeckPackage) -> str:
    reserved = package.media.keys() | package.archive_entries | package.removed_media
    numeric_names = [int(name) for name in reserved if name.isdigit()]
    return str(max(numeric_names, default=-1) + 1)


def _import_references(package: DeckPackage, names: set[str]) -> set[str]:
    """Resolve both possible spellings in a single pass over the deck for the whole batch."""
    references = _design_reference_names(package)
    candidates = {name for name in names if not name.startswith("_") and name not in references}
    if not candidates:
        return references
    candidates.update({"_" + name for name in candidates})
    for note_type in package.note_types:
        for row in note_type.notes:
            for value in row:
                if "[" not in value and "<" not in value and "(" not in value and "@" not in value:
                    continue
                for raw, _dynamic in _markup_media_values(value):
                    filename = media_reference_filename(raw)
                    if filename in candidates:
                        references.add(filename)
    return references


def import_media(
    package: DeckPackage, paths: list[str | Path], *, template_asset: bool = False
) -> list[dict[str, Any]]:
    """Stage local files so the next APKG save embeds them as Anki media."""
    staged: list[tuple[str, str, Path]] = []
    used_names = {name.casefold() for name in package.media.values()}
    sources: list[tuple[Path, str]] = []
    for raw_path in paths:
        source = Path(raw_path)
        if not source.is_file():
            raise ValueError(f"미디어 파일을 찾을 수 없습니다: {source.name or source}")
        sources.append((source, _safe_media_name(source.name)))
    names = {name for _, name in sources}
    references = set() if template_asset else _import_references(package, names)
    explicit_names = {name.casefold() for name in names}
    next_stored_name = int(_next_media_stored_name(package))
    try:
        for source, name in sources:
            if template_asset:
                name = _safe_media_name("_" + name.lstrip("_"))
            elif not name.startswith("_") and name not in references:
                # Exact references and explicitly supplied _files take priority over inference.
                prefixed = "_" + name
                if prefixed.casefold() not in explicit_names and (prefixed in references or _media_type(name) == "font"):
                    name = _safe_media_name(prefixed)
            name = _unused_media_name(name, used_names)
            used_names.add(name.casefold())
            temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-media-", suffix=source.suffix, delete=False)
            temporary.close()
            staged_path = Path(temporary.name)
            try:
                shutil.copyfile(source, staged_path)
            except OSError:
                staged_path.unlink(missing_ok=True)
                raise
            staged.append((str(next_stored_name), name, staged_path))
            next_stored_name += 1
    except Exception:
        for _stored_name, _name, staged_path in staged:
            staged_path.unlink(missing_ok=True)
        raise
    for stored_name, name, staged_path in staged:
        package.media[stored_name] = name
        package.pending_media[stored_name] = staged_path
    return [item for stored_name, name, _staged_path in staged if (item := _media_item(package, stored_name, name))]


def remove_media(package: DeckPackage, stored_name: str) -> None:
    if stored_name not in package.media:
        raise ValueError("미디어 파일을 찾을 수 없습니다.")
    staged_path = package.pending_media.pop(stored_name, None)
    if staged_path:
        staged_path.unlink(missing_ok=True)
    elif stored_name in package.archive_entries:
        package.removed_media.add(stored_name)
    package.media_payloads.pop(stored_name, None)
    package.media_etags.pop(stored_name, None)
    del package.media[stored_name]


def remove_media_files(package: DeckPackage, stored_names: list[str]) -> list[str]:
    """Remove several media entries after one shared reference scan.

    Deleting one file at a time re-reads the whole deck to answer "is it still
    used?", which turns a multi-file delete into a quadratic operation.
    """
    unknown = [name for name in stored_names if name not in package.media]
    if unknown:
        raise ValueError("미디어 파일을 찾을 수 없습니다.")
    for stored_name in stored_names:
        remove_media(package, stored_name)
    return stored_names


def rename_media(package: DeckPackage, stored_name: str, new_name: str) -> dict[str, Any]:
    """Rename a media map entry and rewrite matching note/template/CSS references."""
    if stored_name not in package.media:
        raise ValueError("미디어 파일을 찾을 수 없습니다.")
    old_name = package.media[stored_name]
    cleaned = _safe_media_name(new_name.strip())
    old_suffix = Path(old_name).suffix
    new_suffix = Path(cleaned).suffix
    if not new_suffix:
        cleaned = f"{Path(cleaned).stem}{old_suffix}"
    elif new_suffix.casefold() != old_suffix.casefold():
        raise ValueError("확장자는 바꿀 수 없습니다. 파일 이름만 수정해 주세요.")
    else:
        cleaned = f"{Path(cleaned).stem}{old_suffix}"

    staged_path = package.pending_media.get(stored_name)
    if staged_path is not None:
        if not staged_path.is_file():
            raise ValueError("미디어 파일을 찾을 수 없습니다.")
        size = staged_path.stat().st_size
    else:
        if stored_name not in package.archive_entries or stored_name in package.removed_media:
            raise ValueError("미디어 파일을 찾을 수 없습니다.")
        if stored_name in package.media_sizes:
            size = package.media_sizes[stored_name]
        else:
            with zipfile.ZipFile(package.source) as archive:
                size = archive.getinfo(stored_name).file_size

    if cleaned == old_name:
        return {"name": old_name, "stored_name": stored_name, "size": size, "type": _media_type(old_name)}

    used = {name for other_stored, name in package.media.items() if other_stored != stored_name}
    if cleaned.casefold() in {name.casefold() for name in used}:
        raise ValueError("같은 이름의 미디어가 이미 있습니다.")

    package.media[stored_name] = cleaned
    for note_type in package.note_types:
        note_type.css = _rewrite_media_name_in_markup(note_type.css, old_name, cleaned)
        for template in note_type.templates:
            template.front = _rewrite_media_name_in_markup(template.front, old_name, cleaned)
            template.back = _rewrite_media_name_in_markup(template.back, old_name, cleaned)
        for values in note_type.notes:
            for index, value in enumerate(values):
                values[index] = _rewrite_media_name_in_markup(value, old_name, cleaned)
    return {"name": cleaned, "stored_name": stored_name, "size": size, "type": _media_type(cleaned)}


def export_media(
    package: DeckPackage,
    destination: str | Path,
    media_type: Literal["audio", "image", "video", "font", "other"] | None = None,
    stored_names: set[str] | None = None,
) -> Path:
    target = Path(destination)
    items = _exportable_media_items(package, media_type, stored_names)
    with zipfile.ZipFile(package.source) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
        for item in items:
            output.writestr(f"media/{item['name']}", _media_bytes(package, item["stored_name"], source))
    return target


def _media_is_available(package: DeckPackage, stored_name: str) -> bool:
    staged_path = package.pending_media.get(stored_name)
    return (
        staged_path.is_file()
        if staged_path
        else stored_name in package.archive_entries and stored_name not in package.removed_media
    )


def media_health(package: DeckPackage) -> dict[str, Any]:
    """Report missing, unused, and unsafe media relationships without mutating a deck."""
    available: dict[str, str] = {}
    mapped_missing: list[dict[str, str]] = []
    casefolded: dict[str, list[str]] = {}
    for stored_name, name in package.media.items():
        if _media_is_available(package, stored_name):
            available[name] = name
            canonical = media_reference_filename(name)
            if canonical:
                available.setdefault(canonical, name)
        else:
            mapped_missing.append({"name": name, "stored_name": stored_name})
        casefolded.setdefault(name.casefold(), []).append(name)

    references: dict[str, list[MediaReference]] = {}
    missing: list[MediaReference] = []

    def inspect(
        markup: str,
        location: str,
        source: Literal["field", "template", "css"],
        card: str | None = None,
        side: Literal["front", "back"] | None = None,
    ) -> None:
        for raw, dynamic in _markup_media_values(markup):
            filename = media_reference_filename(raw)
            if filename is None:
                continue
            actual_name = available.get(filename)
            if dynamic and actual_name is None and Path(filename).suffix.casefold() not in MEDIA_FILE_EXTENSIONS:
                # JavaScript contains many non-file strings (DOM ids, storage
                # keys, class names). Report only known media-like missing
                # paths, while any filename that actually exists stays valid.
                continue
            reference = MediaReference(
                filename=filename, location=location, source="script" if dynamic else source, card=card, side=side
            )
            if actual_name:
                references.setdefault(actual_name, []).append(reference)
            else:
                missing.append(reference)

    for note_type in package.note_types:
        inspect(note_type.css, f"{note_type.name} · 공통 CSS", "css")
        for template in note_type.templates:
            card_label = f"{note_type.name} · {template.name}"
            inspect(template.front, f"{card_label} 앞면", "template", card=card_label, side="front")
            inspect(template.back, f"{card_label} 뒷면", "template", card=card_label, side="back")
        for note_index, values in enumerate(note_type.notes, 1):
            for field in note_type.fields:
                if field.order < len(values):
                    inspect(values[field.order], f"{note_type.name} · {note_index}번 노트 · {field.name}", "field")

    items = media_items(package)
    used_names = set(references)
    unused = [item for item in items if item["name"] not in used_names and not item["name"].startswith("_")]
    static_unreferenced = [item for item in items if item["name"].startswith("_") and item["name"] not in used_names]
    collisions = [sorted(names, key=str.casefold) for names in casefolded.values() if len(names) > 1]
    indexed_entries = set(package.media) | {"media", package.database_name}
    unindexed = sorted(entry for entry in package.archive_entries if entry.isdigit() and entry not in indexed_entries)
    return {
        "missing": [asdict(reference) for reference in missing],
        "references": {name: [asdict(reference) for reference in items] for name, items in references.items()},
        "unused": unused,
        "static_unreferenced": static_unreferenced,
        "mapped_missing": mapped_missing,
        "case_collisions": collisions,
        "unindexed_entries": unindexed,
    }


def media_references_for(package: DeckPackage, name: str) -> list[dict[str, str]]:
    return media_health(package)["references"].get(name, [])
