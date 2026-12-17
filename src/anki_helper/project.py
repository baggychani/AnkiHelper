"""Round-trip notes and templates through an editable project ZIP and export TSV or bundles."""

from __future__ import annotations

import csv
import io
import json
import re
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path

from .apkg_codec import ApkgReadError
from .design import design_document, export_design
from .media import _exportable_media_items, _media_bytes
from .models import DeckPackage, NoteType
from .package_io import read_apkg, write_apkg_snapshot


class MissingProjectSource(ApkgReadError):
    """The ZIP does not contain the APKG required for identity-preserving edits."""


def open_project(source: Path) -> DeckPackage:
    """Load a project and transfer ownership of the temporary APKG on success."""
    temporary: Path | None = None
    try:
        with zipfile.ZipFile(source) as archive:
            if "source/original.apkg" not in archive.namelist():
                raise MissingProjectSource(
                    "이 편집 프로젝트에는 원본 APKG가 포함되어 있지 않습니다. 새로 내보낸 편집 프로젝트를 사용해 주세요."
                )
            with tempfile.NamedTemporaryFile(prefix="anki-helper-project-", suffix=".apkg", delete=False) as staged:
                temporary = Path(staged.name)
                staged.write(archive.read("source/original.apkg"))
        package = read_apkg(temporary)
        import_project(package, source)
        package.owns_temporary_source = True
        package.display_name = f"{source.stem}.apkg" if source.stem.strip() else "Anki.apkg"
        return package
    except Exception:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def export_tsv(note_type: NoteType, destination: str | Path) -> Path:
    target = Path(destination)
    with target.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow([field.name for field in note_type.fields])
        writer.writerows(note_type.notes)
    return target


def export_project(package: DeckPackage, note_type: NoteType, destination: str | Path) -> Path:
    """Use the same verified revision for the embedded APKG, TSV and design."""
    _exportable_media_items(package)  # Reject unsafe filenames before writing.
    selected = next(index for index, item in enumerate(package.note_types) if item.id == note_type.id)
    with tempfile.TemporaryDirectory() as folder:
        snapshot, _ = write_apkg_snapshot(package, Path(folder) / "original.apkg")
        return _export_project_snapshot(snapshot, snapshot.note_types[selected], Path(destination), package.source.name)


def _export_project_snapshot(package: DeckPackage, note_type: NoteType, target: Path, source_name: str) -> Path:
    media = _exportable_media_items(package)
    if any(field.name in {"__note_id", "__note_type"} for field in note_type.fields):
        raise ValueError("관리 열과 이름이 같은 필드가 있습니다. __note_id 또는 __note_type 필드명을 바꿔 주세요.")
    safe_model = re.sub(r'[\\/:*?"<>|]', "_", note_type.name)
    manifest = {
        "format": "anki-helper/project-v1",
        "sourceApkg": source_name,
        "noteTypeId": note_type.id,
        "noteType": note_type.name,
        "fields": [field.name for field in note_type.fields],
        "templates": [template.name for template in note_type.templates],
        "mediaPolicy": "preserve",
        "identityPolicy": "note-id-preserve",
        "instructions": "notes.tsv의 __note_id 열은 기존 노트 연결용입니다. 삭제하거나 변경하지 마세요.",
    }
    note_ids = package.note_ids.get(note_type.id, [])
    output_stream = io.StringIO(newline="")
    writer = csv.writer(output_stream, delimiter="\t", lineterminator="\n")
    writer.writerow(["__note_id", "__note_type", *[field.name for field in note_type.fields]])
    for index, values in enumerate(note_type.notes):
        writer.writerow([note_ids[index] if index < len(note_ids) else "", note_type.name, *values])
    guide = """Anki Helper 왕복 편집 프로젝트 (.zip)\n\n1. notes.tsv를 Excel 또는 스프레드시트에서 엽니다.\n2. __note_id와 __note_type 열은 수정하지 않습니다.\n3. 일반 필드만 편집합니다.\n4. 파일을 UTF-8 TSV 형식으로 저장합니다.\n5. ZIP 구조를 유지한 채 다시 압축합니다.\n6. Anki Helper의 '파일 열기'에서 편집 프로젝트 ZIP을 선택합니다.\n7. 내용을 확인한 뒤 '저장'을 눌러 새 APKG의 위치를 선택합니다.\n\nmodels 폴더의 HTML/CSS도 편집할 수 있습니다. source/original.apkg는 왕복 편집의 기준 파일이므로 삭제하지 마세요.\n"""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        output.writestr("notes.tsv", "\ufeff" + output_stream.getvalue())
        output.writestr("README.txt", guide)
        output.write(package.source, "source/original.apkg")
        output.writestr(
            f"models/{safe_model}/model.json", json.dumps(design_document(note_type), ensure_ascii=False, indent=2)
        )
        output.writestr(f"models/{safe_model}/style.css", note_type.css)
        for index, template in enumerate(note_type.templates, 1):
            output.writestr(f"models/{safe_model}/card_{index}_front.html", template.front)
            output.writestr(f"models/{safe_model}/card_{index}_back.html", template.back)
        with zipfile.ZipFile(package.source) as source:
            for item in media:
                output.writestr(f"media/{item['name']}", _media_bytes(package, item["stored_name"], source))
    return target


