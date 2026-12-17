"""An editable Excel sheet and a private, checksummed snapshot for three-way comparison."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from .models import DeckPackage, NoteType

BASELINE_SHEET = "__anki_helper_v1"
_EDIT_SHEET = "노트"
_GUID = "__guid"
_BROKEN = "엑셀의 연결 정보가 손상되었습니다. 편집용 엑셀을 다시 내보내 주세요."
_SCHEMA = "내보낸 노트 유형이나 필드 구성이 다릅니다. 해당 유형에서 편집용 엑셀을 다시 내보내 주세요."
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _header(item: NoteType) -> list[str]:
    names = [_GUID, *(field.name for field in item.fields)]
    if len(set(name.casefold() for name in names)) != len(names):
        raise ValueError("중복된 필드명이나 관리 열과 같은 이름(__guid)이 있습니다.")
    if any(field.order != i for i, field in enumerate(item.fields)):
        raise ValueError(_SCHEMA)
    return names


def _check_text(text: str, row: int) -> None:
    # openpyxl silently truncates long strings. Excel also counts UTF-16 pairs.
    if len(text.encode("utf-16-le")) > 32767 * 2 or _ILLEGAL.search(text):
        raise ValueError(f"엑셀 {row}행에 32,767자를 넘거나 저장할 수 없는 문자가 있는 셀이 있습니다.")


def _snapshot_line(row: list[str]) -> str:
    # Keep exact tabs, CRLF and whitespace even if the Excel editor normalizes them.
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"))


def _display(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def export_linked_xlsx(package: DeckPackage, item: NoteType, destination: Path) -> None:
    """Write text cells only. Leave an existing file untouched if any part fails."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    if destination.suffix.casefold() != ".xlsx" or (
        destination.exists() and package.source.exists() and destination.samefile(package.source)
    ):
        raise ValueError("편집용 엑셀은 별도의 .xlsx 파일로 저장해 주세요.")
    header = _header(item)
    if len(item.notes) + 2 > 1048576 or len(header) > 16384:
        raise ValueError("엑셀에 저장할 수 있는 행 또는 열 수를 초과했습니다.")
    ids = package.note_ids.get(item.id, [])
    if len(ids) != len(item.notes) or None in ids:
        raise ValueError("새 노트가 있습니다. 먼저 APKG를 저장한 뒤 엑셀을 내보내 주세요.")
    rows = [header]
    seen: set[str] = set()
    for nid, note in zip(ids, item.notes, strict=True):
        guid = package.note_guids.get(nid)
        if not guid or guid in seen:
            raise ValueError("GUID가 없거나 중복된 노트가 있습니다. 원본 APKG를 확인해 주세요.")
        if len(note) > len(item.fields):
            raise ValueError(_SCHEMA)
        seen.add(guid)
        rows.append([guid, *note, *([""] * (len(item.fields) - len(note)))])

    digest = hashlib.sha256()
    for index, row in enumerate(rows, 1):
        for text in row:
            _check_text(text, index)
        digest.update(_snapshot_line(row).encode())

    with closing(Workbook(write_only=True)) as book:
        sheet = book.create_sheet(_EDIT_SHEET)
        baseline = book.create_sheet(BASELINE_SHEET)
        baseline.sheet_state = "veryHidden"
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(header))}{len(rows)}"
        for i in range(1, len(header) + 1):
            column = sheet.column_dimensions[get_column_letter(i)]
            column.width = 19 if i == 1 else 32
            column.number_format = "@"
        title = Font(color="FFFFFF")
        background = PatternFill("solid", fgColor="344877")
        wrap = Alignment(vertical="top", wrap_text=True)
        baseline.append([item.id, digest.hexdigest()])
        for index, row in enumerate(rows):
            cells = []
            for text in row:
                cell = WriteOnlyCell(sheet, value=_display(text))
                # Explicit text prevents "=..." and "#N/A" turning into formulas/errors.
                cell.data_type = "s"
                cell.number_format = "@"
                cell.alignment = wrap
                if index == 0:
                    cell.font = title
                    cell.fill = background
                cells.append(cell)
            if index == 0:
                cells[0].comment = Comment(
                    "기존 노트의 GUID는 변경하지 마세요. 정렬할 때는 이 열도 포함하고 새 행은 GUID를 비워 두세요.",
                    "Anki Helper",
                )
            sheet.append(cells)
            # A JSON record can exceed one Excel cell. Keep chunks below the UTF-16 limit.
            line = _snapshot_line(row)
            chunks = []
            for start in range(0, len(line), 16000):
                chunk = WriteOnlyCell(baseline, value=line[start : start + 16000])
                chunk.data_type = "s"
                chunks.append(chunk)
            baseline.append(chunks)

        with NamedTemporaryFile(dir=destination.parent, suffix=".xlsx", delete=False) as temp:
            staged = Path(temp.name)
        try:
            book.save(staged)
            staged.replace(destination)
        finally:
            staged.unlink(missing_ok=True)


