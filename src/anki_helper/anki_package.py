from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import os
import re
import sqlite3
import tempfile
import time
import shutil
import unicodedata
from collections import Counter, deque
from contextlib import suppress
from copy import deepcopy
from datetime import datetime
import zipfile
from dataclasses import asdict, dataclass, field as dataclass_field, fields as dataclass_fields, replace
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import quote, unquote
from uuid import uuid4

from .card_generation import cloze_numbers, compile_rules, render_cloze
from .card_sync import CardIndex, card_layout, create_table_cards, incompatible_cards, read_index, sync_cards


FIELD_TOKEN = re.compile(r"{{\s*(?![#^/])([^{}]+?)\s*}}")
CONDITIONAL_SECTION = re.compile(
    r"{{(?P<kind>[#^])\s*(?P<name>[^{}:#]+?)\s*}}(?P<body>.*?){{/\s*(?P=name)\s*}}",
    re.DOTALL,
)
MEDIA_TOKEN = re.compile(
    r"\[sound:[^\]]+\]|<img\b[^>]*>|<(?:audio|video)\b[^>]*>.*?</(?:audio|video)>",
    re.IGNORECASE | re.DOTALL,
)
SOUND_REFERENCE = re.compile(r"\[sound:([^\]]+)\]", re.IGNORECASE)
HTML_MEDIA_ATTRIBUTE = re.compile(
    r"<(?:img|audio|video|source|track|script|iframe|embed|object)\b[^>]*?\s(?:src|poster|data)\s*=\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)
HTML_STYLESHEET_HREF = re.compile(
    r"<link\b[^>]*?\s(?:rel\s*=\s*[\"']?stylesheet[\"']?[^>]*?\s)?href\s*=\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)
HTML_SRCSET = re.compile(r"\ssrcset\s*=\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^\s>]+))", re.IGNORECASE)
CSS_URL_REFERENCE = re.compile(r"url\(\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^)\s]+))\s*\)", re.IGNORECASE)
CSS_IMPORT_REFERENCE = re.compile(r"@import\s+(?:[\"'](?P<quoted>.*?)[\"']|url\(\s*[\"']?(?P<bare>[^)\s\"']+)[\"']?\s*\))", re.IGNORECASE)
SCRIPT_CONTENT = re.compile(r"<script\b[^>]*>(?P<body>.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
SCRIPT_STRING = re.compile(r"(?P<quote>[\"'])(?P<value>(?:\\.|(?!\1).)*)(?P=quote)", re.DOTALL)
MEDIA_FILE_EXTENSIONS = {
    ".aac", ".aif", ".aiff", ".apng", ".avif", ".avi", ".bmp", ".css", ".eot", ".flac",
    ".gif", ".ico", ".jpeg", ".jpg", ".js", ".m4a", ".m4v", ".mov", ".mp3", ".mp4", ".oga",
    ".ogg", ".ogv", ".opus", ".otf", ".png", ".svg", ".ttf", ".wav", ".webm", ".webp", ".wma",
    ".woff", ".woff2",
}
WINDOWS_RESERVED_FILENAMES = {
    "CON", "PRN", "AUX", "NUL", *(f"COM{index}" for index in range(1, 10)), *(f"LPT{index}" for index in range(1, 10)),
}
WINDOWS_ILLEGAL_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_MEDIA_FILENAME_BYTES = 180


@dataclass(slots=True)
class Field:
    name: str
    order: int
    # Store the original identity across renames, moves, clones and name reuse.
    source_name: str | None = dataclass_field(default=None, repr=False, compare=False)
    config: dict | bytes | None = dataclass_field(default=None, repr=False, compare=False)

    def public(self) -> dict[str, str | int]:
        data: dict[str, str | int] = {"name": self.name, "order": self.order}
        if self.protected:
            data["protected"] = True
        return data

    @property
    def protected(self) -> bool:
        if isinstance(self.config, dict):
            return bool(self.config.get("preventDeletion"))
        numbers: dict[int, int] = {}
        if self.config:
            _protobuf_parts(self.config, numbers)
        return bool(numbers.get(11))


@dataclass(slots=True)
class Template:
    name: str
    front: str
    back: str


@dataclass(slots=True)
class NoteType:
    id: str
    name: str
    fields: list[Field]
    templates: list[Template]
    css: str
    notes: list[list[str]]
    source_id: str | None = None
    is_cloze: bool = False
    sort_field: int = 0
    deck_overrides: dict[int, int] = dataclass_field(default_factory=dict)
    # Unsaved copies have no note or card IDs. Keep only their home deck by row.
    copy_decks: dict[int, int] = dataclass_field(default_factory=dict)
    original_stock_kind: int | None = None


@dataclass(slots=True)
class DeckPackage:
    source: Path
    note_types: list[NoteType]
    media: dict[str, str]
    archive_entries: set[str]
    database_name: str
    note_ids: dict[str, list[int | None]]
    removed_note_type_ids: list[str] = dataclass_field(default_factory=list)
    display_name: str | None = None
    pending_media: dict[str, Path] = dataclass_field(default_factory=dict)
    removed_media: set[str] = dataclass_field(default_factory=set)
    # Anki's {{Tags}} and {{Deck}} come from the notes/cards tables rather than
    # from a note type, so the preview keeps them beside the parsed note types.
    note_tags: dict[str, list[str]] = dataclass_field(default_factory=dict)
    deck_name: str | None = None
    source_revision: tuple[int, int, int] | None = None
    owns_temporary_source: bool = False
    card_index: CardIndex = dataclass_field(default_factory=CardIndex)
    card_recoveries: dict[int, tuple[Path, tuple[int, int, int]]] = dataclass_field(default_factory=dict)
    recovery_path: Path | None = None
    confirmation_nonce: str = dataclass_field(default_factory=lambda: uuid4().hex, repr=False)
    media_sizes: dict[str, int] = dataclass_field(default_factory=dict, repr=False, compare=False)
    media_order: list[tuple[str, str]] = dataclass_field(default_factory=list, repr=False, compare=False)
    media_payloads: dict[str, bytes] = dataclass_field(default_factory=dict, repr=False, compare=False)
    media_etags: dict[str, str] = dataclass_field(default_factory=dict, repr=False, compare=False)


class ApkgReadError(RuntimeError):
    pass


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


@dataclass(slots=True, frozen=True)
class MediaReference:
    filename: str
    location: str
    source: Literal["field", "template", "css", "script"]
    card: str | None = None
    side: Literal["front", "back"] | None = None


def _file_revision(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def read_apkg(path: str | Path) -> DeckPackage:
    """Read the parts of an Anki package needed to edit and export a note type."""
    source = Path(path)
    if source.suffix.lower() != ".apkg":
        raise ApkgReadError("APKG 파일만 열 수 있습니다.")

    try:
        revision = _file_revision(source)
        archive = zipfile.ZipFile(source)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ApkgReadError("손상되었거나 읽을 수 없는 APKG 파일입니다.") from exc

    with archive:
        entries = {entry.filename for entry in archive.infolist()}
        db_name = _find_collection(entries)
        if not db_name:
            raise ApkgReadError("Anki 컬렉션 데이터베이스를 찾지 못했습니다.")
        sizes = {item.filename: item.file_size for item in archive.infolist() if item.filename.isdigit()}
        media = _read_media_map(archive, entries, sizes=sizes)
        database_bytes = archive.read(db_name)
        if db_name.endswith(".anki21b"):
            database_bytes = _decompress_anki21b(database_bytes)

    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".anki2", delete=False) as temp:
            temp.write(database_bytes)
            temp_name = temp.name
        package = _read_legacy_collection(source, Path(temp_name), media, entries, db_name)
        db = sqlite3.connect(temp_name)
        try:
            package.card_index = read_index(db, package)
        finally:
            db.close()
        package.source_revision = revision
        package.media_sizes = sizes
        return package
    except sqlite3.DatabaseError as exc:
        raise ApkgReadError(
            "이 APKG의 컬렉션 형식을 읽지 못했습니다. Anki에서 '내보내기 → 구형 호환' 형식으로 다시 내보낸 뒤 열어 주세요."
        ) from exc
    finally:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)


def _find_collection(entries: set[str]) -> str | None:
    # collection.anki2 remains the most portable reader target when both forms exist.
    # Modern APKG exports contain the full collection as a Zstandard-compressed
    # collection.anki21b, plus a small legacy compatibility database.
    for name in ("collection.anki21b", "collection.anki21", "collection.anki2"):
        if name in entries:
            return name
    return None


def _decompress_anki21b(data: bytes) -> bytes:
    try:
        import zstandard
    except ImportError as exc:
        raise ApkgReadError("최신 Anki 덱을 열려면 zstandard 패키지가 필요합니다.") from exc
    try:
        # APKG uses a streaming Zstandard frame without a declared final size.
        with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data)) as reader:
            return reader.read()
    except zstandard.ZstdError as exc:
        raise ApkgReadError("최신 Anki 컬렉션 압축을 해제하지 못했습니다.") from exc


def decode_media_payload(data: bytes) -> bytes:
    """Return a usable media payload from classic and modern Anki packages.

    Recent Anki exports can store each numbered media entry as a Zstandard
    frame, not only ``collection.anki21b`` and the media index.
    """
    return _decompress_anki21b(data) if data.startswith(b"\x28\xb5\x2f\xfd") else data


def _check_media_keys(keys) -> None:
    # A media deletion must never target the collection or other ZIP metadata.
    if any(not re.fullmatch(r"0|[1-9][0-9]*", key) for key in keys):
        raise ValueError("미디어 인덱스에 잘못된 파일 번호가 있습니다.")