def import_project(package: DeckPackage, source: str | Path) -> NoteType:
    with zipfile.ZipFile(source) as archive:
        try:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8-sig"))
            reader = csv.DictReader(
                io.StringIO(archive.read("notes.tsv").decode("utf-8-sig")), delimiter="\t", strict=True
            )
            headers = reader.fieldnames or []
            rows = list(reader)
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError, csv.Error) as exc:
            raise ValueError("Anki Helper 편집 프로젝트 형식이 아닙니다.") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != "anki-helper/project-v1":
            raise ValueError("Anki Helper 편집 프로젝트 형식이 아닙니다.")
        note_type = next((item for item in package.note_types if item.id == str(manifest.get("noteTypeId"))), None)
        if note_type is None:
            raise ValueError("이 프로젝트와 연결된 노트 유형을 현재 APKG에서 찾지 못했습니다.")
        fields = [field.name for field in note_type.fields]
        required = ["__note_id", "__note_type", *fields]
        if len(set(headers)) != len(headers) or sorted(headers) != sorted(required):
            raise ValueError("notes.tsv의 열 이름이 APKG의 필드와 다릅니다. 누락되거나 중복된 열을 확인해 주세요.")
        by_id = {str(note_id): index for index, note_id in enumerate(package.note_ids.get(note_type.id, []))}
        updates: dict[int, list[str]] = {}
        for row in rows:
            index = by_id.get(str(row.get("__note_id", "")))
            if index is None or index in updates or None in row or None in row.values():
                raise ValueError("notes.tsv에서 노트 ID가 일치하지 않거나 열 개수가 잘못된 행이 있습니다.")
            updates[index] = [row[name] for name in fields]
        safe_model = re.sub(r'[\\/:*?"<>|]', "_", note_type.name)
        css_path = f"models/{safe_model}/style.css"
        css = note_type.css
        if css_path in archive.namelist():
            css = archive.read(css_path).decode("utf-8-sig")
        templates = deepcopy(note_type.templates)
        for index, template in enumerate(templates, 1):
            front = f"models/{safe_model}/card_{index}_front.html"
            back = f"models/{safe_model}/card_{index}_back.html"
            if front in archive.namelist():
                template.front = archive.read(front).decode("utf-8-sig")
            if back in archive.namelist():
                template.back = archive.read(back).decode("utf-8-sig")
        for index, values in updates.items():
            note_type.notes[index] = values
        note_type.css = css
        note_type.templates = templates
    return note_type


def export_bundle(package: DeckPackage, note_type: NoteType, destination: str | Path) -> Path:
    target = Path(destination)
    media = _exportable_media_items(package)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        export_tsv(note_type, folder / "input.tsv")
        export_design(note_type, folder / "design.json")
        with (
            zipfile.ZipFile(package.source) as source_archive,
            zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output,
        ):
            output.write(folder / "input.tsv", "input.tsv")
            output.write(folder / "design.json", "design.json")
            for item in media:
                output.writestr(f"media/{item['name']}", _media_bytes(package, item["stored_name"], source_archive))
    return target
