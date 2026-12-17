"""Open, verify and atomically replace APKG archives, including backups and recovery snapshots."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import fields as dataclass_fields
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from .apkg_codec import ApkgReadError, _compress_anki21b, _decompress_anki21b
from .collection_reader import read_collection
from .collection_writer import write_collection
from .media_index import _check_media_keys, _read_media_map, write_archive_contents
from .models import DeckPackage


def _file_revision(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


@contextmanager
def _collection_file(archive: zipfile.ZipFile, name: str) -> Iterator[Path]:
    """Keep the database and any SQLite journal files in one disposable directory."""
    with tempfile.TemporaryDirectory(prefix="anki-helper-") as directory:
        path = Path(directory) / "collection.anki2"
        if name.endswith(".anki21b"):
            path.write_bytes(_decompress_anki21b(archive.read(name)))
        else:
            path.write_bytes(archive.read(name))
        yield path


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
        try:
            with _collection_file(archive, db_name) as database:
                package = read_collection(source, database, media, entries, db_name)
        except sqlite3.DatabaseError as exc:
            raise ApkgReadError(
                "이 APKG의 컬렉션 형식을 읽지 못했습니다. Anki에서 '내보내기 → 구형 호환' 형식으로 다시 내보낸 뒤 열어 주세요."
            ) from exc
    package.source_revision = revision
    package.media_sizes = sizes
    return package


def _find_collection(entries: set[str]) -> str | None:
    # collection.anki2 remains the most portable reader target when both forms exist.
    # Modern APKG exports contain the full collection as a Zstandard-compressed
    # collection.anki21b, plus a small legacy compatibility database.
    for name in ("collection.anki21b", "collection.anki21", "collection.anki2"):
        if name in entries:
            return name
    return None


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
        re.escape(_backup_prefix(source)) + r"(?P<stamp>\d{8}-\d{6})(?:-(?P<counter>\d+))?" + re.escape(source.suffix)
    )

    def backup_key(item: Path) -> tuple[str, int] | None:
        match = pattern.fullmatch(item.name)
        return (match.group("stamp"), int(match.group("counter") or 0)) if match else None

    dated = [(key, item) for item in backup_dir.iterdir() if item.is_file() and (key := backup_key(item)) is not None]
    dated.sort(key=lambda pair: pair[0], reverse=True)
    for _key, stale in dated[keep:]:
        stale.unlink(missing_ok=True)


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
            actual.name,
            actual.fields,
            actual.sort_field,
            actual.templates,
            actual.css,
        ):
            raise ValueError(f"저장 결과의 필드 또는 디자인이 작업본과 다릅니다: {item.name}")
        ids = expected.note_ids.get(item.id, [])
        rows = dict(zip(ids, item.notes))
        actual_ids = saved.note_ids.get(item.id, [])
        if (
            len(rows) != len(item.notes)
            or len(actual_ids) != len(rows)
            or any(rows.get(nid) != values for nid, values in zip(actual_ids, by_id[item.id].notes))
        ):
            raise ValueError(f"저장 결과의 노트 ID 또는 내용이 작업본과 다릅니다: {item.name}")
        tags = expected.note_tags.get(item.id, [])
        for pos, nid in enumerate(ids):
            tag_text = tags[pos].strip() if pos < len(tags) else ""
            if saved.card_index.rows[nid][2] != tag_text:
                raise ValueError(f"저장 결과의 노트 태그가 작업본과 다릅니다: {item.name}")
    destinations = expected.new_deck_ids.union(*(item.moved_decks.values() for item in expected.note_types))
    if any(saved.card_index.decks.get(did) != expected.card_index.decks[did] for did in destinations):
        raise ValueError("저장 결과의 덱 이름이 작업본과 다릅니다.")
    if set(saved.note_ids) - set(by_id):
        raise ValueError("유형을 찾을 수 없는 노트가 있어 저장을 중단했습니다.")
    if any(saved.note_guids.get(nid) != guid for nid, guid in expected.note_guids.items()):
        raise ValueError("저장 결과의 노트 GUID가 원본과 다릅니다.")
    if expected.card_index.by_note != saved.card_index.by_note:
        raise ValueError("저장 결과의 카드 ID, 학습 일정 또는 복습 기록 수가 예상과 달라 저장을 중단했습니다.")
    saved.note_types = [by_id[item.id] for item in expected.note_types]


def _snapshot_workspace(package: DeckPackage, target: Path) -> DeckPackage:
    """Check write constraints and isolate the IDs assigned during a snapshot."""
    _check_source_revision(package)
    if package.card_recoveries:
        protected = {path for path, _ in package.card_recoveries.values()}
        if target.resolve() in {path.resolve() for path in protected}:
            raise ValueError("카드 제거 전 복구본을 덮어쓸 수 없습니다. 다른 저장 위치를 선택해 주세요.")
    _check_media_keys(package.media.keys() | package.pending_media.keys() | package.removed_media)
    # Staged media paths belong to the original session even if a snapshot fails.
    return replace(
        package,
        note_types=[replace(item) for item in package.note_types],
        note_ids=package.note_ids.copy(),
        note_guids=package.note_guids.copy(),
        note_tags=package.note_tags.copy(),
        removed_note_type_ids=package.removed_note_type_ids.copy(),
    )


def _updated_collection(package: DeckPackage, source: zipfile.ZipFile) -> bytes:
    with _collection_file(source, package.database_name) as database:
        write_collection(database, package)
        payload = database.read_bytes()
    return _compress_anki21b(payload) if package.database_name.endswith(".anki21b") else payload


def _write_candidate(package: DeckPackage, candidate: Path) -> None:
    """Close all handles before reopening the candidate or replacing an APKG on Windows."""
    with zipfile.ZipFile(package.source) as source:
        database = _updated_collection(package, source)
        with zipfile.ZipFile(candidate, "w", zipfile.ZIP_DEFLATED) as output:
            write_archive_contents(package, source, output, database)


@contextmanager
def _snapshot_candidate(target: Path) -> Iterator[Path]:
    """Place the candidate beside the destination so the final move is atomic."""
    candidate: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent,
            prefix=".anki-helper-",
            suffix=".apkg",
            delete=False,
        ) as temporary:
            candidate = Path(temporary.name)
        yield candidate
    finally:
        if candidate is not None:
            candidate.unlink(missing_ok=True)


def write_apkg_snapshot(package: DeckPackage, target: Path, *, backup: bool = False) -> tuple[DeckPackage, Path | None]:
    """Write and verify a complete snapshot without consuming the active workspace."""
    working = _snapshot_workspace(package, target)
    with _snapshot_candidate(target) as candidate:
        _write_candidate(working, candidate)
        saved = read_apkg(candidate)
        _verify_snapshot(working, saved)
        _check_source_revision(working)
        backup_path = _backup_source(working.source) if backup else None
        _check_source_revision(working)
        candidate.replace(target)
    saved.source = target
    saved.source_revision = _file_revision(target)
    return saved, backup_path


def save_apkg(
    package: DeckPackage, destination: str | Path | None = None, *, backup: bool = True
) -> tuple[Path, Path | None]:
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


def _save_card_recovery(package: DeckPackage, card_ids: list[int], *, deleting_notes: bool = False) -> None:
    if not card_ids and not deleting_notes:
        return
    # The previous APKG on disk may not include current edits, or may be an
    # ephemeral workbook. Save a verified pre-change snapshot outside rotation.
    try:
        path = _backup_dir() / f"before-card-change-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:12]}.apkg"
        saved, _ = write_apkg_snapshot(package, path)
    except (OSError, ValueError, ApkgReadError, sqlite3.DatabaseError, zipfile.BadZipFile) as exc:
        raise ValueError(f"카드 제거 전 복구본을 만들 수 없어 작업을 중단했습니다. {exc}") from exc
    assert saved.source_revision is not None
    # A note may already have lost siblings in a pending template change.
    # Preserve their earlier recovery, since the new snapshot cannot restore them.
    present = {card.id for cards in saved.card_index.by_note.values() for card in cards}
    if any(cid not in present and cid not in package.card_recoveries for cid in card_ids):
        raise ValueError("제거할 카드가 복구본에 포함되지 않아 작업을 중단했습니다.")
    package.card_recoveries.update({cid: (path, saved.source_revision) for cid in card_ids if cid in present})
    package.recovery_path = path
    package.confirmation_nonce = uuid4().hex
