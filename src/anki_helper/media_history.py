"""Undo media deletions without copying the original archive or holding file bytes."""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from .media import media_health, remove_media_files
from .models import DeckPackage


def _usage(references: dict) -> bytes:
    return hashlib.sha256(json.dumps(references, sort_keys=True, ensure_ascii=False).encode()).digest()


@dataclass
class Deletion:
    names: dict[str, str]
    staged: dict[str, Path]
    usage: bytes
    token: str = field(default_factory=lambda: secrets.token_urlsafe(18))

    def detach(self, package: DeckPackage) -> None:
        # All IDs were validated before changing the package. Take ownership of
        # staged copies before remove_media_files can unlink them.
        for key in self.staged:
            del package.pending_media[key]
        remove_media_files(package, list(self.names))
        package.removed_media.update(self.staged)

    def restore(self, package: DeckPackage) -> None:
        taken = {name.casefold() for name in package.media.values()}
        if self.names.keys() & package.media.keys() or any(name.casefold() in taken for name in self.names.values()):
            raise ValueError("같은 이름의 파일이 있습니다. 새 파일 이름을 바꾼 뒤 다시 복구하세요.")
        if any(not path.is_file() for path in self.staged.values()):
            raise ValueError("삭제한 파일의 임시 복사본을 찾을 수 없습니다.")
        package.media.update(self.names)
        package.pending_media.update(self.staged)
        package.removed_media.difference_update(self.names)

    def repeat(self, package: DeckPackage) -> None:
        if any(package.media.get(key) != name or package.pending_media.get(key) != self.staged.get(key)
               for key, name in self.names.items()):
            raise ValueError("이름이나 파일이 변경되어 다시 삭제할 수 없습니다.")
        references = media_health(package)["references"]
        if self.usage != _usage({key: references.get(name, []) for key, name in self.names.items()}):
            raise ValueError("파일 사용처가 달라졌습니다. 사용처를 확인하고 직접 삭제하세요.")
        self.detach(package)

    def dispose(self) -> None:
        for path in self.staged.values():
            path.unlink(missing_ok=True)


@dataclass
class MediaHistory:
    undo: list[Deletion] = field(default_factory=list)
    redo: list[Deletion] = field(default_factory=list)

    def status(self) -> dict:
        return {
            key: {"count": len(stack[-1].names), "token": stack[-1].token} if stack else None
            for key, stack in (("undo", self.undo), ("redo", self.redo))
        }

    def delete(self, package: DeckPackage, names: dict[str, str], references: dict) -> None:
        staged = {key: package.pending_media[key] for key in names if key in package.pending_media}
        entry = Deletion(names, staged, _usage(references))
        entry.detach(package)
        self.redo.clear()
        self.undo.append(entry)
        if len(self.undo) > 12:
            self.undo.pop(0).dispose()

    def change(self, package: DeckPackage, direction: str, token: str) -> None:
        backwards = direction == "undo"
        source, target = (self.undo, self.redo) if backwards else (self.redo, self.undo)
        if not source or token != source[-1].token:
            raise ValueError("삭제 이력이 달라졌습니다. 미디어 목록을 다시 확인하세요.")
        entry = source[-1]
        if backwards:
            entry.restore(package)
        else:
            entry.repeat(package)
        entry.token = secrets.token_urlsafe(18)
        target.append(source.pop())

    def clear(self) -> None:
        # Restored files in redo are owned by the package, not by this history.
        for entry in self.undo:
            entry.dispose()
        self.undo.clear()
        self.redo.clear()
