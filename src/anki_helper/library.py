"""Content-based media inspection and reviewed, all-or-nothing library changes."""

from __future__ import annotations

import hashlib
import io
import math
import re
import tempfile
import unicodedata
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from PIL import Image
from tinytag import TinyTag, TinyTagException

from .media import _media_bytes, _media_type, _next_media_stored_name, _safe_media_name, media_items
from .media_references import (
    _markup_media_values, _rewrite_media_name_in_markup, _rewrite_media_ref_value, media_reference_filename,
)
from .models import DeckPackage
from .package_io import _check_source_revision


def _metadata(name: str, data: bytes) -> dict:
    """Read header information only. Unknown or damaged files are still manageable."""
    try:
        if _media_type(name) == "audio":
            duration = TinyTag.get(file_obj=io.BytesIO(data), tags=False, image=False).duration
            if duration is not None and math.isfinite(duration) and duration > 0:
                return {"duration": round(duration, 3)}
        elif _media_type(name) == "image":
            with Image.open(io.BytesIO(data)) as image:
                return {"width": image.width, "height": image.height}
    except (Image.DecompressionBombError, TinyTagException, OSError, ValueError, SyntaxError, OverflowError):
        pass
    return {}


def inspect_library(package: DeckPackage) -> dict:
    """Scan decoded bytes once per entry, not compressed archive members or filenames."""
    items = media_items(package)
    groups = defaultdict(list)
    with zipfile.ZipFile(package.source) as archive:
        for item in items:
            key = item["stored_name"]
            data = _media_bytes(package, key, archive)
            item["size"] = len(data)
            item.update(_metadata(item["name"], data))
            if data:
                groups[hashlib.sha256(data).digest()].append(key)
    _check_source_revision(package)
    return {"items": items, "groups": [keys for keys in groups.values() if len(keys) > 1]}


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _valid_target(old: str, new: str) -> None:
    if _safe_media_name(new) != new or any(c in new for c in ("'", "]", "#", "%", "&", "`", "{", "}")):
        raise ValueError(f"사용할 수 없는 파일 이름입니다. {new}")
    if media_reference_filename(old) != old:
        raise ValueError(f"참조를 안전하게 바꿀 수 없는 이름입니다. {old}")
    if old.startswith("_") and not new.startswith("_"):
        raise ValueError(f"디자인 파일의 첫 밑줄을 유지해 주세요. {old}")
    if Path(old).suffix.casefold() != Path(new).suffix.casefold():
        raise ValueError(f"같은 확장자의 파일만 지정할 수 있습니다. {old}")


_VIDEO = re.compile(r"""<video\b(?:[^<>"']|"[^"]*"|'[^']*')*>""", re.I)
_ATTRIBUTE = re.compile(
    r"""\s(?:src|poster|data)\s*=\s*(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s>]+))|"[^"]*"|'[^']*'""",
    re.I,
)


def _extra_video_urls(markup: str):
    # The regular media scanner recognizes the first attribute in each tag.
    # Videos often use two files, one in poster and the other in src.
    for tag in _VIDEO.finditer(markup):
        first = True
        for attr in _ATTRIBUTE.finditer(markup, tag.start(), tag.end()):
            if not attr.lastgroup:
                continue
            if first:
                first = False
                continue
            value = attr[attr.lastgroup]
            name = media_reference_filename(value)
            if name:
                yield attr.span(attr.lastgroup), value, name


def _references(markup: str) -> Counter[str]:
    found = Counter(
        name for value, _ in _markup_media_values(markup)
        if (name := media_reference_filename(value)) is not None
    )
    found.update(name for _, _, name in _extra_video_urls(markup))
    return found


def _update_references(candidate: DeckPackage, names: dict[str, str], *, rename: bool) -> Counter[str]:
    """Revisit only tokens that match an affected name, including CSS, srcset and script literals."""
    counts: Counter[str] = Counter()
    targets = set(names.values())

    def update(text: str) -> str:
        original = _references(text)
        if rename and not targets.isdisjoint(original):
            raise ValueError("새 파일명을 이미 참조하는 곳이 있습니다. 다른 파일명을 지정해 주세요.")
        counts.update(original)
        hits = original.keys() & names.keys()
        if hits:
            for (start, end), value, name in reversed(list(_extra_video_urls(text))):
                if name in names:
                    text = text[:start] + _rewrite_media_ref_value(value, name, names[name]) + text[end:]
            expected = Counter(original)
            for old in hits:
                text = _rewrite_media_name_in_markup(text, old, names[old])
                expected[names[old]] += expected.pop(old)
            if _references(text) != expected:
                raise ValueError("참조를 안전하게 갱신할 수 없습니다. 파일명과 HTML을 확인해 주세요.")
        return text

    candidate.note_types = [
        replace(
            item, css=update(item.css),
            templates=[replace(t, front=update(t.front), back=update(t.back)) for t in item.templates],
            notes=[[update(value) for value in row] for row in item.notes],
        ) for item in candidate.note_types
    ]
    return counts


@dataclass
class LibraryPlan:
    candidate: DeckPackage
    changes: list[dict]
    replacements: dict[str, tuple[Path, str]]
    token: str


