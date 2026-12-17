"""Emit real backend preview HTML for the Playwright browser tests."""

import base64
import io
import json
import math
import struct
import tempfile
import wave
from functools import partial
from pathlib import Path
from secrets import token_urlsafe

from anki_helper import preview
from anki_helper.anki_package import DeckPackage, Field, render_template


def tone() -> bytes:
    """A short mono WAV lets the browser decode and play real audio without any deck files."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(b"".join(struct.pack("<h", round(400 * math.sin(i * math.tau * 440 / 8000))) for i in range(960)))
    return buffer.getvalue()


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        badge = root / "badge.svg"
        badge.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>')
        theme = root / "theme.css"
        theme.write_text('.linked { background-image: url("badge.svg"); }')
        package = DeckPackage(
            source=root / "fixture.apkg", note_types=[],
            media={"0": "badge.svg", "1": "theme.css", "2": "question.wav", "3": "answer.wav"},
            archive_entries=set(), database_name="collection.anki2", note_ids={},
            pending_media={"0": badge, "1": theme},
        )
        # Joining pieces prevents the Python string rewriter from doing the
        # runtime resolver's work. These assignments execute as card scripts.
        front = '''<div id="side">front</div><script>(() => {
          const filename = ["badge", "svg"].join(".");
          const img = new Image(); img.id = "dynamic"; img.src = filename;
          document.getElementById("qa").appendChild(img);
          sessionStorage.setItem("front", "remembered");
          localStorage.setItem("local", "retained");
          const side = document.getElementById("side");
          fetch(filename).then(r => r.text()).then(text => {
            side.dataset.fetched = String(text.includes("<svg"));
          });
        })();</script>'''
        back = '''<div id="side">back</div><script>(() => {
          document.getElementById("side").dataset.session = sessionStorage.getItem("front");
          document.getElementById("side").dataset.local = localStorage.getItem("local");
          const img = new Image(); img.id = "dynamic"; img.src = ["badge", "svg"].join(".");
          document.getElementById("qa").appendChild(img);
        })();</script>'''
        fields = [Field("Q", 0), Field("A", 1)]
        values = ["[sound:question.wav]", "[sound:answer.wav]"]
        question = render_template("{{Q}}", fields, values)
        answer = render_template("{{FrontSide}}<hr>{{A}}", fields, values, front_html=question, is_answer=True)
        style = f"<style>{preview.REPLAY_BUTTON_CSS}</style>"
        origin = "http://127.0.0.1:8765"
        token = token_urlsafe(32)
        embed = partial(preview.embed_preview_media, package=package, media_base_url=origin, preview_token=token)
        base = f"{origin}/api/preview-media/{token}/"
        print(json.dumps({
            "front": embed(front),
            "back": embed(back),
            "assetUrl": base + "0",
            "svg": badge.read_text(),
            "question": embed(style + question),
            "answer": embed(style + answer),
            "questionUrl": base + "2",
            "answerUrl": base + "3",
            "wav": base64.b64encode(tone()).decode("ascii"),
        }))


if __name__ == "__main__":
    main()
