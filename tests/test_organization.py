"""User-facing organization across preview, history, row edits and APKG saves."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper.backend import create_app
from anki_helper.package_io import read_apkg, save_apkg
from anki_helper.tables import create_package_from_table


class OrganizationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        backup = patch("anki_helper.package_io._backup_dir", return_value=self.root)
        backup.start()
        self.addCleanup(backup.stop)
        self.package = create_package_from_table(
            ["단어", "뜻"], [["आना", "오다"], ["कल", "내일"], ["जाना", "가다"]],
            deck_name="힌디어", note_type_name="어휘", front_field=0, back_field=1,
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        self.item = self.package.note_types[0]
        self.ids = self.package.note_ids[self.item.id][:]
        app = create_app()
        app.state.workspace.activate(self.package, requires_save_as=True)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.url = f"/api/note-types/{self.item.id}/bulk/"

    def post(self, endpoint, **data):
        response = self.client.post(self.url + endpoint, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def apply(self, **options):
        plan = self.post("preview", organize=options)
        return self.post("apply", token=plan["token"])["note_types"][0]

    def test_two_verbs_only_with_one_undo_redo_and_save(self):
        target = "힌디어::동사"
        plan = self.post("preview", organize={
            "rows": [2, 0], "deck": target, "add_tags": ["기말고사", "기말고사", "시험::필수"],
        })
        self.assertEqual((plan["created_decks"], plan["moved_cards"], plan["updated"]), ([target], 2, 2))
        self.assertFalse(self.package.new_deck_ids)
        self.assertFalse(self.item.moved_decks)
        self.assertEqual(self.package.note_tags[self.item.id], ["", "", ""])
        result = self.post("apply", token=plan["token"])["note_types"][0]
        self.assertEqual(result["row_decks"], [[target], ["힌디어"], [target]])
        self.assertEqual(result["tags"], [["기말고사", "시험::필수"], [], ["기말고사", "시험::필수"]])
        self.assertEqual(self.client.post(self.url + "apply", json={"token": plan["token"]}).status_code, 409)
        undone = self.post("undo")["note_types"][0]
        self.assertEqual(undone["row_decks"], [["힌디어"]] * 3)
        self.assertEqual(undone["tags"], [[], [], []])
        self.assertNotIn(target, self.package.card_index.decks.values())
        self.assertEqual(self.post("redo")["note_types"][0], result)
        saved = self.root / "out.apkg"
        save_apkg(self.package, saved, backup=False)
        package = read_apkg(saved)
        self.assertEqual(package.note_ids[self.item.id], self.ids)
        self.assertEqual(package.note_tags[self.item.id], ["기말고사 시험::필수", "", "기말고사 시험::필수"])
        for pos, nid in enumerate(self.ids):
            card = package.card_index.by_note[nid][0]
            self.assertEqual(card.id, self.package.card_index.by_note[nid][0].id)
            self.assertEqual(package.card_index.decks[card.did], "힌디어" if pos == 1 else target)

    def test_tag_only_removes_exact_path_and_keeps_decks(self):
        self.apply(rows=[1], add_tags=["Study", "study", "Study::시험", "힌디어"])
        same = self.post("preview", organize={"rows": [1], "add_tags": ["STUDY"]})
        self.assertEqual((same["updated"], same["moved_cards"]), (0, 0))
        result = self.apply(rows=[1], remove_tags=["study"])
        self.assertEqual(result["tags"][1], ["Study::시험", "힌디어"])
        self.assertFalse(self.item.moved_decks)
        self.assertEqual(self.post("undo")["note_types"][0]["tags"][1], ["Study", "Study::시험", "힌디어"])

    def test_delete_then_undo_and_duplicate_keep_explicit_moves_on_the_right_notes(self):
        self.post("rows", action="add", rows=[], values=["खाना", "먹다"])
        target = "Lang::Hindi::Verbs"
        self.apply(rows=[2, 3], deck=target, add_tags=["Verb"])
        deletion = {"action": "delete", "rows": [0]}
        prompt = self.client.post(self.url + "rows", json=deletion)
        self.assertEqual(prompt.status_code, 409)
        result = self.post("rows", **deletion, confirmation_token=prompt.json()["detail"]["token"])
        self.assertEqual(result["note_types"][0]["row_decks"], [["힌디어"], [target], [target]])
        self.post("undo")
        result = self.post("rows", action="duplicate", rows=[3])["note_types"][0]
        self.assertEqual(result["row_decks"][-3:], [[target]] * 3)
        self.assertEqual(result["tags"][-3:], [["Verb"]] * 3)
        self.post("undo")
        self.post("undo")
        self.assertFalse(self.package.new_deck_ids)
        self.assertFalse(self.item.moved_decks)
        self.assertEqual(self.post("undo")["note_types"][0]["notes"][-1][0], "जाना")

    def test_invalid_requests_and_stale_plans_never_mutate_lists(self):
        for change in ({"rows": [0, 0]}, {"rows": [-1]}, {"deck": "A::::B"}, {"deck": "A::"},
                       {"add_tags": ["Study"], "remove_tags": ["study"]}, {"add_tags": ["a b"]}):
            payload = {"rows": [0], "deck": "Lang::Hindi", **change}
            result = self.client.post(self.url + "preview", json={"organize": payload})
            self.assertEqual(result.status_code, 400)
        token = self.post("preview", organize={"rows": [0], "deck": "Lang::Hindi"})["token"]
        self.item.notes[0][1] = "수정"
        self.assertEqual(self.client.post(self.url + "apply", json={"token": token}).status_code, 409)
        self.assertFalse(self.package.new_deck_ids)
        self.assertFalse(self.item.moved_decks)
