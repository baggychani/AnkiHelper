"""Verify spreadsheet imports against an isolated workspace and temporary files."""

import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from anki_helper import backend
from anki_helper.anki_package import create_package_from_table


class TableMappingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / "study.xlsx"
        book = Workbook()
        book.active.title = "단어"
        book.active.append(["뜻", None, "단어"])
        book.active.append(["사과", None, "apple"])
        book.active.append([None, None, "book"])
        book.create_sheet("빈 시트")
        book.create_sheet("제목만").append(["단어", "뜻"])
        book.save(self.source)
        book.close()

        package = create_package_from_table(
            ["단어", "뜻"], [["원래 값", "보존"]], deck_name="원본", note_type_name="단어장", front_field=0, back_field=1,
        )
        self.template = package
        self.addCleanup(package.source.unlink, missing_ok=True)
        self.basic = {"path": str(self.source), "sheet_name": "단어", "first_row_is_header": True, "field_names": ["뜻", "단어"]}
        self.with_template = {
            **self.basic, "template_source_path": str(package.source), "template_note_type_id": package.note_types[0].id,
            "field_mapping": {"0": 1, "1": 0},
        }
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(backend.app.state, "workspace", backend.BackendState()))
        self.client = stack.enter_context(TestClient(backend.app))
        self.assertEqual(self.client.post("/api/packages/open", json={"path": str(package.source)}).status_code, 200)
        self.original = self.client.get("/api/workspace").json()

    def assert_rejected(self, payload, expected=400):
        response = self.client.post("/api/tables/create", json=payload)
        self.assertEqual(expected, response.status_code, response.text)
        self.assertEqual(self.original, self.client.get("/api/workspace").json())

    def test_mapping_uses_preview_positions_after_empty_column_removal(self):
        response = self.client.post("/api/tables/inspect", json={"path": str(self.source), "sheet_name": "단어"})
        self.assertEqual(response.json()["omitted_empty_columns"], 1)
        self.assertEqual(response.json()["column_count"], 2)
        created = self.client.post("/api/tables/create", json=self.with_template)
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["note_types"][0]["notes"], [["apple", "사과"], ["book", ""]])

    def test_invalid_links_do_not_overwrite_workspace(self):
        for mapping in (
            {"0": 0, "1": 0}, {"0": 0, "00": 1}, {"0": 0, "unknown": 1},
            {"0": 0, "-1": 1}, {"0": 0, "2": 1}, {"0": -1, "1": 0}, {"0": 0, "1": 2}, {},
        ):
            with self.subTest(mapping=mapping):
                self.assert_rejected({**self.with_template, "field_mapping": mapping})

    def test_template_mapping_follows_field_order_and_rejects_repeated_ordinals(self):
        fields = self.template.note_types[0].fields
        fields.reverse()
        with patch("anki_helper.api_tables._read_note_type_source", return_value=(self.template, None)):
            inspected = self.client.post("/api/note-types/source", json={"path": str(self.template.source)})
            self.assertEqual([field["name"] for field in inspected.json()["note_types"][0]["fields"]], ["단어", "뜻"])
            with patch.object(self.template.note_types[0], "fields", [fields[0], fields[0]]):
                self.assert_rejected(self.with_template)
            created = self.client.post("/api/tables/create", json=self.with_template)
            self.assertEqual(created.status_code, 200, created.text)
            note_type = created.json()["note_types"][0]
            self.assertEqual([field["name"] for field in note_type["fields"]], ["단어", "뜻"])
            self.assertEqual(note_type["notes"], [["apple", "사과"], ["book", ""]])

    def test_invalid_or_stale_source_settings_do_not_fall_back(self):
        for changes in (
            {"template_source_path": None}, {"template_note_type_id": None}, {"field_mapping": None},
            {"included_columns": [0]}, {"field_names": ["단어"]},
        ):
            with self.subTest(changes=changes):
                self.assert_rejected({**self.with_template, **changes})
        self.assert_rejected({**self.basic, "field_mapping": {"0": 0}})

    def test_sheet_missing_or_empty(self):
        missing = {**self.basic, "sheet_name": "삭제된 시트"}
        self.assertEqual(self.client.post("/api/tables/inspect", json=missing).status_code, 400)
        self.assert_rejected(missing)
        for name in ("빈 시트", "제목만"):
            with self.subTest(name=name):
                self.assert_rejected({**self.with_template, "sheet_name": name})

    def test_rejects_new_values_under_the_same_sheet_name_and_width(self):
        preview = self.client.post("/api/tables/inspect", json=self.basic).json()
        book = load_workbook(self.source)
        book["단어"]["A2"] = "다른 값으로 바뀐 뜻"
        book.save(self.source)
        book.close()
        self.assert_rejected({**self.with_template, "source_revision": preview["source_revision"]}, 409)

    def test_template_revision_must_still_match_both_previews(self):
        preview = self.client.post("/api/tables/inspect", json=self.basic).json()
        path = self.template.source
        template = self.client.post("/api/note-types/source", json={"path": str(path)}).json()
        payload = {
            **self.with_template,
            "source_revision": preview["source_revision"],
            "template_source_revision": template["source_revision"],
        }
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        self.assert_rejected(payload, 409)
        refreshed = self.client.post("/api/note-types/source", json={"path": str(path)}).json()
        payload["template_source_revision"] = refreshed["source_revision"]
        created = self.client.post("/api/tables/create", json=payload)
        self.assertEqual(created.status_code, 200, created.text)

    def test_invalid_column_selection_does_not_silently_drop_or_repeat_values(self):
        for selection in ([], [-1, 0], [0, 2], [0, 0], [0]):
            with self.subTest(selection=selection):
                self.assert_rejected({**self.basic, "included_columns": selection})
        self.assert_rejected({**self.basic, "field_names": ["하나"]})
        self.assert_rejected({**self.basic, "included_columns": [0, True]}, 422)
        self.assert_rejected({**self.with_template, "field_mapping": {"0": False}}, 422)

    def test_valid_subset_and_duplicate_headers_can_be_resolved_manually(self):
        created = self.client.post("/api/tables/create", json={
            **self.with_template, "field_names": ["이름", "이름"], "field_mapping": {"1": 0},
        })
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["note_types"][0]["notes"], [["apple", ""], ["book", ""]])
