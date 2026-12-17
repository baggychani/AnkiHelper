"""Optional real-engine check. Use a separate test environment with anki==26.11."""

from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from anki_helper import anki_package as apkg


@contextmanager
def _empty_collection():
    from anki.collection import Collection

    # Anki changes cwd to the collection's media directory on some platforms.
    original = Path.cwd()
    with tempfile.TemporaryDirectory() as directory:
        try:
            collection = Collection(str(Path(directory) / "collection.anki2"))
            try:
                yield collection
            finally:
                collection.close()
        finally:
            os.chdir(original)


@unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
class AnkiRoundTripTests(unittest.TestCase):
    def test_reimport_preserves_unrelated_edits_and_review_history(self) -> None:
        from anki.collection import ExportAnkiPackageOptions, ImportAnkiPackageRequest

        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as root:
                source = Path(root) / "before.apkg"
                target = Path(root) / "after.apkg"
                with _empty_collection() as col:
                    basic = col.models.by_name("Basic")
                    sun, moon = col.new_note(basic), col.new_note(basic)
                    sun.fields = ["sun", "해"]
                    moon.fields = ["moon", "달"]
                    reverse = col.new_note(col.models.by_name("Basic (and reversed card)"))
                    reverse.fields = ["ocean", "바다"]
                    for note in (sun, moon, reverse):
                        col.add_note(note, col.decks.id("Lang::Words"))
                    card = reverse.cards()[1]
                    card.start_timer()
                    col.sched.answerCard(card, 4)
                    col.export_anki_package(
                        out_path=str(source), limit=None,
                        options=ExportAnkiPackageOptions(with_scheduling=True, legacy=legacy, with_media=True),
                    )
                    moon["Back"] = "Anki edit"
                    col.update_note(moon)
                    package = apkg.read_apkg(source)
                    item = next(nt for nt in package.note_types if nt.name == "Basic")
                    item.notes[0][1] = "Helper edit"
                    # Make the edit unambiguously newer without relying on a sleep.
                    with patch("anki_helper.anki_package.datetime") as clock:
                        clock.now.return_value.timestamp.return_value = col.get_note(moon.id).mod + 10
                        apkg.save_apkg(package, target, backup=False)
                    request = ImportAnkiPackageRequest(package_path=str(target))
                    request.options.with_scheduling = False
                    log = col.import_anki_package(request).log
                    self.assertEqual(1, len(log.updated))
                    self.assertEqual("Helper edit", col.get_note(sun.id)["Back"])
                    self.assertEqual("Anki edit", col.get_note(moon.id)["Back"])
                with _empty_collection() as fresh:
                    request.options.with_scheduling = True
                    fresh.import_anki_package(request)
                    self.assertEqual(3, fresh.note_count())
                    self.assertEqual(4, fresh.card_count())
                    self.assertEqual(1, fresh.db.scalar("SELECT count(*) FROM revlog"))
                    self.assertFalse(fresh.get_empty_cards().report)
