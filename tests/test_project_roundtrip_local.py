"""Exercise the editable project workflow without the optional Anki engine."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from copy import deepcopy
from pathlib import Path

from anki_helper import anki_package as apkg


class LocalProjectRoundTripTests(unittest.TestCase):
    model_dir = "models/한국어_어휘"
    audio = b"ID3\x00voice"
    badge = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
    css = '.card { background-image: url("_도장.svg"); }'
    front = '<img src="_도장.svg"><strong>{{Word}}</strong>'
    back = "{{FrontSide}}<hr>{{Meaning}} {{Voice}}"
    edited_meaning = '새 뜻\t"인용"'

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        table = self.root / "어휘.tsv"
        # Identical first fields make both row position and the usual sort key
        # unreliable identifiers once a spreadsheet has reordered the records.
        table.write_text(
            'Word\tMeaning\tVoice\n눈\t"snow\nice"\t[sound:voice.mp3]\n눈\teye\t\n',
            encoding="utf-8-sig",
        )
        fields, *rows = apkg.inspect_table_source(table).rows
        self.package = apkg.create_package_from_table(
            fields,
            rows,
            deck_name="한국어",
            note_type_name="한국어:어휘",
            front_field=0,
            back_field=1,
        )
        self.addCleanup(self.package.source.unlink, missing_ok=True)
        sound = self._stage("voice.mp3", self.audio)
        apkg.save_apkg(self.package, backup=False)
        self.assertFalse(sound.exists())
        self.item = self.package.note_types[0]
        stored = next(key for key, name in self.package.media.items() if name == "voice.mp3")
        apkg.rename_media(self.package, stored, "발음 1.mp3")
        self.pending = self._stage("도장.svg", self.badge, template_asset=True)
        self.project = self.root / "편집본.zip"

    def _stage(self, name: str, payload: bytes, *, template_asset: bool = False) -> Path:
        source = self.root / name
        source.write_bytes(payload)
        (added,) = apkg.import_media(self.package, [source], template_asset=template_asset)
        staged = self.package.pending_media[added["stored_name"]]
        self.addCleanup(staged.unlink, missing_ok=True)
        source.unlink()  # The project must be independent of the user's media folder.
        return staged

    def _export(self) -> dict[str, bytes]:
        apkg.export_project(self.package, self.item, self.project)
        with zipfile.ZipFile(self.project) as archive:
            return {key: archive.read(key) for key in archive.namelist()}

    def _edit(self, files: dict[str, bytes], *, broken_back: bool = False) -> Path:
        for filename in ("style.css", "card_1_front.html", "card_1_back.html"):
            self.assertIn(f"{self.model_dir}/{filename}", files)
        source = io.StringIO(files["notes.tsv"].decode("utf-8-sig"), newline="")
        rows = list(csv.DictReader(source, delimiter="\t"))
        self.assertEqual([str(key) for key in self.package.note_ids[self.item.id]], [row["__note_id"] for row in rows])
        rows[1]["Meaning"] = self.edited_meaning
        text = io.StringIO(newline="")
        columns = ["Voice", "__note_id", "Meaning", "Word", "__note_type"]
        writer = csv.DictWriter(text, fieldnames=columns, delimiter="\t")
        writer.writeheader()
        writer.writerows(reversed(rows))
        files["notes.tsv"] = text.getvalue().encode("utf-8-sig")
        files[f"{self.model_dir}/style.css"] = self.css.encode("utf-8-sig")
        files[f"{self.model_dir}/card_1_front.html"] = self.front.encode()
        files[f"{self.model_dir}/card_1_back.html"] = b"\xff" if broken_back else self.back.encode()
        edited = self.root / "수정본.zip"
        with zipfile.ZipFile(edited, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        return edited

    def _identities(self, path: Path) -> list[tuple]:
        database = self.root / "check.anki2"
        with zipfile.ZipFile(path) as archive:
            database.write_bytes(archive.read("collection.anki2"))
        with closing(sqlite3.connect(database)) as db:
            self.assertEqual("ok", db.execute("PRAGMA integrity_check").fetchone()[0])
            return db.execute(
                "SELECT n.id, n.guid, c.id, c.ord, c.did FROM notes n JOIN cards c ON n.id=c.nid ORDER BY n.id, c.ord"
            ).fetchall()

    def test_spreadsheet_reordering_and_design_edits_preserve_ids_and_both_kinds_of_media(self) -> None:
        source = self.package.source.read_bytes()
        identities = self._identities(self.package.source)
        self.assertEqual(2, len(identities))
        files = self._export()
        expected_media = {"발음 1.mp3": self.audio, "_도장.svg": self.badge}
        archived = {key.removeprefix("media/"): data for key, data in files.items() if key.startswith("media/")}
        self.assertEqual(expected_media, archived)
        self.assertEqual(self.item.id, json.loads(files["manifest.json"])["noteTypeId"])
        base = self.root / "original.apkg"
        base.write_bytes(files["source/original.apkg"])
        restored = apkg.read_apkg(base)
        apkg.import_project(restored, self._edit(files))
        target, _ = apkg.save_apkg(restored, self.root / "최종.apkg", backup=False)

        reopened = apkg.read_apkg(target)
        (item,) = reopened.note_types
        self.assertEqual(self.package.note_ids, reopened.note_ids)
        self.assertEqual(identities, self._identities(target))
        self.assertEqual([["눈", "snow<br>ice", "[sound:발음 1.mp3]"], ["눈", self.edited_meaning, ""]], item.notes)
        self.assertEqual(self.css, item.css)
        self.assertEqual((self.front, self.back), (item.templates[0].front, item.templates[0].back))
        with zipfile.ZipFile(target) as archive:
            media = json.loads(archive.read("media"))
            self.assertEqual(len(expected_media), len(media))
            self.assertEqual(expected_media, {name: archive.read(key) for key, name in media.items()})
        self.assertEqual([], apkg.media_health(reopened)["missing"])
        self.assertEqual(source, self.package.source.read_bytes())
        self.assertEqual(files["source/original.apkg"], base.read_bytes())
        self.assertEqual(self.badge, self.pending.read_bytes())

    def test_bad_last_template_cannot_partially_apply_valid_tsv_css_or_front(self) -> None:
        files = self._export()
        before = deepcopy(self.package)
        source = self.package.source.read_bytes()
        invalid = self._edit(files.copy(), broken_back=True)
        with self.assertRaises(ValueError):
            apkg.import_project(self.package, invalid)
        self.assertEqual(before, self.package)
        self.assertEqual(source, self.package.source.read_bytes())
        self.assertEqual(self.badge, self.pending.read_bytes())
        applied = apkg.import_project(self.package, self._edit(files))
        self.assertEqual(self.edited_meaning, applied.notes[1][1])
        self.assertEqual(self.back, applied.templates[0].back)

    def test_reserved_field_rejection_preserves_last_project_and_pending_media(self) -> None:
        self._export()
        previous = self.project.read_bytes()
        self.item.fields[1].name = "__note_id"
        with self.assertRaisesRegex(ValueError, "__note_id"):
            apkg.export_project(self.package, self.item, self.project)
        self.assertEqual(previous, self.project.read_bytes())
        self.assertEqual(self.badge, self.pending.read_bytes())
