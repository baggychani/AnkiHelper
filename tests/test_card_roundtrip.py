"""Use anki==26.11 as a card-generation oracle. All collections are disposable."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from anki_helper import anki_package as apkg


BASIC = "Basic"
REVERSED = "Basic (and reversed card)"
OPTIONAL = "Basic (optional reversed card)"
CLOZE = "Cloze"


@contextmanager
def _collection(source: Path | None = None):
    from anki.collection import Collection, ImportAnkiPackageRequest

    original = Path.cwd()
    with tempfile.TemporaryDirectory() as directory:
        try:
            col = Collection(str(Path(directory) / "collection.anki2"))
            try:
                if source is not None:
                    request = ImportAnkiPackageRequest(package_path=str(source))
                    request.options.with_scheduling = True
                    col.import_anki_package(request)
                yield col
            finally:
                col.close()
        finally:
            # Some versions change cwd to the media folder while a collection is open.
            os.chdir(original)


def _add(col, model, fields, deck="Lang::A", review=None):
    note = col.new_note(col.models.by_name(model))
    note.fields = list(fields)
    col.add_note(note, col.decks.id(deck))
    if review is not None:
        card = next(card for card in note.cards() if card.ord == review)
        card.start_timer()
        col.sched.answerCard(card, 4)
    return note


def _export(col, path, legacy):
    from anki.collection import ExportAnkiPackageOptions

    col.export_anki_package(
        out_path=str(path),
        limit=None,
        options=ExportAnkiPackageOptions(legacy=legacy, with_scheduling=True, with_media=True),
    )


@contextmanager
def _database(path, name):
    with ZipFile(path) as archive:
        data = archive.read(name)
    with tempfile.TemporaryDirectory() as directory:
        database = Path(directory) / "saved.anki2"
        database.write_bytes(apkg._decompress_anki21b(data) if name.endswith(".anki21b") else data)
        with closing(sqlite3.connect(database)) as db:
            yield db


def _requirements(db, legacy, type_id):
    if legacy:
        models = json.loads(db.execute("SELECT models FROM col").fetchone()[0])
        return models[type_id]["req"]
    from anki.notetypes_pb2 import Notetype

    config = db.execute("SELECT config FROM notetypes WHERE id=?", (int(type_id),)).fetchone()[0]
    kinds = ("none", "any", "all")
    return [[r.card_ord, kinds[r.kind], list(r.field_ords)] for r in Notetype.Config.FromString(config).reqs]


def _type(package, name):
    return next(item for item in package.note_types if item.name == name)


def _history(col):
    # Anki assigns fresh deck IDs during import. Resolve them to full deck names.
    cards = {
        cid: (nid, ordinal, col.decks.name(did), *scheduling)
        for cid, nid, ordinal, did, *scheduling in col.db.all(
            "SELECT id,nid,ord,did,type,queue,due,ivl,factor,reps,lapses,left,odue,odid,flags,data FROM cards"
        )
    }
    return cards, col.db.all("SELECT id,cid,ease,ivl,lastIvl,factor,time,type FROM revlog ORDER BY id")


def _layout(col):
    """Compare the generated cards even when Anki remaps IDs in a new table deck."""
    empty = {cid for entry in col.get_empty_cards().notes for cid in entry.card_ids}
    return sorted(
        (
            tuple(note.fields),
            note.note_type()["type"],
            sorted((card.ord, col.decks.name(card.did), card.id in empty) for card in note.cards()),
        )
        for note in (col.get_note(nid) for nid in col.find_notes(""))
    )


@unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
class CardRoundTripTests(unittest.TestCase):
    def assert_history(self, col, before):
        old_cards, old_log = before
        cards, log = _history(col)
        self.assertTrue(old_log, "the source must include a real review")
        self.assertEqual(log, old_log)
        for cid, card in old_cards.items():
            self.assertEqual(cards.get(cid), card, f"card {cid} was dropped or rescheduled")
        for cid in cards.keys() - old_cards.keys():
            new = col.get_card(cid)
            self.assertEqual((new.type, new.queue, new.ivl, new.reps, new.lapses), (0, 0, 0, 0, 0))

    def test_move_to_reversed_keeps_each_subdeck_and_review_history(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                source, target = Path(directory) / "before.apkg", Path(directory) / "after.apkg"
                with _collection() as col:
                    _add(col, BASIC, ["sun", "해"], "Lang::A", review=0)
                    _add(col, BASIC, ["moon", "달"], "Lang::B")
                    _add(col, REVERSED, ["sea", "바다"], "Lang::A", review=1)
                    before = _history(col)
                    _export(col, source, legacy)
                package = apkg.read_apkg(source)
                moved = apkg.move_notes_between_types(
                    package, _type(package, BASIC), _type(package, REVERSED), {0: 0, 1: 1}
                )
                self.assertEqual(moved, 2)
                apkg.save_apkg(package, target, backup=False)
                with _collection(target) as fresh:
                    self.assert_history(fresh, before)
                    self.assertEqual((fresh.note_count(), fresh.card_count()), (3, 6))
                    self.assertFalse(fresh.get_empty_cards().report)
                    notes = [fresh.get_note(nid) for nid in fresh.find_notes("")]
                    self.assertCountEqual(
                        [note.fields for note in notes], [["sun", "해"], ["moon", "달"], ["sea", "바다"]]
                    )
                    for note in notes:
                        deck = "Lang::B" if note["Front"] == "moon" else "Lang::A"
                        self.assertEqual(len(note.note_type()["tmpls"]), 2)
                        self.assertCountEqual(
                            [(c.ord, fresh.decks.name(c.did)) for c in note.cards()], [(0, deck), (1, deck)]
                        )

    def test_copies_keep_individual_decks_but_do_not_inherit_reviews(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                source, target = Path(directory) / "before.apkg", Path(directory) / "after.apkg"
                with _collection() as col:
                    _add(col, BASIC, ["sun", "해"], "Lang::A", review=0)
                    _add(col, BASIC, ["moon", "달"], "Lang::B")
                    before = _history(col)
                    _export(col, source, legacy)
                package = apkg.read_apkg(source)
                copy = apkg.save_as_note_type(package, _type(package, BASIC), "Copies", move_cards=False)
                copy.templates.append(apkg.Template("Reverse", "{{Back}}", "{{Front}}"))
                apkg.save_apkg(package, target, backup=False)
                with _collection(target) as fresh:
                    self.assert_history(fresh, before)
                    self.assertEqual((fresh.note_count(), fresh.card_count()), (4, 6))
                    for nid in fresh.find_notes(""):
                        note = fresh.get_note(nid)
                        deck = "Lang::B" if note["Front"] == "moon" else "Lang::A"
                        self.assertEqual({fresh.decks.name(c.did) for c in note.cards()}, {deck})

    def test_move_to_basic_requires_confirmation_and_keeps_a_full_recovery_package(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, target = root / "before.apkg", root / "after.apkg"
                with _collection() as col:
                    _add(col, REVERSED, ["sun", "해"], "Lang::A", review=1)
                    _add(col, REVERSED, ["moon", "달"], "Lang::B", review=0)
                    _add(col, BASIC, ["sea", "바다"], "Lang::A")
                    cards, log = _history(col)
                    layout = _layout(col)
                    _export(col, source, legacy)
                kept = {cid: card for cid, card in cards.items() if card[1] == 0}
                kept_log = [entry for entry in log if entry[1] in kept]
                package = apkg.read_apkg(source)
                reverse, basic = _type(package, REVERSED), _type(package, BASIC)
                mapping = {0: 0, 1: 1}
                with patch("anki_helper.package_io._backup_dir", return_value=root):
                    with self.assertRaises(apkg.CardRemovalRequired) as caught:
                        apkg.move_notes_between_types(package, reverse, basic, mapping)
                    detail = caught.exception.detail
                    self.assertEqual((detail["cards"], detail["reviewed_cards"], detail["reviews"]), (2, 1, 1))
                    self.assertTrue(detail["token"])
                    self.assertEqual((len(reverse.notes), len(basic.notes)), (2, 1))
                    self.assertIsNone(package.recovery_path)
                    apkg.move_notes_between_types(package, reverse, basic, mapping, confirmation_token=detail["token"])
                    recovery = package.recovery_path
                    self.assertIsNotNone(recovery)
                    self.assertTrue(recovery.is_relative_to(root))
                    self.assertNotIn(recovery, (source, target))
                    self.assertTrue(recovery.is_file())
                    apkg.save_apkg(package, target, backup=False)
                with _collection(recovery) as restored:
                    self.assertEqual(_history(restored), (cards, log))
                    self.assertEqual(_layout(restored), layout)
                with _collection(target) as fresh:
                    self.assertEqual(_history(fresh), (kept, kept_log))
                    self.assertEqual((fresh.note_count(), fresh.card_count()), (3, 3))
                    self.assertTrue(
                        all(len(fresh.get_note(nid).note_type()["tmpls"]) == 1 for nid in fresh.find_notes(""))
                    )
                # Anki's importer may skip orphaned reviews. Check the archive itself too.
                with _database(target, package.database_name) as db:
                    reviews = db.execute("SELECT id,cid FROM revlog ORDER BY id").fetchall()
                self.assertEqual(reviews, [(entry[0], entry[1]) for entry in kept_log])

    def test_field_changes_match_anki_including_retained_empty_cards(self):
        cases = [
            (OPTIONAL, ["sun", "해", ""], ["moon", "달", "yes"], 2, "yes", ""),
            (
                CLOZE,
                ["{{c1::red}} {{c2::blue}}", ""],
                ["{{c1::sun}} {{c2::moon}}", ""],
                0,
                "{{c1::red}} {{c2::blue}} {{c3::gold}}",
                "{{c1::sun}}",
            ),
        ]
        for legacy in (True, False):
            for model, first, second, field, activate, remove in cases:
                with self.subTest(legacy=legacy, model=model), tempfile.TemporaryDirectory() as directory:
                    source, target = Path(directory) / "before.apkg", Path(directory) / "after.apkg"
                    with _collection() as col:
                        enabled = _add(col, model, first, "Lang::A")
                        disabled = _add(col, model, second, "Lang::B", review=1)
                        _add(col, model, first, "Lang::B")  # unchanged control
                        before = _history(col)
                        _export(col, source, legacy)
                        edits = {enabled.id: activate, disabled.id: remove}
                        for note in (enabled, disabled):
                            note.fields[field] = edits[note.id]
                            col.update_note(note)
                        expected = _layout(col)
                    package = apkg.read_apkg(source)
                    item = _type(package, model)
                    for nid, row in zip(package.note_ids[item.id], item.notes, strict=True):
                        if nid in edits:
                            row[field] = edits[nid]
                    apkg.save_apkg(package, target, backup=False)
                    with _collection(target) as fresh:
                        self.assert_history(fresh, before)
                        self.assertEqual(_layout(fresh), expected)

    def test_existing_collection_distinguishes_type_change_from_cloze_update(self):
        """Default Anki imports can skip a changed type even if its note is newer."""
        from anki.collection import ImportAnkiPackageRequest

        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory, _collection() as col:
                source, target = Path(directory) / "before.apkg", Path(directory) / "after.apkg"
                basic = _add(col, BASIC, ["sun", "해"], review=0)
                _add(col, REVERSED, ["moon", "달"])
                cloze = _add(col, CLOZE, ["{{c1::red}}", ""], review=0)
                before = _history(col)
                _export(col, source, legacy)
                package = apkg.read_apkg(source)
                apkg.move_notes_between_types(package, _type(package, BASIC), _type(package, REVERSED))
                _type(package, CLOZE).notes[0][0] += " {{c2::blue}}"
                with patch("anki_helper.collection_writer.datetime") as clock:
                    clock.now.return_value.timestamp.return_value = col.db.scalar("SELECT max(mod) FROM notes") + 10
                    apkg.save_apkg(package, target, backup=False)
                saved = apkg.read_apkg(target)
                self.assertEqual(len(saved.card_index.by_note[basic.id]), 2)
                self.assertEqual(len(saved.card_index.by_note[cloze.id]), 2)
                request = ImportAnkiPackageRequest(package_path=str(target))
                request.options.with_scheduling = True
                col.import_anki_package(request)
                self.assertEqual(col.get_note(basic.id).note_type()["name"], BASIC)
                self.assertEqual([c.ord for c in col.get_note(basic.id).cards()], [0])
                self.assertCountEqual([c.ord for c in col.get_note(cloze.id).cards()], [0, 1])
                self.assert_history(col, before)

    def test_table_deck_matches_stock_cloze_and_optional_reverse(self):
        cases = [
            (OPTIONAL, [["sun", "해", ""], ["moon", "달", "yes"]]),
            (CLOZE, [["{{c1::sun}} {{c3::moon}} {{c1::sea}}", "extra"], ["{{c2::blue}}", ""]]),
        ]
        for legacy in (True, False):
            for model, rows in cases:
                with self.subTest(legacy=legacy, model=model), tempfile.TemporaryDirectory() as directory:
                    source = Path(directory) / "template.apkg"
                    with _collection() as col:
                        for row in rows:
                            _add(col, model, row, "New")
                        expected = _layout(col)
                        _export(col, source, legacy)
                    package = apkg.read_apkg(source)
                    template = _type(package, model)
                    created = apkg.create_package_from_table(
                        [f.name for f in template.fields],
                        rows,
                        deck_name="New",
                        note_type_name=template.name,
                        front_field=0,
                        back_field=1,
                        template=template,
                        template_package=package,
                    )
                    self.addCleanup(created.source.unlink, missing_ok=True)
                    with _collection(created.source) as fresh:
                        self.assertEqual(_layout(fresh), expected)

    def test_cloze_numbers_are_deduplicated_before_the_ordinal_limit(self):
        row = ["{{c500::a}} {{c501::b}} {{c501::again}} {{c995::c}}", ""]
        with _collection() as col:
            note = _add(col, CLOZE, row)
            expected = [card.ord for card in note.cards()]
        template = apkg.NoteType(
            "1",
            CLOZE,
            [apkg.Field("Text", 0), apkg.Field("Extra", 1)],
            [apkg.Template("Cloze", "{{cloze:Text}}", "{{cloze:Text}}")],
            "",
            [],
            is_cloze=True,
        )
        package = apkg.create_package_from_table(
            ["Text", "Extra"],
            [row],
            deck_name="Test",
            note_type_name=CLOZE,
            front_field=0,
            back_field=1,
            template=template,
        )
        self.addCleanup(package.source.unlink, missing_ok=True)
        nid = package.note_ids[package.note_types[0].id][0]
        self.assertCountEqual([c.ordinal for c in package.card_index.by_note[nid]], expected)
        before = package.card_index.by_note[nid]
        package.note_types[0].notes[0][0] += "!"
        apkg.save_apkg(package, backup=False)
        self.assertEqual(package.card_index.by_note[nid], before)

    def test_reordered_note_values_refresh_sort_and_duplicate_metadata(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                source, target = Path(directory) / "before.apkg", Path(directory) / "after.apkg"
                with _collection() as col:
                    _add(col, BASIC, ["one", "하나"])
                    _add(col, REVERSED, ["existing", "둘"])
                    _export(col, source, legacy)
                    note = _add(col, REVERSED, ['<img src="a.png">A &amp; B', "one"])
                    expected = col.db.first("SELECT sfld,csum FROM notes WHERE id=?", note.id)
                package = apkg.read_apkg(source)
                item = _type(package, BASIC)
                nid = package.note_ids[item.id][0]
                item.notes[0][1] = '<img src="a.png">A &amp; B'
                apkg.move_notes_between_types(package, item, _type(package, REVERSED), {0: 1, 1: 0})
                apkg.save_apkg(package, target, backup=False)
                with _database(target, package.database_name) as db:
                    row = db.execute("SELECT sfld,csum FROM notes WHERE id=?", (nid,)).fetchone()
                self.assertEqual(list(row), list(expected))

    def test_adding_and_then_changing_a_conditional_template_matches_anki(self):
        conditional, unconditional = "{{#Back}}{{Front}}{{/Back}}", "<i>{{Front}}</i>"
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                source, added, changed = (Path(directory) / f"{stage}.apkg" for stage in ("before", "added", "changed"))
                with _collection() as col:
                    _add(col, BASIC, ["sun", "해"], "Lang::A", review=0)
                    _add(col, BASIC, ["moon", ""], "Lang::B")
                    before = _history(col)
                    _export(col, source, legacy)
                    model = col.models.by_name(BASIC)
                    extra = col.models.new_template("Conditional")
                    extra.update(qfmt=conditional, afmt="{{Back}}")
                    col.models.add_template(model, extra)
                    col.models.update_dict(model)
                    expected_added = _layout(col)
                    model = col.models.by_name(BASIC)
                    requirements_added = model["req"]
                    model["tmpls"][1]["qfmt"] = unconditional
                    col.models.update_dict(model)
                    expected_changed = _layout(col)
                    requirements_changed = col.models.by_name(BASIC)["req"]
                package = apkg.read_apkg(source)
                _type(package, BASIC).templates.append(apkg.Template("Conditional", conditional, "{{Back}}"))
                apkg.save_apkg(package, added, backup=False)
                with _database(added, package.database_name) as db:
                    self.assertEqual(_requirements(db, legacy, _type(package, BASIC).id), requirements_added)
                with _collection(added) as fresh:
                    self.assert_history(fresh, before)
                    self.assertEqual(_layout(fresh), expected_added)
                    after_add = _history(fresh)
                package = apkg.read_apkg(added)
                _type(package, BASIC).templates[1].front = unconditional
                apkg.save_apkg(package, changed, backup=False)
                with _database(changed, package.database_name) as db:
                    self.assertEqual(_requirements(db, legacy, _type(package, BASIC).id), requirements_changed)
                with _collection(changed) as fresh:
                    self.assert_history(fresh, after_add)
                    self.assertEqual(_layout(fresh), expected_changed)
