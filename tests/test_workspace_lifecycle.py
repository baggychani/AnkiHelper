"""Check workspace ownership across routers, failed imports and shutdown."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

from anki_helper.anki_package import create_package_from_table, export_project
from anki_helper.backend import create_app


class WorkspaceLifecycleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.original = create_package_from_table(
            ["Front", "Back"],
            [["sun", "해"]],
            deck_name="Test",
            note_type_name="Basic",
            front_field=0,
            back_field=1,
        )
        self.addCleanup(self.original.source.unlink, missing_ok=True)
        self.source = {"path": str(self.original.source)}
        self.type_url = f"/api/note-types/{self.original.note_types[0].id}"

    def test_apps_own_their_edits_staged_media_and_preview_tokens(self):
        first, second = create_app(), create_app()
        sound = self.root / "speech.mp3"
        sound.write_bytes(b"ID3sample")
        with TestClient(second) as right:
            right.post("/api/packages/open", json=self.source).raise_for_status()
            with TestClient(first) as left:
                left.post("/api/packages/open", json=self.source).raise_for_status()
                left.patch(self.type_url + "/notes/0/fields/0", json={"value": "edited"}).raise_for_status()
                response = left.post("/api/media/import", json={"paths": [str(sound)]})
                response.raise_for_status()
                key = response.json()["items"][0]["stored_name"]
                staged = first.state.workspace.package.pending_media[key]
                self.assertTrue(staged.exists())
                url = f"/api/preview-media/{first.state.workspace.preview_token}/{key}"
                self.assertEqual(left.get(url).content, sound.read_bytes())
                self.assertEqual(right.get(url).status_code, 404)
                self.assertIn("edited", left.get(self.type_url + "/preview").json()["html"])
                self.assertNotEqual(first.state.workspace.preview_token, second.state.workspace.preview_token)
            self.assertFalse(staged.exists())
            self.assertIsNone(first.state.workspace.package)
            data = right.get("/api/workspace").json()
            self.assertEqual(data["note_types"][0]["notes"], [["sun", "해"]])
            self.assertEqual(data["media_count"], 0)
        self.assertTrue(self.original.source.exists())
        self.assertTrue(sound.exists())

    def test_failed_project_and_template_imports_release_their_apkg_and_keep_the_workspace(self):
        broken = self.root / "invalid.zip"
        with ZipFile(broken, "w") as archive:
            archive.write(self.original.source, "source/original.apkg")
            archive.writestr("manifest.json", "not a valid manifest")
        app = create_app()
        with TestClient(app) as client, patch.object(tempfile, "tempdir", str(self.root)):
            client.post("/api/packages/open", json=self.source).raise_for_status()
            previous = client.get("/api/workspace").json()
            token = app.state.workspace.preview_token
            for endpoint in ("/api/packages/open", "/api/note-types/source"):
                with self.subTest(endpoint=endpoint):
                    response = client.post(endpoint, json={"path": str(broken)})
                    self.assertEqual(response.status_code, 400, response.text)
                    self.assertEqual(list(self.root.glob("*.apkg")), [])
                    self.assertEqual(client.get("/api/workspace").json(), previous)
                    self.assertEqual(app.state.workspace.preview_token, token)

    def test_project_is_released_only_after_a_successful_save(self):
        archive = self.root / "study.zip"
        export_project(self.original, self.original.note_types[0], archive)
        app = create_app()
        destination = self.root / "result.apkg"
        with TestClient(app) as client:
            opened = client.post("/api/packages/open", json={"path": str(archive)}).json()
            self.assertTrue(opened["requires_save_as"])
            staged = Path(opened["source"])
            token = app.state.workspace.preview_token
            client.patch(self.type_url + "/css", json={"css": ".card {color: navy}"}).raise_for_status()
            with patch("anki_helper.package_io._verify_snapshot", side_effect=ValueError("Mismatch")):
                failed = client.post("/api/packages/save", json={"path": str(destination)})
            self.assertEqual(failed.status_code, 400)
            self.assertTrue(staged.exists())
            self.assertFalse(destination.exists())
            self.assertEqual(list(self.root.glob(".anki-helper-*")), [])
            self.assertEqual(app.state.workspace.preview_token, token)
            saved = client.post("/api/packages/save", json={"path": str(destination)})
            saved.raise_for_status()
            self.assertFalse(staged.exists())
            self.assertNotEqual(app.state.workspace.preview_token, token)
            self.assertFalse(saved.json()["workspace"]["requires_save_as"])
            self.assertEqual(saved.json()["workspace"]["note_types"][0]["css"], ".card {color: navy}")
        self.assertTrue(destination.exists())
        self.assertTrue(archive.exists())

    def test_summary_ignores_missing_cells_without_modifying_notes(self):
        app = create_app()
        with TestClient(app) as client:
            app.state.workspace.activate(self.original, requires_save_as=False)
            row = self.original.note_types[0].notes[0]
            row.pop()
            data = client.get(self.type_url + "/fields/1/content-summary").json()
            self.assertEqual(data["filled"], 0)
            self.assertEqual(data["destination_filled"], {"0": 1})
            self.assertEqual(row, ["sun"])
