"""Insert and remove whole notes while keeping their row-indexed metadata aligned."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from uuid import uuid4

from .bulk_edit import _validate, destination_decks
from .card_sync import plans
from .edit_history import BatchEdit, stamp
from .models import DeckPackage, NoteType
from .note_editing import CardRemovalRequired
from .package_io import _save_card_recovery


@dataclass(slots=True)
class Row:
    values: list[str]
    nid: int | None
    tags: str
    deck: int | None
    guid: str | None
    moved_to: int | None = None


def _row(package: DeckPackage, item: NoteType, pos: int) -> Row:
    ids = package.note_ids.get(item.id, [])
    tags = package.note_tags.get(item.id, [])
    return Row(
        item.notes[pos], ids[pos] if pos < len(ids) else None, tags[pos] if pos < len(tags) else "",
        item.copy_decks.get(pos), item.pending_guids.get(pos), item.moved_decks.get(pos),
    )


@dataclass
class RowEdit(BatchEdit):
    deleting: bool
    rows: dict[int, Row]
    id_count: int
    tag_count: int

    def apply(self, package: DeckPackage, item: NoteType, undo: bool) -> None:
        # Merge in one pass. Only the inserted/deleted rows are retained in history.
        removing = self.deleting != undo
        notes, ids, tags = [], [], []
        decks, guids, moved = {}, {}, {}
        source = 0
        for pos in range(len(item.notes) + (0 if removing else len(self.rows))):
            if pos in self.rows:
                if removing:
                    source += 1
                    continue
                stored = self.rows[pos]
                row = replace(stored, values=stored.values[:])
            else:
                row = _row(package, item, source)
                source += 1
            target = len(notes)
            notes.append(row.values)
            ids.append(row.nid)
            tags.append(row.tags)
            if row.deck is not None:
                decks[target] = row.deck
            if row.guid is not None:
                guids[target] = row.guid
            if row.moved_to is not None:
                moved[target] = row.moved_to

        if undo:
            # Bulk pastes may leave the trailing unsaved IDs and tags implicit.
            del ids[self.id_count:]
            del tags[self.tag_count:]
        if self.deleting:
            saved = {row.nid for row in self.rows.values() if row.nid is not None}
            if undo:
                package.deleted_note_ids.difference_update(saved)
            else:
                package.deleted_note_ids.update(saved)
            package.confirmation_nonce = uuid4().hex
        item.notes, item.copy_decks, item.pending_guids, item.moved_decks = notes, decks, guids, moved
        package.note_ids[item.id], package.note_tags[item.id] = ids, tags


def _confirm_delete(package: DeckPackage, item: NoteType, edit: RowEdit, token: str | None) -> None:
    signature = hashlib.sha256(package.confirmation_nonce.encode() + edit.before)
    signature.update(repr(tuple(edit.rows)).encode())
    cards = [
        card for row in edit.rows.values() if row.nid is not None for card in package.card_index.by_note.get(row.nid, [])
    ]
    for card in cards:
        signature.update(repr(card).encode())
    saved = any(row.nid is not None for row in edit.rows.values())
    if signature.hexdigest() != token:
        # A prior template reduction may already have removed a sibling and its reviews.
        total = reviewed = reviews = 0
        for plan in plans(package, item):
            if plan.pos in edit.rows:
                total += len(plan.keep) + len(plan.add)
                reviewed += sum(c.reviewed for c in plan.keep)
                reviews += sum(c.reviews for c in plan.keep)
        raise CardRemovalRequired({
            "code": "card_removal", "token": signature.hexdigest(), "notes": len(edit.rows),
            "cards": total, "reviewed_cards": reviewed, "reviews": reviews, "templates": [], "backup": saved,
        })
    if saved:
        _save_card_recovery(package, [card.id for card in cards], deleting_notes=True)


def plan_rows(
    package: DeckPackage, item: NoteType, action: str, rows: list[int], values: list[str] | None,
    deck_id: str | None, confirmation_token: str | None,
) -> RowEdit:
    size = len(item.notes)
    edit = RowEdit(
        item.id, stamp(package, item), action == "delete", {},
        len(package.note_ids.get(item.id, [])), len(package.note_tags.get(item.id, [])),
    )
    if action != "add":
        if not rows or len(set(rows)) != len(rows) or any(not 0 <= pos < size for pos in rows):
            raise ValueError("대상 노트를 다시 선택해 주세요.")
        if values is not None or deck_id is not None:
            raise ValueError("새 노트를 추가할 때만 필드와 덱을 지정할 수 있습니다.")
    if action == "delete":
        for pos in sorted(rows):
            source = _row(package, item, pos)
            edit.rows[pos] = replace(source, values=source.values[:])
        _confirm_delete(package, item, edit, confirmation_token)
        return edit

    choices = destination_decks(package, item)
    if not choices and package.card_index.decks:
        raise ValueError("새 노트를 추가할 일반 덱이 없습니다.")
    available = {int(deck["id"]) for deck in choices}
    default = int(choices[0]["id"]) if choices else 1
    if action == "add":
        if rows or not values or len(values) != len(item.fields) or not any(v.strip() for v in values):
            raise ValueError("필드 수를 확인하고 내용을 한 칸 이상 입력해 주세요.")
        if deck_id is not None and not any(deck["id"] == deck_id for deck in choices):
            raise ValueError("추가할 덱을 다시 선택해 주세요.")
        edit.rows[size] = Row([_validate(v) for v in values], None, "", int(deck_id or default), uuid4().hex[:16])
    elif action == "duplicate":
        for target, pos in enumerate(sorted(rows), size):
            source = _row(package, item, pos)
            cards = package.card_index.by_note.get(source.nid, []) if source.nid is not None else []
            home = min(cards, key=lambda card: card.ordinal).home if cards else source.deck
            deck = source.moved_to or (home if home in available else default)
            edit.rows[target] = Row(source.values[:], None, source.tags, deck, uuid4().hex[:16], source.moved_to)
    else:
        raise ValueError("지원하지 않는 노트 작업입니다.")
    return edit
