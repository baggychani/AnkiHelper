"""Exercise Excel round trips independently of matching policy or the desktop UI."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from anki_helper.linked_xlsx import BASELINE_SHEET, export_linked_xlsx, read_linked_xlsx
from anki_helper.models import DeckPackage, Field, NoteType
from anki_helper.tables import inspect_table_source


class LinkedXlsxTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.path = root / "힌디어 편집.xlsx"
        self.item = NoteType(
            "1800000000000000123",
            "기본",
            [Field("단어", 0), Field("뜻", 1), Field("음성", 2)],
            [],
            "",
            [["किताब", "  책\r\n책자  ", "[sound:book.mp3]"], ["पानी", "<b>물</b>", ""]],
        )
        self.package = DeckPackage(
            root / "source.apkg",
            [self.item],
            {},
            set(),
            "collection.anki2",
            {self.item.id: [101, 102]},
            note_guids={101: "=3+4", 102: "00123456789123456789"},
        )

    def _write(self):
        export_linked_xlsx(self.package, self.item, self.path)

    def _read(self):
        return read_linked_xlsx(self.path, None, self.item)

    def test_preserves_guid_html_whitespace_and_unsafe_excel_text_literally(self) -> None:
        self.item.notes[1][0] = "=1+1"
        self.item.notes[1][1] = "#N/A"
        self.item.notes[1][2] = "⚑" * 16000 + "=1+2\n\t  " + "ක" * 16000
        self._write()
        table = inspect_table_source(self.path)
        self.assertEqual(["노트", BASELINE_SHEET], table.sheet_names)
        self.assertEqual(["__guid", "단어", "뜻", "음성"], table.rows[0])
        with closing(load_workbook(self.path)) as book:
            self.assertEqual("veryHidden", book[BASELINE_SHEET].sheet_state)
            self.assertEqual("A1:D3", book.active.auto_filter.ref)
            for cell in ["A2", "A3", "B3", "C3"]:
                self.assertEqual("s", book.active[cell].data_type)
                self.assertEqual("@", book.active[cell].number_format)
        rows, original = read_linked_xlsx(self.path, table.selected_sheet, self.item)
        self.assertEqual(self.item.notes, [row[1:] for row in rows])
        self.assertEqual(list(self.package.note_guids.values()), [row[0] for row in rows])
        self.assertEqual(dict(zip(self.package.note_guids.values(), self.item.notes)), original)

    def test_manual_sort_reordered_fields_and_added_rows_leave_original_snapshot_intact(self) -> None:
        self._write()
        with closing(load_workbook(self.path)) as book:
            sheet = book.active
            sheet.delete_rows(2)
            sheet["C2"] = "물, 식수"
            sheet.append(["", "घर", "집"])
            sheet.move_range("B1:B3", cols=3)
            sheet.delete_cols(2)
            book.save(self.path)
        rows, original = self._read()
        self.assertEqual(
            [["00123456789123456789", "पानी", "물, 식수", ""], ["", "घर", "집", ""]],
            rows,
        )
        self.assertEqual(self.item.notes[0], original["=3+4"])
        self.assertEqual(self.item.notes[1], original["00123456789123456789"])

    def test_rejects_missing_baseline_or_changed_worksheet(self) -> None:
        self._write()
        with self.assertRaisesRegex(ValueError, "노트"):
            read_linked_xlsx(self.path, BASELINE_SHEET, self.item)
        self.item.id = "other"
        with self.assertRaisesRegex(ValueError, "유형"):
            self._read()
        self.item.id = "1800000000000000123"
        self.item.fields[0].name = "표제어"
        with self.assertRaisesRegex(ValueError, "필드"):
            self._read()
        with closing(load_workbook(self.path)) as book:
            del book[BASELINE_SHEET]
            book.save(self.path)
        with self.assertRaisesRegex(ValueError, "손상"):
            self._read()

    def test_rejects_guid_schema_formula_or_snapshot_changes(self) -> None:
        cases = [
            ("노트", "A2", "00123456789123456789", "GUID"),
            ("노트", "A2", "알 수 없는 값", "GUID"),
            ("노트", "A1", None, "__guid"),
            ("노트", "D1", "단어", "필드"),
            ("노트", "B2", "=A1", "수식"),
            ("노트", "E3", "추가 열", "필드"),
            (BASELINE_SHEET, "A3", '["=3+4","किताब","서적",""]', "손상"),
        ]
        for sheet, address, value, reason in cases:
            with self.subTest(sheet=sheet, address=address, value=value):
                self._write()
                with closing(load_workbook(self.path)) as book:
                    book[sheet][address] = value
                    book.save(self.path)
                with self.assertRaisesRegex(ValueError, reason):
                    self._read()

    def test_unsaved_or_unexportable_rows_leave_destination_intact(self) -> None:
        self.path.write_bytes(b"original")
        with patch.object(Path, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self._write()
        self.assertEqual([self.path], list(self.path.parent.iterdir()))
        for text in ("x" * 32768, "💡" * 16384, "책\x01"):
            self.item.notes[0][0] = text
            with self.assertRaisesRegex(ValueError, "2행"):
                self._write()
        self.package.note_ids[self.item.id][1] = None
        with self.assertRaisesRegex(ValueError, "APKG"):
            self._write()
        self.assertEqual(b"original", self.path.read_bytes())

    def test_plain_tables_use_the_normal_import_path(self) -> None:
        with closing(Workbook()) as book:
            book.active.append(["word", "meaning"])
            book.save(self.path)
        self.assertIsNone(self._read())
        self.assertIsNone(read_linked_xlsx(self.path.with_suffix(".csv"), None, self.item))
