"""Preview deck placement and note tags, then apply both as one reversible action."""

from __future__ import annotations

import time
import unicodedata
from dataclasses import dataclass, field, replace

from .card_sync import Plan, card_counts, plans
from .edit_history import BatchEdit, stamp
from .models import DeckPackage, NoteType


def deck_ids(package: DeckPackage, item: NoteType, plan: Plan) -> list[int]:
    """Match the writer for existing cards, unsaved siblings and explicit moves."""
    count = len(plan.keep) + len(plan.add)
    if plan.pos in item.moved_decks:
        return [item.moved_decks[plan.pos]] * count
    decks = package.card_index.decks
    result = [card.did for card in plan.keep]
    if plan.add:
        home = (min(plan.keep, key=lambda card: card.ordinal).home if plan.keep
                else item.copy_decks.get(plan.pos, next(iter(decks), 1)))
        for ordinal in plan.add:
            override = item.deck_overrides.get(ordinal)
            result.append(override if not item.is_cloze and override in decks else home)
    return result


def deck_names(package: DeckPackage, item: NoteType, plan: Plan) -> list[str]:
    decks = package.card_index.decks
    return [decks[did] for did in dict.fromkeys(deck_ids(package, item, plan)) if did in decks]


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _destination(package: DeckPackage, name: str) -> tuple[int | None, dict[int, str]]:
    if not name:
        return None, {}
    index = package.card_index
    existing = {_key(value): did for did, value in index.decks.items()}
    created: dict[int, str] = {}
    parent = ""
    next_id = max(time.time_ns() // 1_000_000, max(index.decks, default=0) + 1)
    for raw in unicodedata.normalize("NFC", name).split("::"):
        part = raw.strip()
        if (not part or part.startswith(":") or part.endswith(":") or '"' in part
                or any(unicodedata.category(c) == "Cc" for c in raw)):
            raise ValueError("덱 이름을 확인해 주세요. 하위 덱은 ‘힌디어::동사’처럼 입력합니다.")
        path = f"{parent}::{part}" if parent else part
        did = existing.get(_key(path))
        if did in index.filtered_decks:
            raise ValueError("필터 덱은 이동 대상이나 상위 덱으로 사용할 수 없습니다.")
        if did is None:
            did = next_id
            next_id += 1
            created[did] = path
            parent = path
        else:
            parent = index.decks[did]
    return did, created


def _tags(names: list[str]) -> dict[str, str]:
    result = {}
    for name in names:
        name = unicodedata.normalize("NFC", name)
        if (any(c.isspace() or unicodedata.category(c) == "Cc" for c in name)
                or any(not part or part.startswith(":") or part.endswith(":") for part in name.split("::"))):
            raise ValueError("태그를 공백으로 구분하고 계층은 ‘시험::기말’처럼 입력해 주세요.")
        result.setdefault(_key(name), name)
    return result


@dataclass
class OrganizationEdit(BatchEdit):
    tag_count: int
    tags: dict[int, tuple[str, str]] = field(default_factory=dict)
    moves: dict[int, tuple[int | None, int]] = field(default_factory=dict)
    created: dict[int, str] = field(default_factory=dict)

    def apply(self, package: DeckPackage, item: NoteType, undo: bool) -> None:
        if not self.tags and not self.moves:
            raise ValueError("반영할 변경이 없습니다.")
        decks = package.card_index.decks
        if not undo:
            names = {_key(name): did for did, name in decks.items()}
            if any(decks.get(did, name) != name or names.get(_key(name), did) != did for did, name in self.created.items()):
                raise ValueError("덱 구성이 달라졌습니다. 이동할 덱을 다시 선택해 주세요.")
            if any(did not in decks and did not in self.created for _, did in self.moves.values()):
                raise ValueError("이동할 덱이 없어졌습니다. 덱을 다시 선택해 주세요.")
            decks.update(self.created)
            package.new_deck_ids.update(self.created)
        if self.tags:
            tags = package.note_tags.setdefault(item.id, [])
            tags.extend([""] * (len(item.notes) - len(tags)))
            for pos, (old, new) in self.tags.items():
                tags[pos] = old if undo else new
            if undo:
                del tags[self.tag_count:]
        for pos, (old, new) in self.moves.items():
            if undo and old is None:
                item.moved_decks.pop(pos, None)
            else:
                item.moved_decks[pos] = old if undo else new
        if undo and self.created:
            # Another note type may already use the new deck or one of its children.
            used = {
                did for other in package.note_types
                for mapping in (other.moved_decks, other.copy_decks, other.deck_overrides) for did in mapping.values()
            }
            for did, name in reversed(self.created.items()):
                if did not in used and not any(child.startswith(name + "::") for child in decks.values()):
                    package.new_deck_ids.discard(did)
                    decks.pop(did, None)


def plan_organization(
    package: DeckPackage, item: NoteType, rows: list[int], deck: str, add_tags: list[str], remove_tags: list[str],
) -> tuple[OrganizationEdit, dict]:
    selected = set(rows)
    if not rows or len(selected) != len(rows) or any(not 0 <= pos < len(item.notes) for pos in rows):
        raise ValueError("변경할 노트를 다시 선택해 주세요.")
    destination, created = _destination(package, deck)
    additions, removals = _tags(add_tags), _tags(remove_tags)
    if additions.keys() & removals.keys():
        raise ValueError("같은 태그를 동시에 추가하고 삭제할 수 없습니다.")
    if destination is None and not additions and not removals:
        raise ValueError("대상 덱이나 변경할 태그를 입력해 주세요.")
    stored = package.note_tags.get(item.id, [])
    edit = OrganizationEdit(item.id, stamp(package, item), len(stored), created=created)
    index = package.card_index
    names = {**index.decks, **created}
    changes = []
    moved = updated = total = blank = 0
    for plan in plans(package, item):
        total += len(plan.keep) + len(plan.add)
        blank += plan.blank
        pos = plan.pos
        if pos not in selected:
            continue
        fields = []
        if destination is not None:
            if any(card.original_deck or card.did in index.filtered_decks for card in (*plan.keep, *plan.remove)):
                raise ValueError(f"{pos + 1}행에 필터 덱 카드가 있습니다. Anki에서 원래 덱으로 돌려놓고 다시 시도하세요.")
            ids = deck_ids(package, item, plan)
            count = sum(did != destination for did in ids)
            if count:
                edit.moves[pos] = (item.moved_decks.get(pos), destination)
                moved += count
                fields.append({"name": "덱", "before": ", ".join(names.get(did, str(did)) for did in dict.fromkeys(ids)),
                               "after": names[destination]})
        if additions or removals:
            before = stored[pos] if pos < len(stored) else ""
            tags = [tag for tag in before.split() if _key(tag) not in removals]
            present = {_key(tag) for tag in tags}
            tags.extend(tag for key, tag in additions.items() if key not in present)
            if tags != before.split():
                after = " ".join(sorted(tags, key=_key))
                edit.tags[pos] = before, after
                fields.append({"name": "태그", "before": before, "after": after})
        updated += bool(fields)
        changes.append({"row": pos + 1, "status": "update" if fields else "same",
                        "reason": f"노트 {pos + 1}행", "fields": fields})
    card_delta = blank_delta = 0
    if edit.tags:
        # {{Tags}} may participate in card generation. Preview against a detached tag list.
        candidate = stored + [""] * (len(item.notes) - len(stored))
        for pos, (_, value) in edit.tags.items():
            candidate[pos] = value
        after = replace(package, note_tags={**package.note_tags, item.id: candidate})
        new_count, new_blank = card_counts(after, item)
        card_delta, blank_delta = new_count - total, new_blank - blank
    return edit, {
        "total": len(rows), "updated": updated, "unchanged": len(rows) - updated, "added": 0, "skipped": 0,
        "card_delta": card_delta, "blank_delta": blank_delta, "moved_cards": moved,
        "created_decks": list(created.values()), "changes": changes,
    }
