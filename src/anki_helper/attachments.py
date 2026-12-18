"""Stage chosen folder files or generated speech before touching any note or archive."""

from __future__ import annotations

import hashlib
import html
import re
import secrets
import shutil
import tempfile
import unicodedata
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, StrictInt

from . import azure_speech
from .bulk_edit import Edit
from .edit_history import stamp
from .media import _media_bytes, _media_is_available, _media_type, _next_media_stored_name, media_health
from .models import DeckPackage, NoteType
from .package_io import _check_source_revision
from .speech_files import fingerprint, generated_signature, named_mp3, plain_text, reserve, safe_name, speech_name


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[StrictInt]
    source: StrictInt
    target: StrictInt
    kind: Literal["audio", "image", "speech"]
    folder: str = ""
    prefix: str = ""
    suffix: str = ""
    ignore_case: bool = False
    policy: Literal["empty", "append", "refresh"] = "empty"
    voice: str = ""
    gender: Literal["f", "m", "x"] = "f"
    rate: StrictInt = 0
    group: Literal["w", "p", "s"] = "w"
    label: StrictInt | None = None

    def validate_rows(self, item: NoteType) -> None:
        fields = [self.source, self.target] + ([] if self.label is None else [self.label])
        if (not self.rows or len(set(self.rows)) != len(self.rows)
                or any(not 0 <= pos < len(item.notes) for pos in self.rows)
                or any(not 0 <= col < len(item.fields) for col in fields)):
            raise ValueError("노트 범위와 필드를 다시 선택해 주세요.")
        if self.kind != "speech" and (not self.folder.strip() or self.policy == "refresh"):
            raise ValueError("연결할 폴더와 입력 방식을 확인하세요.")
        if self.source == self.target and self.policy != "append":
            raise ValueError("원문과 대상이 같으면 ‘기존 내용 뒤에 추가’를 선택하세요.")
        if any(c in self.prefix + self.suffix for c in "/\\\x00\x1f\r\n") or len(self.prefix.encode()) > 58:
            raise ValueError("파일명 접두사와 접미사를 확인하세요.")

    def key(self, text: str) -> str:
        text = unicodedata.normalize("NFC", text)
        return text.casefold() if self.ignore_case else text


@dataclass
class Task:
    name: str
    text: str
    digest: str
    source: Path | None = None
    ready: Path | None = None
    error: str = ""
    preview_audio: bytes | None = field(default=None, repr=False)


@dataclass
class AttachmentEdit(Edit):
    files: dict[str, Path] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)

    def matches(self, package: DeckPackage, item: NoteType, undo: bool) -> bool:
        if not super().matches(package, item, undo):
            return False
        return all(package.media.get(key) == name and _media_is_available(package, key)
                   for name, key in self.links.items())

    def apply(self, package: DeckPackage, item: NoteType, undo: bool) -> None:
        if undo:
            candidate = self.candidate(item, undo=True)
            # A later operation in another note type may now share the same file.
            original = item.notes
            item.notes = candidate.notes
            try:
                used = media_health(package)["references"] if self.files else {}
            finally:
                item.notes = original
            for name in self.files:
                if name in used:
                    continue
                stored = self.links.pop(name)
                package.pending_media.pop(stored)
                package.media.pop(stored)
                package.media_sizes.pop(stored, None)
                package.media_etags.pop(stored, None)
                package.media_payloads.pop(stored, None)
        else:
            existing = {name.casefold() for name in package.media.values()}
            adding = self.files.keys() - self.links.keys()
            if any(name.casefold() in existing or not self.files[name].is_file() for name in adding):
                raise ValueError("미디어 파일이 변경되었습니다. 연결할 파일을 다시 확인하세요.")
            start = int(_next_media_stored_name(package))
            for index, name in enumerate(sorted(adding), start):
                stored = str(index)
                package.media[stored] = name
                package.pending_media[stored] = self.files[name]
                self.links[name] = stored
        super().apply(package, item, undo)


