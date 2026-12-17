"""Grid actions, note identities and shared undo history in a temporary workspace."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper.backend import create_app
from anki_helper.package_io import read_apkg, save_apkg
from anki_helper.tables import create_package_from_table


class RowActionTests(unittest.TestCase):
    def open_grid(self, count=3):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backups = Path(temp.name)
        backup = patch("anki_helper.package_io._backup_dir", return_value=self.backups)
        backup.start()
        self.addCleanup(backup.stop)
        self.original = [[f"word{i}", f"뜻{i}"] for i in range(count)]
        self.package = create_package_from_table(
            ["단어", "뜻"], self.original, deck_name="읽기", note_type_name="어휘", front_field=0, back_field=1
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        self.item = self.package.note_types[0]
        self.ids = self.package.note_ids[self.item.id][:]
        app = create_app()
        app.state.workspace.activate(self.package, requires_save_as=True)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.url = f"/api/note-types/{self.item.id}"

    def post(self, endpoint, **data):
        response = self.client.post(f"{self.url}/bulk/{endpoint}", json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def confirm(self, rows, token=None):
        response = self.client.post(
            self.url + "/bulk/rows", json={"action": "delete", "rows": rows, "confirmation_token": token}
        )
        self.assertEqual(response.status_code, 409, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "card_removal")
        return detail

    def cell(self, row, value):
        response = self.client.patch(self.url + f"/notes/{row}/fields/1?compact=true", json={"value": value})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("note_types", response.json())

    def test_duplicate_keeps_tags_and_home_but_not_identity(self):
        self.open_grid()
        self.package.note_tags[self.item.id][1] = " 공부 "
        home = self.package.card_index.by_note[self.ids[1]][0].home
        self.package.card_index.decks[11] = "읽기::추가"
        self.post("rows", action="add", rows=[], values=["bread", "빵"], deck_id="11")
        self.post("rows", action="duplicate", rows=[1, 3])
        self.assertEqual(self.item.notes[4:], [self.original[1], ["bread", "빵"]])
        self.assertEqual(self.item.copy_decks, {3: 11, 4: home, 5: 11})
        self.assertEqual(self.package.note_tags[self.item.id][4], " 공부 ")
        self.assertEqual([nid for nid in self.package.note_ids[self.item.id] if nid is not None], self.ids)
        guids = self.item.pending_guids.copy()
        self.assertEqual(len(set(guids.values())), 3)
        self.assertTrue(set(guids.values()).isdisjoint(self.package.note_guids.values()))
        self.cell(4, "변경")
        self.assertEqual(self.item.notes[1], self.original[1])
        self.post("undo")
        self.post("undo")
        self.assertEqual(self.item.pending_guids, {3: guids[3]})
        self.post("redo")
        self.assertEqual(self.item.pending_guids, guids)
        self.assertEqual(self.package.note_tags[self.item.id][4], " 공부 ")

    def test_mixed_delete_reindexes_survivors_and_restores_original_rows(self):
        self.open_grid()
        self.post("rows", action="duplicate", rows=[0, 2])
        guids = self.item.pending_guids.copy()
        decks = self.item.copy_decks.copy()
        rows = [0, 2, 3]
        detail = self.confirm(rows)
        self.assertEqual(detail["cards"], 3)
        self.assertEqual(detail["reviews"], 0)
        self.assertFalse(list(self.backups.iterdir()))
        result = self.post("rows", action="delete", rows=rows, confirmation_token=detail["token"])
        path = Path(result["recovery_path"])
        self.assertEqual(path.parent, self.backups)
        before = self.original + [self.original[0], self.original[2]]
        self.assertEqual(read_apkg(path).note_types[0].notes, before)
        self.assertEqual(self.item.notes, self.original[1:])
        self.assertEqual(self.package.deleted_note_ids, {self.ids[0], self.ids[2]})
        self.assertEqual(self.item.pending_guids, {1: guids[4]})
        self.assertEqual(self.item.copy_decks, {1: decks[4]})
        self.assertEqual(self.package.note_ids[self.item.id][0], self.ids[1])
        self.post("undo")
        self.assertEqual(self.item.notes, before)
        self.assertFalse(self.package.deleted_note_ids)
        self.assertEqual(self.package.note_ids[self.item.id][:3], self.ids)
        self.assertEqual(self.item.pending_guids, guids)
        self.assertEqual(self.item.copy_decks, decks)
        self.post("redo")
        self.assertEqual(self.item.notes, self.original[1:])
        self.assertEqual(self.package.deleted_note_ids, {self.ids[0], self.ids[2]})
        self.post("undo")
        self.post("undo")
        self.assertEqual(self.item.notes, self.original)

    def test_delete_binds_confirmation_to_selection_and_content_and_fails_closed(self):
        self.open_grid()
        original_token = self.confirm([1])["token"]
        self.assertNotEqual(self.confirm([0], original_token)["token"], original_token)
        self.cell(1, "새 뜻")
        fresh = self.confirm([1], original_token)["token"]
        self.assertNotEqual(fresh, original_token)
        with patch("anki_helper.package_io.write_apkg_snapshot", side_effect=OSError("disk full")):
            response = self.client.post(
                self.url + "/bulk/rows", json={"action": "delete", "rows": [1], "confirmation_token": fresh}
            )
        self.assertTrue(400 <= response.status_code < 500, response.text)
        self.assertEqual(self.item.notes[1][1], "새 뜻")
        self.assertFalse(self.package.deleted_note_ids)
        self.assertEqual(self.package.note_ids[self.item.id], self.ids)
        self.post("undo")
        self.assertEqual(self.item.notes, self.original)

    def test_unsaved_delete_can_be_undone_and_invalid_targets_never_mutate(self):
        self.open_grid()
        for action, rows in [("delete", [-1]), ("delete", [1, 3]), ("duplicate", [2, 2]), ("duplicate", [])]:
            with self.subTest(action=action, rows=rows):
                response = self.client.post(self.url + "/bulk/rows", json={"action": action, "rows": rows})
                self.assertIn(response.status_code, (400, 422), response.text)
        self.assertEqual(self.item.notes, self.original)
        self.post("rows", action="add", rows=[], values=["bread", "빵"])
        guid = self.item.pending_guids[3]
        token = self.confirm([3])["token"]
        self.post("rows", action="delete", rows=[3], confirmation_token=token)
        self.assertEqual(self.item.notes, self.original)
        self.assertFalse(self.package.deleted_note_ids)
        self.post("undo")
        self.assertEqual(self.item.pending_guids, {3: guid})
        self.post("undo")
        self.assertEqual(self.item.notes, self.original)

    def test_empty_grid_can_be_saved_and_repopulated(self):
        self.open_grid()
        token = self.confirm([0, 1, 2])["token"]
        self.post("rows", action="delete", rows=[0, 1, 2], confirmation_token=token)
        empty = self.backups / "empty.apkg"
        save_apkg(self.package, empty, backup=False)
        self.assertEqual(read_apkg(empty).note_types[0].notes, [])
        self.post("rows", action="add", rows=[], values=["new", "새"])
        target = self.backups / "new.apkg"
        save_apkg(self.package, target, backup=False)
        result = read_apkg(target)
        self.assertEqual(result.note_types[0].notes, [["new", "새"]])
        self.assertTrue(set(self.ids).isdisjoint(result.note_guids))
        self.post("undo")
        self.post("undo")
        self.assertEqual(self.item.notes, self.original)

    def test_invalid_new_notes_have_no_side_effects(self):
        self.open_grid()
        for values in ([" ", ""], ["no"], ["a", "b", "c"], ["bad\x1f", ""], ["x", "\x00"]):
            response = self.client.post(self.url + "/bulk/rows", json={"action": "add", "rows": [], "values": values})
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.item.notes, self.original)
        self.assertEqual(self.client.post(self.url + "/bulk/undo").status_code, 409)

    def test_three_hundred_meanings_are_one_step_between_compact_cell_edits(self):
        self.open_grid(300)
        self.cell(0, "첫 수정")
        before = [["word0", "첫 수정"], *self.original[1:]]
        after = [[f"word{i}", f"변경{i}"] for i in range(300)]
        preview = self.post("preview", paste={
            "text": "\n".join(row[1] for row in after), "rows": list(range(300)), "column": 1, "allow_append": False,
        })
        self.assertEqual(preview["updated"], 300)
        self.post("apply", token=preview["token"])
        self.cell(299, "마지막 수정")
        self.post("undo")
        self.assertEqual(self.item.notes, after)
        self.post("undo")
        self.assertEqual(self.item.notes, before)
        self.post("undo")
        self.assertEqual(self.item.notes, self.original)
        self.post("redo")
        self.post("redo")
        self.assertEqual(self.item.notes, after)
        self.cell(299, "다른 수정")
        self.assertEqual(self.client.post(self.url + "/bulk/redo").status_code, 409)
        self.post("undo")
        self.assertEqual(self.item.notes, after)
