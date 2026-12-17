from __future__ import annotations

import asyncio
import importlib
import io
import os
import re
import tempfile
import unittest
import zipfile
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

from anki_helper.anki_package import create_package_from_table, export_project, import_media, save_apkg


API_TESTS_AVAILABLE = find_spec("fastapi") is not None and find_spec("httpx2") is not None
if API_TESTS_AVAILABLE:
    from fastapi.testclient import TestClient

    from anki_helper import api_media, backend


@unittest.skipUnless(API_TESTS_AVAILABLE, "FastAPI and httpx2 are required for API integration tests")
class BackendApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.package = create_package_from_table(
            ["Front", "Back"],
            [["question", "[sound:answer.mp3]"]],
            deck_name="API test",
            note_type_name="Basic",
            front_field=0,
            back_field=1,
        )
        self.audio_bytes = b"ID3\x04\x00\x00\x00\x00\x00\x08test-audio-payload"
        self.audio_path = self.root / "answer.mp3"
        self.audio_path.write_bytes(self.audio_bytes)
        import_media(self.package, [self.audio_path])
        save_apkg(self.package, backup=False)
        self.previous_state = backend.app.state.workspace
        backend.app.state.workspace = backend.BackendState()

    def tearDown(self) -> None:
        current = backend.app.state.workspace
        if current.package is not None:
            for staged_path in current.package.pending_media.values():
                staged_path.unlink(missing_ok=True)
        backend.app.state.workspace = self.previous_state
        for staged_path in self.package.pending_media.values():
            staged_path.unlink(missing_ok=True)
        self.package.source.unlink(missing_ok=True)
        self.temporary.cleanup()

    def _open_workspace(self, client: TestClient) -> tuple[dict, str]:
        opened = client.post("/api/packages/open", json={"path": str(self.package.source)})
        self.assertEqual(200, opened.status_code, opened.text)
        workspace = opened.json()
        note_type_id = workspace["selected_note_type_id"]
        self.assertIsNotNone(note_type_id)
        return workspace, note_type_id  # type: ignore[return-value]

    def test_health_empty_workspace_and_import_safe_entrypoint(self) -> None:
        with patch("anki_helper.backend.main") as mocked_main:
            module = importlib.import_module("anki_helper.__main__")
            importlib.reload(module)
        mocked_main.assert_not_called()

        with TestClient(backend.app) as client:
            self.assertEqual({"ok": True}, client.get("/api/health").json())
            self.assertIsNone(client.get("/api/workspace").json())

    def test_loopback_api_token_rejects_unauthenticated_calls(self) -> None:
        headers = {backend.API_TOKEN_HEADER: "session-token"}
        with patch.dict(os.environ, {backend.API_TOKEN_ENV: "session-token"}, clear=False):
            with TestClient(backend.app) as client:
                denied = client.get("/api/workspace")
                self.assertEqual(401, denied.status_code, denied.text)
                self.assertEqual({"ok": True}, client.get("/api/health").json())
                allowed = client.get("/api/workspace", headers=headers)
                self.assertEqual(200, allowed.status_code, allowed.text)
                via_query = client.get("/api/workspace", params={"access_token": "session-token"})
                self.assertEqual(200, via_query.status_code, via_query.text)

    def test_preview_media_stays_on_its_own_capability_token(self) -> None:
        headers = {backend.API_TOKEN_HEADER: "session-token"}
        with patch.dict(os.environ, {backend.API_TOKEN_ENV: "session-token"}, clear=False):
            with TestClient(backend.app) as client:
                opened = client.post("/api/packages/open", json={"path": str(self.package.source)}, headers=headers)
                self.assertEqual(200, opened.status_code, opened.text)
                note_type_id = opened.json()["selected_note_type_id"]
                preview = client.get(
                    f"/api/note-types/{note_type_id}/preview",
                    params={"side": "back"},
                    headers=headers,
                )
                self.assertEqual(200, preview.status_code, preview.text)
                match = re.search(r"/api/preview-media/([^/]+)/0", preview.json()["html"])
                self.assertIsNotNone(match, preview.text)
                preview_media = client.get(f"/api/preview-media/{match.group(1)}/0")
                self.assertEqual(200, preview_media.status_code, preview_media.text)
                self.assertEqual(401, client.get("/api/media/0").status_code)

    def test_open_preview_and_range_media_round_trip(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)

            preview = client.get(
                f"/api/note-types/{note_type_id}/preview",
                params={"side": "back"},
            )
            self.assertEqual(200, preview.status_code, preview.text)
            preview_html = preview.json()["html"]
            self.assertEqual(1, preview_html.count("class='replay-button anki-audio sound'"))
            match = re.search(r"/api/preview-media/([^/]+)/0", preview_html)
            self.assertIsNotNone(match, preview_html)
            token = match.group(1)  # type: ignore[union-attr]
            preview_media = client.get(f"/api/preview-media/{token}/0", headers={"Origin": "null"})
            self.assertEqual(200, preview_media.status_code, preview_media.text)
            self.assertEqual("null", preview_media.headers.get("access-control-allow-origin"))
            self.assertEqual(self.audio_bytes, preview_media.content)
            self.assertEqual(404, client.get("/api/preview-media/not-the-token/0").status_code)
            regular_media = client.get("/api/media/0", headers={"Origin": "null"})
            self.assertIsNone(regular_media.headers.get("access-control-allow-origin"))

            items = client.get("/api/media")
            self.assertEqual(200, items.status_code, items.text)
            stored_name = items.json()[0]["stored_name"]
            ranged = client.get(f"/api/media/{stored_name}", headers={"Range": "bytes=1-4"})
            self.assertEqual(206, ranged.status_code, ranged.text)
            self.assertEqual(self.audio_bytes[1:5], ranged.content)
            self.assertEqual(f"bytes 1-4/{len(self.audio_bytes)}", ranged.headers["content-range"])
            self.assertEqual("bytes", ranged.headers["accept-ranges"])
            self.assertEqual("no-store", ranged.headers["cache-control"])

            suffix = client.get(f"/api/media/{stored_name}", headers={"Range": "bytes=-3"})
            self.assertEqual(206, suffix.status_code, suffix.text)
            self.assertEqual(self.audio_bytes[-3:], suffix.content)

        self.assertIsNone(backend.app.state.workspace.package)
        self.assertIsNone(backend.app.state.workspace.selected_note_type_id)

    def test_save_package_and_field_crud(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)

            added = client.post(f"/api/note-types/{note_type_id}/fields", json={"name": "Extra"})
            self.assertEqual(200, added.status_code, added.text)
            fields = added.json()["note_types"][0]["fields"]
            self.assertEqual(["Front", "Back", "Extra"], [field["name"] for field in fields])

            renamed = client.patch(f"/api/note-types/{note_type_id}/fields/0", json={"name": "Question"})
            self.assertEqual(200, renamed.status_code, renamed.text)
            self.assertEqual("Question", renamed.json()["note_types"][0]["fields"][0]["name"])

            updated_note = client.patch(
                f"/api/note-types/{note_type_id}/notes/0/fields/0",
                json={"value": "updated question"},
            )
            self.assertEqual(200, updated_note.status_code, updated_note.text)
            self.assertEqual("updated question", updated_note.json()["note_types"][0]["notes"][0][0])

            reordered = client.post(
                f"/api/note-types/{note_type_id}/fields/2/reorder",
                json={"new_order": 0},
            )
            self.assertEqual(200, reordered.status_code, reordered.text)
            self.assertEqual(["Extra", "Question", "Back"], [field["name"] for field in reordered.json()["note_types"][0]["fields"]])

            save_path = self.root / "saved.apkg"
            backup_dir = self.root / "backups"
            backup_dir.mkdir()
            with patch("anki_helper.package_io._backup_dir", return_value=backup_dir):
                saved = client.post("/api/packages/save", json={"path": str(save_path)})
            self.assertEqual(200, saved.status_code, saved.text)
            self.assertTrue(save_path.is_file())
            self.assertEqual(str(save_path), saved.json()["saved_to"])
            self.assertFalse(saved.json()["workspace"]["requires_save_as"])

            deleted = client.delete(f"/api/note-types/{note_type_id}/fields/2")
            self.assertEqual(200, deleted.status_code, deleted.text)
            self.assertEqual(["Extra", "Question"], [field["name"] for field in deleted.json()["note_types"][0]["fields"]])

    def test_field_rename_and_delete_update_conditional_template_sections(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)

            templated = client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={"front": "{{#Back}}Extra: {{Back}}{{/Back}}", "back": None},
            )
            self.assertEqual(200, templated.status_code, templated.text)

            renamed = client.patch(f"/api/note-types/{note_type_id}/fields/1", json={"name": "Answer"})
            self.assertEqual(200, renamed.status_code, renamed.text)
            front_after_rename = renamed.json()["note_types"][0]["templates"][0]["front"]
            self.assertEqual("{{#Answer}}Extra: {{Answer}}{{/Answer}}", front_after_rename)

            deleted = client.delete(f"/api/note-types/{note_type_id}/fields/1")
            self.assertEqual(200, deleted.status_code, deleted.text)
            front_after_delete = deleted.json()["note_types"][0]["templates"][0]["front"]
            self.assertEqual("Extra: ", front_after_delete)

    def test_project_import_marks_workspace_dirty(self) -> None:
        project_path = self.root / "project.zip"
        export_project(self.package, self.package.note_types[0], project_path)

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            imported = client.post("/api/projects/import", json={"path": str(project_path)})
            self.assertEqual(200, imported.status_code, imported.text)
            payload = imported.json()
            self.assertEqual(note_type_id, payload["note_type_id"])
            self.assertTrue(payload["workspace"]["requires_save_as"])

    def test_opened_project_uses_the_project_file_name(self) -> None:
        project_path = self.root / "단어장.zip"
        export_project(self.package, self.package.note_types[0], project_path)

        with TestClient(backend.app) as client:
            opened = client.post("/api/packages/open", json={"path": str(project_path)})
            self.assertEqual(200, opened.status_code, opened.text)
            workspace = opened.json()
            self.assertTrue(workspace["requires_save_as"])
            self.assertEqual("단어장.apkg", workspace["source_name"])

    def test_xlsx_inspect_and_create_from_table(self) -> None:
        openpyxl = find_spec("openpyxl")
        self.assertIsNotNone(openpyxl, "openpyxl is required for XLSX import tests")
        from openpyxl import Workbook

        xlsx_path = self.root / "cards.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Cards"
        sheet.append(["Front", "Back"])
        sheet.append(["hello", "world"])
        workbook.save(xlsx_path)
        workbook.close()

        with TestClient(backend.app) as client:
            inspected = client.post("/api/tables/inspect", json={"path": str(xlsx_path), "sheet_name": "Cards"})
            self.assertEqual(200, inspected.status_code, inspected.text)
            preview = inspected.json()
            self.assertEqual("xlsx", preview["kind"])
            self.assertEqual("Cards", preview["selected_sheet"])
            self.assertEqual(["Front", "Back"], preview["sample_rows"][0])
            self.assertEqual(["hello", "world"], preview["sample_rows"][1])

            created = client.post(
                "/api/tables/create",
                json={
                    "path": str(xlsx_path),
                    "sheet_name": "Cards",
                    "first_row_is_header": True,
                    "field_names": ["Front", "Back"],
                    "deck_name": "Imported deck",
                    "note_type_name": "Imported",
                    "front_field": 0,
                    "back_field": 1,
                },
            )
            self.assertEqual(200, created.status_code, created.text)
            workspace = created.json()
            self.assertTrue(workspace["requires_save_as"])
            self.assertEqual("Imported deck.apkg", workspace["source_name"])
            self.assertEqual("Imported", workspace["note_types"][0]["name"])
            self.assertEqual([["hello", "world"]], workspace["note_types"][0]["notes"])

    def test_create_from_table_skips_excluded_columns(self) -> None:
        openpyxl = find_spec("openpyxl")
        self.assertIsNotNone(openpyxl, "openpyxl is required for XLSX import tests")
        from openpyxl import Workbook

        xlsx_path = self.root / "cards_with_notes.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Cards"
        sheet.append(["Front", "Internal Note", "Back"])
        sheet.append(["hello", "skip me", "world"])
        workbook.save(xlsx_path)
        workbook.close()

        with TestClient(backend.app) as client:
            created = client.post(
                "/api/tables/create",
                json={
                    "path": str(xlsx_path),
                    "sheet_name": "Cards",
                    "first_row_is_header": True,
                    "field_names": ["Front", "Back"],
                    "deck_name": "Imported deck",
                    "note_type_name": "Imported",
                    "front_field": 0,
                    "back_field": 1,
                    "included_columns": [0, 2],
                },
            )
            self.assertEqual(200, created.status_code, created.text)
            workspace = created.json()
            note_type = workspace["note_types"][0]
            self.assertEqual(["Front", "Back"], [field["name"] for field in note_type["fields"]])
            self.assertEqual([["hello", "world"]], note_type["notes"])

    def test_media_delete_requires_force_when_referenced(self) -> None:
        asset = self.root / "badge.svg"
        asset.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            imported = client.post("/api/media/import", json={"paths": [str(asset)], "template_asset": True})
            self.assertEqual(200, imported.status_code, imported.text)
            client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={"front": '<img src="_badge.svg">'},
            )
            stored_name = client.get("/api/media").json()[0]["stored_name"]

            blocked = client.delete(f"/api/media/{stored_name}")
            self.assertEqual(409, blocked.status_code, blocked.text)

            forced = client.delete(f"/api/media/{stored_name}?force=true")
            self.assertEqual(200, forced.status_code, forced.text)
            self.assertEqual(1, forced.json()["workspace"]["media_count"])
            remaining = client.get("/api/media").json()
            self.assertEqual(["answer.mp3"], [item["name"] for item in remaining])

    def test_media_deletion_undo_redo_restores_archive_and_staged_bytes_together(self) -> None:
        new = self.root / "word.mp3"
        new.write_bytes(b"new sound")
        with TestClient(backend.app) as client, patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}):
            self._open_workspace(client)
            added = client.post("/api/media/import", json={"paths": [str(new)]}).json()["items"][0]
            new.unlink()
            key = added["stored_name"]
            original = next(x for x in client.get("/api/media").json() if x["name"] == "answer.mp3")["stored_name"]
            staged = backend.app.state.workspace.require_package().pending_media[key]
            deleted = client.post("/api/media/delete", json={"stored_names": [key, original], "force": True})
            history = deleted.json()["workspace"]["media_history"]
            self.assertEqual(2, history["undo"]["count"])
            self.assertTrue(staged.exists())
            self.assertEqual([], client.get("/api/media").json())
            self.assertEqual(404, client.get(f"/api/media/{key}").status_code)
            undo = {"direction": "undo", "token": history["undo"]["token"]}
            restored = client.post("/api/media/history", json=undo).json()
            self.assertEqual(2, len(restored["items"]))
            self.assertEqual(b"new sound", client.get(f"/api/media/{key}").content)
            self.assertEqual(self.audio_bytes, client.get(f"/api/media/{original}").content)
            self.assertEqual(409, client.post("/api/media/history", json=undo).status_code)
            redo = {"direction": "redo", "token": restored["workspace"]["media_history"]["redo"]["token"]}
            again = client.post("/api/media/history", json=redo).json()
            self.assertEqual([], again["items"])
            undo["token"] = again["workspace"]["media_history"]["undo"]["token"]
            saved = client.post("/api/packages/save", json={"path": str(self.root / "clean.apkg")})
            self.assertEqual(200, saved.status_code, saved.text)
            self.assertFalse(staged.exists())
            self.assertEqual({"undo": None, "redo": None}, saved.json()["workspace"]["media_history"])
            self.assertEqual(409, client.post("/api/media/history", json=undo).status_code)
            self.assertEqual([], client.get("/api/media").json())

    def test_media_undo_reserves_pending_ids_and_never_overwrites_a_reused_name(self) -> None:
        sound = self.root / "sound.mp3"
        sound.write_bytes(b"old")
        with TestClient(backend.app) as client:
            self._open_workspace(client)
            key = client.post("/api/media/import", json={"paths": [str(sound)]}).json()["items"][0]["stored_name"]
            staged = backend.app.state.workspace.require_package().pending_media[key]
            deleted = client.delete(f"/api/media/{key}").json()
            undo = {"direction": "undo", "token": deleted["workspace"]["media_history"]["undo"]["token"]}
            sound.write_bytes(b"different")
            other = client.post("/api/media/import", json={"paths": [str(sound)]}).json()["items"][0]["stored_name"]
            self.assertNotEqual(key, other)
            self.assertEqual(409, client.post("/api/media/history", json=undo).status_code)
            self.assertEqual(b"different", client.get(f"/api/media/{other}").content)
            client.patch(f"/api/media/{other}", json={"name": "other.mp3"})
            self.assertEqual(200, client.post("/api/media/history", json=undo).status_code)
            self.assertEqual(b"old", client.get(f"/api/media/{key}").content)
            client.delete(f"/api/media/{key}")
            self._open_workspace(client)
            self.assertFalse(staged.exists())

    def test_media_redo_rechecks_new_references_and_preserves_note_edits(self) -> None:
        with TestClient(backend.app) as client:
            _, note_type_id = self._open_workspace(client)
            key = client.get("/api/media").json()[0]["stored_name"]
            deleted = client.delete(f"/api/media/{key}?force=true").json()
            undo = {"direction": "undo", "token": deleted["workspace"]["media_history"]["undo"]["token"]}
            restored = client.post("/api/media/history", json=undo).json()
            redo = {"direction": "redo", "token": restored["workspace"]["media_history"]["redo"]["token"]}
            route = f"/api/note-types/{note_type_id}/notes/0/fields/0"
            client.patch(route, json={"value": "[sound:answer.mp3]"})
            self.assertEqual(409, client.post("/api/media/history", json=redo).status_code)
            self.assertEqual(self.audio_bytes, client.get(f"/api/media/{key}").content)
            workspace = client.get("/api/workspace").json()
            self.assertEqual("[sound:answer.mp3]", workspace["note_types"][0]["notes"][0][0])
            self.assertTrue(workspace["bulk_history"]["undo"])

    def test_media_bulk_delete_scans_deck_references_once(self) -> None:
        assets = []
        for index in range(4):
            asset = self.root / f"badge{index}.svg"
            asset.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
            assets.append(str(asset))

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            self.assertEqual(200, client.post("/api/media/import", json={"paths": assets}).status_code)
            client.patch(f"/api/note-types/{note_type_id}/templates/0", json={"front": '<img src="badge0.svg">'})
            stored_names = [item["stored_name"] for item in client.get("/api/media").json() if item["name"] != "answer.mp3"]

            blocked = client.post("/api/media/delete", json={"stored_names": stored_names})
            self.assertEqual(409, blocked.status_code, blocked.text)
            self.assertIn("badge0.svg", blocked.json()["detail"])

            real_health = api_media.media_health
            calls = []

            def counted(package):
                calls.append(package)
                return real_health(package)

            with patch("anki_helper.api_media.media_health", counted):
                forced = client.post("/api/media/delete", json={"stored_names": stored_names, "force": True})

            self.assertEqual(200, forced.status_code, forced.text)
            self.assertEqual(1, len(calls))
            self.assertEqual(["answer.mp3"], [item["name"] for item in client.get("/api/media").json()])

    def test_media_export_respects_type_filter(self) -> None:
        asset = self.root / "badge.svg"
        asset.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            imported = client.post("/api/media/import", json={"paths": [str(asset)], "template_asset": True})
            self.assertEqual(200, imported.status_code, imported.text)

            filtered = client.get(f"/api/note-types/{note_type_id}/export/media", params={"media_type": "audio"})
            self.assertEqual(200, filtered.status_code, filtered.text)
            self.assertIn("_미디어_음성.zip", unquote(filtered.headers.get("content-disposition", "")))
            with zipfile.ZipFile(io.BytesIO(filtered.content)) as archive:
                self.assertEqual(["media/answer.mp3"], archive.namelist())

            complete = client.get(f"/api/note-types/{note_type_id}/export/media")
            self.assertEqual(200, complete.status_code, complete.text)
            disposition = unquote(complete.headers.get("content-disposition", ""))
            self.assertIn("_미디어.zip", disposition)
            self.assertNotIn("_미디어_음성.zip", disposition)
            with zipfile.ZipFile(io.BytesIO(complete.content)) as archive:
                self.assertEqual(["media/_badge.svg", "media/answer.mp3"], sorted(archive.namelist()))

    def test_media_export_rejects_unsafe_media_name_with_client_error(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            item = client.get("/api/media").json()[0]
            package = backend.app.state.workspace.package
            assert package is not None
            package.media[item["stored_name"]] = "../escaped.mp3"

            response = client.get(f"/api/note-types/{note_type_id}/export/media")
            self.assertEqual(400, response.status_code, response.text)
            self.assertIn("내보낼 수 없는 미디어", response.json()["detail"])

    def test_media_rename_updates_references(self) -> None:
        asset = self.root / "badge.svg"
        asset.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            imported = client.post("/api/media/import", json={"paths": [str(asset)], "template_asset": True})
            self.assertEqual(200, imported.status_code, imported.text)
            client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={"front": '<img src="_badge.svg">{{Front}}'},
            )
            client.patch(
                f"/api/note-types/{note_type_id}/notes/0/fields/1",
                json={"value": "[sound:answer.mp3]"},
            )
            badge = next(item for item in client.get("/api/media").json() if item["name"] == "_badge.svg")
            sound = next(item for item in client.get("/api/media").json() if item["name"] == "answer.mp3")

            renamed = client.patch(f"/api/media/{badge['stored_name']}", json={"name": "_logo.svg"})
            self.assertEqual(200, renamed.status_code, renamed.text)
            self.assertEqual("_badge.svg", renamed.json()["old_name"])
            self.assertEqual("_logo.svg", renamed.json()["new_name"])
            template = client.get("/api/workspace").json()["note_types"][0]["templates"][0]["front"]
            self.assertIn('src="_logo.svg"', template)

            blocked = client.patch(f"/api/media/{sound['stored_name']}", json={"name": "answer.wav"})
            self.assertEqual(400, blocked.status_code, blocked.text)

    def test_move_notes_between_note_types_with_field_mapping(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, source_id = self._open_workspace(client)
            cloned = client.post(
                f"/api/note-types/{source_id}/clone",
                json={"name": "Target", "move_cards": False},
            )
            self.assertEqual(200, cloned.status_code, cloned.text)
            target_id = cloned.json()["selected_note_type_id"]
            self.assertNotEqual(source_id, target_id)

            # Leave the clone empty so the move appends only the source cards.
            package = backend.app.state.workspace.package
            assert package is not None
            destination = next(item for item in package.note_types if item.id == target_id)
            destination.notes = []
            package.note_ids[target_id] = []

            moved = client.post(
                f"/api/note-types/{source_id}/move-notes",
                json={"destination_id": target_id, "mapping": {"0": 1, "1": 0}},
            )
            self.assertEqual(200, moved.status_code, moved.text)
            payload = moved.json()
            self.assertEqual(1, payload["moved"])
            self.assertEqual(target_id, payload["workspace"]["selected_note_type_id"])

            types = {item["id"]: item for item in payload["workspace"]["note_types"]}
            self.assertEqual([], types[source_id]["notes"])
            self.assertEqual([["[sound:answer.mp3]", "question"]], types[target_id]["notes"])

            deleted = client.delete(f"/api/note-types/{source_id}")
            self.assertEqual(200, deleted.status_code, deleted.text)
            remaining = deleted.json()["note_types"]
            self.assertEqual(1, len(remaining))
            self.assertEqual("Target", remaining[0]["name"])

            same = client.post(
                f"/api/note-types/{target_id}/move-notes",
                json={"destination_id": target_id, "mapping": {"0": 0}},
            )
            self.assertEqual(400, same.status_code, same.text)

    def test_preview_embeds_pending_design_assets(self) -> None:
        asset = self.root / "badge.svg"
        asset.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.post("/api/media/import", json={"paths": [str(asset)], "template_asset": True})
            client.patch(
                f"/api/note-types/{note_type_id}/css",
                json={"css": '.badge { background-image: url("_badge.svg"); }'},
            )
            client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={"front": '<img src="_badge.svg">'},
            )
            preview = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]
            badge_item = next(item for item in client.get("/api/media").json() if item["name"] == "_badge.svg")
            badge_url = re.compile(rf"/api/preview-media/[^/]+/{re.escape(badge_item['stored_name'])}")

            self.assertNotIn('src="_badge.svg"', preview)
            self.assertNotIn('url("_badge.svg")', preview)
            self.assertEqual(3, len(badge_url.findall(preview)))

    def test_preview_resolves_anki_font_face_underscore_urls(self) -> None:
        font = self.root / "KNMaiyuan-Regular.ttf"
        font.write_bytes(b"OTTO")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            imported = client.post("/api/media/import", json={"paths": [str(font)]})
            self.assertEqual(200, imported.status_code, imported.text)
            self.assertEqual("_KNMaiyuan-Regular.ttf", imported.json()["items"][0]["name"])
            client.patch(
                f"/api/note-types/{note_type_id}/css",
                json={"css": '@font-face { font-family: myfont; src: url("_KNMaiyuan-Regular.ttf"); }'},
            )
            preview = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]
            font_item = next(item for item in client.get("/api/media").json() if item["name"] == "_KNMaiyuan-Regular.ttf")
            font_url = re.compile(rf"/api/preview-media/[^/]+/{re.escape(font_item['stored_name'])}")
            self.assertNotIn('url("_KNMaiyuan-Regular.ttf")', preview)
            self.assertGreaterEqual(len(font_url.findall(preview)), 1)

    def test_preview_fills_ankis_special_template_fields(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={"front": "{{Deck}} | {{Subdeck}} | {{Type}} | {{Card}} | {{CardFlag}} | {{Tags}}"},
            )
            preview = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]

            self.assertIn("API test | API test | Basic | Card 1 | flag0 |", preview)

    def test_preview_selects_a_cloze_card_by_number(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.patch(f"/api/note-types/{note_type_id}/templates/0", json={"front": "{{cloze:Front}}"})
            client.patch(
                f"/api/note-types/{note_type_id}/notes/0/fields/0",
                json={"value": "{{c1::Ankara}} is in {{c3::Turkey}}"},
            )

            first = client.get(f"/api/note-types/{note_type_id}/preview").json()
            third = client.get(f"/api/note-types/{note_type_id}/preview", params={"cloze_ordinal": 3}).json()

            self.assertEqual([1, 3], first["cloze_ordinals"])
            self.assertEqual(1, first["cloze_ordinal"])
            self.assertIn('<span class="cloze" data-ordinal="1">[...]</span>', first["html"])
            self.assertEqual(3, third["cloze_ordinal"])
            self.assertIn('<span class="cloze-inactive" data-ordinal="1">Ankara</span>', third["html"])
            self.assertIn('<span class="cloze" data-ordinal="3">[...]</span>', third["html"])

    def test_preview_keeps_the_place_of_an_unplayable_tts_control(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={"front": "{{tts en_US voices=Bob:Front}}"},
            )
            preview = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]

            self.assertIn("class='replay-button soundLink anki-tts' disabled", preview)
            self.assertIn("aria-label='TTS 자리: question'", preview)
            self.assertIn(".replay-button:disabled{opacity:.5", preview)

    def test_preview_only_ships_media_a_scriptless_card_can_reach(self) -> None:
        unrelated = self.root / "unrelated.png"
        unrelated.write_bytes(b"\x89PNG\r\n\x1a\n")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.post("/api/media/import", json={"paths": [str(unrelated)]})

            quiet = client.get(f"/api/note-types/{note_type_id}/preview", params={"side": "back"}).json()["html"]
            self.assertNotIn('"unrelated.png":', quiet)
            self.assertIn('"answer.mp3":', quiet)

            client.patch(f"/api/note-types/{note_type_id}/templates/0", json={"front": "<script>run()</script>"})
            scripted = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]
            self.assertIn('"unrelated.png":', scripted)

    def test_preview_uses_anki_compatible_replay_button(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            preview = client.get(
                f"/api/note-types/{note_type_id}/preview",
                params={"side": "back"},
            ).json()["html"]
            self.assertIn("class='replay-button anki-audio sound'", preview)
            self.assertIn("aria-label='음성 재생'><span><svg", preview)
            self.assertIn("<svg class='playImage' viewBox='0 0 64 64'", preview)
            self.assertIn("<circle cx='32' cy='32' r='29'/>", preview)
            self.assertIn(".replay-button span{display:inline-flex", preview)

    def test_preview_does_not_autoplay_frontside_audio_again_on_answer(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.patch(
                f"/api/note-types/{note_type_id}/notes/0/fields/0",
                json={"value": "[sound:answer.mp3]"},
            )
            preview = client.get(
                f"/api/note-types/{note_type_id}/preview",
                params={"side": "back"},
            ).json()["html"]

            self.assertEqual(2, preview.count("class='replay-button anki-audio sound'"))
            self.assertEqual(1, preview.count("data-autoplay='false'"))

    def test_preview_resolves_quoted_sound_filenames_safely(self) -> None:
        sound = self.root / "teacher's answer.mp3"
        sound.write_bytes(b"audio")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.post("/api/media/import", json={"paths": [str(sound)]})
            client.patch(
                f"/api/note-types/{note_type_id}/notes/0/fields/1",
                json={"value": "[sound:teacher's answer.mp3]"},
            )
            preview = client.get(
                f"/api/note-types/{note_type_id}/preview",
                params={"side": "back"},
            ).json()["html"]
            self.assertIn("/api/preview-media/", preview)
            self.assertEqual(1, preview.count("class='replay-button anki-audio sound'"))

    def test_preview_resolves_dynamic_template_media_assignments(self) -> None:
        asset = self.root / "badge.svg"
        asset.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
        stylesheet = self.root / "theme.css"
        stylesheet.write_text('.badge{background:url("_badge.svg")}', encoding="utf-8")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.post(
                "/api/media/import",
                json={"paths": [str(asset), str(stylesheet)], "template_asset": True},
            )
            client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={
                    "front": (
                        '<script>const filename = "./_badge.svg"; image.src = filename;'
                        'image.srcset = `${filename} 1x, _badge.svg 2x`;'
                        'const panel = document.createElement("div");'
                        'panel.style.backgroundImage = `url("${filename}")`; document.body.append(panel);'
                        'const style = document.createElement("style");'
                        'style.textContent = `.badge{background:url("${filename}")}`; document.head.append(style);'
                        'const link = document.createElement("link"); link.rel = "stylesheet";'
                        'link.href = "_theme.css"; document.head.append(link);'
                        "</script>"
                    )
                },
            )
            preview = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]

            self.assertIn('"_badge.svg":', preview)
            self.assertRegex(preview, r'"_theme\.css":\s*"data:text/css;base64,')
            self.assertIn('image.srcset = `${filename} 1x, _badge.svg 2x`', preview)
            self.assertIn('patch(HTMLImageElement.prototype,"src")', preview)
            self.assertIn('patch(HTMLImageElement.prototype,"srcset",resolveSrcset)', preview)
            self.assertIn('patch(CSSStyleDeclaration.prototype,property,resolveCss)', preview)
            self.assertIn('attributeFilter:["src","srcset","poster","href","style"]', preview)
            self.assertIn("element instanceof HTMLStyleElement", preview)
            self.assertLess(preview.index('patch(HTMLImageElement.prototype,"src")'), preview.index("image.src = filename"))
            self.assertIn("https://preview.invalid/", preview)
            self.assertIn('plain.split("/").filter(Boolean).pop()', preview)
            self.assertNotIn("document.baseURI", preview)
            self.assertRegex(preview, r'const filename = "http://[^"]+/api/preview-media/[^"]+"')
            self.assertRegex(preview, r'link\.href = "data:text/css;base64,')

    def test_preview_uses_opaque_iframe_storage_without_parent_access(self) -> None:
        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            preview = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]
            self.assertNotIn("window.parent", preview)
            self.assertIn('Object.defineProperty(window,"localStorage"', preview)
            self.assertIn('Object.defineProperty(window,"sessionStorage"', preview)
            # Flipping a card re-injects this script into #qa. Anki does not
            # allocate a fresh Storage on reveal, so the helper must reuse the
            # same in-memory buckets instead of wiping the previous side's state.
            self.assertIn(
                "window.__ankiHelperCardState||(window.__ankiHelperCardState=",
                preview,
            )

    def test_preview_rewrites_linked_stylesheet_assets(self) -> None:
        asset = self.root / "badge.svg"
        asset.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
        stylesheet = self.root / "theme.css"
        stylesheet.write_text('.badge { background-image: url("_badge.svg"); }', encoding="utf-8")

        with TestClient(backend.app) as client:
            _workspace, note_type_id = self._open_workspace(client)
            client.post("/api/media/import", json={"paths": [str(asset), str(stylesheet)], "template_asset": True})
            client.patch(
                f"/api/note-types/{note_type_id}/templates/0",
                json={"front": '<link rel="stylesheet" href="_theme.css">'},
            )
            preview = client.get(f"/api/note-types/{note_type_id}/preview").json()["html"]

            encoded = preview.split("data:text/css;base64,", 1)[1].split('"', 1)[0]
            stylesheet_preview = __import__("base64").b64decode(encoded).decode("utf-8")
            self.assertIn("/api/preview-media/", stylesheet_preview)


@unittest.skipUnless(API_TESTS_AVAILABLE, "FastAPI and httpx2 are required for API integration tests")
class WorkspaceSerializationTests(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch_serializes_overlapping_requests(self) -> None:
        """Two overlapping requests against the shared workspace must not interleave.

        Route handlers are plain ``def`` functions, so Starlette runs each one
        in a worker thread: without the middleware's lock, a fast request
        could start and finish while a slower one is still in flight. ``fast``
        has zero delay here, so if the lock ever let it jump the queue,
        "fast-start" would land before "slow-end" in ``order``.
        """
        order: list[str] = []

        def make_call_next(label: str, delay: float):
            async def call_next(_request):
                order.append(f"{label}-start")
                await asyncio.sleep(delay)
                order.append(f"{label}-end")
                return label

            return call_next

        middleware = backend.SerializeWorkspaceAccessMiddleware(app=lambda *_args: None)
        await asyncio.gather(
            middleware.dispatch(None, make_call_next("slow", 0.05)),
            middleware.dispatch(None, make_call_next("fast", 0.0)),
        )

        self.assertEqual(["slow-start", "slow-end", "fast-start", "fast-end"], order)


if __name__ == "__main__":
    unittest.main()
