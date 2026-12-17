"""Edit note fields and move notes between types with card-removal protection."""

from __future__ import annotations

import hashlib
import re
from copy import deepcopy
from dataclasses import replace
from typing import Any, Literal
from uuid import uuid4

from .card_sync import card_counts, incompatible_cards
from .models import DeckPackage, Field, NoteType
from .package_io import _save_card_recovery
from .templates import rewrite_template_fields

MEDIA_TOKEN = re.compile(
    r"\[sound:[^\]]+\]|<img\b[^>]*>|<(?:audio|video)\b[^>]*>.*?</(?:audio|video)>",
    re.IGNORECASE | re.DOTALL,
)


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


def summarize_field(note_type: NoteType, field_order: int) -> dict:
    """Inspect a field without padding or otherwise editing short rows."""
    filled = 0
    text_only = 0
    media_only = 0
    mixed = 0
    destination_filled = {field.order: 0 for field in note_type.fields if field.order != field_order}
    sample = ""
    for values in note_type.notes:
        value = values[field_order] if field_order < len(values) else ""
        if not sample and value.strip():
            sample = value
        kind = field_content_kind(value)
        if kind != "empty":
            filled += 1
        if kind == "text":
            text_only += 1
        elif kind == "media":
            media_only += 1
        elif kind == "mixed":
            mixed += 1
        for order in destination_filled:
            if order < len(values) and values[order].strip():
                destination_filled[order] += 1
    sample_text, sample_media = split_field_content(sample)
    return {
        "field_order": field_order,
        "filled": filled,
        "text_only": text_only,
        "media_only": media_only,
        "mixed": mixed,
        "has_mixed": mixed > 0,
        "destination_filled": destination_filled,
        "sample_text": sample_text[:80],
        "sample_media": sample_media[:120],
    }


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


def append_field(note_type: NoteType, name: str) -> None:
    """Append a validated field and its empty value to every note."""
    note_type.fields.append(Field(name=name, order=len(note_type.fields)))
    for values in note_type.notes:
        values.append("")


def _rewrite_field_references(note_type: NoteType, old_name: str, new_name: str | None) -> None:
    mapping = {old_name: new_name}
    for template in note_type.templates:
        template.front = rewrite_template_fields(template.front, mapping)
        template.back = rewrite_template_fields(template.back, mapping)


def rename_field(note_type: NoteType, field: Field, name: str) -> None:
    """Keep the field's identity and settings when renaming its template references."""
    old_name = field.name
    field.name = name
    _rewrite_field_references(note_type, old_name, name)


def remove_field(note_type: NoteType, field_index: int) -> None:
    """Remove a validated field and realign the remaining fields, sort key and values."""
    old_name = note_type.fields.pop(field_index).name
    if note_type.sort_field == field_index:
        note_type.sort_field = 0
    elif note_type.sort_field > field_index:
        note_type.sort_field -= 1
    for index, field in enumerate(note_type.fields):
        field.order = index
    for values in note_type.notes:
        if field_index < len(values):
            del values[field_index]
    _rewrite_field_references(note_type, old_name, None)


def set_note_field(
    package: DeckPackage,
    note_type: NoteType,
    note_index: int,
    field_order: int,
    value: str,
    *,
    calculate_deltas: bool,
) -> tuple[int, int] | None:
    """Set one cell, optionally returning the change in total and blank card counts."""
    previous = note_type.notes[note_index]
    updated = previous + [""] * (len(note_type.fields) - len(previous))
    updated[field_order] = value
    if not calculate_deltas:
        note_type.notes[note_index] = updated
        return None

    before, blank_before = card_counts(package, note_type, only_row=note_index)
    note_type.notes[note_index] = updated
    try:
        after, blank_after = card_counts(package, note_type, only_row=note_index)
    except Exception:
        note_type.notes[note_index] = previous
        raise
    return after - before, blank_after - blank_before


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
        values[source_order], values[destination_order] = move_field_piece(before_source, before_destination, mode)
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
    package: DeckPackage,
    item: NoteType,
    count: int,
    operation: tuple,
    confirmation_token: str | None,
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
        raise CardRemovalRequired(
            {
                "code": "card_removal",
                "token": token,
                "cards": len(cards),
                "reviewed_cards": sum(c.reviewed for c in cards),
                "reviews": sum(c.reviews for c in cards),
                "templates": names,
            }
        )

    return [card.id for card in cards]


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
            package,
            source,
            len(destination.templates),
            ("move", destination.id, destination.fields, destination.templates, mapping),
            confirmation_token,
        )
        _save_card_recovery(package, removed)
    destination_ids = package.note_ids.setdefault(destination.id, [])
    destination_ids.extend([None] * (len(destination.notes) - len(destination_ids)))
    destination_ids.extend(package.note_ids.pop(source.id, []))
    tags = package.note_tags.setdefault(destination.id, [])
    del tags[len(destination.notes) :]
    tags.extend([""] * (len(destination.notes) - len(tags)))
    tags.extend(package.note_tags.pop(source.id, []))
    offset = len(destination.notes)
    destination.copy_decks.update({offset + pos: did for pos, did in source.copy_decks.items()})
    source.copy_decks.clear()
    destination.moved_decks.update({offset + pos: did for pos, did in source.moved_decks.items()})
    source.moved_decks.clear()
    destination.pending_guids.update({offset + pos: guid for pos, guid in source.pending_guids.items()})
    source.pending_guids.clear()
    destination.notes.extend(rows)
    source.notes = []
    package.note_ids[source.id] = []
    return moved


def save_as_note_type(package: DeckPackage, source: NoteType, name: str, *, move_cards: bool = True) -> NoteType:
    """Create a new note type from the current one, moving cards by default."""
    copied = replace(
        source,
        id=str(uuid4()),
        name=name,
        fields=deepcopy(source.fields),
        templates=deepcopy(source.templates),
        deck_overrides=source.deck_overrides.copy(),
        copy_decks=source.copy_decks.copy(),
        moved_decks=source.moved_decks.copy(),
        pending_guids=source.pending_guids.copy() if move_cards else {},
    )
    # An intermediate clone may only have a workspace UUID, not a database row.
    copied.source_id = source.source_id or source.id
    package.note_tags[copied.id] = list(package.note_tags.get(source.id, []))
    if move_cards:
        package.note_tags.pop(source.id, None)
        source.notes = []
        source.copy_decks.clear()
        source.moved_decks.clear()
        source.pending_guids.clear()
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
