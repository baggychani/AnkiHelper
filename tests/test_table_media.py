"""Media boundaries when borrowing a note type from another package."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from anki_helper import anki_package as apkg


class TableMediaTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.seed = apkg.create_package_from_table(
            ["Front", "Back"],
            [["old", "[sound:old.mp3]"]],
            deck_name="Old",
            note_type_name="Chosen",
            front_field=0,
            back_field=1,
        )
        self.addCleanup(self.seed.source.unlink, missing_ok=True)
        other = apkg.save_as_note_type(self.seed, self.seed.note_types[0], "Other", move_cards=False)
        other.notes[0] = ["other", "[sound:other.mp3]"]
        other.css = "body {background: url(_other.png)}"
        other.templates[0].front = '<img src="_different.png">{{Front}}'
        apkg.save_apkg(self.seed, backup=False)

    def _source(self, entries: list[tuple[str, bytes]], modern: bool = False) -> apkg.DeckPackage:
        path = self.root / "source.apkg"
        with zipfile.ZipFile(self.seed.source) as original, zipfile.ZipFile(path, "w") as archive:
            database = original.read("collection.anki2")
            if modern:
                archive.writestr("collection.anki21b", apkg._compress_anki21b(database))
                archive.writestr("media", apkg._compress_anki21b(apkg._encode_modern_media_index(entries)))
            else:
                archive.writestr("collection.anki2", database)
                archive.writestr("media", json.dumps({i: name for i, (name, _) in enumerate(entries)}))
            for index, (_, payload) in enumerate(entries):
                archive.writestr(str(index), apkg._compress_anki21b(payload) if modern else payload)
        return apkg.read_apkg(path)

    def _create(self, source: apkg.DeckPackage, rows: list[list[str]]) -> apkg.DeckPackage:
        created = apkg.create_package_from_table(
            ["Front", "Back"],
            rows,
            deck_name="New",
            note_type_name="Chosen",
            front_field=0,
            back_field=1,
            template=source.note_types[0],
            template_package=source,
        )
        self.addCleanup(created.source.unlink, missing_ok=True)
        return created

    def _assert_media(self, created: apkg.DeckPackage, expected: dict[str, bytes]) -> None:
        with zipfile.ZipFile(created.source) as archive:
            names = {str(i) for i in range(len(expected))}
            self.assertCountEqual(archive.namelist(), {"collection.anki2", "media", *names})
            index = json.loads(archive.read("media"))
            self.assertEqual(names, set(index))
            self.assertEqual(expected, {name: archive.read(i) for i, name in index.items()})

    def test_only_new_cells_and_selected_card_design_are_copied(self) -> None:
        unrelated = ["old.mp3", "other.mp3", "_other.png", "_different.png", "_unused.png", "note.jpg"]
        used = {
            "new.mp3": b"audio",
            "new image.jpg": b"image",
            "_front.svg": b"front",
            "_back.svg": b"back",
            "_font.woff2": b"font",
            "_second.jpg": b"second",
        }
        for modern in (False, True):
            with self.subTest(modern=modern):
                source = self._source([(name, b"private") for name in unrelated] + list(used.items()), modern)
                original = source.source.read_bytes()
                chosen = source.note_types[0]
                chosen.templates[0].front = '<img src="_front.svg">{{Front}}'
                chosen.templates[0].back = '<img src="_back.svg">{{Back}}'
                chosen.templates.append(apkg.Template("Second", "{{Back}}", '<img src="_second.jpg">'))
                chosen.css = '@font-face{src:url("./_font.woff2")}'
                rows = [["first", "[sound:new.mp3]"], ["note.jpg", '<img src="new%20image.jpg">[sound:new.mp3]']]
                with patch("anki_helper.tables._media_bytes", wraps=apkg._media_bytes) as read:
                    result = self._create(source, rows)
                    self.assertCountEqual(used, [source.media[call.args[1]] for call in read.call_args_list])
                self._assert_media(result, used)
                self.assertEqual(rows, result.note_types[0].notes)
                self.assertEqual(original, source.source.read_bytes())

    def test_follows_only_reachable_assets_and_handles_cycles(self) -> None:
        used = {
            "_main.css": b'@import "_base.css"; .card {background: url("_paper.jpg?v=4")}',
            "_base.css": b"@import url(_main.css); @font-face {src:url(_font.woff)}",
            "_paper.jpg": b"wallpaper",
            "_font.woff": b"font",
            "_main.js": b'new Audio("_voice.ogg");',
            "_voice.ogg": b"voice",
            "_flag.bin": b"logo",
        }
        source = self._source(
            [*used.items(), ("_private.css", b"body {background:url(old.jpg)}"), ("old.jpg", b"other")]
        )
        front = '<link rel="stylesheet" href="_main.css"><script src="_main.js"></script>'
        source.note_types[0].templates[0].front = front + '<script>fetch("_flag.bin")</script>{{Front}}'
        self._assert_media(self._create(source, [["new", ""]]), used)

    def test_uses_only_resolvable_new_row_filenames(self) -> None:
        source = self._source(
            [
                ("old.png", b"old image"),
                ("old.mp3", b"old audio"),
                ("new.png", b"new image"),
                ("new.mp3", b"new audio"),
                ("private.png", b"private"),
                ("icon.jpg", b"private"),
            ]
        )
        chosen = source.note_types[0]
        chosen.templates[0].front = '<img src="{{Front}}.png">[sound:{{Front}}.mp3]'
        chosen.templates[0].back = (
            '<img src="../private.png"><img src="HTTPS://other.invalid/icon.jpg">'
            '<!-- <img src="private.png"> -->'
            '<script>image.src = prefix + "private.png"; // play("old.mp3")\n</script>{{Back}}'
        )
        chosen.css = "/*background:url(private.png)*/"
        self._assert_media(self._create(source, [["new", ""]]), {"new.png": b"new image", "new.mp3": b"new audio"})

    def test_media_attributes_and_literal_js_are_supported_without_guessing_files(self) -> None:
        used = {"clip.mp4": b"video", "cover.png": b"poster", "_badge.svg": b"svg", "hi.png": b"hi"}
        source = self._source([*used.items(), ("_unused.svg", b"private")])
        source.note_types[0].templates[0].front = (
            '<video src="clip.mp4" poster="cover.png"></video>'
            '<img srcset="cover.png 1x, hi.png 2x">'
            "<script>image.src = `_badge.svg`;</script>"
        )
        self._assert_media(self._create(source, [["new", ""]]), used)

    def test_missing_filenames_do_not_import_a_substitute(self) -> None:
        source = self._source([("Old.mp3", b"upper"), ("old-2.mp3", b"other")])
        source.media["9"] = "missing.png"
        result = self._create(source, [["[sound:old.mp3]", '<img src="missing.png">']])
        self._assert_media(result, {})
        self.assertCountEqual(
            ["old.mp3", "missing.png"], [item["filename"] for item in apkg.media_health(result)["missing"]]
        )

    def test_duplicate_names_are_rejected_only_when_referenced(self) -> None:
        source = self._source([("same.mp3", b"first"), ("same.mp3", b"second")])
        self._assert_media(self._create(source, [["new", ""]]), {})
        with self.assertRaisesRegex(ValueError, "same.mp3"):
            self._create(source, [["new", "[sound:same.mp3]"]])

    def test_case_variants_must_match_exactly_and_cannot_collide_in_output(self) -> None:
        source = self._source([("Voice.mp3", b"other"), ("voice.mp3", b"correct")])
        result = self._create(source, [["new", "[sound:voice.mp3]"]])
        self._assert_media(result, {"voice.mp3": b"correct"})
        with self.assertRaisesRegex(ValueError, "겹칩니다"):
            self._create(source, [["new", "[sound:voice.mp3][sound:Voice.mp3]"]])
