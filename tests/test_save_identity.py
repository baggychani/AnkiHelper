from __future__ import annotations

import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from anki_helper.anki_package import (
    DeckPackage,
    _compress_anki21b,
    _decompress_anki21b,
    _protobuf_bytes_field,
    create_package_from_table,
    read_apkg,
    remove_note_type,
    save_apkg,
    save_as_note_type,
)


class SaveIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def _package(self, normalized: bool) -> DeckPackage:
        package = create_package_from_table(
            ["Front", "Back"],
            [["one", "하나"], ["two", "둘"]],
            deck_name="Numbers",
            note_type_name="Original",
            front_field=0,
            back_field=1,
        )
        self.addCleanup(package.source.unlink, missing_ok=True)
        if not normalized:
            return package

        # Exercise the normalized writer by moving metadata into its three tables.
        database = self.root / "normalized.anki2"
        with zipfile.ZipFile(package.source) as archive:
            database.write_bytes(archive.read(package.database_name))
        note_type = package.note_types[0]
        template = note_type.templates[0]
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""
                UPDATE col SET models='';
                CREATE TABLE notetypes (id INTEGER PRIMARY KEY, name TEXT, mtime_secs INTEGER, usn INTEGER, config BLOB);
                CREATE TABLE fields (ntid INTEGER, ord INTEGER, name TEXT, config BLOB, PRIMARY KEY (ntid, ord));
                CREATE TABLE templates (ntid INTEGER, ord INTEGER, name TEXT, mtime_secs INTEGER, usn INTEGER,
                                        config BLOB, PRIMARY KEY (ntid, ord));
            """)
            db.execute(
                "INSERT INTO notetypes VALUES (?, ?, 1, -1, ?)",
                (note_type.id, note_type.name, _protobuf_bytes_field(3, note_type.css.encode())),
            )
            db.executemany(
                "INSERT INTO fields VALUES (?, ?, ?, x'')",
                [(note_type.id, field.order, field.name) for field in note_type.fields],
            )
            config = _protobuf_bytes_field(1, template.front.encode()) + _protobuf_bytes_field(
                2, template.back.encode()
            )
            db.execute("INSERT INTO templates VALUES (?, 0, ?, 1, -1, ?)", (note_type.id, template.name, config))
            db.commit()
        with zipfile.ZipFile(package.source, "w") as archive:
            archive.writestr("collection.anki21b", _compress_anki21b(database.read_bytes()))
            archive.writestr("media", _compress_anki21b(b""))
        return read_apkg(package.source)

    def _identities(self, package: DeckPackage) -> list[tuple]:
        with zipfile.ZipFile(package.source) as archive:
            payload = archive.read(package.database_name)
        if package.database_name.endswith(".anki21b"):
            payload = _decompress_anki21b(payload)
        database = self.root / "check.anki2"
        database.write_bytes(payload)
        with closing(sqlite3.connect(database)) as db:
            return db.execute(
                "SELECT n.id, n.guid, c.id, c.ord, c.did FROM notes n JOIN cards c ON c.nid=n.id ORDER BY c.id"
            ).fetchall()

    def _revisions(self, package: DeckPackage) -> list[tuple]:
        with zipfile.ZipFile(package.source) as archive:
            payload = archive.read(package.database_name)
        database = self.root / "revisions.anki2"
        database.write_bytes(_decompress_anki21b(payload) if package.database_name.endswith(".anki21b") else payload)
        with closing(sqlite3.connect(database)) as db:
            return db.execute("SELECT id, mod, usn FROM notes ORDER BY id").fetchall()

    def test_only_edited_notes_receive_new_revisions_on_reimport(self) -> None:
        for normalized in (False, True):
            with self.subTest(normalized=normalized):
                package = self._package(normalized)
                before = self._revisions(package)
                with patch("anki_helper.collection_writer.datetime") as clock:
                    clock.now.return_value.timestamp.return_value = before[0][1] + 10
                    package.note_types[0].css += ".example { color: navy }"
                    save_apkg(package, backup=False)
                    self.assertEqual(before, self._revisions(package))
                    package.note_types[0].notes[0][1] = "edited"
                    save_apkg(package, backup=False)
                after = self._revisions(package)
                self.assertEqual(before[1], after[1])
                self.assertEqual((before[0][0], before[0][1] + 10, -1), after[0])

    def test_double_clone_then_delete_original_keeps_all_notes_and_cards(self) -> None:
        for normalized in (False, True):
            with self.subTest(normalized=normalized):
                package = self._package(normalized)
                original = package.note_types[0]
                before = self._identities(package)
                middle = save_as_note_type(package, original, "Middle")
                final = save_as_note_type(package, middle, "Final")
                final.notes[0][1] = "edited"
                remove_note_type(package, original.id)

                save_apkg(package, backup=False)
                saved = read_apkg(package.source)
                self.assertEqual(
                    {"Middle": [], "Final": [["one", "edited"], ["two", "둘"]]},
                    {item.name: item.notes for item in saved.note_types},
                )
                self.assertEqual(before, self._identities(saved))

    def test_failed_replace_preserves_workspace_for_retry(self) -> None:
        for normalized in (False, True):
            with self.subTest(normalized=normalized):
                package = self._package(normalized)
                original = package.note_types[0]
                before = self._identities(package)
                final = save_as_note_type(package, original, "Final")
                final.notes[1][1] = "edited"
                remove_note_type(package, original.id)
                workspace = deepcopy(package)
                source = package.source.read_bytes()

                with patch.object(Path, "replace", side_effect=PermissionError("destination busy")):
                    with self.assertRaises(PermissionError):
                        save_apkg(package, backup=False)
                self.assertEqual(source, package.source.read_bytes())
                self.assertEqual(workspace, package)

                save_apkg(package, backup=False)
                saved = read_apkg(package.source)
                self.assertEqual(["Final"], [item.name for item in saved.note_types])
                self.assertEqual([["one", "하나"], ["two", "edited"]], saved.note_types[0].notes)
                self.assertEqual(before, self._identities(saved))

    def test_removal_of_type_with_remaining_database_notes_aborts(self) -> None:
        for normalized in (False, True):
            with self.subTest(normalized=normalized):
                package = self._package(normalized)
                source = package.source.read_bytes()
                package.removed_note_type_ids.append(package.note_types[0].id)
                with self.assertRaises(ValueError):
                    save_apkg(package, backup=False)
                self.assertEqual(source, package.source.read_bytes())

    def test_save_does_not_overwrite_existing_tmp_neighbor(self) -> None:
        package = self._package(False)
        target = self.root / "output.apkg"
        neighbor = self.root / "output.apkg.tmp"
        neighbor.write_bytes(b"unrelated file")
        save_apkg(package, target, backup=False)
        self.assertTrue(neighbor.exists())
        self.assertEqual(b"unrelated file", neighbor.read_bytes())
        self.assertEqual(self._identities(package), self._identities(read_apkg(target)))
