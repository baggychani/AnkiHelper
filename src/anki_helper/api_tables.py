"""Inspect spreadsheets, map columns and activate newly created decks."""

from __future__ import annotations

import sqlite3
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StrictInt

from .api_workspace import Workspace
from .apkg_codec import ApkgReadError
from .linked_xlsx import BASELINE_SHEET
from .models import DeckPackage
from .package_io import _file_revision, read_apkg
from .project import MissingProjectSource, open_project
from .tables import TablePreview, create_package_from_table, inspect_table_source, rows_for_template, select_columns

router = APIRouter()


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


def _read_note_type_source(path: str | Path) -> tuple[DeckPackage, Path | None]:
    """Read an APKG or an exported Anki Helper project as a reusable design source."""
    source = Path(path)
    if source.suffix.lower() != ".zip":
        return read_apkg(source), None
    try:
        package = open_project(source)
    except MissingProjectSource as exc:
        raise ValueError("노트 유형 원본으로는 APKG 또는 Anki Helper 편집 프로젝트 ZIP을 선택해 주세요.") from exc
    except zipfile.BadZipFile as exc:
        raise ValueError("읽을 수 없는 노트 유형 원본 파일입니다.") from exc
    return package, package.source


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
    if sheet_name is None and BASELINE_SHEET in table.sheet_names and table.selected_sheet != "노트":
        table = inspect_table_source(source, "노트")
    if table.selected_sheet == BASELINE_SHEET:
        raise ValueError("편집용 엑셀의 관리 시트는 가져올 수 없습니다.")
    if sheet_name is not None and sheet_name != table.selected_sheet:
        raise ValueError("선택한 시트를 찾지 못했습니다. 파일을 다시 열어 시트를 확인해 주세요.")
    return table


@router.post("/api/tables/inspect")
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


@contextmanager
def _template_source(source: Path, expected: str | None = None) -> Iterator[tuple[DeckPackage, str]]:
    """Keep an extracted project open only while reading its model or copying assets."""
    temporary: Path | None = None
    try:
        with _import_revision(source, "노트 유형 원본", expected) as revision:
            package, temporary = _read_note_type_source(source)
        yield package, revision
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


@router.post("/api/note-types/source")
def inspect_note_type_source(payload: NoteTypeSourceRequest) -> dict:
    source = Path(payload.path)
    if not source.is_file():
        raise HTTPException(status_code=400, detail="선택한 파일을 찾을 수 없습니다.")
    try:
        with _template_source(source) as (package, revision):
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


def _create_with_template(payload: TableCreateRequest, rows: list[list[str]], width: int) -> DeckPackage:
    if not payload.template_source_path or not payload.template_note_type_id:
        raise ValueError("연결할 노트 유형 원본 파일과 노트 유형을 모두 선택해 주세요.")
    if payload.included_columns is not None:
        raise ValueError("기존 노트 유형을 사용할 때는 필드 연결로 가져올 열을 지정해 주세요.")
    if len(payload.field_names) != width:
        raise ValueError("시트의 열 수가 미리보기와 다릅니다. 파일을 다시 열어 열 연결을 확인해 주세요.")
    with _template_source(Path(payload.template_source_path), payload.template_source_revision) as (source, _):
        template = next((item for item in source.note_types if item.id == payload.template_note_type_id), None)
        if template is None:
            raise ValueError("선택한 노트 유형을 원본 파일에서 찾지 못했습니다.")
        fields, values = rows_for_template(rows, width, template, payload.field_mapping)
        return create_package_from_table(
            fields,
            values,
            deck_name=payload.deck_name,
            note_type_name=template.name,
            front_field=0,
            back_field=min(1, len(template.fields) - 1),
            template=template,
            template_package=source,
        )


@router.post("/api/tables/create")
def create_from_table(state: Workspace, payload: TableCreateRequest) -> dict:
    source = Path(payload.path)
    if not source.is_file():
        raise HTTPException(status_code=400, detail="선택한 파일을 찾을 수 없습니다.")
    try:
        with _import_revision(source, "표 원본", payload.source_revision):
            table = _requested_table(source, payload.sheet_name)
        if BASELINE_SHEET in table.sheet_names:
            raise ValueError("편집용 엑셀은 원본 덱을 연 뒤 카드 데이터에서 ‘엑셀 반영’을 사용해 주세요.")
        # Column numbers refer to the preview after completely empty columns were dropped.
        width = max((len(row) for row in table.rows), default=0)
        rows = table.rows[1:] if payload.first_row_is_header else table.rows
        if not width or not rows:
            raise ValueError("선택한 시트에 가져올 데이터가 없습니다.")
        if any(
            value is not None
            for value in (
                payload.template_source_path,
                payload.template_source_revision,
                payload.template_note_type_id,
                payload.field_mapping,
            )
        ):
            package = _create_with_template(payload, rows, width)
        else:
            rows = select_columns(rows, width, len(payload.field_names), payload.included_columns)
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
    package.owns_temporary_source = True
    state.activate(package, requires_save_as=True)
    return state.data() or {}
