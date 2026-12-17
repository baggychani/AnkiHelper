"""Reversible note data edits in the open workspace. Never retain a package or media."""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .card_sync import card_layout
from .models import DeckPackage, NoteType

if TYPE_CHECKING:
    from .bulk_edit import PendingEdit


def stamp(package: DeckPackage, item: NoteType) -> bytes:
    """Bind a batch to the exact note identities, contents and field order."""
    digest = hashlib.sha256()
    for block in (
        (item.id, card_layout(item), item.deck_overrides),
        package.note_ids.get(item.id, []),
        package.note_tags.get(item.id, []),
        item.copy_decks,
        item.moved_decks,
        item.pending_guids,
        item.notes,
    ):
        digest.update(json.dumps(block, ensure_ascii=False, sort_keys=True).encode())
    return digest.digest()


@dataclass
class BatchEdit(ABC):
    note_type: str
    before: bytes
    after: bytes = field(default=b"", init=False)
    required_decks: dict[int, str] = field(default_factory=dict, init=False)

    def matches(self, package: DeckPackage, item: NoteType, undo: bool) -> bool:
        if not undo and any(package.card_index.decks.get(did) != name for did, name in self.required_decks.items()):
            return False
        return item.id == self.note_type and stamp(package, item) == (self.after if undo else self.before)

    @abstractmethod
    def apply(self, package: DeckPackage, item: NoteType, undo: bool) -> None: ...


def _identity(package: DeckPackage, item: NoteType, pos: int) -> tuple:
    # Compact cell updates must stay independent of the number of notes.
    ids = package.note_ids.get(item.id, [])
    return (len(item.notes), card_layout(item), ids[pos] if pos < len(ids) else None, item.pending_guids.get(pos))


@dataclass
class CellEdit:
    note_type: str
    pos: int
    identity: tuple
    old: list[str]
    new: list[str]

    def matches(self, package: DeckPackage, item: NoteType, undo: bool) -> bool:
        return (
            item.id == self.note_type
            and self.identity == _identity(package, item, self.pos)
            and item.notes[self.pos] == (self.new if undo else self.old)
        )

    def apply(self, package: DeckPackage, item: NoteType, undo: bool) -> None:
        item.notes[self.pos] = (self.old if undo else self.new)[:]


Change = BatchEdit | CellEdit


@dataclass
class BulkHistory:
    pending: PendingEdit | None = None
    undo: list[Change] = field(default_factory=list)
    redo: list[Change] = field(default_factory=list)

    @staticmethod
    def _latest(stack: list[Change], item: NoteType) -> int | None:
        return next((i for i in reversed(range(len(stack))) if stack[i].note_type == item.id), None)

    def status(self, package: DeckPackage, item: NoteType) -> dict:
        undo = self._latest(self.undo, item)
        redo = self._latest(self.redo, item)
        return {
            "undo": undo is not None and self.undo[undo].matches(package, item, True),
            "redo": redo is not None and self.redo[redo].matches(package, item, False),
        }

    def _record(self, edit: Change, *, backwards: bool = False, fresh: bool = True) -> None:
        if fresh:
            self.redo = [other for other in self.redo if other.note_type != edit.note_type]
        target = self.redo if backwards else self.undo
        target.append(edit)
        del target[:-12]
        self.pending = None

    def record_cell(self, package: DeckPackage, item: NoteType, pos: int, old: list[str]) -> None:
        new = item.notes[pos]
        if old != new:
            self._record(CellEdit(item.id, pos, _identity(package, item, pos), old[:], new[:]))

    def change(self, package: DeckPackage, item: NoteType, action: str, edit: BatchEdit | None = None) -> None:
        if edit is not None:
            if action != "apply" or not edit.matches(package, item, False):
                raise ValueError("검토 이후 데이터가 달라졌습니다. 변경 내용을 다시 확인해 주세요.")
            # A different type can undo the creation of a shared deck before this edit is redone.
            existing = package.new_deck_ids.copy()
            edit.apply(package, item, False)
            for did in existing.intersection((*item.copy_decks.values(), *item.moved_decks.values())):
                edit.required_decks[did] = package.card_index.decks[did]
            edit.after = stamp(package, item)
            self._record(edit)
            return

        backwards = action == "undo"
        stack = self.undo if backwards else self.redo
        index = self._latest(stack, item)
        if index is None or not stack[index].matches(package, item, backwards):
            raise ValueError("현재 노트 유형에서 되돌릴 수 있는 작업이 없습니다.")
        stack[index].apply(package, item, backwards)
        self._record(stack.pop(index), backwards=backwards, fresh=False)
