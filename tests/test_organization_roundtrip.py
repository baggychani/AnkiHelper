"""Authoritative APKG round trips for per-note tags and card deck moves."""

import json
import tempfile
import unittest
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path

from anki_helper import anki_package as apkg
from anki_helper.card_sync import card_layout, plans
from anki_helper.collection_reader import _unicase
from test_card_roundtrip import REVERSED, _add, _collection, _database, _export, _history, _type


def _destination(package):
    first = max(package.card_index.decks) + 100
    package.card_index.decks.update({first: "힌디어", first + 1: "힌디어::동사"})
    package.new_deck_ids.update({first, first + 1})
    return first + 1


class OrganizationRoundtripTests(unittest.TestCase):
    def table(self):
        package = apkg.create_package_from_table(
            ["Word", "Meaning"], [["आना", "오다"], ["दिन", "날"]],
            deck_name="원본", note_type_name="어휘", front_field=0, back_field=1,
        )
        self.addCleanup(package.source.unlink, missing_ok=True)
        return package, package.note_types[0]

    def test_moves_cover_new_notes_and_new_siblings_overriding_template_defaults(self):
        package, item = self.table()
        original = next(iter(package.card_index.by_note.values()))[0]
        target = _destination(package)
        item.templates.append(apkg.Template("Reverse", "{{Meaning}}", "{{Word}}"))
        item.deck_overrides[1] = original.did
        item.notes.append(["जाना", "가다"])
        item.copy_decks[2] = original.did
        item.moved_decks.update({0: target, 2: target})
        package.note_tags[item.id].extend(["기말고사"])
        apkg.save_apkg(package, backup=False)
        ids = package.note_ids[item.id]
        cards = package.card_index.by_note
        self.assertEqual(cards[ids[0]][0].id, original.id)
        self.assertEqual([[c.did for c in cards[nid]] for nid in ids], [[target] * 2, [original.did] * 2, [target] * 2])
        self.assertEqual(package.note_tags[item.id], ["", "", "기말고사"])
        self.assertFalse(package.note_types[0].moved_decks)
        self.assertFalse(package.new_deck_ids)
        apkg.save_apkg(package, backup=False)
        self.assertEqual(package.card_index.by_note, cards)

    def test_tag_change_only_generates_newly_enabled_siblings_on_a_partial_export(self):
        package, item = self.table()
        item.templates.extend([
            apkg.Template("Reverse", "{{Meaning}}", "{{Word}}"),
            apkg.Template("Tagged", "{{#Tags}}{{Word}}{{/Tags}}", "{{Meaning}}"),
        ])
        # Simulate an APKG containing only ordinal 0 for this three-template type.
        package.card_index.layouts[item.id] = card_layout(item)
        package.note_tags[item.id][0] = "시험"
        self.assertEqual([plan.add for plan in plans(package, item)], [[2], []])

    def test_filtered_source_or_destination_cannot_move_or_replace_original(self):
        package, item = self.table()
        before = package.source.read_bytes()
        target = _destination(package)
        item.moved_decks[0] = target
        package.card_index.filtered_decks.add(target)
        with self.assertRaises(ValueError):
            apkg.save_apkg(package, backup=False)
        package.card_index.filtered_decks.clear()
        group = next(iter(package.card_index.by_note.values()))
        group[0] = replace(group[0], original_deck=group[0].did)
        with self.assertRaisesRegex(ValueError, "필터 덱"):
            apkg.save_apkg(package, backup=False)
        self.assertEqual(package.source.read_bytes(), before)

    @unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
    def test_official_import_preserves_schedule_identity_reviews_and_tags(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as temp:
                source, target = Path(temp) / "before.apkg", Path(temp) / "after.apkg"
                with _collection() as col:
                    moved = _add(col, REVERSED, ["आना", "오다"], "Lang::A", review=1).id
                    tagged = _add(col, REVERSED, ["दिन", "날"], "Lang::B", review=0)
                    tagged.tags = ["Original"]
                    col.update_note(tagged)
                    tagged_id = tagged.id
                    both = _add(col, REVERSED, ["जाना", "go"], "Lang::B", review=0).id
                    untouched = _add(col, REVERSED, ["माँ", "어머니"], "Lang::A").id
                    cards, log = _history(col)
                    _export(col, source, legacy)
                package = apkg.read_apkg(source)
                item = _type(package, REVERSED)
                ids = package.note_ids[item.id]
                destination = _destination(package)
                item.moved_decks.update({ids.index(moved): destination, ids.index(both): destination})
                package.note_tags[item.id][ids.index(tagged_id)] = "Original 기말고사"
                package.note_tags[item.id][ids.index(both)] = "시험::동사"
                item.notes[ids.index(both)][1] = "가다"
                apkg.save_apkg(package, target, backup=False)
                self.assertEqual(package.card_index.by_note[moved][0].home, next(
                    did for did, name in package.card_index.decks.items() if name == "Lang::A"
                ))
                saved = apkg.read_apkg(target)
                self.assertEqual(saved.note_guids, package.note_guids)
                for nid in (tagged_id, untouched):
                    self.assertEqual(saved.card_index.by_note[nid], package.card_index.by_note[nid])
                with _database(target, package.database_name) as db:
                    db.create_collation("unicase", _unicase)
                    if legacy:
                        tags = set(json.loads(db.execute("SELECT tags FROM col").fetchone()[0]))
                    else:
                        tags = {row[0] for row in db.execute("SELECT tag FROM tags")}
                    self.assertTrue({"기말고사", "시험::동사"}.issubset(tags))
                with _collection(target) as col:
                    for cid, old in cards.items():
                        if old[0] in (moved, both):
                            cards[cid] = (*old[:2], "힌디어::동사", *old[3:])
                    self.assertEqual(_history(col), (cards, log))
                    self.assertEqual(set(col.get_note(tagged_id).tags), {"Original", "기말고사"})
                    self.assertEqual(col.get_note(both).tags, ["시험::동사"])
                    self.assertEqual(col.get_note(both).fields[1], "가다")
