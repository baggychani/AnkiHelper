"""Compare single-cell responses with full card counts from an isolated workspace."""

import unittest
from contextlib import ExitStack
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper import anki_package as apkg
from anki_helper import backend


class CellUpdateTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        names = ["Front", "Back", "Reverse"]
        template = apkg.NoteType(
            id="1", name="Optional",
            fields=[apkg.Field(name, i) for i, name in enumerate(names)],
            templates=[
                apkg.Template("Card", "{{Front}}", "{{Back}}"),
                apkg.Template("Reverse", "{{#Reverse}}{{Back}}{{/Reverse}}", "{{Front}}"),
            ],
            notes=[], css="",
        )
        package = apkg.create_package_from_table(
            names, [["sun", "해", "yes"], ["moon", "달", ""]],
            deck_name="Test", note_type_name=template.name, front_field=0, back_field=1, template=template,
        )
        stack.callback(package.source.unlink, missing_ok=True)
        self.item = package.note_types[0]
        self.url = f"/api/note-types/{self.item.id}/notes"
        state = backend.BackendState(package=package, selected_note_type_id=self.item.id)
        stack.enter_context(patch.object(backend.app.state, "workspace", state))
        self.client = stack.enter_context(TestClient(backend.app))

    def compact(self, row, field, value, card_delta, blank_delta):
        result = self.client.patch(f"{self.url}/{row}/fields/{field}?compact=true", json={"value": value})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {
            "note_type_id": self.item.id, "note_index": row, "field_order": field, "value": value,
            "card_delta": card_delta, "blank_delta": blank_delta,
        })

    def counts(self):
        data = self.client.get("/api/workspace").json()["note_types"][0]
        return data["card_count"], data["blank_card_count"]

    def test_conditional_card_activation_and_undo_match_workspace_counts(self):
        self.assertEqual(self.counts(), (3, 0))
        self.compact(1, 2, "yes", 1, 0)
        self.assertEqual(self.counts(), (4, 0))
        self.compact(1, 2, "yes", 0, 0)
        self.compact(1, 2, "", -1, 0)
        self.assertEqual(self.counts(), (3, 0))
        # A persisted reverse card stays in the collection after its condition disappears.
        self.compact(0, 2, "", 0, 1)
        self.assertEqual(self.counts(), (3, 1))
        self.compact(0, 2, "yes", 0, -1)
        self.assertEqual(self.counts(), (3, 0))

    def test_compact_does_not_walk_other_notes_or_encode_the_workspace(self):
        class OnlyLastRow(list):
            def __iter__(self):
                raise AssertionError("unexpected scan of all notes")

            def __getitem__(self, pos):
                if pos != len(self) - 1:
                    raise AssertionError("unexpected access to another note")
                return super().__getitem__(pos)

        self.item.notes = OnlyLastRow(self.item.notes)
        with patch.object(backend.BackendState, "data", side_effect=AssertionError("unexpected full response")):
            self.compact(1, 1, "달\n🌙", 0, 0)
        self.assertEqual(self.item.notes[1], ["moon", "달\n🌙", ""])

    def test_default_and_explicit_false_still_return_the_full_workspace(self):
        for query in ("", "?compact=false"):
            response = self.client.patch(f"{self.url}/1/fields/2{query}", json={"value": "yes"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), self.client.get("/api/workspace").json())
            item = response.json()["note_types"][0]
            self.assertEqual((item["notes"][1][2], item["card_count"]), ("yes", 4))

    def test_invalid_requests_do_not_change_the_workspace(self):
        original = self.client.get("/api/workspace").json()
        path = f"{self.url}/0/fields/1"
        cases = [
            (f"{self.url}/-1/fields/1", "true", {"value": "x"}, 404),
            (f"{self.url}/2/fields/1", "true", {"value": "x"}, 404),
            (f"{self.url}/0/fields/-1", "true", {"value": "x"}, 404),
            (f"{self.url}/0/fields/3", "true", {"value": "x"}, 404),
            ("/api/note-types/missing/notes/0/fields/1", "true", {"value": "x"}, 404),
            (path, "invalid", {"value": "x"}, 422),
            (path, "true", {"value": None}, 422),
            (path, "true", {"value": "a\x1fb"}, 400),
        ]
        for url, compact, body, status in cases:
            with self.subTest(url=url, body=body, compact=compact):
                result = self.client.patch(url + "?compact=" + compact, json=body)
                self.assertEqual(result.status_code, status, result.text)
                self.assertEqual(self.client.get("/api/workspace").json(), original)