@dataclass
class Plan:
    note_type: str
    before: bytes
    options: Options
    media: dict[str, str]
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    tasks: dict[str, Task] = field(default_factory=dict)
    entries: list[dict] = field(default_factory=list)
    unused: list[str] = field(default_factory=list)
    changes: dict[int, tuple[str, list[str]]] = field(default_factory=dict)
    reused: dict[str, str] = field(default_factory=dict)
    cursor: int = 0
    queue: list[Task] = field(default_factory=list)
    errors: list[Task] = field(default_factory=list)
    recent: list[Task] = field(default_factory=list)

    def preview(self) -> dict:
        self.queue = list(self.tasks.values())
        return {
            "token": self.token, "entries": self.entries, "unused": self.unused, "tasks": len(self.tasks),
            "characters": sum(len(t.text) for t in self.queue if t.source is None and t.preview_audio is None),
            "cached": sum(t.preview_audio is not None for t in self.queue), "updated": len(self.changes),
            "current": self.queue[0].text if self.queue else "",
        }

    def progress(self) -> dict:
        remaining = len(self.queue) - self.cursor
        return {
            "remaining": remaining, "done": len(self.tasks) - remaining - len(self.errors), "failed": len(self.errors),
            "errors": [f"{task.name} · {task.error}" for task in self.errors[:12]],
            "current": self.queue[self.cursor].text if remaining else "",
            "recent": [{"name": t.name, "text": t.text} for t in self.recent],
        }

    def retry(self) -> None:
        if self.cursor != len(self.queue):
            raise ValueError("남은 항목을 먼저 처리하세요.")
        self.queue, self.errors, self.cursor = self.errors, [], 0
        for task in self.queue:
            task.error = ""

    def step(self, directory: Path) -> None:
        # One remote request per step keeps the workspace lock interruptible between clips.
        limit = 1 if self.options.kind == "speech" else 32
        for task in self.queue[self.cursor:self.cursor + limit]:
            path = directory / (uuid4().hex + Path(task.name).suffix)
            try:
                if task.source:
                    if task.source.is_symlink() or not task.source.is_file():
                        raise ValueError("파일이 사라졌습니다. 폴더를 다시 확인해 주세요.")
                    shutil.copyfile(task.source, path)
                    if _digest(path) != task.digest:
                        raise ValueError("비교 이후 파일이 바뀌었습니다. 다시 비교하세요.")
                else:
                    voice = self.options.voice
                    audio = task.preview_audio or azure_speech.synthesize(task.text, voice, self.options.rate)
                    path.write_bytes(named_mp3(audio, task.text, voice, task.digest))
                    self.recent = [task, *self.recent[:2]]
                    task.preview_audio = None
                task.ready = path
            except (ValueError, OSError) as exc:
                path.unlink(missing_ok=True)
                task.error = str(exc) if isinstance(exc, ValueError) else "파일을 준비하지 못했습니다."
                self.errors.append(task)
            self.cursor += 1

    def edit(self, item: NoteType, allow_partial: bool) -> AttachmentEdit:
        if self.cursor != len(self.queue) or (self.errors and not allow_partial):
            raise ValueError("준비되지 않은 파일이 있습니다. 진행 상황을 확인하세요.")
        edit = AttachmentEdit(item.id, self.before, 0, len(item.notes))
        edit.files = {t.name: t.ready for t in self.tasks.values() if t.ready is not None}
        edit.links = self.reused.copy()
        edit.updated = {
            pos: (item.notes[pos][:], values)
            for pos, (name, values) in self.changes.items() if name in edit.files or name in edit.links
        }
        if not edit.updated:
            raise ValueError("반영할 미디어가 없습니다.")
        return edit


@dataclass
class Session:
    plan: Plan | None = None
    temp: tempfile.TemporaryDirectory | None = None

    def directory(self) -> Path:
        if self.temp is None:
            self.temp = tempfile.TemporaryDirectory(prefix="anki-helper-attachments-")
        return Path(self.temp.name)

    def discard(self) -> None:
        if self.plan:
            for task in self.plan.tasks.values():
                if task.ready:
                    task.ready.unlink(missing_ok=True)
        self.plan = None

    def close(self) -> None:
        self.plan = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None


def _digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as source:
        for data in iter(lambda: source.read(1024 * 1024), b""):
            result.update(data)
    return result.hexdigest()


def _proposed_name(options: Options, pos: int, values: list[str], text: str, key: str) -> str:
    label = plain_text(values[options.label]) if options.label is not None else ""
    return speech_name(text, options.voice, options.gender, options.group, pos, label, options.prefix, key)


def speech_sample(package: DeckPackage, item: NoteType, options: Options) -> dict:
    """Show one local example. Never scan the archive or replace the active batch."""
    options.validate_rows(item)
    if options.kind != "speech" or len(options.rows) != 1:
        raise ValueError("예시로 사용할 노트 하나를 선택하세요.")
    pos = options.rows[0]
    values = item.notes[pos] + [""] * (len(item.fields) - len(item.notes[pos]))
    text = plain_text(values[options.source])
    if not text:
        return {"text": "", "name": ""}
    key = fingerprint(text, options.voice, options.rate)
    name = _proposed_name(options, pos, values, text, key)
    return {"text": text[:azure_speech.MAX_PREVIEW],
            "name": reserve(name, {n.casefold() for n in package.media.values()}, key)}


