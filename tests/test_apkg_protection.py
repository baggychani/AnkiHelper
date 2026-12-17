"""Protection against silent APKG, project, and working-copy data loss."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper import anki_package as apkg
from anki_helper import backend


class PackageProtectionTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.package = apkg.create_package_from_table(
            ["Word", "Meaning"], [["apple", "사과"], ["moon", "달"]],
            deck_name="Test", note_type_name="Vocabulary", front_field=0, back_field=1,
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        self.nt = self.package.note_types[0]
        self.path = f"/api/note-types/{self.nt.id}"
        self.project = self.root / "work.zip"
        self.audio = self.root / "one.mp3"
        self.audio.write_bytes(b"ID3-test")

    def _open(self, client: TestClient, path: Path | None = None) -> dict:
        response = client.post("/api/packages/open", json={"path": str(path or self.package.source)})
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def test_copy_and_bundle_preserve_workspace_and_do_not_overwrite_open_file(self) -> None:
        source = self.package.source
        original = source.read_bytes()
        dest = self.root / "copy.apkg"
        with TestClient(backend.app) as client:
            self._open(client)
            client.post("/api/media/import", json={"paths": [str(self.audio)]}).raise_for_status()
            client.patch(self.path + "/notes/0/fields/1", json={"value": "[sound:one.mp3]"}).raise_for_status()
            self.assertEqual(409, client.post("/api/packages/copy", json={"path": str(source)}).status_code)
            self.assertEqual(400, client.post("/api/packages/copy", json={"path": str(self.audio)}).status_code)
            for _ in range(2):
                client.post("/api/packages/copy", json={"path": str(dest)}).raise_for_status()
                out = client.get(self.path + "/export/bundle")
                out.raise_for_status()
                for archive in [dest, io.BytesIO(out.content)]:
                    with zipfile.ZipFile(archive) as z:
                        self.assertEqual(b"ID3-test", z.read("0"))
                self.assertEqual("[sound:one.mp3]", apkg.read_apkg(dest).note_types[0].notes[0][1])
                self.assertEqual(original, source.read_bytes())
                self.assertEqual(b"ID3-test", client.get("/api/media/0").content)
            with patch("anki_helper.package_io._backup_dir", return_value=self.root):
                result = client.post("/api/packages/save", json={})
                result.raise_for_status()
                self.assertEqual(original, Path(result.json()["backup"]).read_bytes())
            self.assertEqual(b"ID3-test", client.get("/api/media/0").content)

    def test_external_change_or_bad_field_cannot_replace_original(self) -> None:
        self.nt.notes[0][1] = "wrong\x1fcolumn"
        source = self.package.source
        before = source.read_bytes()
        with self.assertRaises(ValueError):
            apkg.save_apkg(self.package, backup=False)
        self.assertEqual(before, source.read_bytes())
        self.nt.notes[0][1] = "fixed"
        with zipfile.ZipFile(source, "a") as z:
            z.writestr("external-edit", b"new")
        external = source.read_bytes()
        with self.assertRaisesRegex(ValueError, "외부"):
            apkg.save_apkg(self.package, backup=False)
        self.assertEqual(external, source.read_bytes())

    def test_design_cannot_drop_cards_or_mutate_media_on_refusal(self) -> None:
        self.nt.templates.append(apkg.Template("Reverse", "{{Meaning}}", "{{Word}}"))
        apkg.save_apkg(self.package, backup=False)
        current = self.package.note_types[0]
        before = deepcopy(self.package)
        design = apkg.AnkiDesign(current.templates[:1], "different", {"one.mp3": b"ID3"})
        with self.assertRaisesRegex(ValueError, "학습 기록"):
            apkg.apply_ankidesign(self.package, current, design, {}, overwrite_media=True)
        self.assertEqual(before, self.package)
        current.templates.pop()
        with self.assertRaisesRegex(ValueError, "학습 기록"):
            apkg.save_apkg(self.package, backup=False)
        self.assertEqual(2, len(apkg.read_apkg(self.package.source).note_types[0].templates))

    def test_project_uses_one_revision_for_unsaved_type_field_values_and_media(self) -> None:
        original = self.package.source.read_bytes()
        with TestClient(backend.app) as client:
            self._open(client)
            client.post("/api/media/import", json={"paths": [str(self.audio)]}).raise_for_status()
            client.patch(self.path + "/fields/0", json={"name": "Term"}).raise_for_status()
            client.patch(self.path + "/notes/1/fields/1", json={"value": "달 [sound:one.mp3]"}).raise_for_status()
            clone = client.post(self.path + "/clone", json={"name": "Clone", "move_cards": True}).json()
            clone_id = clone["selected_note_type_id"]
            out = client.get(f"/api/note-types/{clone_id}/export/project")
            out.raise_for_status()
            self.project.write_bytes(out.content)
            self.assertEqual(original, self.package.source.read_bytes())
            self.assertEqual(clone_id, client.get("/api/workspace").json()["selected_note_type_id"])
            self.assertEqual(b"ID3-test", client.get("/api/media/0").content)
            workspace = self._open(client, self.project)
            item = next(nt for nt in workspace["note_types"] if nt["name"] == "Clone")
            self.assertEqual("Term", item["fields"][0]["name"])
            self.assertEqual([["apple", "사과"], ["moon", "달 [sound:one.mp3]"]], item["notes"])
            self.assertEqual(b"ID3-test", client.get("/api/media/0").content)
            self.assertEqual(409, client.post("/api/packages/save", json={"path": workspace["source"]}).status_code)
            self.assertTrue(Path(workspace["source"]).is_file())
        self.assertFalse(Path(workspace["source"]).exists())

    def test_broken_project_rows_cannot_clear_existing_values(self) -> None:
        apkg.export_project(self.package, self.nt, self.project)
        with zipfile.ZipFile(self.project) as z:
            contents = {name: z.read(name) for name in z.namelist()}
        header, first, last = contents["notes.tsv"].decode("utf-8-sig").splitlines()
        before = deepcopy(self.nt)
        for columns, final in [(header.replace("Word", "Other"), last), (header, first), (header, last.rsplit("\t", 1)[0])]:
            contents["notes.tsv"] = "\n".join([columns, first.replace("apple", "changed"), final]).encode()
            with zipfile.ZipFile(self.project, "w") as z:
                for name, data in contents.items():
                    z.writestr(name, data)
            with self.assertRaisesRegex(ValueError, "notes.tsv"):
                apkg.import_project(self.package, self.project)
            self.assertEqual(before, self.nt)

    def test_import_into_user_file_in_temp_never_transfers_file_ownership(self) -> None:
        apkg.export_project(self.package, self.nt, self.project)
        with TestClient(backend.app) as client:
            self._open(client)
            client.post("/api/projects/import", json={"path": str(self.project)}).raise_for_status()
        self.assertTrue(self.package.source.exists())

    def test_stale_field_index_cannot_delete_a_different_field(self) -> None:
        with TestClient(backend.app) as client:
            self._open(client)
            client.post(self.path + "/fields", json={"name": "Extra"}).raise_for_status()
            url = self.path + "/fields/0?expected_name=Word"
            self.assertEqual(200, client.delete(url).status_code)
            self.assertEqual(409, client.delete(url).status_code)
            self.assertEqual([["사과", ""], ["달", ""]], client.get("/api/workspace").json()["note_types"][0]["notes"])

    def _modern(self, *, extra: bool = False) -> Path:
        dest = self.root / "modern.apkg"
        media = [("a.mp3", b"a"), ("b.mp3", b"b"), ("c.mp3", b"c")]
        with zipfile.ZipFile(self.package.source) as src, zipfile.ZipFile(dest, "w") as z:
            z.writestr("collection.anki21b", apkg._compress_anki21b(src.read("collection.anki2")))
            z.writestr("media", apkg._compress_anki21b(apkg._encode_modern_media_index(media)))
            for index, (_, body) in enumerate(media):
                z.writestr(str(index), apkg._compress_anki21b(body))
            if extra:
                z.writestr("3", apkg._compress_anki21b(b"unknown"))
        return dest

    def test_stale_media_selection_cannot_target_another_file_after_reindex(self) -> None:
        with TestClient(backend.app) as client, patch("anki_helper.package_io._backup_dir", return_value=self.root):
            self._open(client, self._modern())
            client.delete("/api/media/0?expected_name=a.mp3").raise_for_status()
            client.post("/api/packages/save", json={}).raise_for_status()
            url = "/api/media/1"
            self.assertEqual(b"c", client.get(url + "?expected_name=c.mp3").content)
            self.assertEqual(409, client.get(url + "?expected_name=b.mp3").status_code)
            self.assertEqual(409, client.patch(url, json={"name": "new.mp3", "expected_name": "b.mp3"}).status_code)
            self.assertEqual(409, client.delete(url + "?force=true&expected_name=b.mp3").status_code)
            batch = {"stored_names": ["0", "1"], "expected_names": {"0": "b.mp3", "1": "b.mp3"}, "force": True}
            self.assertEqual(409, client.post("/api/media/delete", json=batch).status_code)
            self.assertEqual(["b.mp3", "c.mp3"], sorted(item["name"] for item in client.get("/api/media").json()))

    def test_unindexed_media_cannot_be_discarded_by_modern_rebuild(self) -> None:
        source = self._modern(extra=True)
        original = source.read_bytes()
        package = apkg.read_apkg(source)
        apkg.rename_media(package, "0", "renamed.mp3")
        with self.assertRaisesRegex(ValueError, "인덱스"):
            apkg.save_apkg(package, backup=False)
        self.assertEqual(original, source.read_bytes())

    def test_media_index_cannot_target_collection_database(self) -> None:
        with zipfile.ZipFile(self.package.source, "r") as z:
            db = z.read("collection.anki2")
        with zipfile.ZipFile(self.package.source, "w") as z:
            z.writestr("collection.anki2", db)
            z.writestr("media", json.dumps({"collection.anki2": "voice.mp3"}))
        with self.assertRaises(apkg.ApkgReadError):
            apkg.read_apkg(self.package.source)
