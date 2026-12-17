"""Portable, readable MP3 names and a private ID3 frame for exact reuse after APKG export."""

from __future__ import annotations

import hashlib
import html
import json
import re
import unicodedata
from datetime import date
from pathlib import Path

from anyascii import anyascii

from .media import _safe_media_name

# Source text is displayed for review before any remote request.
_MARKUP = re.compile(r"<!--.*?-->|<(script|style)\b[^>]*>.*?</\1\s*>|\[sound:[^\]]*\]", re.I | re.S)
_ID = b"AnkiHelper.Speech.v1\0"


def plain_text(value: str) -> str:
    value = _MARKUP.sub(" ", value)
    value = re.sub(r"</?(?:br|div|li|p|tr|td|hr)\b[^>]*>", " ", value, flags=re.I)
    value = re.sub(r"</?[a-zA-Z][^>]*>", "", value)
    value = re.sub(r"{{c[\d,]+::(.*?)(?:::[^{}]*)?}}", r"\1", value, flags=re.S)
    return unicodedata.normalize("NFC", " ".join(html.unescape(value).split()))


def fingerprint(text: str, voice: str, rate: int) -> str:
    raw = json.dumps([text, voice, rate, "mp3-24khz-96k-v1"], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def slug(text: str) -> str:
    latin = anyascii(text).lower()
    words = re.findall("[a-z0-9]+", latin)
    return "-".join(words)[:40].rstrip("-")


def speech_name(
    text: str, voice: str, gender: str, kind: str, pos: int, label: str, prefix: str, signature: str,
) -> str:
    # DailyLanguages uses w/p for vocabulary, and a dated ordinal for sentences.
    group = f"{date.today():%y%m%d}-{pos + 1}" if kind == "s" else kind
    lang = voice.split("-", 1)[0].lower()
    word = slug(label) or slug(text) or signature[:8]
    return safe_name(f"{prefix}{group}_{lang}_{gender}_{word}.mp3")


def safe_name(name: str) -> str:
    # A literal closing bracket would prematurely terminate an Anki sound tag.
    return _safe_media_name(re.sub(r'[\[\]/\\#%?]', "_", name))


def reserve(name: str, used: set[str], signature: str) -> str:
    candidate = name
    path = Path(name)
    attempt = 1
    while candidate.casefold() in used:
        extra = signature[:8] + ("" if attempt == 1 else f"-{attempt}")
        stem = path.stem.encode()[:135].decode("utf-8", "ignore")
        candidate = _safe_media_name(f"{stem}-{extra}{path.suffix}")
        attempt += 1
    used.add(candidate.casefold())
    return candidate


def _frame(key: bytes, data: bytes) -> bytes:
    return key + len(data).to_bytes(4, "big") + b"\0\0" + data


def _payload(audio: bytes) -> bytes:
    if audio.startswith(b"ID3") and len(audio) >= 10:
        offset = 10 + sum(n << shift for n, shift in zip(audio[6:10], (21, 14, 7, 0)))
        if offset < len(audio):
            return audio[offset:]
    return audio


def named_mp3(audio: bytes, text: str, voice: str, signature: str) -> bytes:
    payload = _payload(audio)
    checksum = hashlib.sha256(payload).digest()
    frames = (
        _frame(b"PRIV", _ID + bytes.fromhex(signature) + checksum)
        + _frame(b"TIT2", b"\x01" + text.encode("utf-16"))
        + _frame(b"TPE1", b"\x01" + voice.encode("utf-16"))
    )
    size = bytes((len(frames) >> shift) & 127 for shift in (21, 14, 7, 0))
    return b"ID3\x03\x00\x00" + size + frames + payload


def generated_signature(audio: bytes) -> str | None:
    if not audio.startswith(b"ID3\x03") or audio[10:14] != b"PRIV" or not audio.startswith(_ID, 20):
        return None
    start = 20 + len(_ID)
    if hashlib.sha256(_payload(audio)).digest() != audio[start + 32:start + 64]:
        return None
    return audio[start:start + 32].hex()
