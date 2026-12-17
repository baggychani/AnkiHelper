"""Anki 26.11 imports into the collection that originally exported each APKG."""

from __future__ import annotations

import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper import anki_package as apkg
from anki_helper import backend
from test_card_roundtrip import BASIC, _add, _collection, _export, _history, _type


@unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
class AnkiMergeTests(unittest.TestCase):
    def test_rename_alone_updates_existing_type_by_default(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                self._check_import(legacy, rename=True)

    def test_reorder_conflicts_by_default(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                self._check_import(legacy, rename=False)

    def test_merge_accepts_notes_but_keeps_local_field_order(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                self._check_import(legacy, rename=False, merge=True)

    def _check_import(self, legacy: bool, *, rename: bool, merge: bool = False):
        from anki.collection import ImportAnkiPackageRequest

        with tempfile.TemporaryDirectory() as directory, _collection() as col:
            source, target = Path(directory) / "source.apkg", Path(directory) / "edited.apkg"
            first = _add(col, BASIC, ["sun", "해"], review=0)
            second = _add(col, BASIC, ["moon", "달"], deck="Lang::B")
            model = first.note_type()
            field_ids = [field["id"] for field in model["flds"]]
            _export(col, source, legacy)

            with TestClient(backend.app) as client:
                client.post("/api/packages/open", json={"path": str(source)}).raise_for_status()
                url = f"/api/note-types/{model['id']}/fields/0"
                if rename:
                    client.patch(url, json={"name": "단어"}).raise_for_status()
                else:
                    client.post(url + "/reorder", json={"new_order": 1}).raise_for_status()
                # Guarantee that the edit is newer even on a sub-second round trip.
                saved_mod = col.db.scalar("SELECT max(mod) FROM notes")
                with patch("anki_helper.collection_writer.datetime") as clock:
                    clock.now.return_value.timestamp.return_value = max(model["mod"], saved_mod) + 10
                    client.post("/api/packages/copy", json={"path": str(target)}).raise_for_status()

            saved = apkg.read_apkg(target)
            item = _type(saved, BASIC)
            self.assertEqual([f.name for f in item.fields], ["단어", "Back"] if rename else ["Back", "Front"])
            self.assertEqual(item.sort_field, 0 if rename else 1)
            rows = dict(zip(saved.note_ids[item.id], item.notes, strict=True))
            for note in (first, second):
                self.assertEqual(rows[note.id], note.fields if rename else note.fields[::-1])

            # This third note and its review exist only in the receiving collection.
            local = _add(col, BASIC, ["star", "별"], deck="Lang::C", review=0)
            notes = {note.id: (note.guid, list(note.fields)) for note in (first, second, local)}
            history = _history(col)
            self.assertEqual(len(history[1]), 2)
            request = ImportAnkiPackageRequest(package_path=str(target))
            self.assertFalse(request.options.merge_notetypes)
            if merge:
                request.options.merge_notetypes = True
            log = col.import_anki_package(request).log
            col.models._clear_cache()

            self.assertEqual(log.found_notes, 2)
            self.assertEqual(len(log.conflicting), 0 if rename or merge else 2)
            self.assertEqual(len(log.updated), 2 if merge else 0)
            self.assertEqual(len(log.duplicate), 2 if rename else 0)
            self.assertCountEqual(col.find_notes(""), notes.keys())
            self.assertEqual(_history(col), history)
            for nid, (guid, fields) in notes.items():
                restored = col.get_note(nid)
                self.assertEqual((restored.guid, restored.fields), (guid, fields))
                self.assertEqual(restored.keys(), ["단어" if rename else "Front", "Back"])
                actual = restored.note_type()
                self.assertEqual(actual["id"], model["id"])
                self.assertEqual([field["id"] for field in actual["flds"]], field_ids)
                self.assertEqual(actual["tmpls"][0]["qfmt"], "{{단어}}" if rename else "{{Front}}")
                # Anki keeps local field order on merge but applies the incoming
                # sort index literally. Even the local-only note then sorts by Back.
                sort_index = 1 if merge else 0
                self.assertEqual(actual["sortf"], sort_index)
                self.assertEqual(col.db.scalar("SELECT sfld FROM notes WHERE id=?", nid), fields[sort_index])
