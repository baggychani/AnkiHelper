"""Duplicate comparison, safe consolidation and reviewed cleanup, using real temporary packages."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper.backend import create_app
from anki_helper.package_io import read_apkg, save_apkg
from anki_helper.tables import create_package_from_table


class CleanupTest(unittest.TestCase):
    def open(self, rows):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        backup = patch("anki_helper.package_io._backup_dir", return_value=self.root)
        backup.start()
        self.addCleanup(backup.stop)
        self.package = create_package_from_table(
            ["단어", "뜻", "예문", "음성"], rows,
            deck_name="힌디어", note_type_name="단어", front_field=0, back_field=1,
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        self.item = self.package.note_types[0]
        self.rows = list(range(len(rows)))
        app = create_app()
        app.state.workspace.activate(self.package, requires_save_as=True)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.url = f"/api/note-types/{self.item.id}/"

    def post(self, endpoint, status=200, **data):
        response = self.client.post(self.url + endpoint, json=data)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def scan(self, **options):
        return self.post("cleanup/inspect", **{
            "keys": [0], "rows": self.rows, "required": [1, 2], **options,
        })

    def preview(self, mode, **options):
        return self.post("cleanup/preview", **{
            "mode": mode, "rows": self.rows, "fields": [1], **options,
        })

    def apply(self, mode, **options):
        preview = self.preview(mode, **options)
        self.post("bulk/apply", token=preview["token"])
        return preview

    def test_conservative_criteria_and_incomplete_notes(self):
        self.open([
            ["कल", "내일", "<div><br></div>", ""],
            ["काल", "시간", "<img src='file.jpg'>", ""],
            ["कुल", "전체", "[sound:file.mp3]", ""],
            ["kal", "내일", "　", ""],
            [" Kal ", "내일", "예문", ""],
            ["kal", "어제", "예문", ""],
            ["", "항목", "예문", ""],
            ["", "다른 항목", "예문", ""],
        ])
        result = self.scan()
        self.assertEqual([group["rows"] for group in result["groups"]], [[3, 5]])
        self.assertEqual([issue["row"] for issue in result["issues"]], [0, 3, 6, 7])
        self.assertEqual(result["issues"][0]["empty"], [2])
        self.assertEqual(result["issues"][-1]["blank"], 1)
        result = self.scan(keys=[0, 1], trim=True, ignore_case=True)
        self.assertEqual([group["rows"] for group in result["groups"]], [[3, 4]])
        self.assertEqual(self.scan(rows=[1, 3, 4])["groups"], [])
        self.assertEqual(self.scan(keys=[], status=400)["detail"], "대상 행과 필드를 다시 선택해 주세요.")

    def donors(self):
        self.open([
            ["घर", "집", "", ""],
            ["रात", "밤", "", ""],
            ["घर", "가옥", "यह घर है।", ""],
            ["घर", "", "", "[sound:house.mp3]"],
        ])
        scan = self.scan()
        return dict(rows=scan["groups"][0]["rows"], keys=[0], keep=2, sources=[2, 0, 2, 3], revision=scan["revision"])

    def test_copy_fields_without_deleting_or_mutating_other_notes(self):
        payload = self.donors()
        original = self.item.notes[:]
        plan = self.post("cleanup/preview", **payload)
        self.assertEqual(plan["updated"], 1)
        self.assertNotIn("removal", plan)
        self.assertEqual(self.item.notes, original)
        self.post("bulk/apply", token=plan["token"])
        self.assertEqual(self.item.notes[2], ["घर", "집", "यह घर है।", "[sound:house.mp3]"])
        self.assertEqual(self.item.notes[3], original[3])
        self.post("bulk/undo")
        self.assertEqual(self.item.notes, original)
        self.post("bulk/redo")
        self.assertEqual(self.item.notes[2][1], "집")

    def test_merge_with_explicit_approval_backup_and_one_undo(self):
        payload = self.donors()
        original = self.item.notes[:]
        ids = self.package.note_ids[self.item.id][:]
        plan = self.post("cleanup/preview", remove=[0, 3], **payload)
        detail = plan["removal"]
        self.assertEqual((detail["notes"], detail["cards"], plan["card_delta"]), (2, 2, -2))
        self.post("bulk/apply", 409, token=plan["token"])
        self.post("cleanup/merge-delete", 409, token=plan["token"], confirmation_token="stale")
        self.assertEqual(self.item.notes, original)
        self.assertFalse(list(self.root.iterdir()))
        result = self.post("cleanup/merge-delete", token=plan["token"], confirmation_token=detail["token"])
        self.assertEqual(read_apkg(Path(result["recovery_path"])).note_types[0].notes, original)
        self.assertEqual(self.item.notes[1], ["घर", "집", "यह घर है।", "[sound:house.mp3]"])
        self.assertEqual(self.package.note_ids[self.item.id], ids[1:3])
        self.post("bulk/undo")
        self.assertEqual(self.item.notes, original)
        self.assertEqual(self.package.note_ids[self.item.id], ids)
        self.assertFalse(self.package.deleted_note_ids)
        self.post("bulk/redo")
        dest = self.root / "kept.apkg"
        save_apkg(self.package, dest, backup=False)
        saved = read_apkg(dest)
        self.assertEqual(saved.note_ids[self.item.id], ids[1:3])
        self.assertEqual(saved.note_types[0].notes, self.item.notes)
        self.assertEqual(saved.card_index.by_note[ids[2]], self.package.card_index.by_note[ids[2]])

    def test_stale_invalid_sources_and_missing_backup_are_rejected(self):
        payload = self.donors()
        original = self.item.notes[:]
        for invalid in ({"rows": self.rows}, {"sources": [2, 1, 2, 2]}, {"remove": [2]}, {"remove": [1]}):
            self.post("cleanup/preview", 400, **{**payload, **invalid})
        plan = self.post("cleanup/preview", remove=[0], **payload)
        with patch("anki_helper.package_io.write_apkg_snapshot", side_effect=OSError("disk full")):
            self.post("cleanup/merge-delete", 400, token=plan["token"], confirmation_token=plan["removal"]["token"])
        self.assertEqual(self.item.notes, original)
        self.assertFalse(self.package.deleted_note_ids)
        self.item.notes[2][1] = "바뀐 뜻"
        self.post("cleanup/merge-delete", 409, token=plan["token"], confirmation_token=plan["removal"]["token"])
        self.post("cleanup/preview", 400, **payload)

    def test_selected_cleanup_preserves_media_and_cloze_markup(self):
        self.open([
            ["A", "  ①  집   가옥\t", "", ""],
            ["B", '①  <b title="①  ">집</b>\n[sound:①  house.mp3]', "", ""],
            ["C", "{{c1::집::힌트}}", "", ""],
        ])
        # The table importer trims and rewrites line endings, so stage raw editor values.
        self.item.notes[0][1] = "  ①  집   가옥\t"
        self.item.notes[1][1] = '①  <b title="①  ">집</b>\n[sound:①  house.mp3]'
        self.apply("trim", rows=[0])
        self.apply("spaces")
        self.assertEqual(self.item.notes[0][1], "① 집 가옥")
        self.assertEqual(self.item.notes[1][1], '① <b title="①  ">집</b>\n[sound:①  house.mp3]')
        self.apply("regex", rows=[1], pattern=r"^①\s*", replacement="")
        self.assertEqual(self.item.notes[1][1], '<b title="①  ">집</b>\n[sound:①  house.mp3]')
        self.apply("regex", pattern="(집)|1", replacement=r"[\1]")
        self.assertEqual(self.item.notes[2][1], "{{c1::[집]::힌트}}")
        self.apply("html", rows=[1])
        self.apply("breaks", rows=[1])
        self.assertEqual(self.item.notes[1][1], "[집]<br>[sound:①  house.mp3]")
        self.assertEqual(self.item.notes[0][1], "① [집] 가옥")

    def test_strip_formatting_retains_audio_images_and_paragraph_breaks(self):
        self.open([["A", "test", "", ""]])
        self.item.notes[0][1] = (
            '<div><b>अ</b></div><div><span style="color: red">क</span><br/>'
            '<img alt=">" src="चित्र.jpg">[sound:TTS.mp3]<br></div><script>ignored()</script>'
        )
        self.apply("html")
        self.assertEqual(self.item.notes[0][1], 'अ<br>क<br><img alt=">" src="चित्र.jpg">[sound:TTS.mp3]<br>')

    def test_join_split_and_destination_conflicts(self):
        self.open([["A", "집|건물", "", ""], ["B", "x|y", "보호", ""], ["C", "단어", "", ""]])
        preview = self.apply("split", targets=[2, 3], separator="|")
        self.assertEqual((preview["updated"], preview["skipped"]), (1, 2))
        self.assertEqual(self.item.notes[0][1:], ["집|건물", "집", "건물"])
        self.assertEqual(self.item.notes[1][2:], ["보호", ""])
        self.apply("join", rows=[0], fields=[3, 2], targets=[1], separator=" · ", overwrite=True)
        self.assertEqual(self.item.notes[0][1], "건물 · 집")
        self.post("bulk/undo")
        self.assertEqual(self.item.notes[0][1], "집|건물")
        self.post("bulk/undo")
        self.assertEqual(self.item.notes[0][2:], ["", ""])

    def test_bad_transformations_do_not_change_notes(self):
        self.open([["A", "a" * 100000 + "!", "", ""]])
        original = self.item.notes[:]
        for change in (
            {"mode": "regex", "pattern": "("}, {"mode": "regex", "pattern": "a", "replacement": r"\2"},
            {"mode": "regex", "pattern": "(a+)+$"}, {"mode": "regex", "pattern": "a{999999999}"},
            {"mode": "split", "targets": [1, 2]}, {"mode": "join", "targets": [0]}, {"mode": "trim", "rows": [0, 0]},
        ):
            self.preview(status=400, **change)
        self.assertEqual(self.item.notes, original)
