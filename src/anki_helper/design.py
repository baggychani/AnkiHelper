"""Import and export Anki Helper designs and their associated assets."""

from __future__ import annotations

import hashlib
import json
import tempfile
import zipfile
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .media import _available_stored_media, _next_media_stored_name, _read_media_bytes, remove_media
from .media_references import MEDIA_FILE_EXTENSIONS, _markup_media_values, media_reference_filename
from .models import DeckPackage, NoteType, Template
from .note_editing import _confirm_reduction
from .package_io import _save_card_recovery
from .templates import rewrite_template_fields

ANKIDESIGN_FORMAT = "anki-helper/ankidesign-v1"


@dataclass(slots=True)
class AnkiDesign:
    templates: list[Template]
    css: str
    media: dict[str, bytes]


def design_document(note_type: NoteType) -> dict[str, Any]:
    return {
        "format": "anki-helper/design-v1",
        "note_type": note_type.name,
        "fields": [field.public() for field in note_type.fields],
        "templates": [asdict(template) for template in note_type.templates],
        "css": note_type.css,
    }


def export_design(note_type: NoteType, destination: str | Path) -> Path:
    target = Path(destination)
    target.write_text(json.dumps(design_document(note_type), ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def note_type_design_media(note_type: NoteType) -> list[str]:
    """Filenames written in this note type's card code, in first-seen order."""
    ordered: list[str] = []
    seen: set[str] = set()
    markups = [note_type.css, *(side for template in note_type.templates for side in (template.front, template.back))]
    for markup in markups:
        for raw, dynamic in _markup_media_values(markup):
            filename = media_reference_filename(raw)
            if not filename or filename in seen:
                continue
            if dynamic and Path(filename).suffix.casefold() not in MEDIA_FILE_EXTENSIONS:
                continue
            seen.add(filename)
            ordered.append(filename)
    return ordered


def design_media_lists(package: DeckPackage, note_type: NoteType) -> tuple[list[str], list[str]]:
    """Split code-referenced filenames into those present in the package and those missing."""
    included: list[str] = []
    missing: list[str] = []
    for filename in note_type_design_media(note_type):
        if (
            filename != Path(filename).name
            or filename in {".", ".."}
            or _available_stored_media(package, filename) is None
        ):
            missing.append(filename)
        else:
            included.append(filename)
    return included, missing


def export_ankidesign(package: DeckPackage, note_type: NoteType, destination: str | Path) -> tuple[Path, list[str]]:
    """Write card code plus the media files that code names.

    Returns the written path and filenames the code names that are not in the package.
    """
    included_names, missing = design_media_lists(package, note_type)
    included: list[tuple[str, bytes]] = []
    for filename in included_names:
        stored_name = _available_stored_media(package, filename)
        if stored_name is None:
            continue
        included.append((filename, _read_media_bytes(package, stored_name)))
    manifest = {
        "format": ANKIDESIGN_FORMAT,
        "templates": [
            {"name": template.name, "front": template.front, "back": template.back} for template in note_type.templates
        ],
        "css": note_type.css,
        "media": [name for name, _data in included],
    }
    target = Path(destination)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for name, data in included:
            output.writestr(f"media/{name}", data)
    return target, missing


def read_ankidesign(path: str | Path) -> AnkiDesign:
    source = Path(path)
    if source.suffix.casefold() != ".ankidesign":
        raise ValueError("Anki Helper 디자인 파일(.ankidesign)만 가져올 수 있습니다.")
    if not source.is_file():
        raise ValueError("디자인 파일을 찾을 수 없습니다.")
    try:
        archive = zipfile.ZipFile(source)
    except zipfile.BadZipFile as exc:
        raise ValueError("디자인 파일을 읽을 수 없습니다.") from exc
    with archive:
        names = set(archive.namelist())
        if "manifest.json" not in names:
            raise ValueError("디자인 파일 형식이 아닙니다.")
        try:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("디자인 파일 형식이 아닙니다.") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != ANKIDESIGN_FORMAT:
            raise ValueError("이 버전의 Anki Helper에서 읽을 수 없는 디자인 파일입니다.")
        raw_templates = manifest.get("templates")
        if not isinstance(raw_templates, list) or not raw_templates:
            raise ValueError("디자인에 카드가 없습니다.")
        templates: list[Template] = []
        for item in raw_templates:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("front"), str)
                or not isinstance(item.get("back"), str)
            ):
                raise ValueError("디자인 카드 코드가 올바르지 않습니다.")
            raw_name = item.get("name")
            name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else f"Card {len(templates) + 1}"
            templates.append(Template(name=name, front=item["front"], back=item["back"]))
        css = manifest.get("css")
        if not isinstance(css, str):
            raise ValueError("디자인 CSS가 올바르지 않습니다.")
        media_names = manifest.get("media", [])
        if not isinstance(media_names, list) or any(not isinstance(name, str) for name in media_names):
            raise ValueError("디자인 미디어 목록이 올바르지 않습니다.")
        media: dict[str, bytes] = {}
        for name in media_names:
            if name != Path(name).name or name in {".", ".."}:
                raise ValueError(f"디자인 미디어 이름이 올바르지 않습니다: {name}")
            member = f"media/{name}"
            if member not in names:
                raise ValueError(f"디자인 파일에 미디어가 없습니다: {name}")
            media[name] = archive.read(member)
    return AnkiDesign(templates=templates, css=css, media=media)


