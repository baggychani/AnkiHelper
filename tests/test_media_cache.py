"""Media list, byte-range, and reindex behavior against temporary APKG files."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

from anki_helper import anki_package as apkg
from anki_helper import backend


class MediaCacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        seed = apkg.create_package_from_table(
            ["Front", "Back"], [["one", "two"]], deck_name="Test", note_type_name="Basic", front_field=0, back_field=1,
        )
        self.addCleanup(seed.source.unlink, missing_ok=True)
        self.source = self.root / "modern.apkg"
        self.entries = [("first.mp3", b"ID3-first" * 1024), ("second.mp3", b"ID3-second" * 2048)]
        with ZipFile(seed.source) as original, ZipFile(self.source, "w") as archive:
            archive.writestr("collection.anki21b", apkg._compress_anki21b(original.read("collection.anki2")))
            archive.writestr("media", apkg._compress_anki21b(apkg._encode_modern_media_index(self.entries)))
            for index, (_, data) in enumerate(self.entries):
                archive.writestr(str(index), apkg._compress_anki21b(data))
        self.package = apkg.read_apkg(self.source)

    def test_list_uses_original_sizes_and_follows_renames_without_reopening_zip(self):
        with patch("anki_helper.media.zipfile.ZipFile", side_effect=AssertionError("unexpected ZIP open")):
            first = apkg.media_items(self.package)
            self.assertEqual([item["size"] for item in first], [len(data) for _, data in self.entries])
            first[0]["size"] = 0
            renamed = apkg.rename_media(self.package, "0", "z-last.mp3")
            self.assertEqual(renamed["size"], len(self.entries[0][1]))
            self.assertEqual([item["stored_name"] for item in apkg.media_items(self.package)], ["1", "0"])
            apkg.remove_media(self.package, "1")
            self.assertEqual(apkg.media_items(self.package), [renamed])

    def test_media_and_preview_share_a_single_decode_and_refuse_changed_sources(self):
        state = backend.BackendState(package=self.package)
        with patch.object(backend.app.state, "workspace", state), TestClient(backend.app) as client:
            path = "/api/media/0"
            preview_path = f"/api/preview-media/{state.preview_token}/0"
            with patch("anki_helper.api_media.media_items", side_effect=AssertionError("unexpected full list")), \
                    patch("anki_helper.media.decode_media_payload", wraps=apkg.decode_media_payload) as decode:
                initial = client.get(path)
                self.assertEqual(initial.content, self.entries[0][1])
                with patch("anki_helper.api_media.hashlib.sha256", side_effect=AssertionError("unexpected second hash")):
                    partial = client.get(preview_path, headers={"range": "bytes=0-3"})
                self.assertEqual(initial.headers["etag"], partial.headers["etag"])
                self.assertEqual((partial.status_code, partial.content), (206, b"ID3-"))
                self.assertEqual(decode.call_count, 1)
                self.assertEqual(client.get(path + "?expected_name=old.mp3").status_code, 409)
                self.assertEqual(client.get("/api/preview-media/not-current/0").status_code, 404)
            with ZipFile(self.source, "a") as archive:
                archive.writestr("external-change", b"x")
            for url in (path, preview_path, "/api/media", "/api/media/health"):
                self.assertEqual(client.get(url).status_code, 409)

    def test_modern_reindex_reuses_unchanged_frames_and_hashes_only_new_assets(self):
        old = apkg._read_media_bytes(self.package, "0")
        self.assertEqual(old, self.entries[0][1])
        with ZipFile(self.source) as archive:
            unchanged = archive.read("1")
        apkg.remove_media(self.package, "0")
        apkg.rename_media(self.package, "1", "renamed.mp3")
        added = self.root / "added.mp3"
        added.write_bytes(b"brand new bytes")
        apkg.import_media(self.package, [added])
        for staged in self.package.pending_media.values():
            self.addCleanup(staged.unlink, missing_ok=True)
        with patch("anki_helper.media_index.decode_media_payload", side_effect=AssertionError("unexpected decode")), \
                patch("anki_helper.media_index.hashlib.sha1", wraps=hashlib.sha1) as sha:
            apkg.save_apkg(self.package, backup=False)
            for call in sha.call_args_list:
                self.assertNotIn(call.args[0], [data for _, data in self.entries])
            self.assertIn(added.read_bytes(), [call.args[0] for call in sha.call_args_list])
        self.assertEqual(apkg._read_media_bytes(self.package, "0"), self.entries[1][1])
        self.assertEqual(apkg._read_media_bytes(self.package, "1"), added.read_bytes())
        with ZipFile(self.source) as archive:
            self.assertEqual(archive.read("0"), unchanged)
            index = apkg._decompress_anki21b(archive.read("media"))
            expected = [("renamed.mp3", self.entries[1][1]), ("added.mp3", added.read_bytes())]
            self.assertEqual(index, apkg._encode_modern_media_index(expected))

    def test_staged_files_do_not_inherit_cached_bytes_or_sizes(self):
        apkg._read_media_bytes(self.package, "0")
        staged = self.root / "replacement.mp3"
        self.package.pending_media["0"] = staged
        for payload in (b"new", b"second replacement"):
            staged.write_bytes(payload)
            self.assertEqual(apkg._read_media_bytes(self.package, "0"), payload)
            self.assertEqual(apkg.media_items(self.package)[0]["size"], len(payload))
        apkg.save_apkg(self.package, backup=False)
        self.assertEqual(apkg._read_media_bytes(self.package, "0"), b"second replacement")
