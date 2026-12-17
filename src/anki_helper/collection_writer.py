"""Persist edited notes, field metadata and templates in Anki's two SQLite schemas."""

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Any
from uuid import uuid4

from .apkg_codec import (
    _decode_protobuf_text,
    _encode_varint,
    _protobuf_bytes_field,
    _protobuf_parts,
    _replace_protobuf_bytes,
    _replace_protobuf_field,
    _replace_protobuf_text,
)
from .card_generation import compile_rules
from .card_sync import card_layout, sync_cards
from .collection_reader import _unicase
from .deck_writer import sync_decks_and_tags
from .models import DeckPackage, Field, NoteType, Template
from .templates import rewrite_template_fields


def write_collection(database_path: Path, package: DeckPackage) -> None:
    """Apply notes and cards as one transaction on the extracted working copy."""
    with closing(sqlite3.connect(database_path)) as connection:
        connection.create_collation("unicase", _unicase)
        normalized = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notetypes'"
        ).fetchone()
        sync_decks_and_tags(connection, package, normalized=bool(normalized))
        if normalized:
            _write_normalized_changes(connection, package)
        else:
            _write_legacy_changes(connection, package)
        connection.commit()


_NOTE_HTML = re.compile(
    r"<!--.*?-->|<(script|style)\b[^>]*>.*?</\1\s*>|<[^>]*>",
    re.IGNORECASE | re.DOTALL,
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


def _purge_removed_note_types_legacy(
    connection: sqlite3.Connection, package: DeckPackage, models: dict[str, Any]
) -> None:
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


def _new_note_ids(connection: sqlite3.Connection):
    # Reserve IDs before deleting anything, including the previous highest row.
    # On a later save that ID is only present in Anki's note tombstones.
    highest = connection.execute("SELECT COALESCE(MAX(id), 0) FROM notes").fetchone()[0]
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='graves'").fetchone():
        deleted = connection.execute("SELECT COALESCE(MAX(oid), 0) FROM graves WHERE type=1").fetchone()[0]
        highest = max(highest, deleted)
    yield from count(highest + 1)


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
    new_ids = _new_note_ids(connection)
    for index, (nid, values) in enumerate(zip(note_ids, note_type.notes, strict=True)):
        tag_text = tags[index].strip() if index < len(tags) else ""
        padded_tags = f" {tag_text} " if tag_text else ""
        if nid is not None:
            original = package.card_index.rows.get(nid)
            if not original or original[0] != key or original[1] != tuple(values):
                connection.execute(
                    "UPDATE notes SET flds=?, mid=?, mod=updated_at(mod), usn=-1, sfld=?, csum=?, "
                    "tags=coalesce(?,tags) WHERE id=?",
                    ("\x1f".join(values), type_id, *_note_metadata(values, note_type.sort_field),
                     padded_tags if not original or original[2] != tag_text else None, nid),
                )
            elif original[2] != tag_text:
                connection.execute(
                    "UPDATE notes SET tags=?, mod=updated_at(mod), usn=-1 WHERE id=?", (padded_tags, nid),
                )
            continue
        nid = next(new_ids)
        guid = note_type.pending_guids.get(index) or uuid4().hex[:10]
        connection.execute(
            "INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld, csum, flags, data) "
            "VALUES (?, ?, ?, ?, -1, ?, ?, ?, ?, 0, '')",
            (
                nid,
                guid,
                type_id,
                mod,
                padded_tags,
                "\x1f".join(values),
                *_note_metadata(values, note_type.sort_field),
            ),
        )
        note_ids[index] = nid
        package.note_guids[nid] = guid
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
            font=_decode_protobuf_text(parts, 3) or "Arial",
            size=numbers.get(4, 20),
            description=_decode_protobuf_text(parts, 5),
        )
        for key, number in (
            ("sticky", 1),
            ("rtl", 2),
            ("plainText", 6),
            ("collapsed", 7),
            ("excludeFromSearch", 8),
            ("preventDeletion", 11),
        ):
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
    # Resolve deletions after assigning new IDs but before checking for empty types.
    sync_cards(connection, package, clock.updated_at)
    _purge_removed_note_types_legacy(connection, package, models)
    if changed:
        connection.execute(
            "UPDATE col SET models=?, mod=?, usn=-1", (json.dumps(models, ensure_ascii=False), clock.stamp * 1000)
        )


def _write_normalized_changes(connection: sqlite3.Connection, package: DeckPackage) -> None:
    clock = _SaveClock(connection)
    now = clock.start
    # Materialize every clone before changing its source. Keep field/template IDs
    # and opaque configuration until we know which records actually changed.
    for item in package.note_types:
        if item.id.isdigit() or not item.source_id or not item.source_id.isdigit():
            continue
        source = int(item.source_id)
        new_id = max(
            connection.execute("SELECT COALESCE(MAX(id), 0) FROM notetypes").fetchone()[0] + 1,
            int(datetime.now().timestamp() * 1000),
        )
        if not connection.execute(
            "INSERT INTO notetypes (id,name,mtime_secs,usn,config) SELECT ?,?,?,-1,config FROM notetypes WHERE id=?",
            (new_id, item.name, now, source),
        ).rowcount:
            raise ValueError(f"복제할 노트 유형의 원본을 찾을 수 없습니다: {item.name}")
        connection.execute(
            "INSERT INTO fields (ntid,ord,name,config) SELECT ?,ord,name,config FROM fields WHERE ntid=?",
            (new_id, source),
        )
        connection.execute(
            "INSERT INTO templates (ntid,ord,name,mtime_secs,usn,config) "
            "SELECT ?,ord,name,?,-1,config FROM templates WHERE ntid=?",
            (new_id, now, source),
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
        fields = connection.execute(
            "SELECT ord,name,config FROM fields WHERE ntid=? ORDER BY ord", (type_id,)
        ).fetchall()
        mapping = _field_mapping([name for _, name, _ in fields], item.fields)
        updated = [
            (
                f.order,
                f.name,
                f.config
                if isinstance(f.config, bytes)
                else _protobuf_bytes_field(3, b"Arial") + b"\x20\x14\x48" + _encode_varint(uuid4().int >> 65),
            )
            for f in item.fields
        ]
        changed = original[0] != item.name or fields != updated
        if fields != updated:
            connection.execute("DELETE FROM fields WHERE ntid=?", (type_id,))
            connection.executemany(
                "INSERT INTO fields (ntid,ord,name,config) VALUES (?,?,?,?)", ((type_id, *row) for row in updated)
            )
        templates = connection.execute(
            "SELECT name,mtime_secs,config FROM templates WHERE ntid=? ORDER BY ord",
            (type_id,),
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
            connection.execute(
                "UPDATE notetypes SET name=?,config=?,mtime_secs=?,usn=-1 WHERE id=?",
                (item.name, config, clock.updated_at(original[1]), type_id),
            )
        _sync_note_rows(connection, package, item, type_id)
    sync_cards(connection, package, clock.updated_at)
    _purge_removed_note_types_normalized(connection, package)
