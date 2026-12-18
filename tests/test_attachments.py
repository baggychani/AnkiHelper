"""Attachment workflows only touch disposable decks, media and stub Azure audio."""

import base64
import tempfile
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper import azure_speech
from anki_helper.backend import create_app
from anki_helper.media import _read_media_bytes, import_media, media_items
from anki_helper.package_io import read_apkg, save_apkg
from anki_helper.tables import create_package_from_table

AUDIO = b"\xff\xfb\x90\x64" + b"synthetic" * 46
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgQIAKkBonAAAAABJRU5ErkJggg=="
)
VOICE = "hi-IN-SwaraNeural"
FILENAME = "w_hi_f_paise.mp3"
SOUND = f"[sound:{FILENAME}]"


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch("anki_helper.package_io._backup_dir", return_value=self.root))
        stack.enter_context(patch.object(azure_speech, "_cache", azure_speech._SpeechCache()))
        stack.enter_context(patch.object(azure_speech, "_path", return_value=self.root / "speech.dat"))
        stack.enter_context(patch.object(azure_speech, "_load", return_value=("centralindia", "test")))
        stack.enter_context(patch.object(azure_speech, "_request", side_effect=AssertionError("unexpected Azure call")))
        self.synthesize = stack.enter_context(patch.object(azure_speech, "synthesize", return_value=AUDIO))
        app = create_app()
        self.state = app.state.workspace
        self.client = stack.enter_context(TestClient(app))
        self.activate(create_package_from_table(
            ["단어", "음성", "로마자"],
            [
                ["पैसे", "", "paise"], ["पैसे", "", "paise"], ["पैसे", "", "paise"],
                ["चाय", "", "chai"], ["पानी", "[sound:manual.mp3]", "paani"], ["पानी", "", "paani"],
            ],
            deck_name="힌디어", note_type_name="어휘", front_field=0, back_field=2,
        ))

    def activate(self, package):
        self.state.activate(package, requires_save_as=True)
        self.package = package
        self.item = package.note_types[0]
        self.base = f"/api/note-types/{self.item.id}/"

    def post(self, action, **body):
        response = self.client.post(self.base + "attachments/" + action, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def speech(self, rows, **options):
        return self.post(
            "preview", kind="speech", rows=rows, source=0, target=1,
            voice=VOICE, gender="f", group="w", label=2, **options,
        )

    def finish(self, token):
        for _ in range(len(self.item.notes)):
            result = self.post("step", token=token)
            self.assertFalse(result["failed"], result["errors"])
            if not result["remaining"]:
                return self.post("apply", token=token)
        self.fail("Attachment steps did not finish")

    def media(self):
        return {entry["name"]: entry["stored_name"] for entry in media_items(self.package)}

    def test_sample_uses_clean_text_and_exact_naming_rules_without_replacing_plan(self):
        self.item.notes[3][0] = " <b>चाय</b> [sound:guide.mp3] "
        options = dict(
            kind="speech", rows=[3], source=0, target=1, label=2, voice=VOICE,
            prefix="deck_", gender="f", group="s", rate=15,
        )
        with patch("anki_helper.speech_files.date") as today:
            today.today.return_value = date(2026, 12, 17)
            sample = self.post("sample", **options)
            self.assertEqual(sample, {"text": "चाय", "name": "deck_261217-4_hi_f_chai.mp3"})
            collision = self.root / sample["name"]
            collision.write_bytes(AUDIO)
            import_media(self.package, [collision])
            plan = self.post("preview", **options)
            renamed = self.post("sample", **options)
        self.assertNotEqual(renamed["name"], sample["name"])
        self.assertEqual(renamed["name"], plan["entries"][0]["name"])
        self.post("cancel", token=plan["token"])
        self.assertEqual(self.item.notes[3][1], "")
        self.synthesize.assert_not_called()

    def test_sample_allows_only_one_row_and_limits_the_audition_length(self):
        options = dict(kind="speech", source=0, target=1, voice=VOICE)
        self.item.notes[0][0] = "<br>[sound:skip.mp3]"
        self.item.notes[1][0] = "a" * 400
        self.assertEqual(self.post("sample", rows=[0], **options), {"text": "", "name": ""})
        self.assertEqual(self.post("sample", rows=[1], **options)["text"], "a" * azure_speech.MAX_PREVIEW)
        for rows in ([], [0, 1], [-1]):
            response = self.client.post(self.base + "attachments/sample", json={**options, "rows": rows})
            self.assertEqual(response.status_code, 400)
        self.synthesize.assert_not_called()

    def test_previewed_clip_is_pinned_and_excluded_from_batch_character_estimate(self):
        payload = {"voice": VOICE, "rate": 10, "text": "पैसे"}
        for _ in range(2):
            preview = self.client.post("/api/speech/preview", json=payload)
            self.assertEqual(base64.b64decode(preview.json()["audio"]), AUDIO)
        plan = self.speech([0, 1, 3], rate=10)
        self.assertEqual((plan["updated"], plan["tasks"], plan["cached"]), (3, 2, 1))
        self.assertEqual((plan["characters"], plan["current"]), (len("चाय"), "पैसे"))
        # An eviction after the user reviewed the estimate must not increase paid requests.
        azure_speech._clear_cache()
        self.synthesize.return_value = AUDIO + b"second"
        first = self.post("step", token=plan["token"])
        self.assertEqual((first["current"], first["done"]), ("चाय", 1))
        self.assertEqual(first["recent"], [{"name": FILENAME, "text": "पैसे"}])
        self.synthesize.assert_called_once_with("पैसे", VOICE, 10)
        self.finish(plan["token"])
        self.assertEqual(self.synthesize.call_count, 2)
        self.synthesize.assert_called_with("चाय", VOICE, 10)
        self.assertTrue(_read_media_bytes(self.package, self.media()[FILENAME]).endswith(AUDIO))
        self.assertEqual([row[1] for row in self.item.notes[:2]], [SOUND, SOUND])

    def test_listen_only_returns_completed_speech_in_the_active_job(self):
        for pos in range(4):
            self.item.notes[pos] = [f"word{pos}", "", f"label{pos}"]
        plan = self.speech([0, 1, 2, 3])
        token = plan["token"]
        name = plan["entries"][0]["name"]
        url = self.base + "attachments/listen"
        self.assertEqual(self.client.post(url, json={"token": token, "name": name}).status_code, 404)
        for _ in range(4):
            progress = self.post("step", token=token)
        self.assertEqual(progress["current"], "")
        self.assertEqual([entry["text"] for entry in progress["recent"]], ["word3", "word2", "word1"])
        audio = self.post("listen", token=token, name=name)
        self.assertTrue(base64.b64decode(audio["audio"]).endswith(AUDIO))
        self.assertEqual(self.client.post(url, json={"token": "stale", "name": name}).status_code, 409)
        self.assertEqual(self.client.post(url, json={"token": token, "name": "other.mp3"}).status_code, 404)
        self.post("cancel", token=token)
        self.assertEqual(self.client.post(url, json={"token": token, "name": name}).status_code, 409)
        self.assertEqual(self.synthesize.call_count, 4)

    def test_five_hundred_recordings_batch_roundtrip_and_history(self):
        data = [[f"word{i}", ""] for i in range(500)]
        self.activate(create_package_from_table(
            ["Word", "Audio"], data, deck_name="Listening", note_type_name="Words", front_field=0, back_field=1,
        ))
        directory = self.root / "recordings"
        directory.mkdir()
        for pos in range(500):
            (directory / f"word{pos}.mp3").write_bytes(AUDIO + str(pos).encode())
        plan = self.post("preview", rows=list(range(500)), source=0, target=1, folder=str(directory), kind="audio")
        self.assertEqual((plan["tasks"], plan["updated"], plan["unused"]), (500, 500, []))
        self.finish(plan["token"])
        self.assertEqual(len(self.package.media), 500)
        self.assertEqual(self.client.post(self.base + "bulk/undo").status_code, 200)
        self.assertEqual(self.item.notes, data)
        self.assertFalse(self.package.media)
        self.assertEqual(self.client.post(self.base + "bulk/redo").status_code, 200)
        target = self.root / "listening.apkg"
        save_apkg(self.package, target, backup=False)
        saved = read_apkg(target)
        self.assertEqual(len(saved.media), 500)
        self.assertEqual(saved.note_types[0].notes, [[word, f"[sound:{word}.mp3]"] for word, _ in data])
        self.synthesize.assert_not_called()

    def test_one_request_readable_filename_undo_redo_and_reuse_after_reopen(self):
        plan = self.speech([0, 1])
        self.synthesize.assert_not_called()
        self.assertEqual(plan["characters"], len("पैसे"))
        self.assertEqual(plan["tasks"], 1)
        self.assertEqual([row["name"] for row in plan["entries"]], [FILENAME, FILENAME])
        job = self.post("step", token=plan["token"])
        self.assertEqual((job["remaining"], job["failed"], job["done"]), (0, 0, 1))
        self.assertEqual(self.item.notes[0][1], "")
        self.post("apply", token=plan["token"])
        self.synthesize.assert_called_once()
        self.assertEqual([row[1] for row in self.item.notes[:3]], [SOUND, SOUND, ""])
        self.assertIn(FILENAME, self.media())
        self.assertEqual(self.client.post(self.base + "bulk/undo").status_code, 200)
        self.assertEqual([row[1] for row in self.item.notes[:3]], ["", "", ""])
        self.assertNotIn(FILENAME, self.media())
        self.assertEqual(self.client.post(self.base + "bulk/redo").status_code, 200)
        self.assertEqual([row[1] for row in self.item.notes[:3]], [SOUND, SOUND, ""])
        target = self.root / "result.apkg"
        save_apkg(self.package, target, backup=False)
        self.activate(read_apkg(target))
        self.assertIn(AUDIO, _read_media_bytes(self.package, self.media()[FILENAME]))
        repeated = self.speech([2])
        self.assertEqual((repeated["characters"], repeated["tasks"]), (0, 0))
        self.post("apply", token=repeated["token"])
        self.assertEqual(self.item.notes[2][1], SOUND)
        self.synthesize.assert_called_once()

    def test_refresh_preserves_manual_recordings_and_shared_original(self):
        manual = self.root / "manual.mp3"
        recorded = AUDIO + b"recorded"
        manual.write_bytes(recorded)
        import_media(self.package, [manual])
        self.finish(self.speech([0, 1])["token"])
        self.synthesize.return_value = AUDIO + b"new"
        preview = self.speech([0, 4], policy="refresh", rate=-20)
        self.assertEqual(preview["tasks"], 1)
        self.finish(preview["token"])
        self.assertEqual(self.synthesize.call_count, 2)
        self.assertEqual(self.item.notes[4][1], "[sound:manual.mp3]")
        self.assertEqual(_read_media_bytes(self.package, self.media()["manual.mp3"]), recorded)
        self.assertEqual(self.item.notes[1][1], SOUND)
        self.assertNotEqual(self.item.notes[0][1], SOUND)
        self.assertNotIn(AUDIO + b"new", _read_media_bytes(self.package, self.media()[FILENAME]))

    def test_failed_requests_only_are_retried_and_cannot_be_silently_applied(self):
        self.synthesize.side_effect = [AUDIO, ValueError("일시적 오류"), AUDIO + b"retry"]
        token = self.speech([0, 3])["token"]
        self.assertEqual(self.post("step", token=token)["remaining"], 1)
        job = self.post("step", token=token)
        self.assertEqual((job["failed"], job["remaining"]), (1, 0))
        self.assertTrue(job["errors"])
        response = self.client.post(self.base + "attachments/apply", json={"token": token})
        self.assertIn(response.status_code, (400, 409))
        self.assertEqual(self.item.notes[0][1], "")
        retry = self.post("retry", token=token)
        self.assertEqual((retry["current"], retry["done"], retry["remaining"], retry["failed"]), ("चाय", 1, 1, 0))
        self.assertEqual(retry["recent"], [{"name": FILENAME, "text": "पैसे"}])
        finished = self.post("step", token=token)
        self.assertEqual((finished["current"], finished["done"], finished["remaining"]), ("", 2, 0))
        self.assertEqual([entry["text"] for entry in finished["recent"]], ["चाय", "पैसे"])
        self.post("apply", token=token)
        self.assertEqual(self.synthesize.call_count, 3)
        self.assertEqual(self.synthesize.call_args_list[1], self.synthesize.call_args_list[2])
        self.assertTrue(all(self.item.notes[pos][1].startswith("[sound:") for pos in (0, 3)))

    def test_cancelling_mid_job_does_not_attach_anything_or_replay(self):
        before = self.media()
        token = self.speech([0, 3])["token"]
        self.assertEqual(self.post("step", token=token)["remaining"], 1)
        self.post("cancel", token=token)
        self.assertEqual(self.media(), before)
        self.assertEqual(self.item.notes[0][1], "")
        response = self.client.post(self.base + "attachments/step", json={"token": token})
        self.assertIn(response.status_code, (400, 409))
        self.synthesize.assert_called_once()

    def test_stale_note_preview_is_rejected_before_the_first_paid_request(self):
        token = self.speech([0])["token"]
        self.item.notes[0][0] = "बदलाव"
        response = self.client.post(self.base + "attachments/step", json={"token": token})
        self.assertEqual(response.status_code, 409)
        self.synthesize.assert_not_called()
        self.assertEqual(self.item.notes[0][1], "")

    def test_changed_folder_file_is_skipped_after_explicit_partial_approval(self):
        (self.root / "paise.mp3").write_bytes(AUDIO + b"paise")
        (self.root / "chai.mp3").write_bytes(AUDIO + b"chai")
        token = self.post(
            "preview", kind="audio", rows=[0, 3], source=2, target=1, folder=str(self.root),
        )["token"]
        (self.root / "chai.mp3").write_bytes(AUDIO + b"different")
        job = self.post("step", token=token)
        self.assertEqual((job["done"], job["failed"], job["remaining"]), (1, 1, 0))
        self.assertEqual(job["recent"], [])
        listen = self.client.post(self.base + "attachments/listen", json={"token": token, "name": "paise.mp3"})
        self.assertEqual(listen.status_code, 404)
        self.post("apply", token=token, allow_partial=True)
        self.assertEqual(self.item.notes[0][1], "[sound:paise.mp3]")
        self.assertEqual(self.item.notes[3][1], "")
        self.assertEqual(set(self.media()), {"paise.mp3"})
        self.synthesize.assert_not_called()

    def test_folder_assigns_multiple_files_without_guessing_ambiguous_or_missing_names(self):
        for name in ("paise.mp3", "chai.mp3", "chai.wav", "unrelated.mp3"):
            (self.root / name).write_bytes(AUDIO + name.encode())
        plan = self.post(
            "preview", kind="audio", rows=[0, 3, 5], source=2, target=1, folder=str(self.root),
        )
        self.assertIn("unrelated.mp3", plan["unused"])
        self.assertEqual(len(plan["entries"]), 3)
        self.assertEqual([row["status"] for row in plan["entries"]], ["ready", "ambiguous", "missing"])
        self.finish(plan["token"])
        self.assertEqual(self.item.notes[0][1], "[sound:paise.mp3]")
        self.assertEqual([self.item.notes[pos][1] for pos in (1, 3, 5)], ["", "", ""])
        self.assertEqual(set(self.media()), {"paise.mp3"})
        for name in ("pic_CHAI_hi.png", "pic_paani_hi.png"):
            (self.root / name).write_bytes(PNG)
        images = self.post(
            "preview", kind="image", rows=[3, 5], source=2, target=1, folder=str(self.root),
            ignore_case=True, prefix="pic_", suffix="_hi",
        )
        self.finish(images["token"])
        for row, name in ((3, "pic_CHAI_hi.png"), (5, "pic_paani_hi.png")):
            self.assertIn("<img", self.item.notes[row][1])
            self.assertIn(name, self.item.notes[row][1])
            self.assertEqual(_read_media_bytes(self.package, self.media()[name]), PNG)
        self.synthesize.assert_not_called()
