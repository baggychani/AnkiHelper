"""Inspect spreadsheets and delimited text and create a deck with only referenced media."""

from __future__ import annotations

import csv
import html
import io
import json
import re
import sqlite3
import tempfile
import unicodedata
import zipfile
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

from .card_generation import compile_rules
from .card_sync import create_table_cards
from .collection_writer import _legacy_field, _note_metadata
from .media import _media_bytes, _media_is_available
from .media_references import MEDIA_FILE_EXTENSIONS, SCRIPT_CONTENT, _markup_media_values
from .models import DeckPackage, Field, NoteType, Template
from .package_io import _check_source_revision, read_apkg
from .templates import FIELD_TOKEN, validate_field_name


@dataclass(slots=True)
class TablePreview:
    """A worksheet-shaped view of a structured source file.

    The importer deliberately keeps this separate from Anki fields: a sheet's
    first row is only a suggestion until the user confirms it in the UI.
    """

    source_name: str
    kind: str
    sheet_names: list[str]
    selected_sheet: str
    rows: list[list[str]]
    omitted_empty_columns: int = 0


def inspect_table_source(path: str | Path, sheet_name: str | None = None) -> TablePreview:
    """Load a tabular source without assigning meaning to its rows or columns."""
    source = Path(path)
    extension = source.suffix.casefold()
    if extension == ".xlsx":
        sheets = _read_xlsx(source)
        if not sheets:
            raise ValueError("엑셀 파일에서 읽을 수 있는 시트를 찾지 못했습니다.")
        selected = sheet_name if sheet_name in sheets else next(iter(sheets))
        rows, omitted = _drop_empty_columns(sheets[selected])
        return TablePreview(source.name, "xlsx", list(sheets), selected, rows, omitted)
    if extension not in {".csv", ".tsv", ".txt"}:
        raise ValueError("Excel(.xlsx), CSV, TSV 또는 TXT 파일만 가져올 수 있습니다.")
    encoding = "utf-8-sig"
    try:
        content = source.read_text(encoding=encoding)
    except UnicodeDecodeError:
        content = source.read_text(encoding="cp949")
    delimiter = "\t" if extension == ".tsv" else _csv_delimiter(content)
    rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(content), delimiter=delimiter)]
    rows, omitted = _drop_empty_columns(_trim_table(rows))
    return TablePreview(source.name, extension.lstrip("."), ["데이터"], "데이터", rows, omitted)


_TABLE_SCRIPT_TOKEN = re.compile(r"""(?P<quote>["'`])(?P<value>(?:\\.|(?!\1).)*)(?P=quote)|//[^\r\n]*""", re.DOTALL)


