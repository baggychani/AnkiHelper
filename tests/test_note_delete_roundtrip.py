"""Deletion must be explicit, recoverable, and isolated from surviving cards."""

import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from anki_helper import anki_package as apkg
from anki_helper.edit_history import BulkHistory
from anki_helper.note_editing import CardRemovalRequired
from anki_helper.package_io import _save_card_recovery
from anki_helper.row_editing import plan_rows
from test_card_roundtrip import REVERSED, _add, _collection, _database, _export, _history, _type


def _stage_delete(package, item, pos):
    nid = package.note_ids[item.id].pop(pos)
    package.deleted_note_ids.add(nid)
    package.note_tags[item.id].pop(pos)
    item.notes.pop(pos)


class NoteDeleteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        backup = patch("anki_helper.package_io._backup_dir", return_value=self.root)
        backup.start()
        self.addCleanup(backup.stop)
        self.package = apkg.create_package_from_table(
            ["Front", "Back"], [["sun", "해"], ["moon", "달"]],
            deck_name="Lang::A", note_type_name="Pair", front_field=0, back_field=1,
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        self.item = self.package.note_types[0]
        self.last = self.package.note_ids[self.item.id][-1]
        self.card = self.package.card_index.by_note[self.last][0]

    def test_unconfirmed_or_conflicting_deletion_does_not_replace_original(self):
        original = self.package.source.read_bytes()
        self.package.deleted_note_ids.add(self.last)
        with self.assertRaisesRegex(ValueError, "남아"):
            apkg.save_apkg(self.package, backup=False)
        _stage_delete(self.package, self.item, -1)
        with self.assertRaisesRegex(ValueError, "카드 제거"):
            apkg.save_apkg(self.package, backup=False)
        self.assertEqual(self.package.source.read_bytes(), original)

    def test_deleted_ids_are_reserved_across_saves_and_copy_does_not_consume_edits(self):
        package = self.package
        _save_card_recovery(package, [self.card.id])
        _stage_delete(package, self.item, -1)
        target = self.root / "copy.apkg"
        apkg.save_apkg(package, target, backup=False)
        self.assertIn(self.last, package.note_guids)
        self.assertIn(self.last, package.card_index.by_note)
        self.assertEqual(package.deleted_note_ids, {self.last})
        with _database(target, package.database_name) as db:
            self.assertEqual(
                set(db.execute("SELECT oid,type,usn FROM graves")), {(self.card.id, 0, -1), (self.last, 1, -1)}
            )
        apkg.save_apkg(package, backup=False)
        self.assertFalse(package.deleted_note_ids)
        package.note_types[0].notes.append(["sea", "바다"])
        apkg.save_apkg(package, backup=False)
        self.assertNotIn(self.last, package.note_guids)
        self.assertNotIn(self.card.id, {card.id for group in package.card_index.by_note.values() for card in group})
        self.assertEqual(len(package.note_guids), 2)

    def test_reduced_sibling_keeps_earlier_recovery_and_empty_type_can_be_removed(self):
        package = self.package
        self.item.templates.append(apkg.Template("Reverse", "{{Back}}", "{{Front}}"))
        apkg.save_apkg(package, backup=False)
        item = package.note_types[0]
        originals = [card for group in package.card_index.by_note.values() for card in group]
        _save_card_recovery(package, [card.id for card in originals if card.ordinal == 1])
        earlier = package.recovery_path
        item.templates.pop()
        _save_card_recovery(package, [card.id for card in originals])
        for card in originals:
            expected = earlier if card.ordinal == 1 else package.recovery_path
            self.assertEqual(package.card_recoveries[card.id][0], expected)
        apkg.save_as_note_type(package, item, "Copy", move_cards=False)
        _stage_delete(package, item, 1)
        _stage_delete(package, item, 0)
        apkg.remove_note_type(package, item.id)
        apkg.save_apkg(package, backup=False)
        self.assertEqual([item.name for item in package.note_types], ["Copy"])
        self.assertTrue(package.card_index.by_note.keys().isdisjoint(card.nid for card in originals))

    @unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
    def test_duplicate_preserves_home_and_tags_with_fresh_unstudied_cards(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                source, target = self.root / "source.apkg", self.root / "duplicate.apkg"
                with _collection() as col:
                    note = _add(col, REVERSED, ["moon", "달"], "Lang::B", review=0)
                    note.tags = ["sky"]
                    col.update_note(note)
                    original = note.id
                    cards, log = _history(col)
                    _export(col, source, legacy)
                package = apkg.read_apkg(source)
                item = _type(package, REVERSED)
                edit = plan_rows(package, item, "duplicate", [0], None, None, None)
                BulkHistory().change(package, item, "apply", edit)
                apkg.save_apkg(package, target, backup=False)
                with _collection(target) as result:
                    current, history = _history(result)
                    self.assertEqual(history, log)
                    self.assertEqual({cid: current[cid] for cid in cards}, cards)
                    copies = [c for c in current.values() if c[0] != original]
                    self.assertEqual(len(copies), 2)
                    self.assertEqual({(c[2], c[3], c[4], c[8]) for c in copies}, {("Lang::B", 0, 0, 0)})
                    self.assertEqual(result.get_note(copies[0][0]).tags, ["sky"])
                    self.assertNotEqual(result.get_note(original).guid, result.get_note(copies[0][0]).guid)

    @unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
    def test_both_schemas_keep_surviving_schedule_and_all_reviews_in_recovery(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                source, target = self.root / "before.apkg", self.root / "after.apkg"
                with _collection() as col:
                    _add(col, REVERSED, ["sun", "해"], "Lang::A", review=1)
                    removed = _add(col, REVERSED, ["moon", "달"], "Lang::B", review=0).id
                    cards, log = _history(col)
                    _export(col, source, legacy)
                package = apkg.read_apkg(source)
                item = _type(package, REVERSED)
                rows = [package.note_ids[item.id].index(removed)]
                with self.assertRaises(CardRemovalRequired) as prompt:
                    plan_rows(package, item, "delete", rows, None, None, None)
                detail = prompt.exception.detail
                self.assertEqual((detail["cards"], detail["reviewed_cards"], detail["reviews"]), (2, 1, 1))
                edit = plan_rows(package, item, "delete", rows, None, None, detail["token"])
                history = BulkHistory()
                history.change(package, item, "apply", edit)
                history.change(package, item, "undo")
                history.change(package, item, "redo")
                apkg.save_apkg(package, target, backup=False)
                kept = {cid: card for cid, card in cards.items() if card[0] != removed}
                kept_log = [entry for entry in log if entry[1] in kept]
                with _collection(package.recovery_path) as restored:
                    self.assertEqual(_history(restored), (cards, log))
                with _collection(target) as result:
                    self.assertEqual((result.note_count(), result.card_count()), (1, 2))
                    self.assertEqual(_history(result), (kept, kept_log))
                with _database(target, package.database_name) as db:
                    self.assertEqual(db.execute("SELECT cid FROM revlog").fetchall(), [(kept_log[0][1],)])
                    self.assertEqual(db.execute("SELECT count(*) FROM notes WHERE id=?", (removed,)).fetchone(), (0,))
