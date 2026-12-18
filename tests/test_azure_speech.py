"""Use transient test credentials and fake HTTP responses. No Azure requests."""

import base64
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from fastapi import FastAPI
from fastapi.testclient import TestClient

from anki_helper import api_speech, azure_speech as speech

KEY = "sample-azure-key"
VOICE = "hi-IN-SwaraNeural"
AUDIO = b"\xff\xf3\x98\xc4" + b"x" * 100
SETTINGS = "/api/speech/settings"


class AzureSpeechTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(speech, "_cache", speech._SpeechCache()))
        self.path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "speech.dat"
        stack.enter_context(patch.object(speech, "_path", return_value=self.path))
        self.https = stack.enter_context(patch("http.client.HTTPSConnection"))
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.length = 0
        self.response.read.return_value = AUDIO
        app = FastAPI()
        app.include_router(api_speech.router)
        self.client = stack.enter_context(TestClient(app))

    @unittest.skipUnless(os.name == "nt", "current-user DPAPI requires Windows")
    def test_temporary_windows_credentials_survive_reload_then_delete(self):
        self.assertEqual(self.client.get(SETTINGS).json(), {"configured": False, "region": "", "key_tail": ""})
        result = self.client.put(SETTINGS, json={"key": KEY, "region": "KoreaCentral"})
        self.assertEqual(result.json(), {"configured": True, "region": "koreacentral", "key_tail": KEY[-4:]})
        self.assertEqual([self.path], list(self.path.parent.iterdir()))
        self.assertNotIn(KEY.encode(), self.path.read_bytes())
        self.assertEqual(self.client.get(SETTINGS).json(), result.json())
        self.assertEqual(speech._load(), ("koreacentral", KEY))
        self.path.write_bytes(b"damaged")
        self.assertEqual(self.client.get(SETTINGS).status_code, 400)
        self.assertEqual(self.client.delete(SETTINGS).json(), {"configured": False, "region": "", "key_tail": ""})
        self.assertFalse(self.path.exists())
        self.https.assert_not_called()

    def test_settings_show_only_the_last_four_characters_of_a_long_key(self):
        with patch.object(speech, "_load", return_value=("koreacentral", KEY)):
            self.assertEqual(self.client.get(SETTINGS).json(),
                             {"configured": True, "region": "koreacentral", "key_tail": "-key"})
        with patch.object(speech, "_load", return_value=("koreacentral", "short")):
            self.assertEqual(self.client.get(SETTINGS).json()["key_tail"], "")

    def test_bad_requests_never_reflect_the_key_or_write_plaintext(self):
        for body in (
            b'{"key":"sample-azure-key"',
            json.dumps({"key": KEY}).encode(),
            json.dumps({"key": KEY, "region": "eastus.example.net"}).encode(),
            json.dumps({"key": KEY, "region": ["eastus"]}).encode(),
            json.dumps({"key": KEY, "region": "https://eastus/"}).encode(),
            json.dumps({"key": KEY + "\r\nX-Foo: 1", "region": "eastus"}).encode(),
            json.dumps({"key": KEY * 4096, "region": "eastus"}).encode(),
        ):
            result = self.client.put(SETTINGS, content=body, headers={"Content-Type": "application/json"})
            self.assertEqual(result.status_code, 400)
            self.assertNotIn(KEY, result.text)
        with patch.object(speech, "_dpapi", side_effect=OSError(KEY)):
            result = self.client.put(SETTINGS, json={"key": KEY, "region": "centralindia"})
            self.assertEqual(result.status_code, 400)
            self.assertNotIn(KEY, result.text)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.client.get("/api/speech/voices").status_code, 400)
        self.https.assert_not_called()

    @patch.object(speech, "_load", Mock(return_value=("centralindia", KEY)))
    def test_voice_list_exposes_only_required_attributes(self):
        self.response.read.return_value = json.dumps([
            {"ShortName": VOICE, "Locale": "hi-IN", "LocalName": "स्वरा", "Gender": "Female", "Other": KEY},
            {"ShortName": "<bad>"}, None,
        ]).encode()
        response = self.client.get("/api/speech/voices")
        self.assertEqual(response.json(), [
            {"name": VOICE, "locale": "hi-IN", "display_name": "स्वरा", "gender": "Female"},
        ])
        self.https.assert_called_once_with("centralindia.tts.speech.microsoft.com", timeout=25)
        self.assertEqual(self.connection.request.call_args.args, ("GET", "/cognitiveservices/voices/list"))
        self.assertEqual(self.connection.request.call_args.kwargs["headers"]["Ocp-Apim-Subscription-Key"], KEY)
        self.connection.close.assert_called_once()

    @patch.object(speech, "_load", Mock(return_value=("centralindia", KEY)))
    def test_explicit_preview_sends_literal_ssml_text_and_returns_base64_audio(self):
        text = 'खाना & <audio src="https://invalid.example">नमस्ते</audio>'
        response = self.client.post("/api/speech/preview", json={"text": text, "voice": VOICE, "rate": -15})
        self.assertEqual(response.json(), {"audio": base64.b64encode(AUDIO).decode()})
        method = self.connection.request.call_args
        self.assertEqual(method.args, ("POST", "/cognitiveservices/v1"))
        self.assertEqual(method.kwargs["headers"]["X-Microsoft-OutputFormat"], speech.OUTPUT_FORMAT)
        doc = ElementTree.fromstring(method.kwargs["body"])
        self.assertEqual(doc.attrib["{http://www.w3.org/XML/1998/namespace}lang"], "hi-IN")
        self.assertEqual(doc[0].attrib["name"], VOICE)
        self.assertEqual(doc[0][0].attrib["rate"], "-15%")
        self.assertEqual(doc[0][0].text, text)
        self.assertFalse(list(doc[0][0]))
        self.assertNotIn(KEY.encode(), method.kwargs["body"])

    @patch.object(speech, "_load", Mock(return_value=("centralindia", KEY)))
    def test_voice_list_refresh_replaces_only_after_success(self):
        url = "/api/speech/voices"
        row = {"ShortName": VOICE, "Locale": "hi-IN", "LocalName": "स्वरा", "Gender": "Female"}
        self.response.read.return_value = json.dumps([row]).encode()
        first = self.client.get(url).json()
        self.assertEqual(self.client.get(url).json(), first)
        self.assertEqual(self.connection.request.call_count, 1)
        self.response.read.return_value = b"[]"
        self.assertEqual(self.client.get(url + "?refresh=true").status_code, 400)
        self.assertEqual(self.client.get(url).json(), first)
        self.response.read.return_value = json.dumps([{**row, "LocalName": "Swara"}]).encode()
        self.assertEqual(self.client.get(url + "?refresh=true").json()[0]["display_name"], "Swara")
        self.assertEqual(self.client.get(url).json()[0]["display_name"], "Swara")
        self.assertEqual(self.connection.request.call_count, 3)

    @patch.object(speech, "_load", Mock(return_value=("centralindia", KEY)))
    def test_preview_matches_exact_text_voice_rate_and_is_available_to_batch(self):
        url = "/api/speech/preview"
        sample = {"text": "पानी", "voice": VOICE, "rate": 10}
        for _ in range(2):
            result = self.client.post(url, json=sample)
            self.assertEqual(base64.b64decode(result.json()["audio"]), AUDIO)
        self.assertEqual(speech.cached_audio(**sample), AUDIO)
        self.assertEqual(self.connection.request.call_count, 1)
        for change in ({"voice": "hi-IN-AaravNeural"}, {"rate": 15}, {"text": "पानी?"}):
            self.assertIsNone(speech.cached_audio(**{**sample, **change}))
            self.assertEqual(self.client.post(url, json={**sample, **change}).status_code, 200)
        self.assertEqual(self.connection.request.call_count, 4)
        self.assertFalse(self.path.exists())

    def test_preview_cache_is_lru_and_bounded_by_audio_bytes(self):
        with patch.object(speech, "synthesize", return_value=AUDIO), patch.object(speech, "_MAX_PREVIEWS", 2):
            for word in ("one", "two", "one", "three"):
                speech.preview_audio(word, VOICE, 0)
            self.assertIsNone(speech.cached_audio("two", VOICE, 0))
            self.assertEqual(speech.cached_audio("one", VOICE, 0), AUDIO)
            with patch.object(speech, "_MAX_PREVIEW_BYTES", len(AUDIO)):
                speech.preview_audio("four", VOICE, 0)
            self.assertEqual(speech.cached_audio("four", VOICE, 0), AUDIO)
            self.assertIsNone(speech.cached_audio("one", VOICE, 0))
            self.assertIsNone(speech.cached_audio("three", VOICE, 0))

    def test_cache_does_not_cross_a_settings_save_or_delete(self):
        voices = json.dumps([{"ShortName": VOICE, "Locale": "hi-IN", "Gender": "Female"}]).encode()
        with patch.object(speech, "_request", return_value=voices) as request, \
             patch.object(speech, "synthesize", return_value=AUDIO), \
             patch.object(speech, "_dpapi", return_value=b"fake ciphertext"):
            for save in (True, False):
                speech.voices()
                speech.preview_audio("word", VOICE, 0)
                if save:
                    speech.save_settings("centralindia", KEY)
                else:
                    speech.clear_settings()
                self.assertIsNone(speech.cached_audio("word", VOICE, 0))
                speech.voices()
            self.assertEqual(request.call_count, 3)

    @patch.object(speech, "_load", Mock(return_value=("eastus", KEY)))
    def test_validation_precedes_all_network_calls(self):
        for text, voice, rate in (
            ("", VOICE, 0), ("\x00", VOICE, 0), ("x" * 2001, VOICE, 0),
            ("abc", 'hi-IN-SwaraNeural"><audio/>', 0), ("abc", VOICE, -51), ("abc", VOICE, 51),
        ):
            with self.assertRaises(ValueError):
                speech.synthesize(text, voice, rate)
        response = self.client.post("/api/speech/preview", json={"text": "x" * 301, "voice": VOICE})
        self.assertEqual(response.status_code, 400)
        self.https.assert_not_called()

    @patch.object(speech, "_load", Mock(return_value=("eastus", KEY)))
    def test_redirects_errors_and_truncated_audio_are_never_forwarded(self):
        self.response.read.return_value = KEY.encode()
        for code in (302, 401, 403, 429, 500):
            self.response.status = code
            request = self.client.post("/api/speech/preview", json={"text": "abc", "voice": VOICE})
            self.assertEqual(request.status_code, 400)
            self.assertNotIn(KEY, request.text)
        self.assertEqual(self.connection.request.call_count, 5)
        self.response.read.assert_not_called()
        self.response.status = 200
        with self.assertRaisesRegex(ValueError, "MP3"):
            speech.synthesize("abc", VOICE, 0)
        self.response.read.return_value = AUDIO
        self.response.length = 10
        with self.assertRaises(ValueError):
            speech.synthesize("abc", VOICE, 0)
        self.connection.request.side_effect = TimeoutError(KEY)
        response = self.client.get("/api/speech/voices")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(KEY, response.text)
