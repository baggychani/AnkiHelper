"""Card safety checks that also run without the optional Anki engine."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

from anki_helper import anki_package as apkg
from anki_helper import backend
from anki_helper.card_sync import card_counts


def _cards(package):
    return {c.id: c for cards in package.card_index.by_note.values() for c in cards}


class CardSyncTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch("anki_helper.package_io._backup_dir", return_value=self.root))
        self.package = apkg.create_package_from_table(
            ["Front", "Back"],
            [["sun", "해"], ["moon", "달"]],
            deck_name="Lang::A",
            note_type_name="Pair",
            front_field=0,
            back_field=1,
        )
        self.path = self.package.source
        self.stack.callback(self.path.unlink, missing_ok=True)
        self.single = self.root / "single.ankidesign"
        item = self.package.note_types[0]
        apkg.export_ankidesign(self.package, item, self.single)
        dest = apkg.save_as_note_type(self.package, item, "Single", move_cards=False)
        dest.notes = []
        item.templates.append(apkg.Template("Reverse", "{{Back}}", "{{Front}}"))
        apkg.save_apkg(self.package, backup=False)
        self.pair, self.dest = self.package.note_types
        self.api = f"/api/note-types/{self.pair.id}"
        self.original = self.path.read_bytes()

    def _open(self):
        client = self.stack.enter_context(TestClient(backend.app))
        response = client.post("/api/packages/open", json={"path": str(self.path)})
        response.raise_for_status()
        self.assertEqual(response.json()["note_types"][0]["card_count"], 4)
        return client

    def _confirm(self, client, route, payload):
        result = client.post(self.api + route, json=payload)
        self.assertEqual(result.status_code, 409, result.text)
        detail = result.json()["detail"]
        self.assertEqual(detail["code"], "card_removal")
        self.assertEqual(detail["cards"], 2)
        self.assertEqual(detail["reviewed_cards"], 0)
        self.assertEqual(detail["reviews"], 0)
        return dict(payload, confirmation_token=detail["token"])

    def test_move_checks_inputs_and_never_changes_original_before_save(self):
        client = self._open()
        url = self.api + "/move-notes"
        payload = {"destination_id": self.dest.id, "mapping": {"0": 0, "1": 1}}
        for bad in [{"0": 0, "1": 0}, {"-1": 0}, {"0": 2}, {"1": False}]:
            res = client.post(url, json=dict(payload, mapping=bad))
            self.assertIn(res.status_code, [400, 422])
        confirmed = self._confirm(client, "/move-notes", payload)
        client.patch(self.api + "/notes/0/fields/1", json={"value": "태양"}).raise_for_status()
        fresh = self._confirm(client, "/move-notes", confirmed)
        self.assertNotEqual(fresh, confirmed)
        self._confirm(client, "/move-notes", dict(fresh, mapping={"0": 1, "1": 0}))
        with patch("anki_helper.package_io.write_apkg_snapshot", side_effect=OSError("disk full")):
            failure = client.post(url, json=fresh)
        self.assertEqual(failure.status_code, 400)
        self.assertIn("복구본", failure.json()["detail"])
        self.assertEqual(list(self.root.glob("*.apkg")), [])
        items = client.get("/api/workspace").json()["note_types"]
        self.assertEqual([t["card_count"] for t in items], [4, 0])
        moved = client.post(url, json=fresh)
        moved.raise_for_status()
        self.assertEqual(moved.json()["moved"], 2)
        workspace = moved.json()["workspace"]
        self.assertEqual([t["card_count"] for t in workspace["note_types"]], [0, 2])
        recovered = apkg.read_apkg(workspace["recovery_path"])
        self.assertEqual(_cards(recovered), _cards(self.package))
        self.assertEqual(recovered.note_types[0].notes[0][1], "태양")
        self.assertIsNone(client.get("/api/workspace").json()["recovery_path"])
        self.assertEqual(self.path.read_bytes(), self.original)
        client.post("/api/packages/save", json={}).raise_for_status()
        saved = apkg.read_apkg(self.path)
        self.assertEqual(_cards(saved), {k: c for k, c in _cards(self.package).items() if c.ordinal == 0})
        self.assertEqual(saved.note_ids[self.dest.id], self.package.note_ids[self.pair.id])

    def test_design_guards_against_overwritten_missing_or_modified_recovery(self):
        client = self._open()
        payload = self._confirm(client, "/ankidesign", {"path": str(self.single)})
        result = client.post(self.api + "/ankidesign", json=payload)
        result.raise_for_status()
        self.assertEqual(result.json()["note_types"][0]["card_count"], 2)
        recovery = Path(result.json()["recovery_path"])
        original = recovery.read_bytes()
        self.assertEqual(client.post("/api/packages/copy", json={"path": str(recovery)}).status_code, 400)
        self.assertEqual(recovery.read_bytes(), original)
        other = recovery.with_suffix(".moved")
        recovery.rename(other)
        missing = client.post("/api/packages/save", json={})
        self.assertEqual(missing.status_code, 400)
        self.assertIn("복구본", missing.json()["detail"])
        other.rename(recovery)
        recovery.write_bytes(original + b"external edit")
        self.assertEqual(client.post("/api/packages/save", json={}).status_code, 400)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_failed_recovery_preserves_staged_design_media_and_original_templates(self):
        audio = self.root / "old.mp3"
        audio.write_bytes(b"old")
        self.package.media["0"] = audio.name
        self.package.pending_media["0"] = audio
        design = apkg.read_ankidesign(self.single)
        design.media = {audio.name: b"new"}
        args = self.package, self.pair, design, {}
        with self.assertRaises(apkg.CardRemovalRequired) as caught:
            apkg.apply_ankidesign(*args, overwrite_media=True)
        with patch("anki_helper.package_io.write_apkg_snapshot", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(ValueError, "복구본"):
                apkg.apply_ankidesign(*args, overwrite_media=True, confirmation_token=caught.exception.detail["token"])
        self.assertEqual(audio.read_bytes(), b"old")
        self.assertEqual(self.package.pending_media, {"0": audio})
        self.assertEqual(len(self.pair.templates), 2)
        self.assertFalse(self.package.card_recoveries)

    def test_consecutive_reductions_keep_each_previous_recovery(self):
        double = self.root / "double.ankidesign"
        apkg.export_ankidesign(self.package, self.pair, double)
        self.pair.templates.append(apkg.Template("Third", "{{Front}}", "{{Back}}"))
        apkg.save_apkg(self.package, backup=False)
        original = self.path.read_bytes()
        paths = []
        for design_path in [double, self.single]:
            design = apkg.read_ankidesign(design_path)
            args = self.package, self.package.note_types[0], design, {}
            with self.assertRaises(apkg.CardRemovalRequired) as caught:
                apkg.apply_ankidesign(*args, overwrite_media=False)
            self.assertEqual(caught.exception.detail["cards"], 2)
            apkg.apply_ankidesign(*args, overwrite_media=False, confirmation_token=caught.exception.detail["token"])
            paths.append(self.package.recovery_path)
        self.assertEqual([len(_cards(apkg.read_apkg(p))) for p in paths], [6, 4])
        apkg.save_apkg(self.package, self.root / "reduced.apkg", backup=False)
        self.assertEqual(len(_cards(apkg.read_apkg(self.root / "reduced.apkg"))), 2)
        paths[0].rename(self.root / "earlier.moved")
        with self.assertRaisesRegex(ValueError, "복구본"):
            apkg.save_apkg(self.package, backup=False)
        self.assertEqual(self.path.read_bytes(), original)

    def _modify_database(self, change):
        with ZipFile(self.path) as archive:
            payload = {name: archive.read(name) for name in archive.namelist()}
        database = self.root / "collection.anki2"
        database.write_bytes(payload["collection.anki2"])
        with closing(sqlite3.connect(database)) as db, db:
            change(db)
        payload["collection.anki2"] = database.read_bytes()
        with ZipFile(self.path, "w") as archive:
            for name, data in payload.items():
                archive.writestr(name, data)
        return apkg.read_apkg(self.path)

    def test_partial_export_css_only_and_edited_note_and_filtered_deck(self):
        def change(db):
            db.execute("DELETE FROM cards WHERE ord=1")
            db.execute("UPDATE cards SET odid=did,did=99,odue=17,due=456,flags=5")

        package = self._modify_database(change)
        originals = _cards(package)
        package.note_types[0].css = "body {}"
        apkg.save_apkg(package, backup=False)
        self.assertEqual(_cards(package), originals)
        package.note_types[0].notes[0][1] = "태양"
        self.assertEqual(card_counts(package, package.note_types[0]), (3, 0))
        apkg.save_apkg(package, backup=False)
        cards = _cards(package)
        self.assertEqual(len(cards), 3)
        (added,) = (c for k, c in cards.items() if k not in originals)
        self.assertEqual(
            (added.did, added.due, added.flags, added.original_deck), (next(iter(originals.values())).home, 17, 0, 0)
        )
        apkg.save_apkg(package, backup=False)
        self.assertEqual(_cards(package), cards)

    def test_new_sibling_obeys_template_override_and_keeps_original_card(self):
        def change(db):
            db.execute("DELETE FROM cards WHERE ord=1")
            models, decks = (json.loads(col) for col in db.execute("SELECT models,decks FROM col").fetchone())
            models[self.pair.id]["tmpls"][1]["did"] = 17
            decks["17"] = {"id": 17, "name": "Lang::Override"}
            db.execute("UPDATE col SET models=?,decks=?", (json.dumps(models), json.dumps(decks)))

        package = self._modify_database(change)
        originals = _cards(package)
        package.note_types[0].templates[1].front = "{{text:Back}}"
        apkg.save_apkg(package, backup=False)
        cards = _cards(package)
        self.assertEqual({k: c for k, c in cards.items() if c.ordinal == 0}, originals)
        self.assertEqual([c.did for c in cards.values() if c.ordinal == 1], [17, 17])

    def test_originals_and_copies_keep_their_own_rows_tags_and_cards(self):
        package = self._modify_database(lambda db: db.execute("UPDATE notes SET tags=' tag '"))
        originals = _cards(package)
        source = package.note_types[0]
        copy = apkg.save_as_note_type(package, source, "Copies", move_cards=False)
        copy.notes[0][0] = "copy"
        apkg.move_notes_between_types(package, source, copy)
        apkg.save_apkg(package, backup=False)
        copied = next(t for t in package.note_types if t.name == "Copies")
        self.assertEqual(package.note_tags[copied.id], ["tag"] * 4)
        self.assertEqual(len(_cards(package)), 8)
        self.assertEqual({k: c for k, c in _cards(package).items() if k in originals}, originals)
        rows = dict(zip(package.note_ids[copied.id], copied.notes))
        first = min(c.nid for c in originals.values())
        self.assertEqual(rows[first][0], "sun")
        self.assertIn(["copy", "해"], copied.notes)

    def test_re_adding_reverse_after_save_assigns_fresh_card_ids(self):
        old = _cards(self.package)
        design = apkg.read_ankidesign(self.single)
        args = self.package, self.pair, design, {}
        with self.assertRaises(apkg.CardRemovalRequired) as caught:
            apkg.apply_ankidesign(*args, overwrite_media=False)
        apkg.apply_ankidesign(*args, overwrite_media=False, confirmation_token=caught.exception.detail["token"])
        apkg.save_apkg(self.package, backup=False)
        self.package.note_types[0].templates.append(apkg.Template("Reverse", "{{Back}}", "{{Front}}"))
        apkg.save_apkg(self.package, backup=False)
        saved = _cards(self.package)
        self.assertEqual(len(saved), 4)
        self.assertEqual(set(saved) & set(old), {k for k, c in old.items() if c.ordinal == 0})

    def test_existing_empty_cards_are_counted_and_retained(self):
        old = _cards(self.package)
        self.pair.notes[0][1] = ""
        self.assertEqual(card_counts(self.package, self.pair), (4, 1))
        apkg.save_apkg(self.package, backup=False)
        self.assertEqual(_cards(self.package), old)
        self.assertEqual(card_counts(self.package, self.package.note_types[0]), (4, 1))
