from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anki_helper import media
from anki_helper.anki_package import create_package_from_table, read_apkg, save_apkg


class MediaNamingTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.package = create_package_from_table(
            ["Front", "Back"], [["question", "answer"]],
            deck_name="Media", note_type_name="Basic", front_field=0, back_field=1,
        )
        self.note_type = self.package.note_types[0]
        self.addCleanup(self.package.source.unlink, missing_ok=True)

    def tearDown(self) -> None:
        for path in self.package.pending_media.values():
            path.unlink(missing_ok=True)

    def add(self, *names: str, template_asset: bool = False) -> list[str]:
        paths = [self.root / name for name in names]
        for path in paths:
            path.write_bytes(path.name.encode("utf-8"))
        items = media.import_media(self.package, paths, template_asset=template_asset)
        return [item["name"] for item in items]

    def test_template_css_and_field_references_reconnect_after_saving(self) -> None:
        self.note_type.css = ".card {background: url('_sky%20blue.png')}"
        self.note_type.templates[0].front = '<img src="_badge.svg">{{Front}}'
        self.note_type.notes[0][1] = "answer [sound:_sample.mp3]"
        self.assertEqual(
            ["_sky blue.png", "_badge.svg", "_sample.mp3", "book.mp3", "card.jpg", "_type.woff2", "__icon.png"],
            self.add("sky blue.png", "badge.svg", "sample.mp3", "book.mp3", "card.jpg", "type.woff2", "__icon.png"),
        )
        save_apkg(self.package, backup=False)
        self.assertEqual([], media.media_health(read_apkg(self.package.source))["missing"])

    def test_exact_field_and_template_names_win_even_for_fonts_or_ambiguous_references(self) -> None:
        self.note_type.css = ".card {background: url(_bg.png)} @font-face{src:url(_text.ttf)}"
        self.note_type.templates[0].back = '{{Back}}<img src="bg.png">'
        self.note_type.notes[0] = ['<span style="font:url(text.ttf)">word</span>', '[sound:say.mp3]']
        self.note_type.templates[0].front = '{{Front}}[sound:_say.mp3]'
        names = ["text.ttf", "bg.png", "say.mp3"]
        self.assertEqual(names, self.add(*names))

    def test_explicit_prefixed_file_keeps_its_matching_contents(self) -> None:
        self.note_type.css = ".card {background: url(_bg.png)}"
        self.assertEqual(["bg.png", "_bg.png"], self.add("bg.png", "_bg.png"))
        by_name = {name: self.package.pending_media[key].read_bytes() for key, name in self.package.media.items()}
        self.assertEqual(b"_bg.png", by_name["_bg.png"])

    def test_reversible_removals_reserve_their_storage_keys(self) -> None:
        self.package.removed_media.add("5")
        self.add("new.mp3")
        self.assertEqual({"6": "new.mp3"}, self.package.media)

    def test_repeated_import_never_overwrites_and_keeps_long_names_exportable(self) -> None:
        self.assertEqual(["_Logo.svg"], self.add("Logo.svg", template_asset=True))
        self.note_type.css = ".card {background: url(_logo.svg)}"
        self.assertEqual(["_logo-2.svg"], self.add("logo.svg"))
        self.assertEqual(["_Logo.svg", "_logo-2.svg"], list(self.package.media.values()))
        font = "가" * 58 + "aa.ttf"
        first, second = self.add(font, font)
        self.assertTrue(first.startswith("_") and second.endswith("-2.ttf"))
        self.assertEqual([first, second], [media._safe_media_name(name) for name in (first, second)])

    def test_batch_scans_each_marked_field_once_and_ignores_remote_references(self) -> None:
        self.note_type.notes[0] = ['<img src="https://example.org/_card.png">', "word"]
        with patch.object(media, "_markup_media_values", wraps=media._markup_media_values) as scan:
            self.assertEqual(["card.png", "image.jpg", "_font.ttf"], self.add("card.png", "image.jpg", "font.ttf"))
        self.assertEqual(1, scan.call_count)
