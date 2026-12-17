"""Verify actual Anki import behavior and inspect both file formats before import."""

from __future__ import annotations

import json
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from anki_helper import anki_package as apkg
from anki_helper import backend
from test_card_roundtrip import BASIC, REVERSED, _add, _collection, _database, _export, _history, _type


def _records(path, name, type_id):
    with _database(path, name) as db:
        db.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold()) - (a.casefold() < b.casefold()))
        notes = db.execute("SELECT * FROM notes ORDER BY id").fetchall()
        if name.endswith(".anki21b"):
            model = db.execute("SELECT mtime_secs,usn,config FROM notetypes WHERE id=?", (type_id,)).fetchone()
            fields = db.execute("SELECT name,config FROM fields WHERE ntid=? ORDER BY ord", (type_id,)).fetchall()
            templates = db.execute(
                "SELECT name,mtime_secs,usn,config FROM templates WHERE ntid=? ORDER BY ord", (type_id,)
            ).fetchall()
        else:
            saved = json.loads(db.execute("SELECT models FROM col").fetchone()[0])[type_id]
            model = saved["mod"], saved["usn"], saved["css"]
            fields = saved["flds"]
            templates = saved["tmpls"]
    return model, fields, templates, notes


@unittest.skipUnless(find_spec("anki"), "optional Anki engine not installed")
class MetadataRoundTripTests(unittest.TestCase):
    def test_preview_uses_the_selected_cards_actual_deck_flag_and_tags(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "preview.apkg"
                with _collection() as col:
                    note = _add(col, REVERSED, ["sun", "해"])
                    note.tags = ["lesson1", "vocab"]
                    col.update_note(note)
                    col.db.execute("UPDATE cards SET flags=2 WHERE nid=? AND ord=0", note.id)
                    col.db.execute(
                        "UPDATE cards SET did=?, flags=5 WHERE nid=? AND ord=1", col.decks.id("Lang::B"), note.id,
                    )
                    _export(col, path, legacy)
                with TestClient(backend.app) as client:
                    ws = client.post("/api/packages/open", json={"path": str(path)}).json()
                    item = next(t for t in ws["note_types"] if t["name"] == REVERSED)
                    url = "/api/note-types/" + item["id"]
                    fields = "{{Deck}} | {{Subdeck}} | {{CardFlag}} | {{Tags}}"
                    for index, deck, flag in [(0, "A", 2), (1, "B", 5)]:
                        client.patch(f"{url}/templates/{index}", json={"front": fields}).raise_for_status()
                        preview = client.get(f"{url}/preview?template_index={index}").json()["html"]
                        self.assertIn(f"Lang::{deck} | {deck} | flag{flag} | lesson1 vocab", preview)

    def test_sort_values_and_first_field_checksums_match_anki(self):
        with _collection() as col:
            for value in (
                "ni\u030c", "हिन्दी", "ශ්‍රී ලංකාව", "a\xa0b", "x\xa0y&amp;", "A & B &amp;",
                "&amp; &bad;", "&lt; &apos;", "&nbsp; &#xA0;", "&copy; &ndash; &alpha;",
                'a<audio controls><source src="sound.mp3"></audio>', '<object data="a.png">a</object>',
                '<img src="a&amp;b.png">', '<style>ignore</style><b>你好</b>', "[sound:test.mp3]",
            ):
                with self.subTest(value=value):
                    note = _add(col, BASIC, [value, "둘"])
                    row = col.db.first("SELECT sfld,csum FROM notes WHERE id=?", note.id)
                    self.assertEqual(apkg._note_metadata([value], 0), tuple(row))
                    self.assertEqual(apkg._note_metadata([value, "<i>둘</i>"], 1), ("둘", row[1]))

    def test_css_and_template_updates_on_existing_and_new_collections(self):
        from anki.collection import ImportAnkiPackageRequest

        for legacy in (True, False):
            for kind in ("css", "template"):
                with self.subTest(legacy=legacy, kind=kind), tempfile.TemporaryDirectory() as directory:
                    source, target, repeated = (Path(directory) / f"{i}.apkg" for i in range(3))
                    with _collection() as col:
                        m = col.models.by_name(REVERSED)
                        m["css"] += "/*original*/"
                        col.models.update_dict(m)
                        original_mod = col.models.by_name(REVERSED)["mod"]
                        note = _add(col, REVERSED, ["sun", "해"], review=1)
                        other = _add(col, BASIC, ["moon", "달"])
                        _export(col, source, legacy)
                        package = apkg.read_apkg(source)
                        item = _type(package, REVERSED)
                        other_id = _type(package, BASIC).id
                        name = package.database_name
                        before = _records(source, name, item.id)
                        if kind == "css":
                            item.css += "\n.card { font-size: 41px; }"
                        else:
                            item.templates[0].front = "<i>{{text:Front}}</i>"
                            item.templates[0].back = "<b>{{Back}}</b>"
                        with patch("anki_helper.collection_writer.datetime") as clock:
                            clock.now.return_value.timestamp.return_value = original_mod
                            apkg.save_apkg(package, target, backup=False)
                        after = _records(target, name, item.id)
                        self.assertGreater(after[0][0], before[0][0])
                        self.assertEqual(after[0][1], -1)
                        self.assertEqual(after[1], before[1])
                        self.assertEqual(after[3], before[3])
                        self.assertEqual(after[2][1], before[2][1])
                        if kind == "css":
                            self.assertEqual(after[2], before[2])
                        elif not legacy:
                            self.assertGreater(after[2][0][1], before[2][0][1])
                            self.assertEqual(after[2][0][2], -1)
                        self.assertEqual(_records(source, name, other_id), _records(target, name, other_id))
                        apkg.save_apkg(apkg.read_apkg(target), repeated, backup=False)
                        self.assertEqual(after, _records(repeated, name, item.id))
                        # Deliberately make a local change after export, including to
                        # a note of the design being edited. It must win on import.
                        note["Back"] = "Anki local edit"
                        col.update_note(note)
                        other["Front"] = "Anki local moon"
                        col.update_note(other)
                        history = _history(col)
                        request = ImportAnkiPackageRequest(package_path=str(target))
                        request.options.with_scheduling = True
                        col.import_anki_package(request)
                        col.models._clear_cache()
                        saved = col.get_note(note.id).note_type()
                        self.assertEqual(saved["css"], item.css)
                        self.assertEqual(saved["tmpls"][0]["qfmt"], item.templates[0].front)
                        self.assertEqual(saved["tmpls"][0]["afmt"], item.templates[0].back)
                        self.assertEqual(col.get_note(note.id)["Back"], "Anki local edit")
                        self.assertEqual(col.get_note(other.id)["Front"], "Anki local moon")
                        self.assertEqual(_history(col), history)
                    with _collection(target) as fresh:
                        saved = fresh.get_note(note.id).note_type()
                        self.assertEqual(saved["css"], item.css)
                        self.assertEqual(saved["tmpls"][0]["qfmt"], item.templates[0].front)
                        self.assertEqual(saved["tmpls"][0]["afmt"], item.templates[0].back)
                        self.assertEqual(fresh.get_note(note.id)["Back"], "해")
                        self.assertEqual(_history(fresh), history)

    def test_rename_and_reorder_keep_field_identity_and_browser_formats(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, target = root / "source.apkg", root / "after.apkg"
                with _collection() as col:
                    model = col.models.by_name(BASIC)
                    model["flds"][0].update(font="Georgia", size=28, rtl=True, sticky=True, description="설명")
                    model["sortf"] = 1
                    model["tmpls"][0].update(
                        qfmt="{{#Front}}{{text:Front}}{{/Front}}",
                        bqfmt="{{text:Front}}",
                        bafmt="{{#Back}}{{Front}}{{/Back}}",
                    )
                    col.models.update_dict(model)
                    note = _add(col, BASIC, ["apple", "사과"], review=0)
                    original = note.note_type()["flds"][0]
                    _export(col, source, legacy)
                with TestClient(backend.app) as client:
                    opened = client.post("/api/packages/open", json={"path": str(source)}).json()
                    item = next(t for t in opened["note_types"] if t["name"] == BASIC)
                    url = "/api/note-types/" + item["id"] + "/fields/0"
                    client.patch(url, json={"name": "단어"}).raise_for_status()
                    client.post(url + "/reorder", json={"new_order": 1}).raise_for_status()
                    client.post("/api/packages/copy", json={"path": str(target)}).raise_for_status()
                package = apkg.read_apkg(target)
                with _database(target, package.database_name) as db:
                    self.assertEqual(db.execute("SELECT sfld FROM notes").fetchone()[0], "사과")
                with _collection(target) as fresh:
                    restored = fresh.get_note(note.id)
                    model = restored.note_type()
                    self.assertEqual(model["sortf"], 0)
                    self.assertEqual(restored.fields, ["사과", "apple"])
                    self.assertEqual(model["flds"][1], {**original, "ord": 1, "name": "단어"})
                    self.assertEqual(model["tmpls"][0]["qfmt"], "{{#단어}}{{text:단어}}{{/단어}}")
                    self.assertEqual(model["tmpls"][0]["bqfmt"], "{{text:단어}}")
                    self.assertEqual(model["tmpls"][0]["bafmt"], "{{#Back}}{{단어}}{{/Back}}")
                template = _type(package, BASIC)
                new = apkg.create_package_from_table(
                    ["Back", "단어"], [["하늘", "sky"]], deck_name="Table", note_type_name=BASIC,
                    front_field=0, back_field=1, template=template, template_package=package,
                )
                self.addCleanup(new.source.unlink, missing_ok=True)
                with _collection(new.source) as fresh:
                    field = fresh.get_note(fresh.find_notes("")[0]).note_type()["flds"][1]
                    for key in ("name", "font", "rtl", "size", "sticky", "description", "id"):
                        self.assertEqual(field[key], model["flds"][1][key])

    def test_anki_keeps_newer_local_style(self):
        from anki.collection import ImportAnkiPackageRequest

        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory, _collection() as col:
                source, target = Path(directory) / "old.apkg", Path(directory) / "new.apkg"
                _add(col, BASIC, ["word", "단어"])
                _export(col, source, legacy)
                package = apkg.read_apkg(source)
                _type(package, BASIC).css += "/*export*/"
                apkg.save_apkg(package, target, backup=False)
                model = col.models.by_name(BASIC)
                model["css"] += "/*local*/"
                col.models.update_dict(model)
                col.db.execute("UPDATE notetypes SET mtime_secs=mtime_secs+60 WHERE id=?", model["id"])
                col.import_anki_package(ImportAnkiPackageRequest(package_path=str(target)))
                col.models._clear_cache()
                self.assertEqual(col.models.by_name(BASIC)["css"], model["css"])
