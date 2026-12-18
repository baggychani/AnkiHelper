"""Azure Speech REST client. Only the Windows user can unseal the local credentials."""

from __future__ import annotations

import ctypes
import http.client
import json
import os
import re
import tempfile
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from .speech_files import fingerprint

MAX_TEXT = 2_000
MAX_PREVIEW = 300
_MAX_PREVIEWS = 32
_MAX_PREVIEW_BYTES = 16 * 1024 * 1024
OUTPUT_FORMAT = "audio-24khz-96kbitrate-mono-mp3"
_VOICE = re.compile(
    r"(?P<locale>[a-z]{2,3}-(?:[A-Z][a-z]{3}-)?(?:[A-Z]{2}|[0-9]{3})(?:-[a-z]{3,12})?)-[A-Za-z0-9][A-Za-z0-9:_-]{1,120}"
)
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_KEY_ERROR = "Azure Speech 키와 리소스 지역을 확인해 주세요."


def _path() -> Path:
    local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    return Path(local) / "Anki Helper" / "azure-speech.dat"


@dataclass
class _SpeechCache:
    revision: tuple[Path, int, int] | None = None
    voices: list[dict[str, str]] = field(default_factory=list)
    previews: OrderedDict[str, bytes] = field(default_factory=OrderedDict)


# The local API serializes requests. Neither a subscription key nor the source
# text is retained in this process-only cache.
_cache = _SpeechCache()


