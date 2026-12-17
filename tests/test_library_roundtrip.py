"""Library edits must maintain references, confirm exact bytes, and survive APKG reindexing."""

import io
import tempfile
import unittest
import wave
import zipfile
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from anki_helper import anki_package as apkg
from anki_helper.backend import create_app
from anki_helper.library import apply_library, inspect_library, plan_library
from anki_helper.media import _read_media_bytes
from test_card_roundtrip import BASIC, _add, _collection, _export, _history


def _wave():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(bytes(16000))
    return stream.getvalue()


class LibraryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.package = apkg.create_package_from_table(
            ["Front", "Back"], [["word", "answer"]], deck_name="Test", note_type_name=BASIC, front_field=0, back_field=1,
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        app = create_app()
        app.state.workspace.activate(self.package, requires_save_as=True)
        self.addCleanup(app.state.workspace.close)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def add(self, name, data):
        original = self.root / name
        original.write_bytes(data)
        return apkg.import_media(self.package, [original])[0]["stored_name"]

    def post(self, endpoint, **payload):
        response = self.client.post("/api/library/" + endpoint, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_file_info_and_content_duplicates_for_pending_and_saved_bytes(self):
        png = io.BytesIO()
        Image.new("RGB", (5, 7)).save(png, format="PNG")
        self.add("first.wav", _wave())
        self.add("small.png", png.getvalue())
        apkg.save_apkg(self.package, backup=False)
        self.add("second.wav", _wave())
        self.add("broken.mp3", b"broken")
        scan = self.post("inspect")
        items = {item["name"]: item for item in scan["items"]}
        self.assertEqual(len(scan["groups"]), 1)
        self.assertEqual(len(scan["groups"][0]), 2)
        self.assertAlmostEqual(items["first.wav"]["duration"], 0.5)
        self.assertEqual(items["small.png"]["width"], 5)
        self.assertEqual(items["small.png"]["height"], 7)
        self.assertNotIn("duration", items["broken.mp3"])

    def test_reviewed_merge_updates_markup_templates_styles_and_preserves_plain_text(self):
        self.add("keep.wav", _wave())
        key = self.add("old name.wav", _wave())
        item = self.package.note_types[0]
        item.notes[0][1] = 'old name.wav [sound:old name.wav] <audio src="old%20name.wav"></audio>'
        item.templates[0].back += '<script>var sound = "old name.wav";</script>'
        item.css += '\n.a{background:url("old name.wav")}'
        before = self.package.source.read_bytes()
        change = {"action": "merge", "names": {key: "old name.wav"}, "targets": {key: "keep.wav"}}
        review = self.post("preview", **change)
        self.assertEqual(review["changes"][0]["references"], 4)
        self.assertIn(key, self.package.media)
        self.assertIn("[sound:old name.wav]", item.notes[0][1])
        self.post("apply", **change, token=review["token"])
        self.assertNotIn(key, self.package.media)
        self.assertEqual(self.package.source.read_bytes(), before)
        updated = self.package.note_types[0]
        self.assertEqual(updated.notes[0][1], 'old name.wav [sound:keep.wav] <audio src="keep.wav"></audio>')
        self.assertIn("keep.wav", updated.css)
        self.assertIn("keep.wav", updated.templates[0].back)
        self.assertFalse(apkg.media_health(self.package)["missing"])
        self.assertEqual(self.client.post("/api/library/apply", json={**change, "token": review["token"]}).status_code, 409)

    def test_batch_rename_preserves_suffixes_and_rejects_stale_inputs(self):
        a = self.add("a.png", b"one")
        b = self.add("b.png", b"two")
        row = self.package.note_types[0].notes[0]
        row[1] = '<img srcset="a.png 1x, b.png 2x" src="a.png?1"><video src="clip.mp4" poster="b.png">'
        change = {"action": "rename", "names": {a: "a.png", b: "b.png"}, "targets": {a: "앞.png", b: "뒤.png"}}
        token = self.post("preview", **change)["token"]
        row[0] = "new"
        self.assertEqual(self.client.post("/api/library/apply", json={**change, "token": token}).status_code, 409)
        self.assertEqual(self.package.media[a], "a.png")
        token = self.post("preview", **change)["token"]
        self.post("apply", **change, token=token)
        self.assertEqual(
            self.package.note_types[0].notes[0][1],
            '<img srcset="앞.png 1x, 뒤.png 2x" src="앞.png?1"><video src="clip.mp4" poster="뒤.png">',
        )

    def test_rejects_collisions_invalid_targets_and_unrelated_merges(self):
        a = self.add("a.png", b"one")
        b = self.add("b.png", b"two")
        for action, target in (("rename", "../bad.png"), ("rename", "B.png"), ("rename", "a.mp3"),
                               ("merge", "b.png"), ("merge", "missing.png")):
            with self.subTest(action=action, target=target), self.assertRaises(ValueError):
                plan_library(self.package, action, {a: "a.png"}, {a: target})
        with self.assertRaises(ValueError):
            plan_library(self.package, "rename", self.package.media, {a: "renamed.png", b: "RENAMED.png"})
        self.assertEqual(self.package.media, {a: "a.png", b: "b.png"})

    def test_changed_or_interrupted_replacement_leaves_all_originals_untouched(self):
        a = self.add("a.wav", b"one")
        b = self.add("b.wav", b"two")
        first = self.root / "first.wav"
        second = self.root / "second.wav"
        first.write_bytes(b"three")
        second.write_bytes(b"four")
        change = {"action": "replace", "names": dict(self.package.media), "targets": {a: str(first), b: str(second)}}
        token = self.post("preview", **change)["token"]
        first.write_bytes(b"five")
        self.assertEqual(self.client.post("/api/library/apply", json={**change, "token": token}).status_code, 409)
        plan = plan_library(self.package, **change)
        staged = tempfile.NamedTemporaryFile(dir=self.root, delete=False)
        with patch("anki_helper.library.tempfile.NamedTemporaryFile", side_effect=[staged, OSError("disk full")]):
            with self.assertRaises(OSError):
                apply_library(self.package, plan)
        self.assertFalse(Path(staged.name).exists())
        self.assertEqual(_read_media_bytes(self.package, a), b"one")
        self.assertEqual(_read_media_bytes(self.package, b), b"two")
        self.assertEqual(self.package.media, change["names"])

    @unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
    def test_legacy_and_modern_collection_replacement_references_and_scheduling(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                original = self.root / "source.apkg"
                target = self.root / "result.apkg"
                with _collection() as col:
                    _add(col, BASIC, ["word", "[sound:first.wav] [sound:second.wav]"], review=0)
                    col.media.write_data("first.wav", _wave())
                    col.media.write_data("second.wav", _wave())
                    history = _history(col)
                    _export(col, original, legacy)
                package = apkg.read_apkg(original)
                self.assertEqual(len(inspect_library(package)["groups"]), 1)
                keys = {name: key for key, name in package.media.items()}
                old = keys["second.wav"]
                keep = keys["first.wav"]
                apply_library(package, plan_library(package, "merge", {old: "second.wav"}, {old: "first.wav"}))
                apply_library(package, plan_library(package, "rename", {keep: "first.wav"}, {keep: "learn.wav"}))
                replacement = self.root / "learn.wav"
                modified = _wave()[:-2] + b"\x02\x01"
                replacement.write_bytes(modified)
                apply_library(package, plan_library(package, "replace", {keep: "learn.wav"}, {keep: str(replacement)}))
                replacement.unlink()
                apkg.save_apkg(package, target, backup=False)
                for path in package.pending_media.values():
                    path.unlink(missing_ok=True)
                with zipfile.ZipFile(target) as archive:
                    self.assertEqual(len(archive.namelist()), len(set(archive.namelist())))
                result = apkg.read_apkg(target)
                self.assertEqual(list(result.media.values()), ["learn.wav"])
                self.assertEqual(_read_media_bytes(result, next(iter(result.media))), modified)
                self.assertFalse(apkg.media_health(result)["missing"])
                with _collection(target) as col:
                    self.assertEqual(_history(col), history)
                    self.assertEqual(col.db.scalar("select flds from notes").count("[sound:learn.wav]"), 2)
