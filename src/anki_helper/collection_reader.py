"""Read a legacy or normalized SQLite collection into the editing model."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .apkg_codec import ApkgReadError, _decode_protobuf_text, _protobuf_parts
from .card_sync import read_index
from .models import DeckPackage, Field, NoteType, Template


def _unicase(left: str, right: str) -> int:
    """Anki's normalized schema requires this collation for both reads and writes."""
    left, right = left.casefold(), right.casefold()
    return (left > right) - (left < right)


def _read_notes(connection: sqlite3.Connection, package: DeckPackage) -> None:
    """Populate aligned note values, IDs and tags in a single ordered pass."""
    columns = {row[1] for row in connection.execute("PRAGMA table_info(notes)")}
    tags_column = "tags" if "tags" in columns else "''"
    guid_column = "guid" if "guid" in columns else "''"
    rows = connection.execute(f"SELECT id, mid, flds, {tags_column}, {guid_column} FROM notes ORDER BY id")
    by_id = {item.id: item for item in package.note_types}
    for note_id, type_id, fields, tags, guid in rows:
        if guid:
            package.note_guids[int(note_id)] = str(guid)
        key = str(int(type_id))
        if key in by_id:
            by_id[key].notes.append(str(fields).split("\x1f"))
        # Keep unrecognized IDs so snapshot verification can detect orphan notes.
        package.note_ids.setdefault(key, []).append(int(note_id))
        package.note_tags.setdefault(key, []).append(str(tags or "").strip())


def read_collection(
    source: Path, database_path: Path, media: dict[str, str], entries: set[str], database_name: str
) -> DeckPackage:
    """Read either schema and the matching card index on the same connection."""
    with closing(sqlite3.connect(database_path)) as connection:
        connection.create_collation("unicase", _unicase)
        models_json = connection.execute("SELECT models FROM col").fetchone()
        if not models_json:
            raise ApkgReadError("노트 타입 정보를 찾지 못했습니다.")
        if models_json[0]:
            types = _legacy_note_types(json.loads(models_json[0]))
            deck = _read_legacy_deck_name(connection)
        else:
            types = _normalized_note_types(connection)
            deck = _read_normalized_deck_name(connection)
        package = DeckPackage(
            source=source,
            note_types=types,
            media=media,
            archive_entries=entries,
            database_name=database_name,
            note_ids={},
            deck_name=deck,
        )
        _read_notes(connection, package)
        package.card_index = read_index(connection, package)
        return package


def _legacy_note_types(models: dict[str, Any]) -> list[NoteType]:
    note_types: list[NoteType] = []
    for model_id, model in models.items():
        fields = sorted(
            (Field(item["name"], int(item["ord"]), item["name"], item) for item in model.get("flds", [])),
            key=lambda field: field.order,
        )
        records = sorted(model.get("tmpls", []), key=lambda t: int(t.get("ord") or 0))
        templates = [
            Template(name=item["name"], front=item.get("qfmt", ""), back=item.get("afmt", "")) for item in records
        ]
        note_types.append(
            NoteType(
                id=str(model_id),
                name=model.get("name", "이름 없는 노트 타입"),
                fields=fields,
                templates=templates,
                css=model.get("css", ""),
                notes=[],
                is_cloze=model.get("type", 0) == 1,
                sort_field=int(model.get("sortf") or 0),
                original_stock_kind=model.get("originalStockKind"),
                deck_overrides={i: int(t["did"]) for i, t in enumerate(records) if t.get("did")},
            )
        )
    return note_types


def _normalized_note_types(connection: sqlite3.Connection) -> list[NoteType]:
    """Read fields, templates and note types in the normalized schema."""
    note_type_rows = connection.execute("SELECT id, name, config FROM notetypes ORDER BY id").fetchall()
    fields_by_type: dict[int, list[Field]] = {}
    for type_id, order, name, config in connection.execute(
        "SELECT ntid, ord, name, config FROM fields ORDER BY ntid, ord"
    ):
        fields_by_type.setdefault(type_id, []).append(Field(name, order, name, config))

    templates_by_type: dict[int, list[Template]] = {}
    overrides: dict[int, dict[int, int]] = {}
    for type_id, _order, name, config in connection.execute(
        "SELECT ntid, ord, name, config FROM templates ORDER BY ntid, ord"
    ):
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
                notes=[],
                is_cloze=numbers.get(1, 0) == 1,
                sort_field=numbers.get(2, 0),
                original_stock_kind=numbers.get(9),
                deck_overrides=overrides.get(type_id, {}),
            )
        )
    return note_types


def _dominant_deck_name(names: dict[int, str], counts: list[tuple[int, int]]) -> str | None:
    """Fallback for previews where no card or home deck is available."""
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
