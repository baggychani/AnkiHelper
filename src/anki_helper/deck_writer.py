"""Write new normal decks and register added tags without replacing existing settings."""

from __future__ import annotations

import json
import sqlite3
import time

from .apkg_codec import _protobuf_bytes_field
from .models import DeckPackage


def _new_decks(package: DeckPackage) -> dict[int, str]:
    index = package.card_index
    names = {name.casefold(): did for did, name in index.decks.items() if did not in package.new_deck_ids}
    created = {}
    for did in sorted(package.new_deck_ids):
        name = index.decks.get(did, "")
        if (
            did <= 0 or did in index.filtered_decks or name.casefold() in names
            or "\x1f" in name or "\x00" in name or any(not part.strip() for part in name.split("::"))
        ):
            raise ValueError("저장할 새 덱 이름이나 식별자가 올바르지 않습니다.")
        names[name.casefold()] = did
        created[did] = name
    for name in created.values():
        parent = name.rpartition("::")[0]
        if parent and (parent.casefold() not in names or names[parent.casefold()] in index.filtered_decks):
            raise ValueError("하위 덱을 추가할 일반 상위 덱을 찾을 수 없습니다.")
    return created


def _added_tags(package: DeckPackage) -> list[str]:
    # Anki keeps unused tags until explicitly cleaned. Do not remove tag metadata.
    added = {}
    for key, tags in package.note_tags.items():
        ids = package.note_ids.get(key, [])
        for pos, value in enumerate(tags):
            if not value:
                continue
            nid = ids[pos] if pos < len(ids) else None
            original = package.card_index.rows.get(nid) if nid is not None else None
            if not original or original[2] != value.strip():
                for tag in value.split():
                    added.setdefault(tag.casefold(), tag)
    return list(added.values())


def sync_decks_and_tags(db: sqlite3.Connection, package: DeckPackage, *, normalized: bool) -> None:
    decks = _new_decks(package) if package.new_deck_ids else {}
    tags = _added_tags(package)
    if not decks and not tags:
        return
    now = int(time.time())
    if normalized:
        # Common.study_collapsed, Common.browser_collapsed, Normal.config_id = 1.
        common = b"\x08\x01\x10\x01"
        kind = _protobuf_bytes_field(1, b"\x08\x01")
        if decks:
            db.executemany(
                "INSERT INTO decks(id,name,mtime_secs,usn,common,kind) VALUES (?,?,?,-1,?,?)",
                ((did, name.replace("::", "\x1f"), now, common, kind) for did, name in decks.items()),
            )
        if tags:
            db.executemany("INSERT OR IGNORE INTO tags(tag,usn,collapsed) VALUES (?,-1,1)", ((tag,) for tag in tags))
        return

    if decks:
        existing = json.loads(db.execute("SELECT decks FROM col").fetchone()[0] or "{}")
        for did, name in decks.items():
            if str(did) in existing:
                raise ValueError("새 덱의 식별자가 기존 덱과 중복됩니다.")
            existing[str(did)] = {
                "id": did, "mod": now, "name": name, "usn": -1, "dyn": 0, "conf": 1, "desc": "",
                "lrnToday": [0, 0], "revToday": [0, 0], "newToday": [0, 0], "timeToday": [0, 0],
                "collapsed": True, "browserCollapsed": True, "extendNew": 0, "extendRev": 0,
            }
        db.execute("UPDATE col SET decks=?", (json.dumps(existing, ensure_ascii=False),))
    if tags:
        registry = json.loads(db.execute("SELECT tags FROM col").fetchone()[0] or "{}")
        known = {name.casefold() for name in registry}
        registry.update({tag: -1 for tag in tags if tag.casefold() not in known})
        db.execute("UPDATE col SET tags=?", (json.dumps(registry, ensure_ascii=False),))