def prepare(package: DeckPackage, item: NoteType, options: Options) -> Plan:
    options.validate_rows(item)
    _check_source_revision(package)
    plan = Plan(item.id, stamp(package, item), options, package.media.copy())
    speech = options.kind == "speech"
    files: dict[str, list[Path]] = defaultdict(list)
    matched: set[Path] = set()
    reserved = {name.casefold() for name in package.media.values()}
    existing = {name: stored for stored, name in package.media.items() if _media_is_available(package, stored)}
    generated: dict[str, str] = {}
    dedup: dict[str, str] = {}
    if not speech:
        directory = Path(options.folder)
        if not directory.is_dir():
            raise ValueError("선택한 폴더를 찾을 수 없습니다.")
        for path in directory.iterdir():
            if not path.is_symlink() and path.is_file() and _media_type(path.name) == options.kind:
                files[options.key(path.stem)].append(path)
    with zipfile.ZipFile(package.source) as archive:
        if speech:
            for name, stored in existing.items():
                if name.lower().endswith(".mp3"):
                    signature = generated_signature(_media_bytes(package, stored, archive))
                    if signature:
                        generated[name] = signature
                        dedup.setdefault(signature, name)
        for pos in sorted(options.rows):
            values = item.notes[pos] + [""] * (len(item.fields) - len(item.notes[pos]))
            text = plain_text(values[options.source])
            old = values[options.target]
            entry = {"row": pos + 1, "text": text, "name": "", "status": "skip", "reason": ""}
            plan.entries.append(entry)
            if not text:
                entry["reason"] = "원문 없음"
                continue
            source = None
            if not speech:
                candidates = files.get(options.key(options.prefix + text + options.suffix), [])
                matched.update(candidates)
                if len(candidates) != 1:
                    entry.update(status="ambiguous" if candidates else "missing",
                                 reason=", ".join(sorted(p.name for p in candidates)) if candidates else "일치 파일 없음")
                    continue
                source = candidates[0]
            current = re.fullmatch(r"\[sound:([^\]]+)\]", old.strip())
            previous = generated.get(current[1]) if current else None
            if old.strip() and options.policy != "append" and not (options.policy == "refresh" and previous):
                entry["reason"] = "기존 내용 보호"
                continue
            if speech:
                try:
                    azure_speech.validate_speech(text, options.voice, options.rate)
                except ValueError as exc:
                    entry["reason"] = str(exc)
                    continue
                key = digest = fingerprint(text, options.voice, options.rate)
                if previous == key:
                    entry["reason"] = "같은 원문과 음성"
                    continue
                name = dedup.get(key)
                if not name:
                    proposed = _proposed_name(options, pos, values, text, key)
                    name = reserve(proposed, reserved, key)
            else:
                key = str(source)
                name = dedup.get(key)
                if not name:
                    if source.stat().st_size == 0:
                        entry["reason"] = "빈 파일"
                        continue
                    digest = _digest(source)
                    proposed = safe_name(source.name)
                    stored = existing.get(proposed)
                    same = stored and hashlib.sha256(_media_bytes(package, stored, archive)).hexdigest() == digest
                    name = proposed if same else reserve(proposed, reserved, digest)
            entry["name"] = name
            markup = (f'<img src="{html.escape(name, quote=True)}">' if options.kind == "image"
                      else f"[sound:{name}]")
            if markup in old:
                entry["reason"] = "이미 연결됨"
                continue
            if name in existing:
                plan.reused[name] = existing[name]
            elif key not in plan.tasks:
                # Hold only cached hits for this reviewed plan so an eviction cannot
                # silently increase the number of characters sent to Azure.
                cached = azure_speech.cached_audio(text, options.voice, options.rate) if speech else None
                plan.tasks[key] = Task(name, text, digest, source, preview_audio=cached)
            dedup[key] = name
            values[options.target] = old + markup if options.policy == "append" else markup
            plan.changes[pos] = name, values
            entry.update(status="ready", reason="기존 파일 재사용" if name in existing else
                         "미리 듣기 재사용" if plan.tasks[key].preview_audio is not None else
                         "생성 음성 갱신" if previous else "새 음성" if speech else "파일 연결")
    plan.unused = sorted(p.name for paths in files.values() for p in paths if p not in matched)
    return plan
