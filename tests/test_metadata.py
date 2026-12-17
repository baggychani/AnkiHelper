"""Local field editing, validation and metadata preservation without the Anki wheel."""

from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from anki_helper import anki_package as apkg
from anki_helper import backend


class FieldTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.package = apkg.create_package_from_table(
            ["Word", "Back", "Note"], [["one", "하나", "1"]],
            deck_name="Demo", note_type_name="Vocabulary", front_field=0, back_field=1,
        )
        stack.callback(self.package.source.unlink, missing_ok=True)
        self.item = self.package.note_types[0]
        self.url = f"/api/note-types/{self.item.id}/fields"
        state = backend.BackendState(package=self.package, selected_note_type_id=self.item.id)
        stack.enter_context(patch.object(backend.app.state, "workspace", state))
        self.client = stack.enter_context(TestClient(backend.app))

    def test_special_references_preserve_filters_other_names_and_spacing(self):
        text = (
            "{{Word}} {{text:Word}} {{type:Word}} {{cloze:Word}} {{tts en_US:Word}} "
            "{{ #Word }}{{^ Word }}{{/Word}}{{ text:cloze: Word }} {{Word::hint}}"
        )
        other = " Word {{Word2}} {{Tags}} {{FrontSide}} {{Back}} {{text:Back}}"
        self.item.templates[0].front = text + other
        self.item.templates[0].back = "{{=<% %>=}}<%#Word%><%tts ja_JP:Word%><%/Word%>"
        self.assertEqual(apkg.template_field_names(text, other), ["Word", "Word2", "Back"])
        self.client.patch(self.url + "/0", json={"name": "단어"}).raise_for_status()
        self.assertEqual(self.item.templates[0].front, text.replace("Word", "단어") + other)
        self.assertEqual(self.item.templates[0].back, "{{=<% %>=}}<%#단어%><%tts ja_JP:단어%><%/단어%>")
        self.client.delete(self.url + "/0").raise_for_status()
        self.assertEqual(self.item.templates[0].front.strip(), other.strip())
        self.assertEqual(self.item.templates[0].back, "{{=<% %>=}}")

    def test_invalid_names_cannot_break_templates_after_import(self):
        for name in ("", "A:B", "#Bad", " ^Bad", "/Bad", "Bad{field}", "FrontSide"):
            with self.subTest(name=name):
                self.assertEqual(self.client.patch(self.url + "/0", json={"name": name}).status_code, 400)
                self.assertEqual(self.client.post(self.url, json={"name": name}).status_code, 400)
                with self.assertRaises(ValueError):
                    apkg.create_package_from_table(
                        [name], [["abc"]], deck_name="Test", note_type_name="Test", front_field=0, back_field=0,
                    )
        self.assertEqual(self.item.fields[0].name, "Word")
        self.assertEqual(apkg.validate_field_name(" A/B #1 "), "A/B #1")

    def test_protected_fields_are_kept_in_both_formats(self):
        field = self.item.fields[0]
        for config in ({"preventDeletion": True, "tag": 0}, b"\x50\x00\x58\x01"):
            field.config = config
            self.assertTrue(field.public()["protected"])
            self.assertNotIn("config", field.public())
            self.assertEqual(apkg._legacy_field(field)["tag"], 0)
            self.assertEqual(self.client.delete(self.url + "/0").status_code, 400)
            self.assertIs(field, self.item.fields[0])
            self.assertEqual(self.item.notes, [["one", "하나", "1"]])

    def test_rename_reuse_delete_clone_and_reorder_preserve_settings(self):
        field = self.item.fields[0]
        field.config.update(font="Demo", size=32, rtl=True, unknown="unchanged")
        original_id = field.config["id"]
        self.client.patch(self.url + "/0", json={"name": "단어"}).raise_for_status()
        self.client.post(self.url, json={"name": "Word"}).raise_for_status()
        self.client.post(self.url + "/0/reorder", json={"new_order": 2}).raise_for_status()
        self.assertEqual(self.item.sort_field, 2)
        self.client.delete(self.url + "/1").raise_for_status()
        self.assertEqual(self.item.sort_field, 1)
        apkg.save_as_note_type(self.package, self.item, "Copy")
        apkg.save_apkg(self.package, backup=False)
        for item in self.package.note_types:
            self.assertEqual(item.sort_field, 1)
            self.assertEqual([f.name for f in item.fields], ["Back", "단어", "Word"])
            self.assertEqual(item.fields[1].config, {**field.config, "name": "단어", "ord": 1})
            self.assertNotEqual(item.fields[2].config["id"], original_id)
            self.assertNotIn("unknown", item.fields[2].config)

    def test_same_second_revisions_wait_and_never_accumulate_future_seconds(self):
        with patch("anki_helper.collection_writer.datetime") as clock, patch("anki_helper.collection_writer.time.time", return_value=101.25), \
                patch("anki_helper.collection_writer.time.sleep") as sleep:
            clock.now.return_value.timestamp.return_value = 101.25
            snapshot = apkg._SaveClock(Mock())
            self.assertEqual(snapshot.updated_at(90), 101)
            self.assertEqual(snapshot.updated_at(150), 101)
            sleep.assert_not_called()
            self.assertEqual(snapshot.updated_at(101), 102)
            self.assertEqual(snapshot.updated_at(101), 102)
            self.assertEqual(snapshot.updated_at(102), 102)
            sleep.assert_called_once_with(0.75)
