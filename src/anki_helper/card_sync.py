"""Reconcile Anki cards by (note ID, ordinal) while preserving existing scheduling."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from .apkg_codec import _protobuf_parts
from .card_generation import compile_rules
from .models import Card, CardIndex, DeckPackage, NoteType


def card_layout(item: NoteType) -> tuple:
    return (
        item.is_cloze,
        tuple((f.order, f.name) for f in item.fields),
        tuple(t.front for t in item.templates),
    )


def read_index(db: sqlite3.Connection, package: DeckPackage) -> CardIndex:
    index = CardIndex()
    for item in package.note_types:
        index.layouts[item.id] = card_layout(item)
        tags = package.note_tags.get(item.id, [])
        for pos, (nid, values) in enumerate(zip(package.note_ids.get(item.id, []), item.notes)):
            if nid is not None:
                index.rows[nid] = (item.id, tuple(values), tags[pos] if pos < len(tags) else "")
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "decks" in tables:
        index.decks = {did: name.replace("\x1f", "::") for did, name in db.execute("SELECT id, name FROM decks")}
        if "kind" in {row[1] for row in db.execute("PRAGMA table_info(decks)")}:
            index.filtered_decks = {
                did for did, kind in db.execute("SELECT id, kind FROM decks") if kind and 2 in _protobuf_parts(kind)
            }
    elif "decks" in {row[1] for row in db.execute("PRAGMA table_info(col)")}:
        raw = db.execute("SELECT decks FROM col").fetchone()[0]
        decks = json.loads(raw or "{}")
        index.decks = {int(k): v.get("name", "") for k, v in decks.items()}
        index.filtered_decks = {int(k) for k, v in decks.items() if v.get("dyn")}
    if "cards" not in tables:
        return index
    counts = dict(db.execute("SELECT cid, count(*) FROM revlog GROUP BY cid")) if "revlog" in tables else {}
    for row in db.execute(
        "SELECT id,nid,did,ord,mod,usn,type,queue,due,ivl,factor,reps,lapses,left,odue,odid,flags,data "
        "FROM cards ORDER BY id"
    ):
        card = Card(*row, counts.get(row[0], 0))
        index.by_note.setdefault(card.nid, []).append(card)
    return index


@dataclass(slots=True)
class Plan:
    pos: int
    nid: int | None
    keep: list[Card]
    remove: list[Card]
    add: list[int]
    blank: int


def plans(
    package: DeckPackage, item: NoteType, *, changes_only: bool = False, only_row: int | None = None,
) -> Iterator[Plan]:
    """Field edits add cards but never discard a previously generated blank."""
    index = package.card_index
    rules = compile_rules(item)
    ids = package.note_ids.get(item.id, [])
    tags = package.note_tags.get(item.id, [])
    changed_layout = index.layouts.get(item.id) != card_layout(item)
    if only_row is not None and not 0 <= only_row < len(item.notes):
        raise IndexError("노트를 찾지 못했습니다.")
    # Index directly. Filtering enumerate() would still walk an entire large deck.
    rows = enumerate(item.notes) if only_row is None else ((only_row, item.notes[only_row]),)
    for pos, values in rows:
        nid = ids[pos] if pos < len(ids) else None
        previous = index.by_note.get(nid, []) if nid is not None else []
        tag = tags[pos] if pos < len(tags) else ""
        # A partial export may intentionally omit siblings. A CSS-only save
        # or a deck move must not manufacture them.
        original = index.rows.get(nid) if nid is not None and not changed_layout else None
        same_fields = original is not None and original[0] == item.id and original[1] == tuple(values)
        if same_fields and original[2] == tag:
            if changes_only and pos not in item.moved_decks:
                continue
            if nid not in index.original_blanks:
                wanted = set(rules.ordinals(values, tag))
                index.original_blanks[nid] = sum(c.ordinal not in wanted for c in previous)
            yield Plan(pos, nid, previous, [], [], index.original_blanks[nid])
            continue
        sequence = rules.ordinals(values, tag)
        wanted = set(sequence)
        keep, remove = [], []
        for card in previous:
            # Cloze ordinals identify deletions, not indexes into the template list.
            if item.is_cloze or card.ordinal < len(item.templates):
                keep.append(card)
            else:
                remove.append(card)
        existing = {c.ordinal for c in keep}
        if same_fields:
            # On a tag-only edit, add only templates newly enabled by {{Tags}}.
            existing.update(rules.ordinals(values, original[2]))
        add = [ordinal for ordinal in sequence if ordinal not in existing]
        fallback = not keep and not add and not same_fields
        if fallback:
            # Anki keeps a note addressable even if every front is blank.
            add = [0]
        blank = sum(c.ordinal not in wanted for c in keep) + int(fallback)
        yield Plan(pos, nid, keep, remove, add, blank)


def card_counts(package: DeckPackage, item: NoteType, *, only_row: int | None = None) -> tuple[int, int]:
    total = blank = 0
    for plan in plans(package, item, only_row=only_row):
        total += len(plan.keep) + len(plan.add)
        blank += plan.blank
    return total, blank


def incompatible_cards(package: DeckPackage, item: NoteType, count: int) -> list[Card]:
    return [
        card
        for nid in package.note_ids.get(item.id, [])
        if nid is not None
        for card in package.card_index.by_note.get(nid, [])
        if card.ordinal >= count and (item.is_cloze or card.ordinal < len(item.templates))
    ]


def _next_position(db: sqlite3.Connection, modern_config: bool) -> int:
    # Review due dates are days or timestamps, not positions in the new queue.
    highest = db.execute(
        "SELECT coalesce(max(CASE WHEN odid != 0 THEN odue ELSE due END), 0) FROM cards WHERE type=0"
    ).fetchone()[0]
    if modern_config:
        row = db.execute("SELECT val FROM config WHERE key='nextPos'").fetchone()
        configured = json.loads(row[0]) if row else 1
    else:
        configured = json.loads(db.execute("SELECT conf FROM col").fetchone()[0] or "{}").get("nextPos", 1)
    return max(int(highest) + 1, int(configured or 1), 1)


def _store_position(db: sqlite3.Connection, modern_config: bool, value: int, now: int) -> None:
    if modern_config:
        db.execute(
            "INSERT OR REPLACE INTO config(key,usn,mtime_secs,val) VALUES ('nextPos',-1,?,?)",
            (now, str(value).encode()),
        )
    else:
        conf = json.loads(db.execute("SELECT conf FROM col").fetchone()[0] or "{}")
        conf["nextPos"] = value
        db.execute("UPDATE col SET conf=?", (json.dumps(conf, ensure_ascii=False),))


_INSERT = (
    "INSERT INTO cards (id,nid,did,ord,mod,usn,type,queue,due,ivl,factor,reps,lapses,left,odue,odid,flags,data) "
    "VALUES (?,?,?,?,?,-1,0,0,?,0,0,0,0,0,0,0,0,'{}')"
)


def create_table_cards(db: sqlite3.Connection, item: NoteType, ids: list[int], deck_id: int, now: int) -> None:
    rules = compile_rules(item)
    card_id = ids[0] + 1
    for position, (nid, row) in enumerate(zip(ids, item.notes, strict=True), 1):
        for ordinal in rules.ordinals(row) or [0]:
            db.execute(_INSERT, (card_id, nid, deck_id, ordinal, now, position))
            card_id += 1


def _check_recovery(package: DeckPackage, cards: list[Card], verified: set[Path]) -> None:
    for card in cards:
        recovery = package.card_recoveries.get(card.id)
        if not recovery:
            raise ValueError(
                "기존 카드와 학습 기록을 보호하기 위해 저장을 중단했습니다. 카드 제거를 먼저 확인해 주세요."
            )
        path, expected = recovery
        if path not in verified:
            try:
                stat = path.stat()
            except OSError as exc:
                raise ValueError(
                    "카드 제거 전 복구본을 찾을 수 없습니다. 복구본을 원래 위치에 돌려놓아 주세요."
                ) from exc
            if (stat.st_ino, stat.st_size, stat.st_mtime_ns) != expected:
                raise ValueError("카드 제거 전 복구본이 변경되었습니다. 원본을 다시 열어 주세요.")
            verified.add(path)


def _delete_cards(db: sqlite3.Connection, nid: int, cards: list[Card], *, graves: bool) -> None:
    for card in cards:
        if card.reviews and db.execute("DELETE FROM revlog WHERE cid=?", (card.id,)).rowcount != card.reviews:
            raise ValueError("제거할 카드의 복습 기록 수가 원본과 다릅니다.")
        if db.execute("DELETE FROM cards WHERE id=? AND nid=?", (card.id, nid)).rowcount != 1:
            raise ValueError("제거할 카드를 원본에서 찾을 수 없습니다.")
        if graves:
            db.execute("INSERT OR IGNORE INTO graves(oid,type,usn) VALUES (?,0,-1)", (card.id,))


def _move_cards(
    db: sqlite3.Connection, index: CardIndex, plan: Plan, destination: int, updated_at: Callable[[int], int],
) -> list[Card]:
    if destination not in index.decks or destination in index.filtered_decks:
        raise ValueError("이동할 일반 덱을 찾을 수 없습니다.")
    if any(c.original_deck or c.did in index.filtered_decks for c in index.by_note.get(plan.nid, ())):
        raise ValueError("필터 덱에 있는 카드는 원래 덱으로 돌려놓은 뒤 이동해 주세요.")
    result = []
    for card in plan.keep:
        if card.did != destination:
            card = replace(card, did=destination, mod=updated_at(card.mod), usn=-1)
            changed = db.execute(
                "UPDATE cards SET did=?, mod=?, usn=-1 WHERE id=? AND nid=? AND odid=0",
                (destination, card.mod, card.id, card.nid),
            )
            if changed.rowcount != 1:
                raise ValueError("이동할 카드를 원본에서 찾을 수 없습니다.")
        result.append(card)
    return result


def sync_cards(db: sqlite3.Connection, package: DeckPackage, updated_at: Callable[[int], int]) -> None:
    """Reconcile only after clones have real IDs and all notes have their final type."""
    index = package.card_index
    timestamp = datetime.now().timestamp()
    now = int(timestamp)
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    # Never recycle an ID that may still be referenced by a deletion or review.
    last_id = max(db.execute("SELECT max(id) FROM cards").fetchone()[0] or 0, int(timestamp * 1000))
    if "graves" in tables:
        last_id = max(last_id, db.execute("SELECT max(oid) FROM graves WHERE type=0").fetchone()[0] or 0)
    if "revlog" in tables:
        last_id = max(last_id, db.execute("SELECT max(cid) FROM revlog").fetchone()[0] or 0)
    default_deck = next(iter(index.decks), 1)
    modern = "config" in tables
    position = start = _next_position(db, modern)
    expected = index.by_note.copy()
    verified: set[Path] = set()
    deleted = package.deleted_note_ids
    if deleted and any(not deleted.isdisjoint(ids) for ids in package.note_ids.values()):
        raise ValueError("삭제할 노트가 아직 작업본에 남아 있어 저장을 중단했습니다.")
    for nid in deleted:
        removed = expected.pop(nid, [])
        _check_recovery(package, removed, verified)
        _delete_cards(db, nid, removed, graves="graves" in tables)
        if nid not in index.rows or db.execute("DELETE FROM notes WHERE id=?", (nid,)).rowcount != 1:
            raise ValueError("삭제할 노트를 원본에서 찾을 수 없습니다.")
        if "graves" in tables:
            db.execute("INSERT OR IGNORE INTO graves(oid,type,usn) VALUES (?,1,-1)", (nid,))
        package.note_guids.pop(nid, None)
    for item in package.note_types:
        if not item.templates and item.notes:
            raise ValueError("노트가 있는 유형에는 카드 템플릿이 필요합니다.")
        if item.is_cloze and len(item.templates) != 1:
            raise ValueError("빈칸 채우기 유형에는 템플릿을 하나만 사용할 수 있습니다.")
        if any(not 0 <= pos < len(item.notes) for pos in item.moved_decks):
            raise ValueError("덱 이동 대상 노트가 변경되었습니다.")
        for plan in plans(package, item, changes_only=True):
            destination = item.moved_decks.get(plan.pos)
            if not plan.add and not plan.remove and destination is None:
                continue
            if plan.nid is None:
                raise ValueError("카드를 연결할 노트 ID가 없습니다.")
            if destination is not None:
                plan.keep = _move_cards(db, index, plan, destination, updated_at)
            _check_recovery(package, plan.remove, verified)
            _delete_cards(db, plan.nid, plan.remove, graves="graves" in tables)
            siblings = plan.keep or plan.remove
            home = (
                min(siblings, key=lambda c: c.ordinal).home if siblings else item.copy_decks.get(plan.pos, default_deck)
            )
            due = next((c.original_due if c.original_deck else c.due for c in siblings if c.kind == 0), None)
            if plan.add and due is None:
                due = position
                position += 1
            for ordinal in plan.add:
                override = item.deck_overrides.get(ordinal)
                deck = override if override in index.decks and not item.is_cloze else home
                if destination is not None:
                    deck = destination
                last_id += 1
                db.execute(_INSERT, (last_id, plan.nid, deck, ordinal, now, due))
                plan.keep.append(
                    Card(last_id, plan.nid, deck, ordinal, now, -1, 0, 0, due, 0, 0, 0, 0, 0, 0, 0, 0, "{}", 0)
                )
            expected[plan.nid] = plan.keep
    if position != start:
        _store_position(db, modern, position, now)
    # Only the isolated writer receives the expected result. Reopening the
    # candidate must reproduce every card column and review count before commit.
    package.card_index = CardIndex(by_note=expected, decks=index.decks)
