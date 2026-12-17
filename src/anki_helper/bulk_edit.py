"""Plan note-only edits without touching the open deck or its scheduling data."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from .card_sync import card_counts
from .edit_history import BatchEdit, stamp
from .models import DeckPackage, NoteType


def destination_decks(package: DeckPackage, item: NoteType) -> list[dict[str, str]]:
    """Prefer the most frequent home deck of this note type, never a filtered deck."""
    index = package.card_index
    available = index.decks.keys() - index.filtered_decks
    homes = Counter(
        item.moved_decks.get(pos, c.home)
        for pos, nid in enumerate(package.note_ids.get(item.id, [])) if nid is not None
        for c in index.by_note.get(nid, ())
    )
    homes.update(item.moved_decks.get(pos, did) for pos, did in item.copy_decks.items())
    ordered = sorted(available, key=lambda did: (-homes[did], index.decks[did] != package.deck_name, index.decks[did], did))
    return [{"id": str(did), "name": index.decks[did]} for did in ordered]


@dataclass
class Edit(BatchEdit):
    deck: int
    size: int
    updated: dict[int, tuple[list[str], list[str]]] = field(default_factory=dict)
    added: list[list[str]] = field(default_factory=list)
    added_guids: list[str] = field(default_factory=list)

    def apply(self, package: DeckPackage, item: NoteType, undo: bool) -> None:
        if not self.added and not self.updated:
            raise ValueError("반영할 변경이 없습니다.")
        candidate = self.candidate(item, undo=undo)
        item.notes, item.copy_decks = candidate.notes, candidate.copy_decks
        item.pending_guids = candidate.pending_guids

    def candidate(self, item: NoteType, *, undo: bool = False) -> NoteType:
        rows = item.notes[:self.size]
        decks = item.copy_decks.copy()
        guids = item.pending_guids.copy()
        for pos, (old, new) in self.updated.items():
            rows[pos] = (old if undo else new)[:]
        if undo:
            for pos in range(self.size, len(item.notes)):
                decks.pop(pos, None)
                guids.pop(pos, None)
        else:
            rows.extend(row[:] for row in self.added)
            decks.update(dict.fromkeys(range(self.size, len(rows)), self.deck))
            guids.update(enumerate(self.added_guids, self.size))
        return replace(item, notes=rows, copy_decks=decks, pending_guids=guids)


@dataclass
class PendingEdit:
    edit: BatchEdit
    source: Path | None = None
    revision: str | None = None
    token: str = field(default_factory=lambda: token_urlsafe(24))


@dataclass
class MatchOptions:
    mapping: dict[int, int]
    keys: list[int]
    fill_only: list[int]
    allow_add: bool = True
    allow_update: bool = True
    clear_blanks: bool = False


def _validate(value: str) -> str:
    if "\x1f" in value or "\x00" in value:
        raise ValueError("Anki 필드 구분 문자나 널 문자가 포함되어 있습니다.")
    return value


def _key(values: list[str], keys: list[int]) -> tuple[str, ...]:
    # Never use the accent-insensitive partial search for identity.
    return tuple(values[k] if k < len(values) else "" for k in keys)


# Keep protected tokens byte-for-byte, including '>' embedded in quoted attributes.
_ATTRIBUTES = r"""(?:[^<>"']|"[^"]*"|'[^']*')*"""
_PROTECTED = (
    rf"<!--.*?-->|<script\b{_ATTRIBUTES}>.*?</script\s*>|<style\b{_ATTRIBUTES}>.*?</style\s*>"
    rf"|</?[a-z!]{_ATTRIBUTES}>|\[sound:[^\]]+\]|&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]*);"
)
_TEXT_SPLIT = re.compile(f"({_PROTECTED})", re.I | re.S)
_CLOZE_SPLIT = re.compile("(" + _PROTECTED + r"|{{c[0-9,]+::|::|}})", re.I | re.S)


def _replace_text(value: str, pattern: re.Pattern[str], replacement: str, mode: str) -> str:
    # Even entries are editable text. Never join a match across markup or
    # apply a field prefix separately to every span in a formatted definition.
    splitter = _CLOZE_SPLIT if "{{c" in value else _TEXT_SPLIT
    parts = splitter.split(value)
    runs = [i for i in range(0, len(parts), 2) if parts[i]]
    if mode == "prefix":
        runs = runs[:1]
    elif mode == "suffix":
        runs = runs[-1:]
    elif mode == "exact" and len(runs) != 1:
        return value
    for i in runs:
        parts[i] = pattern.sub(lambda _: replacement, parts[i])
    return "".join(parts)


class Planner:
    def __init__(self, package: DeckPackage, item: NoteType, deck_id: str | None):
        choices = destination_decks(package, item)
        if deck_id and not any(deck["id"] == deck_id for deck in choices):
            raise ValueError("추가할 덱을 다시 선택해 주세요.")
        deck = int(deck_id or (choices[0]["id"] if choices else 1))
        self.package = package
        self.item = item
        self.edit = Edit(item.id, stamp(package, item), deck, len(item.notes))
        self.changes: list[dict] = []
        self.width = 0

    def record(self, row: int, status: str, reason: str, fields: list[dict] | None = None) -> None:
        self.changes.append({"row": row, "status": status, "reason": reason, "fields": fields or []})

    def propose(
        self, row: int, pos: int | None, values: dict[int, str], label: str,
        *, baseline: list[str] | None = None, options: MatchOptions | None = None,
    ) -> None:
        old = self.item.notes[pos] if pos is not None else []
        new = old + [""] * (len(self.item.fields) - len(old))
        differences = []
        conflicts = []
        for k, value in values.items():
            if value == new[k]:
                continue
            if pos is not None and options is not None:
                if (not options.clear_blanks and not value.strip()) or (k in options.fill_only and new[k].strip()):
                    continue
                if baseline is not None:
                    if value == baseline[k]:
                        continue  # Local-only edit.
                    if new[k] != baseline[k]:
                        conflicts.append(self.item.fields[k].name)
            differences.append({"name": self.item.fields[k].name, "before": new[k], "after": value})
            new[k] = value
        if conflicts:
            self.record(row, "skip", f"{label} · 양쪽에서 수정한 필드 {', '.join(conflicts)} · 이 행 전체 보류", differences)
        elif not differences or (pos is None and not any(v.strip() for v in new)):
            self.record(row, "same", label)
        elif pos is None:
            self.edit.added.append(new)
            self.edit.added_guids.append(uuid4().hex[:16])
            self.record(row, "add", label, differences)
        else:
            self.edit.updated[pos] = (old[:], new)
            self.record(row, "update", label, differences)

    def replace(
        self, rows: list[int], column: int, find: str, replacement: str, mode: str, case_sensitive: bool,
    ) -> None:
        if not rows or len(set(rows)) != len(rows) or any(not 0 <= pos < self.edit.size for pos in rows):
            raise ValueError("바꿀 노트를 다시 선택해 주세요.")
        if not 0 <= column < len(self.item.fields):
            raise ValueError("바꿀 열을 다시 선택해 주세요.")
        if not _validate(find):
            raise ValueError("찾을 내용을 입력해 주세요.")
        _validate(replacement)
        if mode not in ("contains", "prefix", "suffix", "exact"):
            raise ValueError("찾기 조건을 다시 선택해 주세요.")
        start = r"\A" if mode in ("prefix", "exact") else ""
        end = r"\Z" if mode in ("suffix", "exact") else ""
        pattern = re.compile(start + re.escape(find) + end, 0 if case_sensitive else re.I)
        self.width = 1
        for pos in rows:
            row = self.item.notes[pos]
            before = row[column] if column < len(row) else ""
            after = _replace_text(before, pattern, replacement, mode)
            self.propose(pos + 1, pos, {column: after}, f"노트 {pos + 1}행")

    def paste(self, text: str, rows: list[int], column: int, allow_append: bool) -> None:
        try:
            data = list(csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True))
        except csv.Error as exc:
            raise ValueError("복사한 표의 따옴표와 셀 구분을 확인해 주세요.") from exc
        if not data:
            raise ValueError("붙여넣을 셀이 없습니다.")
        data = [row or [""] for row in data]  # Single-column Excel ranges can have empty lines.
        self.width = len(data[0])
        if any(len(row) != self.width for row in data):
            raise ValueError("행마다 열 수가 다릅니다. 직사각형 범위를 다시 복사해 주세요.")
        if column < 0 or column + self.width > len(self.item.fields):
            raise ValueError("붙여넣을 열이 부족합니다. 시작 셀과 필드 수를 확인해 주세요.")
        rows = rows[:len(data)]
        if len(set(rows)) != len(rows) or any(not 0 <= pos < self.edit.size for pos in rows):
            raise ValueError("대상 행이 올바르지 않습니다. 범위를 다시 선택해 주세요.")
        if len(data) > len(rows) and (not allow_append or (rows and rows[-1] != self.edit.size - 1)):
            raise ValueError("검색 결과보다 행이 많습니다. 검색을 해제하거나 새 노트로 붙여넣어 주세요.")
        for i, source in enumerate(data):
            pos = rows[i] if i < len(rows) else None
            values = {k: _validate(value) for k, value in enumerate(source, column)}
            self.propose(i + 1, pos, values, f"노트 {pos + 1}행" if pos is not None else "새 노트")

    def merge(
        self, rows: list[list[str]], options: MatchOptions, *, first_row: int,
        baseline: dict[str, list[str]] | None = None,
    ) -> None:
        if not rows:
            raise ValueError("선택한 표에 데이터가 없습니다.")
        fields = range(len(self.item.fields))
        linked = baseline is not None
        mapping = {k: k + 1 for k in fields} if linked else options.mapping
        keys = options.keys
        width = max(map(len, rows))
        if (
            not keys or len(set(keys)) != len(keys) or not set(keys + options.fill_only) <= mapping.keys()
            or not mapping.keys() <= set(fields) or len(set(mapping.values())) != len(mapping)
            or any(not 0 <= col < width for col in mapping.values())
        ):
            raise ValueError("연결 기준과 필드별 열 연결을 확인해 주세요.")
        # Ambiguity on either side blocks every row sharing that key, including the first.
        by_key = {}
        by_guid = {}
        ids = self.package.note_ids.get(self.item.id, [])
        for pos, note in enumerate(self.item.notes):
            key = _key(note, keys)
            by_key[key] = None if key in by_key else pos
            if linked and pos < len(ids) and ids[pos] is not None:
                guid = self.package.note_guids.get(ids[pos])
                if guid:
                    by_guid[guid] = None if guid in by_guid else pos

        def incoming(row: list[str]) -> dict[int, str]:
            return {
                k: _validate(row[col] if linked else re.sub(r"\r\n?|\n", "<br>", row[col]))
                for k, col in mapping.items()
            }

        def match_key(values: dict[int, str]) -> tuple[str, ...]:
            return tuple(values[k] for k in keys)

        occurrences = Counter(match_key(incoming(row)) for row in rows)
        for number, row in enumerate(rows, first_row):
            values = incoming(row)
            key = match_key(values)
            label = " · ".join(key)[:140] or f"{number}행"
            guid = row[0] if linked else ""
            if guid:
                pos = by_guid.get(guid)
                if pos is None:
                    self.record(number, "skip", f"{label} · 기존 GUID가 없거나 중복됨")
                    continue
            elif any(not value.strip() for value in key):
                self.record(number, "skip", f"{label} · 연결 기준이 비어 있음")
                continue
            elif occurrences[key] > 1 or (key in by_key and (linked or by_key[key] is None)):
                self.record(number, "skip", f"{label} · 기준값 중복")
                continue
            else:
                pos = by_key.get(key)
            if pos is None and not options.allow_add:
                self.record(number, "skip", f"{label} · 추가 안 함")
            elif pos is not None and not options.allow_update:
                self.record(number, "skip", f"{label} · 수정 안 함")
            else:
                self.propose(number, pos, values, label, baseline=baseline[guid] if guid else None, options=options)

    def summary(self) -> dict:
        index = self.package.card_index
        if self.edit.added and index.decks and self.edit.deck not in index.decks.keys() - index.filtered_decks:
            raise ValueError("새 노트를 추가할 일반 덱이 없습니다.")
        previous, old_blank = card_counts(self.package, self.item)
        total, blank = card_counts(self.package, self.edit.candidate(self.item))
        counts = Counter(entry["status"] for entry in self.changes)
        return {
            "added": counts["add"], "updated": counts["update"], "skipped": counts["skip"],
            "unchanged": counts["same"], "card_delta": total - previous, "blank_delta": blank - old_blank,
            "total": len(self.changes), "changes": self.changes, "width": self.width,
        }
