"""Exercise the review boundary with a real workspace. Never open a user's APKG."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from anki_helper.backend import create_app
from anki_helper.package_io import read_apkg
from anki_helper.tables import create_package_from_table


class BulkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rows = [["book", "책", "[sound:a.mp3]"], ["water", "물", "개인 메모"], ["कल", "어제", ""]]
        package = create_package_from_table(
            ["단어", "뜻", "메모"], self.rows, deck_name="읽기", note_type_name="단어장", front_field=0, back_field=1
        )
        self.addCleanup(package.source.unlink, missing_ok=True)
        app = create_app()
        self.state = app.state.workspace
        self.state.activate(package, requires_save_as=True)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.url = f"/api/note-types/{package.note_types[0].id}"
        self.bulk = self.url + "/bulk/"

    def post(self, action, **options):
        path = action if action.startswith("/") else self.bulk + action
        response = self.client.post(path, json=options)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def notes(self):
        return self.client.get("/api/workspace").json()["note_types"][0]["notes"]

    def source(self, path, **overrides):
        info = self.post("/api/tables/inspect", path=str(path))
        return {
            "path": str(path), "sheet_name": info["selected_sheet"], "source_revision": info["source_revision"],
            "first_row_is_header": True, "keys": [0], "fill_only": [], "mapping": {"0": 0, "1": 1},
            "allow_add": True, "allow_update": True, "clear_blanks": False, **overrides,
        }

    def paste(self, text, rows, column=0, append=True):
        return {"paste": {"text": text, "rows": rows, "column": column, "allow_append": append}}

    def test_update_append_repeat_sort_and_save(self):
        path = self.root / "단어.xlsx"
        with closing(Workbook()) as book:
            for row in (["뜻", "", "단어"], ["물", "", "water"], ["빵", "", "bread"], ["도서", "", "book"]):
                book.active.append(row)
            book.save(path)
        options = self.source(path, mapping={"0": 1, "1": 0})
        preview = self.post("preview", **options)
        self.assertEqual((preview["added"], preview["updated"], preview["unchanged"], preview["card_delta"]), (1, 1, 1, 1))
        self.assertEqual(self.notes(), self.rows)
        self.post("apply", token=preview["token"])
        self.assertEqual(self.notes()[0], ["book", "도서", "[sound:a.mp3]"])
        self.assertEqual(self.notes()[1:3], self.rows[1:])
        self.assertEqual(self.notes()[3], ["bread", "빵", ""])
        self.assertEqual(self.post("preview", **options)["unchanged"], 3)
        copy = self.root / "copy.apkg"
        self.post("/api/packages/copy", path=str(copy))
        target = self.root / "updated.apkg"
        saved = self.post("/api/packages/save", path=str(target))
        self.assertFalse(saved["workspace"]["bulk_history"]["undo"])
        self.assertEqual(read_apkg(target).note_types[0].notes, self.notes())
        self.assertEqual(read_apkg(copy).note_guids, read_apkg(target).note_guids)
        self.assertEqual(self.post("preview", **options)["unchanged"], 3)

    def test_duplicate_and_blank_keys_are_skipped_and_script_is_preserved(self):
        path = self.root / "study.tsv"
        path.write_text("단어\t뜻\nbook\t하나\nbook\t둘\n\t누락\nwater\t\nकाल\t시간\nकुल\t총계\n", encoding="utf-8")
        preview = self.post("preview", **self.source(path))
        self.assertEqual((preview["skipped"], preview["added"], preview["unchanged"]), (3, 2, 1))
        self.post("apply", token=preview["token"])
        self.assertEqual(self.notes()[:3], self.rows)
        self.assertEqual([row[0] for row in self.notes()[-2:]], ["काल", "कुल"])

    def test_compound_and_fill_only_and_clear(self):
        path = self.root / "extra.csv"
        path.write_text("단어,뜻,메모\nbook,책,새 메모\nbook,예약하다,verb\nकल,어제,남김\n", encoding="utf-8")
        options = self.source(path, keys=[0, 1], fill_only=[2], mapping={"0": 0, "1": 1, "2": 2})
        preview = self.post("preview", **options)
        self.post("apply", token=preview["token"])
        self.assertEqual(self.notes()[0], self.rows[0])
        self.assertEqual(self.notes()[2][2], "남김")
        self.assertEqual(self.notes()[-1], ["book", "예약하다", "verb"])
        path.write_text("단어,뜻\nbook,책방\nwater,\nsalt,소금\n", encoding="utf-8")
        preview = self.post("preview", **self.source(path, allow_add=False, clear_blanks=True))
        self.assertEqual(preview["skipped"], 2)
        self.post("apply", token=preview["token"])
        self.assertEqual(self.notes()[1], ["water", "", "개인 메모"])

    def test_linked_conflicts_hold_whole_row_and_preserve_local_only_edits(self):
        path = self.root / "linked.xlsx"
        self.post("export", path=str(path))
        with closing(load_workbook(path)) as book:
            sheet = book.active
            sheet["C2"] = "도서"
            sheet["D2"] = "엑셀에서 함께 고침"
            sheet["C3"] = "마시는 물"
            sheet.delete_rows(4)
            book.save(path)
        for row, col in ((0, 1), (1, 2)):
            self.client.patch(self.url + f"/notes/{row}/fields/{col}", json={"value": "현지 수정"}).raise_for_status()
        options = self.source(path, mapping={})
        preview = self.post("preview", **options)
        self.assertEqual((preview["skipped"], preview["updated"]), (1, 1))
        self.assertIn("양쪽", preview["changes"][0]["reason"])
        self.post("apply", token=preview["token"])
        self.assertEqual(self.notes(), [
            ["book", "현지 수정", "[sound:a.mp3]"], ["water", "마시는 물", "현지 수정"], self.rows[2],
        ])
        self.assertEqual(self.client.post("/api/tables/inspect", json={
            "path": str(path), "sheet_name": "__anki_helper_v1",
        }).status_code, 400)

    def test_paste_visible_rows_only_with_quoted_multiline_and_tabs(self):
        preview = self.post("preview", **self.paste('"책\n도서"\t"a\tb"\r\n어제\t새 메모\r\n', [0, 2], 1, False))
        self.assertEqual(preview["width"], 2)
        self.post("apply", token=preview["token"])
        self.assertEqual(self.notes(), [
            ["book", "책\n도서", "a\tb"], self.rows[1], ["कल", "어제", "새 메모"],
        ])
        self.post("undo")
        self.assertEqual(self.notes(), self.rows)
        self.post("redo")
        self.assertEqual(self.notes()[0][2], "a\tb")

    def test_paste_history_append_then_branch(self):
        for paste in (self.paste("오늘\r\n내일\r\n", [2], 1), self.paste("a\n\nc", [0, 1, 2], 1)):
            preview = self.post("preview", **paste)
            result = self.post("apply", token=preview["token"])
            self.assertTrue(result["bulk_history"]["undo"])
        self.assertEqual(self.notes()[1][1], "")
        self.assertEqual(self.notes()[3], ["", "내일", ""])
        self.post("undo")
        self.assertEqual(self.notes()[1][1], "물")
        self.post("undo")
        self.assertEqual(self.notes(), self.rows)
        self.post("redo")
        self.assertEqual(self.notes()[3], ["", "내일", ""])
        preview = self.post("preview", **self.paste("bread\t빵", []))
        result = self.post("apply", token=preview["token"])
        self.assertFalse(result["bulk_history"]["redo"])
        self.assertEqual(self.client.post(self.bulk + "redo").status_code, 409)

    def test_unsafe_targets_and_ragged_paste_fail_without_partial_edit(self):
        for payload in [
            self.paste("a\tb\nc", [0, 1]), self.paste("a\tb", [0], 2), self.paste("a\nb", [2], 0, False),
            self.paste("a\nb", [1, 1]), self.paste("a\nb", [0]), self.paste("a\nb\x1f", [0, 1]),
            self.paste("a", [-1]), {**self.paste("a", []), "deck_id": "unknown"},
        ]:
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post(self.bulk + "preview", json=payload).status_code, 400)
        self.assertEqual(self.notes(), self.rows)

    def test_no_plan_replay_or_apply_to_changed_sheet_or_new_workspace(self):
        path = self.root / "words.tsv"
        path.write_text("단어\t뜻\nbook\t도서", encoding="utf-8")
        payload = self.source(path)
        preview = self.post("preview", **payload)
        path.write_text("단어\t뜻\nbook\tbookstore", encoding="utf-8")
        self.assertEqual(self.client.post(self.bulk + "apply", json={"token": preview["token"]}).status_code, 409)
        self.assertEqual(self.client.post(self.bulk + "preview", json=payload).status_code, 409)
        self.assertEqual(self.notes(), self.rows)
        for action in ("edit", "replay", "activate"):
            preview = self.post("preview", **self.paste("수정", [1], 1))
            if action == "edit":
                self.client.patch(self.url + "/notes/0/fields/1", json={"value": "책방"}).raise_for_status()
            elif action == "activate":
                self.state.activate(self.state.package, requires_save_as=True)
            else:
                self.post("apply", token=preview["token"])
            self.assertEqual(self.client.post(self.bulk + "apply", json={"token": preview["token"]}).status_code, 409)
        self.assertEqual(self.notes()[0][1], "책방")

    def test_formula_and_invalid_mapping_cannot_erase_data(self):
        path = self.root / "data.xlsx"
        with closing(Workbook()) as book:
            book.active.append(["단어", "뜻"])
            book.active.append(["book", "=1+1"])
            book.save(path)
        response = self.client.post(self.bulk + "preview", json=self.source(path, clear_blanks=True))
        self.assertEqual(response.status_code, 400)
        self.assertIn("수식", response.json()["detail"])
        self.assertEqual(self.notes(), self.rows)