def _read_rows(sheet):
    # A stale Excel dimension must not hide rows/columns pasted below or to the right.
    sheet.reset_dimensions()
    for number, cells in enumerate(sheet.iter_rows(), 1):
        row = []
        for cell in cells:
            if cell.data_type in ("f", "e"):
                raise ValueError(f"엑셀 {number}행에 수식 또는 오류가 있습니다. 값으로 붙여넣어 주세요.")
            text = "" if cell.value is None else str(cell.value)
            _check_text(text, number)
            row.append(text)
        while row and not row[-1]:
            row.pop()
        yield row


def _read_baseline(sheet, item: NoteType, header: list[str]) -> dict[str, list[str]]:
    records = _read_rows(sheet)
    meta = next(records, [])
    if len(meta) != 2 or meta[0] != item.id:
        raise ValueError(_SCHEMA)
    digest = hashlib.sha256()
    original: dict[str, list[str]] = {}
    for number, chunks in enumerate(records):
        line = "".join(chunks)
        digest.update(line.encode())
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(_BROKEN) from exc
        if number == 0:
            if row != header:
                raise ValueError(_SCHEMA)
            continue
        if not isinstance(row, list) or len(row) != len(header) or not all(isinstance(v, str) for v in row):
            raise ValueError(_BROKEN)
        if not row[0] or row[0] in original:
            raise ValueError(_BROKEN)
        original[row[0]] = row[1:]
    if digest.hexdigest() != meta[1]:
        raise ValueError(_BROKEN)
    return original


def read_linked_xlsx(
    path: Path, sheet_name: str | None, item: NoteType
) -> tuple[list[list[str]], dict[str, list[str]]] | None:
    """Return rows in Anki field order prefixed by GUID and the original fields by GUID."""
    from openpyxl import load_workbook

    if path.suffix.casefold() != ".xlsx":
        return None
    with closing(load_workbook(path, read_only=True, data_only=False, keep_links=False)) as book:
        if BASELINE_SHEET not in book.sheetnames:
            sheet = book[sheet_name] if sheet_name in book.sheetnames else book.worksheets[0]
            if _GUID in next(sheet.values, ()):
                raise ValueError(_BROKEN)
            # Missing or stale formula caches must never be treated as instructions to erase a field.
            for number, cells in enumerate(sheet.iter_rows(), 1):
                if any(cell.data_type in ("f", "e") for cell in cells):
                    raise ValueError(f"엑셀 {number}행에 수식이나 오류가 있습니다. 값으로 붙여넣어 주세요.")
            return None
        if sheet_name not in (None, _EDIT_SHEET) or _EDIT_SHEET not in book.sheetnames:
            raise ValueError("편집용 엑셀의 ‘노트’ 시트를 선택해 주세요.")
        header = _header(item)
        original = _read_baseline(book[BASELINE_SHEET], item, header)
        visible = _read_rows(book[_EDIT_SHEET])
        names = next(visible, [])
        if sorted(names) != sorted(header):
            raise ValueError("엑셀의 __guid 열과 필드 이름을 확인해 주세요. 열을 추가하거나 삭제할 수 없습니다.")
        order = [names.index(name) for name in header]
        rows = []
        seen: set[str] = set()
        for number, source in enumerate(visible, 2):
            if len(source) > len(header):
                raise ValueError(f"엑셀 {number}행에 필드 수보다 많은 값이 있습니다.")
            row = [source[i] if i < len(source) else "" for i in order]
            guid = row[0]
            if guid:
                if guid not in original or guid in seen:
                    raise ValueError(f"엑셀 {number}행에 알 수 없거나 중복된 GUID가 있습니다.")
                seen.add(guid)
                for i, before in enumerate(original[guid], 1):
                    if row[i] == _display(before):
                        row[i] = before
            rows.append(row)
        while rows and not any(rows[-1]):
            rows.pop()
        return rows, original