def ankidesign_media_conflicts(package: DeckPackage, design: AnkiDesign) -> list[str]:
    """Media names that already exist in the deck with different bytes."""
    conflicts: list[str] = []
    for name, data in design.media.items():
        stored_name = _available_stored_media(package, name)
        if stored_name is not None and _read_media_bytes(package, stored_name) != data:
            conflicts.append(name)
    return conflicts


def _stage_design_media(package: DeckPackage, name: str, data: bytes, *, overwrite: bool) -> None:
    if name != Path(name).name or name in {".", ".."}:
        raise ValueError(f"디자인 미디어 이름이 올바르지 않습니다: {name}")
    stored_name = _available_stored_media(package, name)
    if stored_name is not None and _read_media_bytes(package, stored_name) == data:
        return
    if stored_name is not None and not overwrite:
        return
    temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-design-media-", suffix=Path(name).suffix, delete=False)
    staged_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(data)
        if stored_name is not None:
            # Preserve files owned by the live workspace until every asset
            # and the pre-change APKG have been successfully written.
            package.pending_media.pop(stored_name, None)
            remove_media(package, stored_name)
        new_stored_name = _next_media_stored_name(package)
        package.media[new_stored_name] = name
        package.pending_media[new_stored_name] = staged_path
    except Exception:
        staged_path.unlink(missing_ok=True)
        raise


def apply_ankidesign(
    package: DeckPackage,
    note_type: NoteType,
    design: AnkiDesign,
    mapping: dict[str, str],
    *,
    overwrite_media: bool,
    confirmation_token: str | None = None,
) -> None:
    """Replace card code and add its media. Fields and note rows stay as they are."""
    if not design.templates:
        raise ValueError("디자인에 카드가 없습니다.")
    if note_type.is_cloze and len(design.templates) != 1:
        raise ValueError("빈칸 채우기 유형에는 카드 템플릿을 하나만 적용할 수 있습니다.")
    current_fields = {field.name for field in note_type.fields}
    clean_mapping: dict[str, str] = {}
    for source_name, target_name in mapping.items():
        if not isinstance(source_name, str) or not isinstance(target_name, str):
            raise ValueError("필드 연결 정보가 올바르지 않습니다.")
        target = target_name.strip()
        if target not in current_fields:
            raise ValueError(f"연결한 필드가 현재 노트 유형에 없습니다: {target}")
        clean_mapping[source_name] = target
    css = rewrite_template_fields(design.css, clean_mapping)
    templates = [
        Template(
            name=item.name,
            front=rewrite_template_fields(item.front, clean_mapping),
            back=rewrite_template_fields(item.back, clean_mapping),
        )
        for item in design.templates
    ]
    removed = []
    if len(templates) < len(note_type.templates):
        assets = [(name, hashlib.sha256(data).digest()) for name, data in design.media.items()]
        removed = _confirm_reduction(
            package,
            note_type,
            len(templates),
            ("design", templates, css, assets, overwrite_media),
            confirmation_token,
        )
    staged = replace(
        package,
        media=package.media.copy(),
        pending_media=package.pending_media.copy(),
        removed_media=package.removed_media.copy(),
    )
    original_files = set(package.pending_media.values())
    try:
        for name, data in design.media.items():
            _stage_design_media(staged, name, data, overwrite=overwrite_media)
        _save_card_recovery(package, removed)
    except Exception:
        for path in set(staged.pending_media.values()) - original_files:
            with suppress(OSError):
                path.unlink(missing_ok=True)
        raise
    package.media = staged.media
    package.pending_media = staged.pending_media
    package.removed_media = staged.removed_media
    for path in original_files - set(package.pending_media.values()):
        with suppress(OSError):
            path.unlink(missing_ok=True)
    note_type.css = css
    note_type.templates = templates
    note_type.deck_overrides = {i: deck for i, deck in note_type.deck_overrides.items() if i < len(templates)}
