"""Workspace lifecycle, selection and response data for a single FastAPI app."""

from __future__ import annotations

import secrets
import tempfile
from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from .attachments import Session
from .bulk_edit import destination_decks
from .edit_history import BulkHistory
from .media_history import MediaHistory
from .card_sync import plans
from .models import DeckPackage, NoteType
from .organization import deck_names


@dataclass(slots=True)
class BackendState:
    """Mutable workspace owned by one desktop-app instance."""

    package: DeckPackage | None = None
    selected_note_type_id: str | None = None
    requires_save_as: bool = False
    bulk: BulkHistory = dataclass_field(default_factory=BulkHistory)
    media_history: MediaHistory = dataclass_field(default_factory=MediaHistory)
    attachments: Session = dataclass_field(default_factory=Session)
    preview_token: str = dataclass_field(default_factory=lambda: secrets.token_urlsafe(32))

    def activate(self, package: DeckPackage, *, requires_save_as: bool, selected_index: int = 0) -> None:
        """Replace a workspace only after the new package was read or verified."""
        selected = package.note_types[selected_index].id if package.note_types else None
        previous = self.package
        self.media_history.clear()
        self.package = package
        self.bulk = BulkHistory()
        self.requires_save_as = requires_save_as
        self.selected_note_type_id = selected
        self.preview_token = secrets.token_urlsafe(32)
        if previous is not package:
            _cleanup_ephemeral_package(previous)
            self.attachments.close()

    def close(self) -> None:
        self.media_history.clear()
        _cleanup_ephemeral_package(self.package)
        self.attachments.close()
        self.package = None
        self.bulk = BulkHistory()
        self.selected_note_type_id = None
        self.requires_save_as = False

    def require_package(self) -> DeckPackage:
        if self.package is None:
            raise HTTPException(status_code=404, detail="먼저 APKG 파일을 열어주세요.")
        return self.package

    def note_type(self, note_type_id: str) -> NoteType:
        for note_type in self.require_package().note_types:
            if note_type.id == note_type_id:
                return note_type
        raise HTTPException(status_code=404, detail="노트 타입을 찾지 못했습니다.")

    def data(self, *, recovery_path: Path | None = None) -> dict | None:
        package = self.package
        if package is None:
            return None
        selected = next((item for item in package.note_types if item.id == self.selected_note_type_id), None)
        return {
            "bulk_history": self.bulk.status(package, selected) if selected else {},
            "media_history": self.media_history.status(),
            "source": str(package.source),
            "source_name": package.display_name or package.source.name,
            "media_count": len(package.media),
            "note_types": [_note_type_data(note_type, package) for note_type in package.note_types],
            "recovery_path": str(recovery_path) if recovery_path else None,
            "selected_note_type_id": self.selected_note_type_id,
            "requires_save_as": self.requires_save_as,
        }


async def get_workspace(request: Request) -> BackendState:
    return request.app.state.workspace


Workspace = Annotated[BackendState, Depends(get_workspace)]


def _note_type_data(note_type: NoteType, package: DeckPackage) -> dict:
    total = blank = 0
    decks = []
    tags = package.note_tags.get(note_type.id, [])
    for plan in plans(package, note_type):
        total += len(plan.keep) + len(plan.add)
        blank += plan.blank
        decks.append(deck_names(package, note_type, plan))
    return {
        "decks": destination_decks(package, note_type),
        "row_decks": decks,
        "tags": [tags[pos].split() if pos < len(tags) else [] for pos in range(len(note_type.notes))],
        "is_cloze": note_type.is_cloze,
        "card_count": total,
        "blank_card_count": blank,
        "id": note_type.id,
        "name": note_type.name,
        "fields": [field.public() for field in note_type.fields],
        "templates": [asdict(template) for template in note_type.templates],
        "css": note_type.css,
        "notes": note_type.notes,
    }


def _cleanup_ephemeral_package(package: DeckPackage | None) -> None:
    """Remove only package copies that this process staged in the temp directory."""
    if package is None:
        return
    for staged_path in package.pending_media.values():
        staged_path.unlink(missing_ok=True)
    package.pending_media.clear()
    if not package.owns_temporary_source:
        return
    source = package.source
    try:
        temporary_root = Path(tempfile.gettempdir()).resolve()
        if source.is_file() and temporary_root in source.resolve().parents:
            source.unlink(missing_ok=True)
    except OSError:
        pass
