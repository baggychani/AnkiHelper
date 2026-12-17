"""Real reviewed Anki decks edited through the linked Excel API."""

import tempfile
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from anki_helper.backend import create_app
from anki_helper.package_io import read_apkg
from test_card_roundtrip import BASIC, _add, _collection, _export, _history, _type


@unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
class BulkRoundTripTests(unittest.TestCase):
    def test_linked_xlsx_updates_one_note_and_adds_one_only_once(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory, _collection() as col:
                self._roundtrip(col, Path(directory), legacy)

    def _roundtrip(self, col, root: Path, legacy: bool):
        from anki.collection import ImportAnkiPackageRequest

        book = _add(col, BASIC, ["book", "책"], "Lang::Reading", review=0)
        water = _add(col, BASIC, ["water", "물"], "Lang::Food")
        old_cards, old_log = _history(col)
        self.assertTrue(old_log)
        source, target, excel = root / "original.apkg", root / "edited.apkg", root / "편집.xlsx"
        _export(col, source, legacy)
        url = f"/api/note-types/{book.note_type()['id']}/bulk"
        with TestClient(create_app()) as client:

            def post(endpoint, **body):
                response = client.post(endpoint, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()

            post("/api/packages/open", path=str(source))
            post(url + "/export", path=str(excel))
            with closing(load_workbook(excel)) as workbook:
                sheet = workbook.active
                row = next(row for row in sheet.iter_rows(min_row=2) if row[0].value == book.guid)
                row[2].value = "도서"
                sheet.append(["", "bread", "빵"])
                workbook.save(excel)
            table = post("/api/tables/inspect", path=str(excel))
            params = dict(
                path=str(excel),
                source_revision=table["source_revision"],
                sheet_name=table["selected_sheet"],
                first_row_is_header=True,
                mapping={},
                keys=[0],
                fill_only=[],
                allow_add=True,
                allow_update=True,
                clear_blanks=False,
                deck_id=str(water.cards()[0].did),
            )
            preview = post(url + "/preview", **params)
            self.assertEqual(
                (preview["added"], preview["updated"], preview["unchanged"], preview["skipped"]), (1, 1, 1, 0)
            )
            self.assertEqual(preview["card_delta"], 1)
            workspace = post(url + "/apply", token=preview["token"])
            expected = [["book", "도서"], ["water", "물"], ["bread", "빵"]]
            self.assertCountEqual(next(t for t in workspace["note_types"] if t["name"] == BASIC)["notes"], expected)
            with patch("anki_helper.package_io._backup_dir", return_value=root):
                post("/api/packages/save", path=str(target))
            # The appended spreadsheet row still has no GUID. Reusing it must not add bread again.
            repeated = post(url + "/preview", **params)
            self.assertEqual((repeated["added"], repeated["updated"], repeated["skipped"]), (0, 0, 1))

        saved = read_apkg(target)
        self.assertCountEqual(_type(saved, BASIC).notes, expected)
        self.assertEqual(saved.note_guids[book.id], book.guid)
        self.assertEqual(saved.note_guids[water.id], water.guid)
        self.assertEqual(len(set(saved.note_guids.values())), 3)

        request = ImportAnkiPackageRequest(package_path=str(target))
        request.options.with_scheduling = True
        for _ in range(2):
            col.import_anki_package(request)
            self.assertEqual((col.note_count(), col.card_count()), (3, 3))
            for note, fields in ((book, expected[0]), (water, expected[1])):
                restored = col.get_note(note.id)
                self.assertEqual((restored.guid, restored.fields), (note.guid, fields))
            cards, log = _history(col)
            self.assertEqual(log, old_log)
            self.assertEqual({cid: cards[cid] for cid in old_cards}, old_cards)
            (new_id,) = cards.keys() - old_cards.keys()
            new = col.get_card(new_id)
            self.assertEqual(new.note().fields, expected[2])
            self.assertEqual((col.decks.name(new.did), new.reps, new.lapses), ("Lang::Food", 0, 0))