def _read_media_map(
    archive: zipfile.ZipFile, entries: set[str], *, sizes: dict[str, int] | None = None,
    records: dict[str, bytes] | None = None,
) -> dict[str, str]:
    if "media" not in entries:
        if any(name.isdigit() for name in entries):
            raise ApkgReadError("미디어 파일은 있지만 미디어 인덱스가 없습니다.")
        return {}
    try:
        content = archive.read("media")
        compressed = content.startswith(b"\x28\xb5\x2f\xfd")
        if compressed:
            content = _decompress_anki21b(content)
        try:
            raw = json.loads(content.decode("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("미디어 인덱스가 예상한 형식이 아닙니다.")
            if any(not isinstance(name, str) or not name for name in raw.values()):
                raise ValueError("미디어 파일 이름이 올바르지 않습니다.")
            _check_media_keys(raw)
            output = raw
        except (UnicodeDecodeError, json.JSONDecodeError):
            if not compressed or "collection.anki21b" not in entries:
                raise ValueError("기존 APKG의 미디어 인덱스는 JSON 객체여야 합니다.")
            # collection.anki21b stores media metadata as protobuf. APKG media
            # payload entries retain the metadata message's zero-based order.
            output = {}
            parts = _protobuf_parts(content)
            if content and not parts.get(1):
                raise ValueError("미디어 항목을 찾지 못했습니다.")
            for index, entry in enumerate(parts.get(1, [])):
                numbers: dict[int, int] = {}
                fields = _protobuf_parts(entry, numbers)
                names = fields.get(1, [])
                if len(names) != 1 or not names[0]:
                    raise ValueError("미디어 파일 이름이 없습니다.")
                output[str(index)] = names[0].decode("utf-8")
                # The ZIP size includes Anki's inner zstd frame. The index
                # records the original file size, including zero-length files.
                if sizes is not None and str(index) in sizes and 2 in numbers:
                    sizes[str(index)] = numbers[2]
                hashes = fields.get(3, [])
                if records is not None and len(hashes) == 1 and len(hashes[0]) == 20 and 2 in numbers:
                    records[str(index)] = entry
        if not output and any(name.isdigit() for name in entries):
            raise ValueError("미디어 파일은 있지만 미디어 인덱스가 비어 있습니다.")
        return output
    except (OSError, AttributeError, ValueError) as exc:
        # A silently empty media map used to look identical to "no media in
        # this deck": every media feature (list/health/preview) would just
        # show zero files, and saving would overwrite the real media index
        # with an empty one while the actual bytes sat orphaned in the zip.
        # Fail loudly instead so a corrupted APKG never looks like a clean one.
        raise ApkgReadError(
            "미디어 인덱스를 읽지 못했습니다. 이 APKG의 media 파일이 손상되었을 수 있습니다."
        ) from exc


def _read_note_rows(connection: sqlite3.Connection) -> list[tuple[int, int, str, str]]:
    """Read notes with their tags, tolerating collections without that column."""
    try:
        rows = connection.execute("SELECT id, mid, flds, tags FROM notes ORDER BY id").fetchall()
    except sqlite3.OperationalError:
        rows = [(*row, "") for row in connection.execute("SELECT id, mid, flds FROM notes ORDER BY id")]
    return [(int(note_id), int(type_id), str(fields), str(tags or "")) for note_id, type_id, fields, tags in rows]


def _read_legacy_collection(
    source: Path, database_path: Path, media: dict[str, str], entries: set[str], database_name: str
) -> DeckPackage:
    connection = sqlite3.connect(database_path)
    connection.create_collation("unicase", lambda left, right: (left.casefold() > right.casefold()) - (left.casefold() < right.casefold()))
    try:
        models_json = connection.execute("SELECT models FROM col").fetchone()
        if not models_json:
            raise ApkgReadError("노트 타입 정보를 찾지 못했습니다.")
        if not models_json[0]:
            return _read_normalized_collection(source, connection, media, entries, database_name)
        models: dict[str, Any] = json.loads(models_json[0])
        rows = _read_note_rows(connection)
        deck_name = _read_legacy_deck_name(connection)
    finally:
        connection.close()

    notes_by_model: dict[str, list[list[str]]] = {}
    note_ids: dict[str, list[int]] = {}
    note_tags: dict[str, list[str]] = {}
    for note_id, model_id, fields, tags in rows:
        notes_by_model.setdefault(str(model_id), []).append(str(fields).split("\x1f"))
        note_ids.setdefault(str(model_id), []).append(int(note_id))
        note_tags.setdefault(str(model_id), []).append(str(tags or "").strip())

    note_types: list[NoteType] = []
    for model_id, model in models.items():
        fields = sorted(
            (Field(item["name"], int(item["ord"]), item["name"], item) for item in model.get("flds", [])),
            key=lambda field: field.order,
        )
        records = sorted(model.get("tmpls", []), key=lambda t: int(t.get("ord") or 0))
        templates = [
            Template(name=item["name"], front=item.get("qfmt", ""), back=item.get("afmt", ""))
            for item in records
        ]
        note_types.append(
            NoteType(
                id=str(model_id),
                name=model.get("name", "이름 없는 노트 타입"),
                fields=fields,
                templates=templates,
                css=model.get("css", ""),
                notes=notes_by_model.get(str(model_id), []),
                is_cloze=model.get("type", 0) == 1,
                sort_field=int(model.get("sortf") or 0),
                original_stock_kind=model.get("originalStockKind"),
                deck_overrides={i: int(t["did"]) for i, t in enumerate(records) if t.get("did")},
            )
        )
    return DeckPackage(source=source, note_types=note_types, media=media, archive_entries=entries, database_name=database_name, note_ids=note_ids, note_tags=note_tags, deck_name=deck_name)


def _read_normalized_collection(
    source: Path, connection: sqlite3.Connection, media: dict[str, str], entries: set[str], database_name: str
) -> DeckPackage:
    """Read Anki's normalized schema used inside collection.anki21b."""
    note_type_rows = connection.execute("SELECT id, name, config FROM notetypes ORDER BY id").fetchall()
    fields_by_type: dict[int, list[Field]] = {}
    for type_id, order, name, config in connection.execute("SELECT ntid, ord, name, config FROM fields ORDER BY ntid, ord"):
        fields_by_type.setdefault(type_id, []).append(Field(name, order, name, config))

    templates_by_type: dict[int, list[Template]] = {}
    overrides: dict[int, dict[int, int]] = {}
    for type_id, _order, name, config in connection.execute("SELECT ntid, ord, name, config FROM templates ORDER BY ntid, ord"):
        numbers: dict[int, int] = {}
        parts = _protobuf_parts(config, numbers)
        if numbers.get(5):
            overrides.setdefault(type_id, {})[_order] = numbers[5]
        templates_by_type.setdefault(type_id, []).append(
            Template(
                name=name,
                front=_decode_protobuf_text(parts, 1),
                back=_decode_protobuf_text(parts, 2),
            )
        )

    notes_by_type: dict[int, list[list[str]]] = {}
    note_ids: dict[str, list[int]] = {}
    note_tags: dict[str, list[str]] = {}
    for note_id, type_id, fields, tags in _read_note_rows(connection):
        notes_by_type.setdefault(type_id, []).append(str(fields).split("\x1f"))
        note_ids.setdefault(str(type_id), []).append(int(note_id))
        note_tags.setdefault(str(type_id), []).append(str(tags or "").strip())

    note_types: list[NoteType] = []
    for type_id, name, config in note_type_rows:
        numbers = {}
        parts = _protobuf_parts(config, numbers)
        note_types.append(
            NoteType(
                id=str(type_id),
                name=name,
                fields=fields_by_type.get(type_id, []),
                templates=templates_by_type.get(type_id, []),
                css=_decode_protobuf_text(parts, 3),
                notes=notes_by_type.get(type_id, []),
                is_cloze=numbers.get(1, 0) == 1,
                sort_field=numbers.get(2, 0),
                original_stock_kind=numbers.get(9),
                deck_overrides=overrides.get(type_id, {}),
            )
        )
    return DeckPackage(source=source, note_types=note_types, media=media, archive_entries=entries, database_name=database_name, note_ids=note_ids, note_tags=note_tags, deck_name=_read_normalized_deck_name(connection))


def _dominant_deck_name(names: dict[int, str], counts: list[tuple[int, int]]) -> str | None:
    """Return the deck holding the most cards, which {{Deck}} previews use.

    A package can span sub-decks, and Anki resolves {{Deck}} per card.  The
    Helper has no scheduling state to pick a card from, so the deck that owns
    most of the package is the closest honest stand-in.
    """
    ranked = sorted(((count, deck_id) for deck_id, count in counts if deck_id in names), reverse=True)
    if ranked:
        return names[ranked[0][1]]
    return next(iter(sorted(names.items())), (0, None))[1]


def _read_legacy_deck_name(connection: sqlite3.Connection) -> str | None:
    try:
        row = connection.execute("SELECT decks FROM col").fetchone()
        decks: dict[str, Any] = json.loads(row[0]) if row and row[0] else {}
        names = {int(deck_id): str(deck.get("name", "")) for deck_id, deck in decks.items() if deck.get("name")}
        counts = connection.execute("SELECT did, count(*) FROM cards GROUP BY did").fetchall()
    except (sqlite3.DatabaseError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return _dominant_deck_name(names, [(int(deck_id), int(count)) for deck_id, count in counts])


def _read_normalized_deck_name(connection: sqlite3.Connection) -> str | None:
    try:
        # The normalized schema separates deck components with 0x1f, not "::".
        names = {
            int(deck_id): str(name).replace("\x1f", "::")
            for deck_id, name in connection.execute("SELECT id, name FROM decks")
            if name
        }
        counts = connection.execute("SELECT did, count(*) FROM cards GROUP BY did").fetchall()
    except (sqlite3.DatabaseError, TypeError, ValueError):
        return None
    return _dominant_deck_name(names, [(int(deck_id), int(count)) for deck_id, count in counts])


def _protobuf_parts(blob: bytes, numbers: dict[int, int] | None = None) -> dict[int, list[bytes]]:
    """Read primitive protobuf fields without tying the inspector to Anki internals."""
    values: dict[int, list[bytes]] = {}
    index = 0
    while index < len(blob):
        key, index = _read_varint(blob, index)
        field, wire_type = key >> 3, key & 7
        if not 1 <= field < 2**29:
            raise ValueError("Invalid protobuf field number")
        if wire_type == 0:
            number, index = _read_varint(blob, index)
            if numbers is not None:
                numbers[field] = number
        elif wire_type == 1:
            index += 8
        elif wire_type == 2:
            length, index = _read_varint(blob, index)
            values.setdefault(field, []).append(blob[index:index + length])
            index += length
        elif wire_type == 5:
            index += 4
        else:
            raise ValueError("Unsupported protobuf wire type")
        if index > len(blob):
            raise ValueError("Truncated protobuf field")
    return values


def _read_varint(data: bytes, index: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while index < len(data):
        byte = data[index]
        index += 1
        if shift == 63 and byte > 1:
            raise ValueError("Protobuf varint exceeds 64 bits")
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, index
        shift += 7
    raise ValueError("Incomplete protobuf varint")


def _decode_protobuf_text(parts: dict[int, list[bytes]], field: int) -> str:
    value = parts.get(field, [b""])[0]
    return value.decode("utf-8", errors="replace")


def _encode_varint(value: int) -> bytes:
    output = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        output.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(output)


def _protobuf_bytes_field(field_number: int, value: bytes) -> bytes:
    return _encode_varint((field_number << 3) | 2) + _encode_varint(len(value)) + value


def _encode_modern_media_index(entries: list[tuple[str, bytes]]) -> bytes:
    """Encode Anki's modern media index (name, size, SHA-1 per entry)."""
    output = bytearray()
    for name, payload in entries:
        encoded_name = name.encode("utf-8")
        entry = bytearray(_protobuf_bytes_field(1, encoded_name))
        entry.extend(_encode_varint(2 << 3))
        entry.extend(_encode_varint(len(payload)))
        entry.extend(_protobuf_bytes_field(3, hashlib.sha1(payload).digest()))
        output.extend(_protobuf_bytes_field(1, bytes(entry)))
    return bytes(output)


def _write_modern_media(
    package: DeckPackage, source: zipfile.ZipFile, output: zipfile.ZipFile, records: dict[str, bytes],
) -> None:
    """Reindex one member at a time. Unchanged Anki media already has a SHA-1 and zstd frame."""
    unindexed = {key for key in package.archive_entries if key.isdigit()} - package.media.keys() - package.removed_media
    if unindexed:
        raise ValueError("인덱스에 없는 미디어가 있어 파일 손실을 막기 위해 저장을 중단했습니다.")
    index = bytearray()
    for position, stored in enumerate(sorted(package.media, key=int)):
        name = package.media[stored]
        staged = package.pending_media.get(stored)
        if staged is None and stored not in package.archive_entries:
            raise ValueError(f"원본 미디어 파일을 찾을 수 없습니다: {name}")
        payload = staged.read_bytes() if staged else source.read(stored)
        # A staged replacement must never inherit the old checksum. For a
        # legacy index or incomplete metadata, rebuild from the actual bytes.
        if staged is None and stored in records and payload.startswith(b"\x28\xb5\x2f\xfd"):
            record = _replace_protobuf_text(records[stored], 1, name)
            index.extend(_protobuf_bytes_field(1, record))
        else:
            decoded = payload if staged else decode_media_payload(payload)
            index.extend(_encode_modern_media_index([(name, decoded)]))
            payload = _compress_anki21b(decoded)
        output.writestr(str(position), payload, compress_type=zipfile.ZIP_STORED)
    output.writestr("media", _compress_anki21b(bytes(index)), compress_type=zipfile.ZIP_STORED)


def _replace_protobuf_text(blob: bytes, field_number: int, text: str) -> bytes:
    return _replace_protobuf_bytes(blob, field_number, [text.encode("utf-8")])


def _replace_protobuf_bytes(blob: bytes, field_number: int, values: list[bytes]) -> bytes:
    """Replace all occurrences of a length-delimited field, preserving unknown data."""
    replacement = b"".join(_protobuf_bytes_field(field_number, value) for value in values)
    return _replace_protobuf_field(blob, field_number, 2, replacement)


def _replace_protobuf_field(blob: bytes, field_number: int, wire: int, replacement: bytes) -> bytes:
    _protobuf_parts(blob)  # Never write a partially decoded, malformed message.
    output = bytearray()
    index = 0
    replaced = False
    while index < len(blob):
        start = index
        key, index = _read_varint(blob, index)
        field, wire_type = key >> 3, key & 7
        if wire_type == 0:
            _, index = _read_varint(blob, index)
        elif wire_type == 1:
            index += 8
        elif wire_type == 2:
            length, payload_start = _read_varint(blob, index)
            index = payload_start + length
        elif wire_type == 5:
            index += 4
        else:
            raise ValueError("지원하지 않는 protobuf 형식입니다.")
        if field == field_number and wire_type == wire:
            if not replaced:
                output.extend(replacement)
                replaced = True
        else:
            output.extend(blob[start:index])
    if not replaced:
        output.extend(replacement)
    return bytes(output)


def _with_card_requirements(config: bytes, note_type: NoteType) -> bytes:
    """Notetype.Config.reqs contains repeated CardRequirement protobufs."""
    kinds = {"none": 0, "any": 1, "all": 2}
    messages = []
    for ordinal, kind, fields in compile_rules(note_type).requirements():
        message = b"\x08" + _encode_varint(ordinal) + b"\x10" + _encode_varint(kinds[kind])
        if fields:
            message += _protobuf_bytes_field(3, b"".join(_encode_varint(i) for i in fields))
        messages.append(message)
    return _replace_protobuf_bytes(config, 8, messages)


def _compress_anki21b(data: bytes) -> bytes:
    try:
        import zstandard
    except ImportError as exc:
        raise ApkgReadError("최신 Anki 덱을 저장하려면 zstandard 패키지가 필요합니다.") from exc
    return zstandard.ZstdCompressor(level=3).compress(data)


def _backup_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    backup_dir = base / "Anki Helper" / "Backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _backup_source(source: Path) -> Path:
    backup_dir = _backup_dir()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = _backup_prefix(source)
    backup = backup_dir / f"{prefix}{stamp}{source.suffix}"
    counter = 1
    while backup.exists():
        backup = backup_dir / f"{prefix}{stamp}-{counter}{source.suffix}"
        counter += 1
    shutil.copy2(source, backup)
    _prune_old_backups(backup_dir, source)
    return backup


MAX_BACKUPS_PER_SOURCE = 20


def _backup_prefix(source: Path) -> str:
    identity = os.path.normcase(str(source.resolve())).encode("utf-8")
    return f"{source.stem}_{hashlib.sha256(identity).hexdigest()[:24]}_"


def _prune_old_backups(backup_dir: Path, source: Path, *, keep: int = MAX_BACKUPS_PER_SOURCE) -> None:
    """Keep only the most recent backups for one source deck.

    Every save adds a timestamped backup with no other cleanup, so a deck
    edited often would otherwise fill the user's disk one copy at a time.
    ``shutil.copy2`` preserves the *source* file's modified time on each
    backup, so mtime can't tell them apart -- only the timestamp encoded in
    each backup's own filename can, hence the bespoke sort key below.
    """
    # Old backups have no source identity. Preserve them because assigning
    # them to a path from the basename alone could delete another deck's data.
    pattern = re.compile(
        re.escape(_backup_prefix(source))
        + r"(?P<stamp>\d{8}-\d{6})(?:-(?P<counter>\d+))?"
        + re.escape(source.suffix)
    )

    def backup_key(item: Path) -> tuple[str, int] | None:
        match = pattern.fullmatch(item.name)
        return (match.group("stamp"), int(match.group("counter") or 0)) if match else None

    dated = [
        (key, item)
        for item in backup_dir.iterdir()
        if item.is_file() and (key := backup_key(item)) is not None
    ]
    dated.sort(key=lambda pair: pair[0], reverse=True)
    for _key, stale in dated[keep:]:
        stale.unlink(missing_ok=True)


_NOTE_HTML = re.compile(
    r"<!--.*?-->|<(script|style)\b[^>]*>.*?</\1\s*>|<[^>]*>", re.IGNORECASE | re.DOTALL,
)
_NOTE_MEDIA = re.compile(
    r"""<(?:img|audio|video|source|object)\b[^>]*?\s(?:src|data)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
    re.IGNORECASE,
)
_NOTE_ENTITY = re.compile(r"&(?:(#x[0-9a-fA-F]+|#[0-9]+|[A-Za-z0-9]+);)?")


def _note_text(value: str) -> str:
    def strip_tag(match: re.Match) -> str:
        media = _NOTE_MEDIA.match(match[0])
        return f" {next(v for v in media.groups() if v is not None)} " if media else ""

    def decode(match: re.Match) -> str:
        key = match[1] or ""
        if key.startswith("#x"):
            code = int(key[2:], 16)
        elif key.startswith("#"):
            code = int(key[1:])
        else:
            code = html.entities.name2codepoint[key]
        if 0xD800 <= code <= 0xDFFF:
            raise ValueError("invalid Unicode scalar")
        return chr(code)

    text = _NOTE_HTML.sub(strip_tag, unicodedata.normalize("NFC", value))
    if "&" in text:
        # Anki falls back to the entire literal string on an unknown entity.
        try:
            return _NOTE_ENTITY.sub(decode, text).replace("\xa0", " ")
        except (KeyError, ValueError, OverflowError):
            pass
    return text


def _note_metadata(values: list[str], sort_field: int) -> tuple[str, int]:
    # Anki hashes the first field even if the browser sorts by another one.
    first = _note_text(values[0]) if values else ""
    sort_text = _note_text(values[sort_field]) if 0 < sort_field < len(values) else first
    return sort_text, int.from_bytes(hashlib.sha1(first.encode()).digest()[:4], "big")


def split_field_content(value: str) -> tuple[str, str]:
    """Separate plain text from Anki media markers in one field cell.

    Media tokens (`[sound:…]`, `<img …>`) are returned exactly as stored so
    playback filenames stay intact after move/split operations.
    """
    raw = value or ""
    media_parts = [match.group(0) for match in MEDIA_TOKEN.finditer(raw)]
    text = MEDIA_TOKEN.sub(" ", raw)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    media = " ".join(media_parts).strip()
    return text, media


def field_content_kind(value: str) -> Literal["empty", "text", "media", "mixed"]:
    text, media = split_field_content(value)
    if text and media:
        return "mixed"
    if media:
        return "media"
    if text:
        return "text"
    return "empty"


def _join_field_parts(text: str, media: str) -> str:
    """Rebuild a cell as text then media tags, without altering tag contents."""
    parts = [part for part in (text.strip(), media.strip()) if part]
    return " ".join(parts).strip()


def move_field_piece(source: str, destination: str, mode: Literal["text", "media", "all"]) -> tuple[str, str]:
    """Move text, media markers, or the whole cell from source into destination."""
    if mode == "all":
        moved = (source or "").strip()
        if not moved:
            return source or "", destination or ""
        if (destination or "").strip():
            return "", f"{destination.strip()} {moved}".strip()
        return "", moved

    source_text, source_media = split_field_content(source)
    dest_text, dest_media = split_field_content(destination)

    if mode == "text":
        if not source_text:
            return source or "", destination or ""
        dest_text = f"{dest_text} {source_text}".strip() if dest_text else source_text
        source_text = ""
    else:
        if not source_media:
            return source or "", destination or ""
        # Keep each [sound:…] / <img> token verbatim; only separate tokens with spaces.
        dest_media = f"{dest_media} {source_media}".strip() if dest_media else source_media
        source_media = ""

    return _join_field_parts(source_text, source_media), _join_field_parts(dest_text, dest_media)


def reorder_field(note_type: NoteType, field_order: int, new_order: int) -> None:
    """Move a field to a new index and keep note values aligned with field order."""
    count = len(note_type.fields)
    if not 0 <= field_order < count:
        raise ValueError("필드를 찾지 못했습니다.")
    if not 0 <= new_order < count:
        raise ValueError("올바른 필드 위치가 아닙니다.")
    if field_order == new_order:
        return

    sort_field = note_type.fields[note_type.sort_field] if 0 <= note_type.sort_field < count else note_type.fields[0]
    field = note_type.fields.pop(field_order)
    note_type.fields.insert(new_order, field)
    for index, item in enumerate(note_type.fields):
        item.order = index
    note_type.sort_field = sort_field.order

    for values in note_type.notes:
        while len(values) < count:
            values.append("")
        value = values.pop(field_order)
        values.insert(new_order, value)


def move_note_field_contents(
    note_type: NoteType,
    source_order: int,
    destination_order: int,
    mode: Literal["text", "media", "all"],
) -> int:
    """Move matching content across every note. Returns how many notes changed."""
    if source_order == destination_order:
        raise ValueError("같은 필드로 이동할 수 없습니다.")
    if not 0 <= source_order < len(note_type.fields):
        raise ValueError("출발 필드를 찾지 못했습니다.")
    if not 0 <= destination_order < len(note_type.fields):
        raise ValueError("도착 필드를 찾지 못했습니다.")

    changed = 0
    for values in note_type.notes:
        while len(values) < len(note_type.fields):
            values.append("")
        before_source = values[source_order]
        before_destination = values[destination_order]
        values[source_order], values[destination_order] = move_field_piece(
            before_source, before_destination, mode
        )
        if values[source_order] != before_source or values[destination_order] != before_destination:
            changed += 1
    return changed


def remap_note_rows(
    source: NoteType,
    destination: NoteType,
    rows: list[list[str]],
    mapping: dict[int, int] | None = None,
) -> list[list[str]]:
    """Map note rows onto another note type.

    ``mapping`` is ``{source_order: destination_order}``. When omitted, fields
    are matched by name and then by shared order.
    """
    if mapping is None:
        mapping = {}
        source_by_name = {field.name: field.order for field in source.fields}
        used_dest: set[int] = set()
        for field in destination.fields:
            if field.name in source_by_name:
                mapping[source_by_name[field.name]] = field.order
                used_dest.add(field.order)
        if len(source.fields) == len(destination.fields):
            for field in source.fields:
                if field.order not in mapping and field.order not in used_dest:
                    mapping[field.order] = field.order

    remapped: list[list[str]] = []
    for row in rows:
        next_row = [""] * len(destination.fields)
        for source_order, destination_order in mapping.items():
            if not 0 <= destination_order < len(destination.fields):
                continue
            next_row[destination_order] = row[source_order] if source_order < len(row) else ""
        remapped.append(next_row)
    return remapped


class CardRemovalRequired(ValueError):
    def __init__(self, detail: dict[str, Any]) -> None:
        super().__init__("기존 카드와 학습 기록이 제거됩니다. 복구본을 만든 뒤 진행할지 확인해 주세요.")
        self.detail = detail


def _confirm_reduction(
    package: DeckPackage, item: NoteType, count: int, operation: tuple, confirmation_token: str | None,
) -> list[int]:
    """Bind confirmation to the current workspace, exact operation and affected cards."""
    if not count:
        raise ValueError("카드 템플릿이 하나 이상 필요합니다.")
    cards = incompatible_cards(package, item, count)
    if not cards:
        return []
    signature = hashlib.sha256()
    for value in (package.confirmation_nonce, item.id, operation, item.fields, item.templates, cards):
        signature.update(repr(value).encode())
    for row in item.notes:
        signature.update(repr(row).encode())
    token = signature.hexdigest()
    if confirmation_token != token:
        names = [
            item.templates[ord_].name if ord_ < len(item.templates) else f"카드 {ord_ + 1}"
            for ord_ in sorted({c.ordinal for c in cards})
        ]
        raise CardRemovalRequired({
            "code": "card_removal", "token": token, "cards": len(cards),
            "reviewed_cards": sum(c.reviewed for c in cards), "reviews": sum(c.reviews for c in cards),
            "templates": names,
        })

    return [card.id for card in cards]


def _save_card_recovery(package: DeckPackage, card_ids: list[int]) -> None:
    if not card_ids:
        return
    # The previous APKG on disk may not include current edits, or may be an
    # ephemeral workbook. Save a verified pre-change snapshot outside rotation.
    try:
        path = _backup_dir() / f"before-card-change-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:12]}.apkg"
        saved, _ = write_apkg_snapshot(package, path)
    except (OSError, ValueError, ApkgReadError, sqlite3.DatabaseError, zipfile.BadZipFile) as exc:
        raise ValueError(f"카드 제거 전 복구본을 만들 수 없어 작업을 중단했습니다. {exc}") from exc
    assert saved.source_revision is not None
    package.card_recoveries.update({cid: (path, saved.source_revision) for cid in card_ids})
    package.recovery_path = path
    package.confirmation_nonce = uuid4().hex


def move_notes_between_types(
    package: DeckPackage,
    source: NoteType,
    destination: NoteType,
    mapping: dict[int, int] | None = None,
    *,
    confirmation_token: str | None = None,
) -> int:
    """Move notes without ever transferring a real note ID to an unsaved copy."""
    if source.id == destination.id:
        raise ValueError("같은 노트 유형으로는 이동할 수 없습니다.")
    moved = len(source.notes)
    if moved == 0:
        return 0
    if mapping is not None and (
        len(set(mapping.values())) != len(mapping)
        or any(not 0 <= a < len(source.fields) or not 0 <= b < len(destination.fields) for a, b in mapping.items())
    ):
        raise ValueError("필드 연결이 중복되었거나 존재하지 않는 필드입니다.")
    rows = remap_note_rows(source, destination, source.notes, mapping)
    if not destination.is_cloze:
        removed = _confirm_reduction(
            package, source, len(destination.templates),
            ("move", destination.id, destination.fields, destination.templates, mapping), confirmation_token,
        )
        _save_card_recovery(package, removed)
    destination_ids = package.note_ids.setdefault(destination.id, [])
    destination_ids.extend([None] * (len(destination.notes) - len(destination_ids)))
    destination_ids.extend(package.note_ids.pop(source.id, []))
    tags = package.note_tags.setdefault(destination.id, [])
    del tags[len(destination.notes):]
    tags.extend([""] * (len(destination.notes) - len(tags)))
    tags.extend(package.note_tags.pop(source.id, []))
    offset = len(destination.notes)
    destination.copy_decks.update({offset + pos: did for pos, did in source.copy_decks.items()})
    source.copy_decks.clear()
    destination.notes.extend(rows)
    source.notes = []
    package.note_ids[source.id] = []
    return moved


def save_as_note_type(package: DeckPackage, source: NoteType, name: str, *, move_cards: bool = True) -> NoteType:
    """Create a new note type from the current one, moving cards by default."""
    copied = replace(
        source, id=str(uuid4()), name=name, fields=deepcopy(source.fields),
        templates=deepcopy(source.templates), deck_overrides=source.deck_overrides.copy(),
        copy_decks=source.copy_decks.copy(),
    )
    # An intermediate clone may only have a workspace UUID, not a database row.
    copied.source_id = source.source_id or source.id
    package.note_tags[copied.id] = list(package.note_tags.get(source.id, []))
    if move_cards:
        package.note_tags.pop(source.id, None)
        source.notes = []
        source.copy_decks.clear()
        package.note_ids[copied.id] = package.note_ids.pop(source.id, [])
        package.note_ids[source.id] = []
    else:
        copied.notes = deepcopy(source.notes)
        for pos, nid in enumerate(package.note_ids.get(source.id, [])):
            if nid is not None and (cards := package.card_index.by_note.get(nid)):
                copied.copy_decks[pos] = min(cards, key=lambda c: c.ordinal).home
        package.note_ids[copied.id] = []
    package.note_types.append(copied)
    return copied


def remove_note_type(package: DeckPackage, note_type_id: str) -> None:
    """Remove an empty note type from the working package."""
    index = next((i for i, item in enumerate(package.note_types) if item.id == note_type_id), None)
    if index is None:
        raise ValueError("노트 유형을 찾지 못했습니다.")
    if len(package.note_types) <= 1:
        raise ValueError("노트 유형은 하나 이상 남겨야 합니다.")
    note_type = package.note_types[index]
    if note_type.notes:
        raise ValueError("카드가 있는 노트 유형은 제거할 수 없습니다. 먼저 카드를 옮기세요.")
    if package.note_ids.get(note_type_id):
        raise ValueError("카드가 있는 노트 유형은 제거할 수 없습니다. 먼저 카드를 옮기세요.")
    del package.note_types[index]
    package.note_ids.pop(note_type_id, None)
    package.note_tags.pop(note_type_id, None)
    package.removed_note_type_ids.append(note_type_id)


def _purge_removed_note_types_legacy(connection: sqlite3.Connection, package: DeckPackage, models: dict[str, Any]) -> None:
    for removed_id in package.removed_note_type_ids:
        models.pop(removed_id, None)
        if not str(removed_id).isdigit():
            continue
        mid = int(removed_id)
        _require_empty_type(connection, mid)
    package.removed_note_type_ids.clear()


def _purge_removed_note_types_normalized(connection: sqlite3.Connection, package: DeckPackage) -> None:
    for removed_id in package.removed_note_type_ids:
        if not str(removed_id).isdigit():
            continue
        type_id = int(removed_id)
        _require_empty_type(connection, type_id)
        connection.execute("DELETE FROM templates WHERE ntid=?", (type_id,))
        connection.execute("DELETE FROM fields WHERE ntid=?", (type_id,))
        connection.execute("DELETE FROM notetypes WHERE id=?", (type_id,))
    package.removed_note_type_ids.clear()


def _require_empty_type(connection: sqlite3.Connection, type_id: int) -> None:
    if connection.execute("SELECT 1 FROM notes WHERE mid=? LIMIT 1", (type_id,)).fetchone():
        raise ValueError("제거할 노트 유형에 노트가 남아 있어 저장을 중단했습니다.")


def _alloc_note_id(connection: sqlite3.Connection) -> int:
    note_id = int(connection.execute("SELECT COALESCE(MAX(id), 0) FROM notes").fetchone()[0]) + 1
    while connection.execute("SELECT 1 FROM notes WHERE id=?", (note_id,)).fetchone():
        note_id += 1
    return note_id


def _legacy_template_record(template: Template, index: int, base: dict[str, Any] | None) -> dict[str, Any]:
    record = dict(base or {"bqfmt": "", "bafmt": "", "did": None, "bfont": "", "bsize": 0})
    record["name"] = template.name
    record["ord"] = index
    record["qfmt"] = template.front
    record["afmt"] = template.back
    return record


class _SaveClock:
    """Anki compares whole seconds. Wait at most once per snapshot for a tie."""

    def __init__(self, connection: sqlite3.Connection):
        self.start = self.stamp = int(datetime.now().timestamp())
        connection.create_function("updated_at", 1, self.updated_at)

    def updated_at(self, previous: int) -> int:
        if self.stamp == self.start == previous:
            # Never keep incrementing a future timestamp across rapid saves.
            time.sleep(max(0, min(1, self.start + 1 - time.time())))
            self.stamp += 1
        return self.stamp


def _sync_note_rows(connection: sqlite3.Connection, package: DeckPackage, note_type: NoteType, type_id: int) -> None:
    key = str(type_id)
    note_ids = list(package.note_ids.get(key, []))
    tags = package.note_tags.get(key, [])
    mod = int(datetime.now().timestamp())
    if len(note_ids) > len(note_type.notes):
        raise ValueError("노트와 식별자의 개수가 맞지 않아 저장을 중단했습니다.")

    # Unsaved copies can be interleaved with existing notes after a move.
    note_ids.extend([None] * (len(note_type.notes) - len(note_ids)))
    for index, (nid, values) in enumerate(zip(note_ids, note_type.notes, strict=True)):
        if nid is not None:
            original = package.card_index.rows.get(nid)
            if original and original[0] == key and original[1] == tuple(values):
                continue
            connection.execute(
                "UPDATE notes SET flds=?, mid=?, mod=updated_at(mod), usn=-1, sfld=?, csum=? WHERE id=?",
                ("\x1f".join(values), type_id, *_note_metadata(values, note_type.sort_field), nid),
            )
            continue
        nid = _alloc_note_id(connection)
        tag_text = tags[index].strip() if index < len(tags) else ""
        connection.execute(
            "INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld, csum, flags, data) "
            "VALUES (?, ?, ?, ?, -1, ?, ?, ?, ?, 0, '')",
            (nid, uuid4().hex[:10], type_id, mod, f" {tag_text} " if tag_text else "",
             "\x1f".join(values), *_note_metadata(values, note_type.sort_field)),
        )
        note_ids[index] = nid
    package.note_ids[key] = note_ids


def _field_mapping(previous: list[str], fields: list[Field]) -> dict[str, str | None]:
    current = {field.source_name: field.name for field in fields if field.source_name is not None}
    return {name: current.get(name) for name in previous if current.get(name) != name}


def _legacy_field(field: Field) -> dict:
    """Preserve raw field options and convert normalized settings for new table decks."""
    if isinstance(field.config, dict):
        return {**field.config, "name": field.name, "ord": field.order}
    options = {"font": "Arial", "size": 20, "rtl": False, "sticky": False}
    if isinstance(field.config, bytes):
        numbers: dict[int, int] = {}
        parts = _protobuf_parts(field.config, numbers)
        options.update(
            font=_decode_protobuf_text(parts, 3) or "Arial", size=numbers.get(4, 20),
            description=_decode_protobuf_text(parts, 5),
        )
        for key, number in (("sticky", 1), ("rtl", 2), ("plainText", 6), ("collapsed", 7),
                            ("excludeFromSearch", 8), ("preventDeletion", 11)):
            options[key] = bool(numbers.get(number))
        if 9 in numbers:
            # Anki's signed int64 IDs are encoded as unsigned protobuf varints.
            options["id"] = numbers[9] if numbers[9] < 2**63 else numbers[9] - 2**64
        if 10 in numbers:
            options["tag"] = numbers[10]
    options.setdefault("id", uuid4().int >> 65)
    return {**options, "name": field.name, "ord": field.order}


def _write_legacy_changes(connection: sqlite3.Connection, package: DeckPackage) -> None:
    models = json.loads(connection.execute("SELECT models FROM col").fetchone()[0])
    clock = _SaveClock(connection)
    changed = bool(package.removed_note_type_ids)
    for item in package.note_types:
        if item.id in models or not item.source_id or item.source_id not in models:
            continue
        new_id = str(max([int(k) for k in models if k.isdigit()] + [int(datetime.now().timestamp() * 1000)]) + 1)
        models[new_id] = {**deepcopy(models[item.source_id]), "id": int(new_id)}
        package.note_ids[new_id] = package.note_ids.pop(item.id, [])
        package.note_tags[new_id] = package.note_tags.pop(item.id, [])
        item.id = new_id
    for item in package.note_types:
        model = models.get(item.id)
        if model is None:
            raise ValueError(f"저장할 노트 유형의 원본을 찾을 수 없습니다: {item.name}")
        fields = [_legacy_field(f) for f in item.fields]
        mapping = _field_mapping([f["name"] for f in model.get("flds", [])], item.fields)
        originals = sorted(model.get("tmpls", []), key=lambda t: int(t.get("ord") or 0))
        templates = []
        for i, template in enumerate(item.templates):
            base = originals[i] if i < len(originals) else None
            record = _legacy_template_record(template, i, base)
            if base is None:
                record["id"] = uuid4().int >> 65
            for key in ("bqfmt", "bafmt"):
                if record.get(key):
                    record[key] = rewrite_template_fields(record[key], mapping)
            if record != base and "mod" in record:
                record.update(mod=clock.updated_at(int(record["mod"])), usn=-1)
            templates.append(record)
        updates = {}
        if fields != sorted(model.get("flds", []), key=lambda f: f["ord"]):
            updates["flds"] = fields
        if templates != originals:
            updates["tmpls"] = templates
        if item.name != model.get("name"):
            updates["name"] = item.name
        if item.css != model.get("css", ""):
            updates["css"] = item.css
        if item.sort_field != model.get("sortf", 0):
            updates["sortf"] = item.sort_field
        if package.card_index.layouts.get(item.id) != card_layout(item):
            updates["req"] = compile_rules(item).requirements()
        if updates:
            model.update(updates, mod=clock.updated_at(int(model.get("mod") or 0)), usn=-1)
            changed = True
        _sync_note_rows(connection, package, item, int(item.id))
    _purge_removed_note_types_legacy(connection, package, models)
    if changed:
        connection.execute("UPDATE col SET models=?, mod=?, usn=-1", (json.dumps(models, ensure_ascii=False), clock.stamp * 1000))


def _write_normalized_changes(connection: sqlite3.Connection, package: DeckPackage) -> None:
    clock = _SaveClock(connection)
    now = clock.start
    # Materialize every clone before changing its source. Keep field/template IDs
    # and opaque configuration until we know which records actually changed.
    for item in package.note_types:
        if item.id.isdigit() or not item.source_id or not item.source_id.isdigit():
            continue
        source = int(item.source_id)
        new_id = max(connection.execute("SELECT COALESCE(MAX(id), 0) FROM notetypes").fetchone()[0] + 1,
                     int(datetime.now().timestamp() * 1000))
        if not connection.execute(
            "INSERT INTO notetypes (id,name,mtime_secs,usn,config) SELECT ?,?,?,-1,config FROM notetypes WHERE id=?",
            (new_id, item.name, now, source),
        ).rowcount:
            raise ValueError(f"복제할 노트 유형의 원본을 찾을 수 없습니다: {item.name}")
        connection.execute("INSERT INTO fields (ntid,ord,name,config) SELECT ?,ord,name,config FROM fields WHERE ntid=?",
                           (new_id, source))
        connection.execute(
            "INSERT INTO templates (ntid,ord,name,mtime_secs,usn,config) "
            "SELECT ?,ord,name,?,-1,config FROM templates WHERE ntid=?", (new_id, now, source),
        )
        package.note_ids[str(new_id)] = package.note_ids.pop(item.id, [])
        package.note_tags[str(new_id)] = package.note_tags.pop(item.id, [])
        item.id = str(new_id)
    for item in package.note_types:
        if not item.id.isdigit():
            raise ValueError(f"저장할 노트 유형의 원본을 찾을 수 없습니다: {item.name}")
        type_id = int(item.id)
        original = connection.execute("SELECT name,mtime_secs,config FROM notetypes WHERE id=?", (type_id,)).fetchone()
        if original is None:
            raise ValueError(f"저장할 노트 유형을 찾을 수 없습니다: {item.name}")
        fields = connection.execute("SELECT ord,name,config FROM fields WHERE ntid=? ORDER BY ord", (type_id,)).fetchall()
        mapping = _field_mapping([name for _, name, _ in fields], item.fields)
        updated = [
            (f.order, f.name, f.config if isinstance(f.config, bytes) else
             _protobuf_bytes_field(3, b"Arial") + b"\x20\x14\x48" + _encode_varint(uuid4().int >> 65))
            for f in item.fields
        ]
        changed = original[0] != item.name or fields != updated
        if fields != updated:
            connection.execute("DELETE FROM fields WHERE ntid=?", (type_id,))
            connection.executemany("INSERT INTO fields (ntid,ord,name,config) VALUES (?,?,?,?)",
                                   ((type_id, *row) for row in updated))
        templates = connection.execute(
            "SELECT name,mtime_secs,config FROM templates WHERE ntid=? ORDER BY ord", (type_id,),
        ).fetchall()
        for i, template in enumerate(item.templates):
            existing = templates[i] if i < len(templates) else None
            blob = existing[2] if existing else b"\x40" + _encode_varint(uuid4().int >> 65)
            parts = _protobuf_parts(blob)
            for number, text in ((1, template.front), (2, template.back), (3, None), (4, None)):
                old_text = _decode_protobuf_text(parts, number)
                if text is None:
                    text = rewrite_template_fields(old_text, mapping)
                if text != old_text:
                    blob = _replace_protobuf_text(blob, number, text)
            if existing and (existing[0], existing[2]) == (template.name, blob):
                continue
            changed = True
            if existing:
                connection.execute(
                    "UPDATE templates SET name=?,config=?,mtime_secs=?,usn=-1 WHERE ntid=? AND ord=?",
                    (template.name, blob, clock.updated_at(existing[1]), type_id, i),
                )
            else:
                connection.execute(
                    "INSERT INTO templates (ntid,ord,name,mtime_secs,usn,config) VALUES (?,?,?,?,-1,?)",
                    (type_id, i, template.name, now, blob),
                )
        if len(templates) > len(item.templates):
            connection.execute("DELETE FROM templates WHERE ntid=? AND ord>=?", (type_id, len(item.templates)))
            changed = True
        config = original[2]
        numbers: dict[int, int] = {}
        if _decode_protobuf_text(_protobuf_parts(config, numbers), 3) != item.css:
            config = _replace_protobuf_text(config, 3, item.css)
        if numbers.get(2, 0) != item.sort_field:
            config = _replace_protobuf_field(config, 2, 0, b"\x10" + _encode_varint(item.sort_field))
        if package.card_index.layouts.get(item.id) != card_layout(item):
            config = _with_card_requirements(config, item)
        if changed or config != original[2]:
            connection.execute("UPDATE notetypes SET name=?,config=?,mtime_secs=?,usn=-1 WHERE id=?",
                               (item.name, config, clock.updated_at(original[1]), type_id))
        _sync_note_rows(connection, package, item, type_id)
    _purge_removed_note_types_normalized(connection, package)


def _check_source_revision(package: DeckPackage) -> None:
    if package.source_revision is not None and _file_revision(package.source) != package.source_revision:
        raise ValueError("작업 중 원본 APKG가 외부에서 변경되었습니다. 덮어쓰지 않고 저장을 중단했습니다.")


def _verify_snapshot(expected: DeckPackage, saved: DeckPackage) -> None:
    by_id = {item.id: item for item in saved.note_types}
    if set(by_id) != {item.id for item in expected.note_types}:
        raise ValueError("저장 결과의 노트 유형이 작업본과 다릅니다.")
    # The reader orders rows by ID. The working copy instead appends moved rows.
    for item in expected.note_types:
        actual = by_id[item.id]
        if (item.name, item.fields, item.sort_field, item.templates, item.css) != (
            actual.name, actual.fields, actual.sort_field, actual.templates, actual.css
        ):
            raise ValueError(f"저장 결과의 필드 또는 디자인이 작업본과 다릅니다: {item.name}")
        ids = expected.note_ids.get(item.id, [])
        rows = dict(zip(ids, item.notes))
        actual_ids = saved.note_ids.get(item.id, [])
        if len(rows) != len(item.notes) or len(actual_ids) != len(rows) or any(
            rows.get(nid) != values for nid, values in zip(actual_ids, by_id[item.id].notes)
        ):
            raise ValueError(f"저장 결과의 노트 ID 또는 내용이 작업본과 다릅니다: {item.name}")
    if set(saved.note_ids) - set(by_id):
        raise ValueError("유형을 찾을 수 없는 노트가 있어 저장을 중단했습니다.")
    if expected.card_index.by_note != saved.card_index.by_note:
        raise ValueError("저장 결과의 카드 ID, 학습 일정 또는 복습 기록 수가 예상과 달라 저장을 중단했습니다.")
    saved.note_types = [by_id[item.id] for item in expected.note_types]


def write_apkg_snapshot(package: DeckPackage, target: Path, *, backup: bool = False) -> tuple[DeckPackage, Path | None]:
    """Write and verify a complete snapshot without consuming the active workspace."""
    _check_source_revision(package)
    if package.card_recoveries:
        protected = {path for path, _ in package.card_recoveries.values()}
        if target.resolve() in {path.resolve() for path in protected}:
            raise ValueError("카드 제거 전 복구본을 덮어쓸 수 없습니다. 다른 저장 위치를 선택해 주세요.")
    _check_media_keys(package.media.keys() | package.pending_media.keys() | package.removed_media)
    # Only IDs and pending removals are changed by the database writers. Staged
    # media paths belong to the original session even when a snapshot fails.
    package = replace(
        package, note_types=[replace(item) for item in package.note_types],
        note_ids=package.note_ids.copy(), note_tags=package.note_tags.copy(),
        removed_note_type_ids=package.removed_note_type_ids.copy(),
    )
    database_path: Path | None = None
    temp_output: Path | None = None
    try:
        with zipfile.ZipFile(package.source) as source_archive:
            database = source_archive.read(package.database_name)
            if package.database_name.endswith(".anki21b"):
                database = _decompress_anki21b(database)
            with tempfile.NamedTemporaryFile(suffix=".anki2", delete=False) as temporary:
                temporary.write(database)
                database_path = Path(temporary.name)
            try:
                connection = sqlite3.connect(database_path)
                try:
                    connection.create_collation("unicase", lambda left, right: (left.casefold() > right.casefold()) - (left.casefold() < right.casefold()))
                    normalized = bool(connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='notetypes'").fetchone())
                    (_write_normalized_changes if normalized else _write_legacy_changes)(connection, package)
                    sync_cards(connection, package)
                    connection.commit()
                finally:
                    connection.close()
                updated_database = database_path.read_bytes()
                if package.database_name.endswith(".anki21b"):
                    updated_database = _compress_anki21b(updated_database)
                with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".anki-helper-", suffix=".apkg", delete=False) as output_file:
                    temp_output = Path(output_file.name)
                modern_media = package.database_name.endswith(".anki21b")
                records: dict[str, bytes] = {}
                if modern_media:
                    original_names = _read_media_map(source_archive, package.archive_entries, records=records)
                    rebuild = bool(
                        package.pending_media or package.removed_media or package.media != original_names
                        or not records or len(records) != len(original_names)
                    )
                    media_payload = None if rebuild else source_archive.read("media")
                else:
                    rebuild = False
                    media_payload = json.dumps(package.media, ensure_ascii=False).encode("utf-8")
                    if "media" in package.archive_entries and source_archive.read("media").startswith(b"\x28\xb5\x2f\xfd"):
                        media_payload = _compress_anki21b(media_payload)
                with zipfile.ZipFile(temp_output, "w", zipfile.ZIP_DEFLATED) as output:
                    for item in source_archive.infolist():
                        if item.filename in package.removed_media:
                            continue
                        if rebuild and (item.filename == "media" or item.filename.isdigit()):
                            continue
                        payload = updated_database if item.filename == package.database_name else media_payload if item.filename == "media" else source_archive.read(item.filename)
                        output.writestr(item, payload)
                    if rebuild:
                        _write_modern_media(package, source_archive, output, records)
                    else:
                        if "media" not in package.archive_entries:
                            output.writestr("media", media_payload)
                        for stored_name, staged_path in package.pending_media.items():
                            output.write(staged_path, stored_name)
            finally:
                if database_path:
                    database_path.unlink(missing_ok=True)
        if temp_output is None:
            raise ApkgReadError("APKG 저장 임시 파일을 만들지 못했습니다.")
        saved = read_apkg(temp_output)
        _verify_snapshot(package, saved)
        _check_source_revision(package)
        backup_path = _backup_source(package.source) if backup else None
        _check_source_revision(package)
        temp_output.replace(target)
        saved.source = target
        saved.source_revision = _file_revision(target)
        return saved, backup_path
    except Exception:
        if temp_output:
            temp_output.unlink(missing_ok=True)
        raise


def save_apkg(package: DeckPackage, destination: str | Path | None = None, *, backup: bool = True) -> tuple[Path, Path | None]:
    """Only an in-place commit takes ownership of staged files."""
    target = Path(destination) if destination else package.source
    saved, backup_path = write_apkg_snapshot(package, target, backup=backup)
    if target.resolve() == package.source.resolve():
        staged_paths = list(package.pending_media.values())
        saved.owns_temporary_source = package.owns_temporary_source
        saved.display_name = package.display_name
        for attr in dataclass_fields(DeckPackage):
            setattr(package, attr.name, getattr(saved, attr.name))
        for staged_path in staged_paths:
            staged_path.unlink(missing_ok=True)
    return target, backup_path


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


_TABLE_SCRIPT_TOKEN = re.compile(
    r"""(?P<quote>["'`])(?P<value>(?:\\.|(?!\1).)*)(?P=quote)|//[^\r\n]*""", re.DOTALL
)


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
        for attr in re.finditer(r"""\s(?:src|poster)\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", video[0], re.IGNORECASE):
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


def validate_field_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("필드 이름을 입력해 주세요.")
    if name == "FrontSide" or name[0] in "#^/" or any(c in name for c in ":{}"):
        raise ValueError("필드 이름에는 FrontSide 또는 :, {, }를 쓸 수 없고 #, ^, /로 시작할 수 없습니다.")
    return name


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
    answer_fields = [name for index, name in enumerate(clean_fields) if index != front_field] or [clean_fields[back_field]]
    answer_markup = "<br>\n".join("{{" + name + "}}" for name in answer_fields)
    templates = (
        [{"name": item.name, "ord": index, "qfmt": item.front, "afmt": item.back, "bqfmt": "", "bafmt": "", "did": None, "bfont": "", "bsize": 0} for index, item in enumerate(template.templates)]
        if template and template.templates
        else [{"name": "Card 1", "ord": 0, "qfmt": "{{" + clean_fields[front_field] + "}}", "afmt": "{{FrontSide}}\n\n<hr id=answer>\n\n" + answer_markup, "bqfmt": "", "bafmt": "", "did": None, "bfont": "", "bsize": 0}]
    )
    item = NoteType(
        str(model_id), note_type_name, [Field(name, i) for i, name in enumerate(clean_fields)],
        [Template(t["name"], t["qfmt"], t["afmt"]) for t in templates], "", values,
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
        "css": template.css if template else ".card {\n  font-family: arial;\n  font-size: 20px;\n  line-height: 1.5;\n  text-align: center;\n  color: black;\n  background-color: white;\n}\n",
        "latexPre": "", "latexPost": "", "latexsvg": False,
        "req": compile_rules(item).requirements(),
    }
    if template and template.original_stock_kind is not None:
        model["originalStockKind"] = template.original_stock_kind
    deck = {"id": deck_id, "mod": now, "name": deck_name, "usn": -1, "lrnToday": [0, 0], "revToday": [0, 0], "newToday": [0, 0], "timeToday": [0, 0], "collapsed": False, "browserCollapsed": False, "desc": "", "dyn": 0, "conf": 1, "extendNew": 0, "extendRev": 0}
    deck_conf = {"1": {"id": 1, "mod": now, "name": "Default", "usn": -1, "maxTaken": 60, "autoplay": True, "timer": 0, "replayq": True, "new": {"delays": [1, 10], "ints": [1, 4], "initialFactor": 2500, "perDay": 20}, "rev": {"ease4": 1.3, "ivlFct": 1, "maxIvl": 36500, "perDay": 200}, "lapse": {"delays": [10], "leechAction": 1, "leechFails": 8, "minInt": 1, "mult": 0}}}

    temporary = tempfile.NamedTemporaryFile(prefix="anki-helper-new-deck-", suffix=".apkg", delete=False)
    temporary.close()
    database = Path(temporary.name).with_suffix(".anki2")
    try:
        connection = sqlite3.connect(database)
        try:
            connection.executescript(_LEGACY_SCHEMA)
            connection.execute(
                "INSERT INTO col VALUES (1, ?, ?, ?, 11, 0, -1, 0, ?, ?, ?, ?, '{}')",
                (now, now * 1000, now * 1000, json.dumps({"curModel": model_id, "curDeck": deck_id, "newSpread": 0, "nextPos": len(values) + 1}), json.dumps({str(model_id): model}, ensure_ascii=False), json.dumps({str(deck_id): deck}, ensure_ascii=False), json.dumps(deck_conf, ensure_ascii=False)),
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


def cloze_ordinals(template: Template, fields: list[Field], values: list[str]) -> list[int]:
    """Find preview choices for ordinary templates that use the cloze filter."""
    names: set[str] = set()
    for token in FIELD_TOKEN.findall(f"{template.front}\n{template.back}"):
        parts = [part.strip() for part in str(token).split(":")]
        if any(part.split(maxsplit=1)[0].casefold() == "cloze" for part in parts[:-1] if part):
            names.add(parts[-1])
    return cloze_numbers([values[f.order] for f in fields if f.name in names and 0 <= f.order < len(values)])


def render_template(
    template: str,
    fields: list[Field],
    values: list[str],
    front_html: str = "",
    *,
    is_answer: bool = False,
    special_values: dict[str, str] | None = None,
    cloze_ordinal: int = 1,
) -> str:
    """Render common Anki field syntax closely enough for a faithful preview.

    Unknown filters deliberately fall back to the underlying field instead of
    hiding it, so client-specific template features stay visible in the Helper.
    """
    field_values = {
        field.name: values[field.order] if field.order < len(values) else ""
        for field in fields
    }
    special_values = special_values or {}

    def plain_text(value: str) -> str:
        # Anki's `text:` filter strips tags and decodes entities; it does not
        # turn <br> back into a line break.
        return html.escape(html.unescape(re.sub(r"<[^>]+>", "", value)))

    def furigana(value: str, mode: str) -> str:
        def replace_ruby(match: re.Match[str]) -> str:
            base, reading = match.group("base"), match.group("reading")
            if mode == "kana":
                return reading
            if mode == "kanji":
                return base
            return f"<ruby>{base}<rt>{reading}</rt></ruby>"

        return re.sub(r"(?P<base>[^\s<>\[]+)\[(?P<reading>[^\]]+)]", replace_ruby, value)

    def apply_filter(filter_name: str, value: str) -> str:
        name = filter_name.strip().split(maxsplit=1)[0].casefold()
        if name == "text":
            return plain_text(value)
        if name == "cloze":
            return render_cloze(value, cloze_ordinal, is_answer=is_answer)
        if name in {"furigana", "kana", "kanji"}:
            return furigana(value, name)
        if name == "hint":
            return (
                f'<details class="hint"><summary>힌트 보기</summary>{value}</details>'
                if value.strip()
                else ""
            )
        if name == "type":
            return (
                f'<code id="typeans">{plain_text(value)}</code>'
                if is_answer
                else '<input id="typeans" type="text" autocomplete="off" aria-label="정답 입력">'
            )
        if name == "tts":
            # Anki turns {{tts}} into a replay control. The preview keeps that
            # control's place in the layout; the API marks it as unplayable.
            spoken = html.escape(re.sub(r"<[^>]+>", "", value).strip(), quote=True)
            return f'<span class="tts" data-tts="{spoken}"></span>'
        return value

    def replace(match: re.Match[str]) -> str:
        token = match.group(1).strip()
        parts = [part.strip() for part in token.split(":")]
        name, filters = parts[-1], parts[:-1]
        if name == "FrontSide":
            # Anki does not autoplay question audio copied into the answer by
            # {{FrontSide}}, but its replay control remains clickable.
            return re.sub(
                r'(<span class="sound"\s+)(data-sound=)',
                r'\1data-anki-autoplay="false" \2',
                front_html,
            )
        value = field_values.get(name, special_values.get(name, ""))
        for filter_name in reversed(filters):
            value = apply_filter(filter_name, value)
        # Anki inserts stored field HTML verbatim; a bare newline stays
        # whitespace exactly as the reviewer renders it.
        return value

    def replace_conditional(match: re.Match[str]) -> str:
        name = match.group("name").strip()
        has_value = bool(field_values.get(name, special_values.get(name, "")).strip())
        return match.group("body") if has_value == (match.group("kind") == "#") else ""

    # Anki processes sections before ordinary field replacement.  Treating an
    # opening {{#Field}} tag as {{Field}} duplicates the contents in previews.
    result = template
    while CONDITIONAL_SECTION.search(result):
        result = CONDITIONAL_SECTION.sub(replace_conditional, result)
    result = FIELD_TOKEN.sub(replace, result)
    result = result.replace("{{FrontSide}}", front_html)
    return _strip_anki_controls(result)


def _strip_anki_controls(markup: str) -> str:
    markup = re.sub(r"{{[\^#][^}]+}}", "", markup)
    markup = re.sub(r"{{/[^}]+}}", "", markup)

    def replace_sound(match: re.Match[str]) -> str:
        # Keep the source filename in a quoted attribute so the API can resolve
        # it safely even when an Anki filename contains apostrophes or ampersands.
        filename = match.group(1)
        escaped = html.escape(filename, quote=True)
        return f'<span class="sound" data-sound="{escaped}">🔊 {html.escape(filename)}</span>'

    markup = re.sub(r"\[sound:([^\]]+)\]", replace_sound, markup, flags=re.IGNORECASE)
    return markup


def export_tsv(note_type: NoteType, destination: str | Path) -> Path:
    target = Path(destination)
    with target.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow([field.name for field in note_type.fields])
        writer.writerows(note_type.notes)
    return target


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


ANKIDESIGN_FORMAT = "anki-helper/ankidesign-v1"
_SPECIAL_TEMPLATE_FIELDS = frozenset({"FrontSide", "Tags", "Type", "Deck", "Subdeck", "Card", "CardFlag"})
_TEMPLATE_FIELD = re.compile(r"\{\{\s*([#^/])?\s*([^{}]+?)\s*\}\}")


@dataclass(slots=True)
class AnkiDesign:
    templates: list[Template]
    css: str
    media: dict[str, bytes]


_LEGACY_FIELD = re.compile(r"<%\s*([#^/]?)\s*([^%]+?)\s*%>")


def _field_pattern(markup: str) -> re.Pattern:
    return _LEGACY_FIELD if markup.lstrip().startswith("{{=<% %>=}}") else _TEMPLATE_FIELD


def _field_reference(match: re.Match[str]) -> str:
    return match[2].partition("::")[0].rsplit(":", 1)[-1].strip()


def template_field_names(*markups: str) -> list[str]:
    """Field names written in card templates, ignoring Anki's built-in fields."""
    names = dict.fromkeys(
        _field_reference(match) for markup in markups for match in _field_pattern(markup).finditer(markup)
    )
    return [name for name in names if name and name not in _SPECIAL_TEMPLATE_FIELDS]


def rewrite_template_fields(markup: str, mapping: dict[str, str | None]) -> str:
    """Change only the field suffix, preserving filters, delimiters and spacing."""
    if not mapping:
        return markup

    def replace(match: re.Match[str]) -> str:
        field = _field_reference(match)
        if not field or field not in mapping:
            return match[0]
        renamed = mapping[field]
        if renamed is None:
            return ""
        body = match[2].partition("::")[0]
        start = match.start(2) - match.start() + body.rindex(field)
        return match[0][:start] + renamed + match[0][start + len(field):]

    return _field_pattern(markup).sub(replace, markup)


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


def design_media_lists(package: DeckPackage, note_type: NoteType) -> tuple[list[str], list[str]]:
    """Split code-referenced filenames into those present in the package and those missing."""
    included: list[str] = []
    missing: list[str] = []
    for filename in note_type_design_media(note_type):
        if filename != Path(filename).name or filename in {".", ".."} or _available_stored_media(package, filename) is None:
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
        "templates": [{"name": template.name, "front": template.front, "back": template.back} for template in note_type.templates],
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
            if not isinstance(item, dict) or not isinstance(item.get("front"), str) or not isinstance(item.get("back"), str):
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
    package: DeckPackage, note_type: NoteType, design: AnkiDesign, mapping: dict[str, str],
    *, overwrite_media: bool, confirmation_token: str | None = None,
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
            package, note_type, len(templates),
            ("design", templates, css, assets, overwrite_media), confirmation_token,
        )
    staged = replace(
        package, media=package.media.copy(), pending_media=package.pending_media.copy(),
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
            package.media_sizes = {item.filename: item.file_size for item in archive.infolist() if item.filename.isdigit()}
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
    used_casefolded = {item.casefold() for item in used}
    if name.casefold() not in used_casefolded:
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    counter = 2
    while f"{stem}-{counter}{suffix}".casefold() in used_casefolded:
        counter += 1
    return f"{stem}-{counter}{suffix}"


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
    numeric_names = [int(name) for name in package.media.keys() | package.archive_entries if name.isdigit()]
    return str(max(numeric_names, default=-1) + 1)


def _design_reference_names(package: DeckPackage) -> set[str]:
    """Return filenames already referenced by note type CSS and templates.

    Only styling and templates are scanned: fonts and other design assets are
    never field media, and skipping notes keeps media import cheap on decks
    with tens of thousands of rows.
    """
    names: set[str] = set()
    for note_type in package.note_types:
        markups = [note_type.css]
        for template in note_type.templates:
            markups.extend((template.front, template.back))
        for markup in markups:
            for raw, _dynamic in _markup_media_values(markup):
                filename = media_reference_filename(raw)
                if filename:
                    names.add(filename)
    return names


def import_media(package: DeckPackage, paths: list[str | Path], *, template_asset: bool = False) -> list[dict[str, Any]]:
    """Stage local files so the next APKG save embeds them as Anki media."""
    staged: list[tuple[str, str, Path]] = []
    used_names = set(package.media.values())
    design_references = _design_reference_names(package)
    next_stored_name = int(_next_media_stored_name(package))
    try:
        for raw_path in paths:
            source = Path(raw_path)
            if not source.is_file():
                raise ValueError(f"미디어 파일을 찾을 수 없습니다: {source.name or source}")
            name = _safe_media_name(source.name)
            # Anki's font install guide names template fonts `_arial.ttf` so
            # `Check Media` keeps them and exports include them. An existing
            # CSS `url()` must keep resolving, so a name the design already
            # references is left exactly as it is.
            if template_asset or (_media_type(name) == "font" and name not in design_references):
                name = "_" + name.lstrip("_")
            name = _unique_media_name(name, used_names)
            used_names.add(name)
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


def _rewrite_media_ref_value(value: str, old_name: str, new_name: str) -> str:
    """Rewrite a single media URL/filename token when it points at old_name."""
    if media_reference_filename(value) != old_name:
        return value
    bare = html.unescape(value).strip()
    path_part = bare.split("?", 1)[0].split("#", 1)[0]
    suffix = bare[len(path_part) :]
    if unquote(path_part) != path_part or "%" in path_part:
        return quote(new_name, safe="") + suffix
    return new_name + suffix


def _rewrite_media_name_in_markup(markup: str, old_name: str, new_name: str) -> str:
    """Replace media references to old_name inside field/template/CSS markup."""
    if not markup or old_name == new_name:
        return markup

    def sound_replacer(match: re.Match[str]) -> str:
        return f"[sound:{_rewrite_media_ref_value(match.group(1), old_name, new_name)}]"

    text = SOUND_REFERENCE.sub(sound_replacer, markup)

    def attr_replacer(match: re.Match[str]) -> str:
        full = match.group(0)
        quoted = match.groupdict().get("quoted")
        bare = match.groupdict().get("bare")
        if quoted is not None:
            rewritten = _rewrite_media_ref_value(quoted, old_name, new_name)
            return full if rewritten == quoted else full.replace(quoted, rewritten, 1)
        if bare is not None:
            rewritten = _rewrite_media_ref_value(bare, old_name, new_name)
            return full if rewritten == bare else full.replace(bare, rewritten, 1)
        return full

    for pattern in (HTML_MEDIA_ATTRIBUTE, HTML_STYLESHEET_HREF, CSS_URL_REFERENCE, CSS_IMPORT_REFERENCE):
        text = pattern.sub(attr_replacer, text)

    def srcset_replacer(match: re.Match[str]) -> str:
        full = match.group(0)
        value = match.group("quoted") if match.group("quoted") is not None else match.group("bare")
        if value is None:
            return full
        parts: list[str] = []
        changed = False
        for candidate in value.split(","):
            piece = candidate.strip()
            if not piece:
                continue
            tokens = piece.split()
            url = tokens[0]
            rewritten = _rewrite_media_ref_value(url, old_name, new_name)
            changed = changed or rewritten != url
            rest = " ".join(tokens[1:])
            parts.append(f"{rewritten} {rest}".strip() if rest else rewritten)
        if not changed:
            return full
        return full.replace(value, ", ".join(parts), 1)

    text = HTML_SRCSET.sub(srcset_replacer, text)

    def script_replacer(match: re.Match[str]) -> str:
        body = match.group("body")

        def string_replacer(string_match: re.Match[str]) -> str:
            quote_char = string_match.group("quote")
            value = string_match.group("value")
            rewritten = _rewrite_media_ref_value(value, old_name, new_name)
            if rewritten == value:
                return string_match.group(0)
            return f"{quote_char}{rewritten}{quote_char}"

        new_body = SCRIPT_STRING.sub(string_replacer, body)
        return match.group(0) if new_body == body else match.group(0).replace(body, new_body, 1)

    return SCRIPT_CONTENT.sub(script_replacer, text)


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


def media_reference_filename(value: str) -> str | None:
    """Normalize an Anki template/field media URL to its stored filename.

    Anki stores the original filename in its media map but URL-encodes spaces
    and special characters in HTML. External URLs and dynamic field references
    deliberately stay outside the local-media health report.
    """
    raw = html.unescape(value).strip()
    if not raw or raw.startswith(("#", "data:", "javascript:", "mailto:", "http:", "https:", "//", "{{")):
        return None
    raw = unquote(raw).split("?", 1)[0].split("#", 1)[0].replace("\\", "/")
    name = PurePosixPath(raw).name
    return name if name and name not in {".", ".."} else None


def _markup_media_values(markup: str, *, scan_scripts: bool = True) -> list[tuple[str, bool]]:
    values = [(match.group(1), False) for match in SOUND_REFERENCE.finditer(markup)]
    for pattern in (HTML_MEDIA_ATTRIBUTE, HTML_STYLESHEET_HREF, HTML_SRCSET, CSS_URL_REFERENCE, CSS_IMPORT_REFERENCE):
        for match in pattern.finditer(markup):
            value = match.group("quoted") or match.group("bare")
            if value:
                if pattern is HTML_SRCSET:
                    values.extend((candidate.strip().split()[0], False) for candidate in value.split(",") if candidate.strip())
                else:
                    values.append((value, False))
    if scan_scripts:
        for script in SCRIPT_CONTENT.finditer(markup):
            values.extend((match.group("value"), True) for match in SCRIPT_STRING.finditer(script.group("body")))
    return values


def _media_is_available(package: DeckPackage, stored_name: str) -> bool:
    staged_path = package.pending_media.get(stored_name)
    return staged_path.is_file() if staged_path else stored_name in package.archive_entries and stored_name not in package.removed_media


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
            reference = MediaReference(filename=filename, location=location, source="script" if dynamic else source, card=card, side=side)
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
        output.writestr(f"models/{safe_model}/model.json", json.dumps(design_document(note_type), ensure_ascii=False, indent=2))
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
            reader = csv.DictReader(io.StringIO(archive.read("notes.tsv").decode("utf-8-sig")), delimiter="\t", strict=True)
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
        with zipfile.ZipFile(package.source) as source_archive, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
            output.write(folder / "input.tsv", "input.tsv")
            output.write(folder / "design.json", "design.json")
            for item in media:
                output.writestr(f"media/{item['name']}", _media_bytes(package, item["stored_name"], source_archive))
    return target