def _table_media_values(markup: str) -> list[tuple[str, bool]]:
    """Exclude commented references and fragments of computed JS filenames."""
    markup = re.sub(r"<!--.*?-->|/\*.*?\*/", "", markup, flags=re.DOTALL)
    values = _markup_media_values(markup, scan_scripts=False)
    for script in SCRIPT_CONTENT.finditer(markup):
        body = script.group("body")
        for token in _TABLE_SCRIPT_TOKEN.finditer(body):
            value = token.group("value")
            if not value:
                continue
            left, right = token.span()
            while left and body[left - 1].isspace():
                left -= 1
            while right < len(body) and body[right].isspace():
                right += 1
            if (left and body[left - 1] == "+") or body.startswith("+", right):
                continue
            values.append((value, True))
    # A single video tag can depend on both a source and a poster.
    for video in re.finditer(r"<video\b[^>]*>", markup, re.IGNORECASE):
        for attr in re.finditer(
            r"""\s(?:src|poster)\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", video[0], re.IGNORECASE
        ):
            values.append((next(value for value in attr.groups() if value), False))
    return values


def _copy_table_media(
    output: zipfile.ZipFile,
    source: DeckPackage,
    model: dict[str, Any],
    rows: list[list[str]],
) -> dict[str, str]:
    """Follow local references from the new cards only, without scanning old notes."""
    if not source.media:
        return {}
    _check_source_revision(source)
    by_name: dict[str, list[str]] = {}
    for stored, name in source.media.items():
        by_name.setdefault(name, []).append(stored)

    pending: deque[str] = deque()
    selected: dict[str, str] = {}
    columns = {field["name"]: field["ord"] for field in model["flds"]}

    def enqueue(raw: str, script: bool) -> None:
        # A remote URL or subdirectory must never select a private file with
        # the same basename. Anki stores all media in a single flat directory.
        url = html.unescape(raw).strip().split("?", 1)[0].split("#", 1)[0]
        name = unquote(url).removeprefix("./")
        if not name or any(token in name for token in ("/", "\\", ":", "{{", "${")):
            return
        if script and not (name.startswith("_") or Path(name).suffix.casefold() in MEDIA_FILE_EXTENSIONS):
            return
        matches = by_name.get(name)
        if not matches:
            return
        if len(matches) != 1:
            raise ValueError(f"원본에 같은 이름의 미디어가 여러 개 있습니다: {name}")
        if not _media_is_available(source, matches[0]):
            return
        key = unicodedata.normalize("NFC", name).casefold()
        if key in selected:
            if selected[key] != name:
                raise ValueError(f"새 덱에서 미디어 파일 이름이 겹칩니다: {selected[key]}, {name}")
            return
        selected[key] = name
        pending.append(name)

    def collect(markup: str, *, expand_fields: bool = False) -> None:
        # Match complete literal filenames in scripts. Never evaluate scripts
        # or guess files from prefixes, patterns or unreferenced '_' assets.
        for raw, script in _table_media_values(markup):
            if expand_fields and "{{" in raw:
                tokens = FIELD_TOKEN.findall(raw)
                if tokens and all(token.strip() in columns for token in tokens):
                    for row in rows:
                        enqueue(FIELD_TOKEN.sub(lambda m: row[columns[m.group(1).strip()]], raw), script)
            else:
                enqueue(raw, script)

    collect(model["css"])
    for template in model["tmpls"]:
        collect(template["qfmt"], expand_fields=True)
        collect(template["afmt"], expand_fields=True)
    for row in rows:
        for value in row:
            if "<" in value or "[" in value or "(" in value or "@" in value:
                collect(value)

    index: dict[str, str] = {}
    with zipfile.ZipFile(source.source) as archive:
        members = Counter(archive.namelist())
        while pending:
            name = pending.popleft()
            stored = by_name[name][0]
            if stored not in source.pending_media and members[stored] != 1:
                raise ValueError(f"원본에서 미디어 파일을 구분할 수 없습니다: {name}")
            payload = _media_bytes(source, stored, archive)
            number = str(len(index))
            output.writestr(number, payload)
            index[number] = name
            # Follow only reachable text dependencies. The selected-name set
            # breaks cycles and the queue keeps binary media out of memory.
            suffix = Path(name).suffix.casefold()
            if suffix in {".css", ".js", ".mjs", ".html", ".htm", ".svg"}:
                text = payload.decode("utf-8-sig", errors="replace")
                collect(f"<script>{text}</script>" if suffix in {".js", ".mjs"} else text)
    _check_source_revision(source)
    return index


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


def rows_for_template(
    rows: list[list[str]],
    width: int,
    template: NoteType,
    field_mapping: dict[str, int] | None,
) -> tuple[list[str], list[list[str]]]:
    """Translate the preview's column positions into the target note type's field order."""
    # Legacy models can list fields in a different order from their ord values.
    fields = sorted(template.fields, key=lambda field: field.order)
    if any(field.order != index for index, field in enumerate(fields)):
        raise ValueError("원본 노트 유형의 필드 순서가 올바르지 않습니다.")
    mapping = _table_field_mapping(field_mapping, width, len(fields))
    mapped_rows = []
    for row in rows:
        mapped = [""] * len(template.fields)
        for source_order, destination_order in mapping.items():
            mapped[destination_order] = row[source_order]
        mapped_rows.append(mapped)
    return [field.name for field in fields], mapped_rows


def select_columns(
    rows: list[list[str]],
    width: int,
    field_count: int,
    selected_columns: list[int] | None,
) -> list[list[str]]:
    if selected_columns is not None:
        if not selected_columns or len(set(selected_columns)) != len(selected_columns):
            raise ValueError("가져올 열을 중복 없이 하나 이상 선택해 주세요.")
        if any(not 0 <= column < width for column in selected_columns):
            raise ValueError("선택한 시트에 없는 열입니다. 열 선택을 다시 확인해 주세요.")
    if field_count != (len(selected_columns) if selected_columns is not None else width):
        raise ValueError("가져올 열 수와 필드 이름 수가 다릅니다. 열 선택을 다시 확인해 주세요.")
    if selected_columns is not None:
        rows = [[row[column] for column in selected_columns] for row in rows]
    return rows


def create_package_from_table(
    fields: list[str],
    rows: list[list[str]],
    *,
    deck_name: str,
    note_type_name: str,
    front_field: int,
    back_field: int,
    template: NoteType | None = None,
    template_package: DeckPackage | None = None,
) -> DeckPackage:
    """Create a small, portable legacy APKG for a reviewed table.

    The legacy collection schema remains importable by current Anki and is
    intentionally used here because it is self-contained and does not need a
    bundled Anki database as a hidden template.
    """
    clean_fields = [validate_field_name(name) for name in fields]
    if not clean_fields:
        raise ValueError("모든 필드에 이름을 입력해 주세요.")
    if len({name.casefold() for name in clean_fields}) != len(clean_fields):
        raise ValueError("같은 이름의 필드는 사용할 수 없습니다.")
    if not 0 <= front_field < len(clean_fields) or not 0 <= back_field < len(clean_fields):
        raise ValueError("카드 앞면과 뒷면에 사용할 필드를 선택해 주세요.")
    deck_name = deck_name.strip() or "새 덱"
    note_type_name = note_type_name.strip() or "기본"

    def cell_html(row: list[str], index: int) -> str:
        # Anki's CSV/TSV importer stores a multi-line cell as <br>, because a
        # bare newline is only whitespace once the reviewer renders the field.
        text = str(row[index]).strip() if index < len(row) else ""
        return re.sub(r"\r\n?|\n", "<br>", text)

    values = [[cell_html(row, index) for index in range(len(clean_fields))] for row in rows]
    values = [row for row in values if any(cell for cell in row)]
    if not values:
        raise ValueError("비어 있지 않은 데이터 행이 하나 이상 필요합니다.")

    now = int(datetime.now().timestamp())
    base_id = int(datetime.now().timestamp() * 1000) * 1000
    model_id, deck_id = base_id + 1, base_id + 2
    answer_fields = [name for index, name in enumerate(clean_fields) if index != front_field] or [
        clean_fields[back_field]
    ]
    answer_markup = "<br>\n".join("{{" + name + "}}" for name in answer_fields)
    templates = (
        [
            {
                "name": item.name,
                "ord": index,
                "qfmt": item.front,
                "afmt": item.back,
                "bqfmt": "",
                "bafmt": "",
                "did": None,
                "bfont": "",
                "bsize": 0,
            }
            for index, item in enumerate(template.templates)
        ]
        if template and template.templates
        else [
            {
                "name": "Card 1",
                "ord": 0,
                "qfmt": "{{" + clean_fields[front_field] + "}}",
                "afmt": "{{FrontSide}}\n\n<hr id=answer>\n\n" + answer_markup,
                "bqfmt": "",
                "bafmt": "",
                "did": None,
                "bfont": "",
                "bsize": 0,
            }
        ]
    )
    item = NoteType(
        str(model_id),
        note_type_name,
        [Field(name, i) for i, name in enumerate(clean_fields)],
        [Template(t["name"], t["qfmt"], t["afmt"]) for t in templates],
        "",
        values,
        is_cloze=bool(template and template.is_cloze),
    )
    if item.is_cloze and len(templates) != 1:
        raise ValueError("빈칸 채우기 유형은 템플릿을 하나만 사용할 수 있습니다.")
    if template and len(template.fields) == len(item.fields):
        source_fields = sorted(template.fields, key=lambda field: field.order)
        for field, source in zip(item.fields, source_fields, strict=True):
            field.config = source.config
        if 0 <= template.sort_field < len(item.fields):
            item.sort_field = template.sort_field
    else:
        item.sort_field = front_field
    for record in templates:
        record["id"] = uuid4().int >> 65
    model = {
        "id": model_id,
        "name": template.name if template else note_type_name,
        "type": int(item.is_cloze),
        "mod": now,
        "usn": -1,
        "sortf": item.sort_field,
        "did": None,
        "tmpls": templates,
        "flds": [_legacy_field(field) for field in item.fields],
        "css": template.css
        if template
        else ".card {\n  font-family: arial;\n  font-size: 20px;\n  line-height: 1.5;\n  text-align: center;\n  color: black;\n  background-color: white;\n}\n",
        "latexPre": "",
        "latexPost": "",
        "latexsvg": False,
        "req": compile_rules(item).requirements(),
    }
    if template and template.original_stock_kind is not None:
        model["originalStockKind"] = template.original_stock_kind
    deck = {
        "id": deck_id,
        "mod": now,
        "name": deck_name,
        "usn": -1,
        "lrnToday": [0, 0],
        "revToday": [0, 0],
        "newToday": [0, 0],
        "timeToday": [0, 0],
        "collapsed": False,
        "browserCollapsed": False,
        "desc": "",
        "dyn": 0,
        "conf": 1,
        "extendNew": 0,
        "extendRev": 0,
    }
    deck_conf = {
        "1": {
            "id": 1,
            "mod": now,
            "name": "Default",
            "usn": -1,
            "maxTaken": 60,
            "autoplay": True,
            "timer": 0,
            "replayq": True,
            "new": {"delays": [1, 10], "ints": [1, 4], "initialFactor": 2500, "perDay": 20},
            "rev": {"ease4": 1.3, "ivlFct": 1, "maxIvl": 36500, "perDay": 200},
            "lapse": {"delays": [10], "leechAction": 1, "leechFails": 8, "minInt": 1, "mult": 0},
        }
    }

    temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-new-deck-", suffix=".apkg", delete=False)
    temporary.close()
    database = Path(temporary.name).with_suffix(".anki2")
    try:
        connection = sqlite3.connect(database)
        try:
            connection.executescript(_LEGACY_SCHEMA)
            connection.execute(
                "INSERT INTO col VALUES (1, ?, ?, ?, 11, 0, -1, 0, ?, ?, ?, ?, '{}')",
                (
                    now,
                    now * 1000,
                    now * 1000,
                    json.dumps({"curModel": model_id, "curDeck": deck_id, "newSpread": 0, "nextPos": len(values) + 1}),
                    json.dumps({str(model_id): model}, ensure_ascii=False),
                    json.dumps({str(deck_id): deck}, ensure_ascii=False),
                    json.dumps(deck_conf, ensure_ascii=False),
                ),
            )
            ids = [base_id + 100 + index * 100 for index in range(len(values))]
            for note_id, row in zip(ids, values, strict=True):
                connection.execute(
                    "INSERT INTO notes VALUES (?, ?, ?, ?, -1, '', ?, ?, ?, 0, '')",
                    (note_id, uuid4().hex[:10], model_id, now, "\x1f".join(row), *_note_metadata(row, item.sort_field)),
                )
            create_table_cards(connection, item, ids, deck_id, now)
            connection.commit()
        finally:
            connection.close()
        with zipfile.ZipFile(temporary.name, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(database, "collection.anki2")
            media = _copy_table_media(archive, template_package, model, values) if template_package else {}
            archive.writestr("media", json.dumps(media, ensure_ascii=False))
        package = read_apkg(temporary.name)
    except Exception:
        Path(temporary.name).unlink(missing_ok=True)
        raise
    finally:
        database.unlink(missing_ok=True)
    package.display_name = f"{deck_name}.apkg"
    return package


def _csv_delimiter(content: str) -> str:
    try:
        return csv.Sniffer().sniff(content[:8192], delimiters=",;\t").delimiter
    except csv.Error:
        return ","


def _trim_table(rows: list[list[str]]) -> list[list[str]]:
    while rows and not any(rows[-1]):
        rows.pop()
    width = max((len(row) for row in rows), default=0)
    return [row + [""] * (width - len(row)) for row in rows]


def _drop_empty_columns(rows: list[list[str]]) -> tuple[list[list[str]], int]:
    """Ignore columns with no value anywhere; users can add them later in Fields."""
    if not rows:
        return rows, 0
    active = [index for index in range(len(rows[0])) if any(row[index].strip() for row in rows)]
    return [[row[index] for index in active] for row in rows], len(rows[0]) - len(active)


def _read_xlsx(source: Path) -> dict[str, list[list[str]]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("Excel(.xlsx) 파일을 읽으려면 openpyxl이 필요합니다.") from exc

    try:
        workbook = load_workbook(source, read_only=True, data_only=True)
    except (OSError, ValueError, KeyError) as exc:
        raise ValueError("읽을 수 없는 Excel(.xlsx) 파일입니다.") from exc

    output: dict[str, list[list[str]]] = {}
    try:
        for sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            rows: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                values = ["" if cell is None else str(cell).strip() for cell in row]
                rows.append(values)
            output[sheet_name] = _trim_table(rows)
    finally:
        workbook.close()
    return output


_LEGACY_SCHEMA = """
CREATE TABLE col (id integer PRIMARY KEY, crt integer NOT NULL, mod integer NOT NULL, scm integer NOT NULL, ver integer NOT NULL, dty integer NOT NULL, usn integer NOT NULL, ls integer NOT NULL, conf text NOT NULL, models text NOT NULL, decks text NOT NULL, dconf text NOT NULL, tags text NOT NULL);
CREATE TABLE notes (id integer PRIMARY KEY, guid text NOT NULL, mid integer NOT NULL, mod integer NOT NULL, usn integer NOT NULL, tags text NOT NULL, flds text NOT NULL, sfld integer NOT NULL, csum integer NOT NULL, flags integer NOT NULL, data text NOT NULL);
CREATE TABLE cards (id integer PRIMARY KEY, nid integer NOT NULL, did integer NOT NULL, ord integer NOT NULL, mod integer NOT NULL, usn integer NOT NULL, type integer NOT NULL, queue integer NOT NULL, due integer NOT NULL, ivl integer NOT NULL, factor integer NOT NULL, reps integer NOT NULL, lapses integer NOT NULL, left integer NOT NULL, odue integer NOT NULL, odid integer NOT NULL, flags integer NOT NULL, data text NOT NULL);
CREATE TABLE revlog (id integer PRIMARY KEY, cid integer NOT NULL, usn integer NOT NULL, ease integer NOT NULL, ivl integer NOT NULL, lastIvl integer NOT NULL, factor integer NOT NULL, time integer NOT NULL, type integer NOT NULL);
CREATE TABLE graves (usn integer NOT NULL, oid integer NOT NULL, type integer NOT NULL);
CREATE INDEX ix_notes_usn ON notes (usn);
CREATE INDEX ix_notes_csum ON notes (csum);
CREATE INDEX ix_cards_nid ON cards (nid);
CREATE INDEX ix_cards_sched ON cards (did, queue, due);
CREATE INDEX ix_cards_usn ON cards (usn);
CREATE INDEX ix_revlog_usn ON revlog (usn);
CREATE INDEX ix_revlog_cid ON revlog (cid);
"""