def plan_library(package: DeckPackage, action: str, names: dict[str, str], targets: dict[str, str]) -> LibraryPlan:
    """Targets are new basenames, deduplication keeper basenames, or local replacement paths."""
    if action not in {"rename", "merge", "replace"} or not targets or targets.keys() != names.keys():
        raise ValueError("변경할 미디어를 다시 선택해 주세요.")
    available = {item["stored_name"]: item["name"] for item in media_items(package)}
    if any(available.get(key) != name for key, name in names.items()):
        raise ValueError("미디어 목록이 달라졌습니다. 다시 선택해 주세요.")
    by_name = {name: key for key, name in available.items()}
    occupied = Counter(map(_key, package.media.values()))
    candidate = replace(
        package, media=package.media.copy(), removed_media=package.removed_media.copy(),
        pending_media=package.pending_media.copy(), media_order=[], media_payloads={}, media_etags={},
    )
    updates: dict[str, str] = {}
    next_key = int(_next_media_stored_name(package))
    replacements: dict[str, tuple[Path, str]] = {}
    changes = []
    # Rebuild and compare the plan at confirmation. No files are staged during preview.
    signature = hashlib.sha256(package.confirmation_nonce.encode())
    signature.update(repr((action, package.media, targets)).encode())
    for item in package.note_types:
        signature.update(repr((item.id, item.css, item.templates)).encode())
        for row in item.notes:
            signature.update(repr(row).encode())
    fingerprints: dict[str, tuple[str, int]] = {}
    with zipfile.ZipFile(package.source) as archive:
        def fingerprint(key: str) -> tuple[str, int]:
            if key not in fingerprints:
                data = _media_bytes(package, key, archive)
                fingerprints[key] = hashlib.sha256(data).hexdigest(), len(data)
            return fingerprints[key]

        for key, target in targets.items():
            old = names[key]
            if occupied[_key(old)] != 1:
                raise ValueError(f"같은 이름의 미디어가 여러 개 있습니다. {old}")
            digest, size = fingerprint(key)
            signature.update(digest.encode())
            new_size = size
            if action == "replace":
                source = Path(target)
                if not source.is_file() or source.suffix.casefold() != Path(old).suffix.casefold():
                    raise ValueError(f"교체할 파일과 확장자를 확인해 주세요. {old}")
                data = source.read_bytes()
                new_size = len(data)
                if not new_size:
                    raise ValueError(f"비어 있는 파일로 교체할 수 없습니다. {source.name}")
                replacement = hashlib.sha256(data).hexdigest()
                signature.update(replacement.encode())
                if digest == replacement:
                    continue
                # Use a fresh member so legacy copies cannot contain two entries at the same key.
                new_key = str(next_key)
                next_key += 1
                candidate.media[new_key] = old
                replacements[new_key] = source, replacement
            else:
                if target == old:
                    continue
                _valid_target(old, target)
                if action == "merge":
                    keeper = by_name.get(target)
                    if keeper is None or keeper in targets or occupied[_key(target)] != 1:
                        raise ValueError(f"남길 파일을 다시 선택해 주세요. {target}")
                    if not size or fingerprint(keeper) != (digest, size):
                        raise ValueError(f"내용이 다른 파일은 통합할 수 없습니다. {old}")
                else:
                    if _key(target) != _key(old):
                        if occupied[_key(target)]:
                            raise ValueError(f"중복되는 파일 이름입니다. {target}")
                        occupied[_key(target)] += 1
                    candidate.media[key] = target
                updates[old] = target
            if action != "rename":
                candidate.media.pop(key)
                candidate.pending_media.pop(key, None)
                if key in candidate.archive_entries:
                    candidate.removed_media.add(key)
            changes.append({"name": old, "target": target, "size": size, "new_size": new_size})
    if not changes:
        raise ValueError("파일 이름 또는 내용이 같아 반영할 변경이 없습니다.")
    counts = _update_references(candidate, updates, rename=action == "rename")
    for change in changes:
        change["references"] = counts[change["name"]]
    _check_source_revision(package)
    return LibraryPlan(candidate, changes, replacements, signature.hexdigest())


def apply_library(package: DeckPackage, plan: LibraryPlan) -> None:
    """Stage and verify every replacement before switching any workspace state."""
    candidate = plan.candidate
    staged: list[Path] = []
    try:
        for key, (source, digest) in plan.replacements.items():
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"교체 파일이 달라졌습니다. {source.name}")
            with tempfile.NamedTemporaryFile(prefix="anki-helper-media-", suffix=source.suffix, delete=False) as output:
                path = Path(output.name)
                staged.append(path)
                output.write(data)
            candidate.pending_media[key] = path
        _check_source_revision(package)
    except Exception:
        for path in staged:
            path.unlink(missing_ok=True)
        raise
    unused = set(package.pending_media.values()) - set(candidate.pending_media.values())
    package.media = candidate.media
    package.pending_media = candidate.pending_media
    package.removed_media = candidate.removed_media
    package.note_types = candidate.note_types
    package.media_order.clear()
    package.media_payloads.clear()
    package.media_etags.clear()
    package.confirmation_nonce = uuid4().hex
    for path in unused:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # A temporary file may still be held by the local player.
            pass