def _current_cache() -> _SpeechCache:
    global _cache
    path = _path()
    try:
        stat = path.stat()
        revision = (path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        revision = (path, 0, 0)
    # Also catch changes made by a different app instance.
    if revision != _cache.revision:
        _cache = _SpeechCache(revision)
    return _cache


def _clear_cache() -> None:
    global _cache
    _cache = _SpeechCache()


def _dpapi(data: bytes, *, decrypt: bool) -> bytes:
    """Use current-user DPAPI, without prompts or a plaintext fallback."""
    if os.name != "nt":
        raise OSError("Windows DPAPI unavailable")
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32")
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    transform.argtypes = [
        ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(Blob),
    ]
    transform.restype = wintypes.BOOL
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(buffer))
    dst = Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN only. Never set CRYPTPROTECT_LOCAL_MACHINE.
        if not transform(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
            raise OSError("DPAPI failed")
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.memset(src.pbData, 0, src.cbData)
        if dst.pbData:
            ctypes.memset(dst.pbData, 0, dst.cbData)
            free(dst.pbData)


def _credentials(region: str, key: str) -> tuple[str, str]:
    if not isinstance(region, str) or not isinstance(key, str):
        raise ValueError(_KEY_ERROR)
    region, key = region.strip().lower(), key.strip()
    # Only a single public Azure region label. Never accept user-supplied URLs.
    if not re.fullmatch(r"[a-z][a-z0-9]{2,30}", region) or not re.fullmatch(r"[!-~]{1,256}", key):
        raise ValueError(_KEY_ERROR)
    if region == key.lower():
        raise ValueError(_KEY_ERROR)
    return region, key


def _load() -> tuple[str, str] | None:
    try:
        with _path().open("rb") as source:
            data = source.read(8193)
        if not data or len(data) > 8192:
            raise ValueError
        saved = json.loads(_dpapi(data, decrypt=True))
        return _credentials(saved["region"], saved["key"])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise ValueError("저장된 Azure Speech 설정을 읽지 못했습니다. 이 Windows 계정에서 키를 다시 저장하세요.") from None


def _summary(credentials: tuple[str, str] | None) -> dict:
    # Only the last four characters identify a saved key on screen, and only for keys long enough to stay secret.
    region, key = credentials or ("", "")
    return {"configured": credentials is not None, "region": region, "key_tail": key[-4:] if len(key) >= 16 else ""}


def settings() -> dict:
    return _summary(_load())


def save_settings(region: str, key: str) -> dict:
    region, key = _credentials(region, key)
    destination = _path()
    staged = None
    try:
        payload = _dpapi(json.dumps({"region": region, "key": key}).encode(), decrypt=False)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
            staged = Path(output.name)
            output.write(payload)
        staged.replace(destination)
        _clear_cache()
    except OSError:
        raise ValueError("Azure Speech 키를 Windows 사용자 계정에 암호화해 저장하지 못했습니다.") from None
    finally:
        if staged:
            staged.unlink(missing_ok=True)
    return _summary((region, key))


def clear_settings() -> dict:
    try:
        _path().unlink(missing_ok=True)
        _clear_cache()
    except OSError:
        raise ValueError("저장된 Azure Speech 키를 삭제하지 못했습니다.") from None
    return _summary(None)


def _request(ssml: bytes | None = None) -> bytes:
    credentials = _load()
    if not credentials:
        raise ValueError("Azure Speech 키와 지역을 먼저 저장하세요.")
    region, key = credentials
    headers = {"Ocp-Apim-Subscription-Key": key, "User-Agent": "AnkiHelper"}
    if ssml is None:
        method, path, limit = "GET", "/cognitiveservices/voices/list", 4 * 1024 * 1024
    else:
        method, path, limit = "POST", "/cognitiveservices/v1", 8 * 1024 * 1024
        headers.update({"Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": OUTPUT_FORMAT})
    # HTTPSConnection never forwards the subscription key to a redirected host.
    try:
        with closing(http.client.HTTPSConnection(f"{region}.tts.speech.microsoft.com", timeout=25)) as connection:
            connection.request(method, path, body=ssml, headers=headers)
            response = connection.getresponse()
            status = response.status
            if status == 200:
                data = response.read(limit + 1)
                if response.length:
                    raise OSError
    except (http.client.HTTPException, OSError, ValueError):
        raise ValueError("Azure Speech 연결에 실패했습니다. 네트워크와 리소스 지역을 확인하세요.") from None
    if status in (401, 403):
        raise ValueError(_KEY_ERROR)
    if status == 429:
        raise ValueError("Azure Speech 사용량 또는 요청 한도를 초과했습니다. 잠시 후 다시 시도하세요.")
    if status != 200:
        # Do not echo the external response, headers or request body.
        raise ValueError(f"Azure Speech 요청에 실패했습니다. (HTTP {status})")
    if not data or len(data) > limit:
        raise ValueError("Azure Speech 응답이 비어 있거나 허용 크기를 초과했습니다.")
    return data


def voices(refresh: bool = False) -> list[dict[str, str]]:
    cache = _current_cache()
    if cache.voices and not refresh:
        return cache.voices
    data = _request()
    try:
        entries = json.loads(data)
    except (ValueError, RecursionError):
        entries = None
    result = []
    for row in entries if isinstance(entries, list) else []:
        if not isinstance(row, dict):
            continue
        name = row.get("ShortName")
        if not isinstance(name, str) or not _VOICE.fullmatch(name) or "MultiTalker" in name:
            continue
        locale, label, gender = row.get("Locale"), row.get("LocalName") or row.get("DisplayName") or name, row.get("Gender")
        if all(isinstance(value, str) and value for value in (locale, label, gender)):
            result.append({"name": name, "locale": locale, "display_name": label, "gender": gender})
    if not result:
        raise ValueError("Azure Speech에서 사용할 수 있는 음성 목록을 받지 못했습니다.")
    cache.voices = sorted(result, key=lambda entry: (entry["locale"], entry["name"]))
    return cache.voices


def validate_speech(text: str, voice: str, rate: int) -> None:
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or _INVALID_XML.search(text):
        raise ValueError(f"읽을 내용은 특수 제어 문자 없이 1~{MAX_TEXT:,}자로 입력하세요.")
    if not isinstance(voice, str) or not _VOICE.fullmatch(voice) or "MultiTalker" in voice:
        raise ValueError("Azure 음성 목록에서 화자를 선택하세요.")
    if type(rate) is not int or not -50 <= rate <= 50:
        raise ValueError("읽기 속도는 50%에서 150% 사이로 지정하세요.")


def cached_audio(text: str, voice: str, rate: int) -> bytes | None:
    """Look up a matching preview without reading credentials or making a request."""
    if not _cache.previews or len(text) > MAX_PREVIEW:
        return None
    key = fingerprint(text, voice, rate)
    if key not in _cache.previews:
        return None
    previews = _current_cache().previews
    audio = previews.get(key)
    if audio is not None:
        previews.move_to_end(key)
    return audio


def preview_audio(text: str, voice: str, rate: int) -> bytes:
    if len(text) > MAX_PREVIEW:
        raise ValueError(f"미리 듣기는 {MAX_PREVIEW}자까지 가능합니다.")
    validate_speech(text, voice, rate)
    audio = cached_audio(text, voice, rate)
    if audio is not None:
        return audio
    previews = _current_cache().previews
    audio = synthesize(text, voice, rate)
    previews[fingerprint(text, voice, rate)] = audio
    while len(previews) > _MAX_PREVIEWS or sum(map(len, previews.values())) > _MAX_PREVIEW_BYTES:
        previews.popitem(last=False)
    return audio


def synthesize(text: str, voice: str, rate: int) -> bytes:
    validate_speech(text, voice, rate)
    locale = _VOICE.fullmatch(voice)["locale"]
    speech = escape(text, {'"': "&quot;", "'": "&apos;"})
    if rate:
        speech = f'<prosody rate="{rate:+d}%">{speech}</prosody>'
    ssml = (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{locale}">'
        f'<voice name="{voice}">{speech}</voice></speak>'
    )
    audio = _request(ssml.encode("utf-8"))
    if len(audio) < 4 or not (audio.startswith(b"ID3") or (audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0)):
        raise ValueError("Azure Speech에서 올바른 MP3 데이터를 받지 못했습니다.")
    return audio
