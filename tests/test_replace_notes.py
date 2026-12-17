"""Field-scoped literal replacement, protected markup and atomic undo."""

import unittest

from fastapi.testclient import TestClient

from anki_helper.backend import create_app
from anki_helper.bulk_edit import Planner
from anki_helper.tables import create_package_from_table


class ReplaceTests(unittest.TestCase):
    def grid(self, values):
        self.original = [[f"①word{i}", value, "①메모"] for i, value in enumerate(values)]
        self.package = create_package_from_table(
            ["단어", "뜻", "메모"], self.original, deck_name="어휘", note_type_name="시험", front_field=0, back_field=1,
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        self.item = self.package.note_types[0]
        return Planner(self.package, self.item, None)

    def test_two_thousand_definitions_are_one_reviewed_undoable_operation(self):
        rows = list(range(2000))
        self.grid([f"①뜻{i} (①)" for i in rows])
        app = create_app()
        app.state.workspace.activate(self.package, requires_save_as=True)
        client = TestClient(app)
        self.addCleanup(client.close)
        url = f"/api/note-types/{self.item.id}/bulk/"

        def post(endpoint, **payload):
            response = client.post(url + endpoint, json=payload)
            self.assertEqual(response.status_code, 200, response.text[:300])
            return response.json()

        preview = post("preview", replace={
            "rows": rows, "column": 1, "find": "①", "replacement": "", "mode": "prefix", "case_sensitive": True,
        })
        self.assertEqual((preview["updated"], preview["added"], preview["card_delta"]), (2000, 0, 0))
        self.assertEqual(preview["changes"][0]["fields"], [{"name": "뜻", "before": "①뜻0 (①)", "after": "뜻0 (①)"}])
        self.assertEqual(self.item.notes, self.original)
        result = post("apply", token=preview["token"])
        expected = [[f"①word{i}", f"뜻{i} (①)", "①메모"] for i in rows]
        self.assertEqual(result["note_types"][0]["notes"], expected)
        self.assertEqual(post("undo")["note_types"][0]["notes"], self.original)
        self.assertEqual(post("redo")["note_types"][0]["notes"], expected)

    def test_subset_literal_matches_keep_html_audio_cloze_and_unicode(self):
        protected = (
            '<style>.a{content:"a."}</style><!--a.--><script>let s = "a."</script>'
            '<img title="x > a." src="a.jpg">[sound:a.mp3]&amp;'
        )
        planner = self.grid(["a.", protected + "<b>A.</b> {{c1::a.::hint}}", "A! á. काल", "a.a."])
        planner.replace([1, 2, 3], 1, "a.", r"\1", "contains", False)
        preview = planner.summary()
        self.assertEqual((preview["total"], preview["updated"], preview["unchanged"]), (3, 2, 1))
        self.assertEqual(preview["changes"][0]["row"], 2)
        values = [row[1] for row in planner.edit.candidate(self.item).notes]
        self.assertEqual(values, ["a.", protected + r"<b>\1</b> {{c1::\1::hint}}", "A! á. काल", r"\1\1"])

    def test_boundaries_apply_to_whole_field_and_do_not_cross_markup(self):
        self.grid(["<b>abc</b>abc", "ABC", "<i>abc</i>", "{{c1::123}}", "<b>a</b>bc"])
        for mode, before, after, expected in [
            ("prefix", "abc", "", ["<b></b>abc", "ABC", "<i></i>", "{{c1::123}}", "<b>a</b>bc"]),
            ("suffix", "abc", "X", ["<b>abc</b>X", "ABC", "<i>X</i>", "{{c1::123}}", "<b>a</b>bc"]),
            ("exact", "abc", "X", ["<b>abc</b>abc", "ABC", "<i>X</i>", "{{c1::123}}", "<b>a</b>bc"]),
            ("contains", "1", "9", ["<b>abc</b>abc", "ABC", "<i>abc</i>", "{{c1::923}}", "<b>a</b>bc"]),
        ]:
            with self.subTest(mode=mode):
                planner = Planner(self.package, self.item, None)
                planner.replace(list(range(5)), 1, before, after, mode, True)
                self.assertEqual([row[1] for row in planner.edit.candidate(self.item).notes], expected)

    def test_invalid_input_never_stages_a_partial_edit(self):
        planner = self.grid(["a"])
        for invalid in (
            {"rows": []}, {"rows": [0, 0]}, {"rows": [-1]}, {"rows": [0, 1]},
            {"column": -1}, {"column": 3}, {"find": ""}, {"find": "\x00"},
            {"replacement": "\x1f"}, {"mode": "unsupported"},
        ):
            arguments = dict(rows=[0], column=1, find="a", replacement="", mode="contains", case_sensitive=True)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                planner.replace(**(arguments | invalid))
            self.assertFalse(planner.edit.updated)
            self.assertEqual(self.item.notes, self.original)
