"""Shared card, note and package data. No I/O or application state."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from uuid import uuid4

from .apkg_codec import _protobuf_parts


@dataclass(frozen=True, slots=True)
class Card:
    id: int
    nid: int
    did: int
    ordinal: int
    mod: int
    usn: int
    kind: int
    queue: int
    due: int
    interval: int
    factor: int
    reps: int
    lapses: int
    left: int
    original_due: int
    original_deck: int
    flags: int
    data: str
    reviews: int

    @property
    def home(self) -> int:
        return self.original_deck or self.did

    @property
    def reviewed(self) -> bool:
        return bool(self.reviews or self.reps or self.kind)


@dataclass(slots=True)
class CardIndex:
    by_note: dict[int, list[Card]] = dataclass_field(default_factory=dict)
    rows: dict[int, tuple[str, tuple[str, ...], str]] = dataclass_field(default_factory=dict)
    layouts: dict[str, tuple] = dataclass_field(default_factory=dict)
    decks: dict[int, str] = dataclass_field(default_factory=dict)
    filtered_decks: set[int] = dataclass_field(default_factory=set)
    original_blanks: dict[int, int] = dataclass_field(default_factory=dict)


@dataclass(slots=True)
class Field:
    name: str
    order: int
    # Store the original identity across renames, moves, clones and name reuse.
    source_name: str | None = dataclass_field(default=None, repr=False, compare=False)
    config: dict | bytes | None = dataclass_field(default=None, repr=False, compare=False)

    def public(self) -> dict[str, str | int]:
        data: dict[str, str | int] = {"name": self.name, "order": self.order}
        if self.protected:
            data["protected"] = True
        return data

    @property
    def protected(self) -> bool:
        if isinstance(self.config, dict):
            return bool(self.config.get("preventDeletion"))
        numbers: dict[int, int] = {}
        if self.config:
            _protobuf_parts(self.config, numbers)
        return bool(numbers.get(11))


@dataclass(slots=True)
class Template:
    name: str
    front: str
    back: str


@dataclass(slots=True)
class NoteType:
    id: str
    name: str
    fields: list[Field]
    templates: list[Template]
    css: str
    notes: list[list[str]]
    source_id: str | None = None
    is_cloze: bool = False
    sort_field: int = 0
    deck_overrides: dict[int, int] = dataclass_field(default_factory=dict)
    # Unsaved copies have no note or card IDs. Keep only their home deck by row.
    copy_decks: dict[int, int] = dataclass_field(default_factory=dict)
    original_stock_kind: int | None = None
    # Keep new rows identifiable even when several copies are exported before the first save.
    pending_guids: dict[int, str] = dataclass_field(default_factory=dict)
    # An explicit move covers every existing or newly generated card for this row.
    moved_decks: dict[int, int] = dataclass_field(default_factory=dict)


@dataclass(slots=True)
class DeckPackage:
    source: Path
    note_types: list[NoteType]
    media: dict[str, str]
    archive_entries: set[str]
    database_name: str
    note_ids: dict[str, list[int | None]]
    removed_note_type_ids: list[str] = dataclass_field(default_factory=list)
    display_name: str | None = None
    pending_media: dict[str, Path] = dataclass_field(default_factory=dict)
    removed_media: set[str] = dataclass_field(default_factory=set)
    # Anki's {{Tags}} and {{Deck}} come from the notes/cards tables rather than
    # from a note type, so the preview keeps them beside the parsed note types.
    note_tags: dict[str, list[str]] = dataclass_field(default_factory=dict)
    deck_name: str | None = None
    source_revision: tuple[int, int, int] | None = None
    owns_temporary_source: bool = False
    card_index: CardIndex = dataclass_field(default_factory=CardIndex)
    card_recoveries: dict[int, tuple[Path, tuple[int, int, int]]] = dataclass_field(default_factory=dict)
    recovery_path: Path | None = None
    confirmation_nonce: str = dataclass_field(default_factory=lambda: uuid4().hex, repr=False)
    media_sizes: dict[str, int] = dataclass_field(default_factory=dict, repr=False, compare=False)
    media_order: list[tuple[str, str]] = dataclass_field(default_factory=list, repr=False, compare=False)
    media_payloads: dict[str, bytes] = dataclass_field(default_factory=dict, repr=False, compare=False)
    media_etags: dict[str, str] = dataclass_field(default_factory=dict, repr=False, compare=False)
    note_guids: dict[int, str] = dataclass_field(default_factory=dict)
    # Only explicit row deletions may remove original notes from the archive.
    deleted_note_ids: set[int] = dataclass_field(default_factory=set)
    # New normal deck names live in card_index.decks alongside existing destinations.
    new_deck_ids: set[int] = dataclass_field(default_factory=set)
