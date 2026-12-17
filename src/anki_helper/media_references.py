"""Recognize and rewrite local media references in Anki markup, styles and scripts."""

from __future__ import annotations

import html
import re
from pathlib import PurePosixPath
from urllib.parse import quote, unquote

from .models import DeckPackage

SOUND_REFERENCE = re.compile(r"\[sound:([^\]]+)\]", re.IGNORECASE)
HTML_MEDIA_ATTRIBUTE = re.compile(
    r"<(?:img|audio|video|source|track|script|iframe|embed|object)\b[^>]*?\s(?:src|poster|data)\s*=\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)
HTML_STYLESHEET_HREF = re.compile(
    r"<link\b[^>]*?\s(?:rel\s*=\s*[\"']?stylesheet[\"']?[^>]*?\s)?href\s*=\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)
HTML_SRCSET = re.compile(r"\ssrcset\s*=\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^\s>]+))", re.IGNORECASE)
CSS_URL_REFERENCE = re.compile(r"url\(\s*(?:[\"'](?P<quoted>.*?)[\"']|(?P<bare>[^)\s]+))\s*\)", re.IGNORECASE)
CSS_IMPORT_REFERENCE = re.compile(
    r"@import\s+(?:[\"'](?P<quoted>.*?)[\"']|url\(\s*[\"']?(?P<bare>[^)\s\"']+)[\"']?\s*\))", re.IGNORECASE
)
SCRIPT_CONTENT = re.compile(r"<script\b[^>]*>(?P<body>.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
SCRIPT_STRING = re.compile(r"(?P<quote>[\"'])(?P<value>(?:\\.|(?!\1).)*)(?P=quote)", re.DOTALL)
MEDIA_FILE_EXTENSIONS = {
    ".aac",
    ".aif",
    ".aiff",
    ".apng",
    ".avif",
    ".avi",
    ".bmp",
    ".css",
    ".eot",
    ".flac",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".m4a",
    ".m4v",
    ".mov",
    ".mp3",
    ".mp4",
    ".oga",
    ".ogg",
    ".ogv",
    ".opus",
    ".otf",
    ".png",
    ".svg",
    ".ttf",
    ".wav",
    ".webm",
    ".webp",
    ".wma",
    ".woff",
    ".woff2",
}


def media_reference_filename(value: str) -> str | None:
    """Normalize an Anki template/field media URL to its stored filename.

    Anki stores the original filename in its media map but URL-encodes spaces
    and special characters in HTML. External URLs and dynamic field references
    deliberately stay outside the local-media health report.
    """
    raw = html.unescape(value).strip()
    if not raw or raw.startswith(("#", "data:", "javascript:", "mailto:", "http:", "https:", "//", "{{")):
        return None
    raw = unquote(raw).split("?", 1)[0].split("#", 1)[0].replace("\\", "/")
    name = PurePosixPath(raw).name
    return name if name and name not in {".", ".."} else None


def _markup_media_values(markup: str, *, scan_scripts: bool = True) -> list[tuple[str, bool]]:
    values = [(match.group(1), False) for match in SOUND_REFERENCE.finditer(markup)]
    for pattern in (HTML_MEDIA_ATTRIBUTE, HTML_STYLESHEET_HREF, HTML_SRCSET, CSS_URL_REFERENCE, CSS_IMPORT_REFERENCE):
        for match in pattern.finditer(markup):
            value = match.group("quoted") or match.group("bare")
            if value:
                if pattern is HTML_SRCSET:
                    values.extend(
                        (candidate.strip().split()[0], False) for candidate in value.split(",") if candidate.strip()
                    )
                else:
                    values.append((value, False))
    if scan_scripts:
        for script in SCRIPT_CONTENT.finditer(markup):
            values.extend((match.group("value"), True) for match in SCRIPT_STRING.finditer(script.group("body")))
    return values


def _design_reference_names(package: DeckPackage) -> set[str]:
    """Return filenames already referenced by note type CSS and templates.

    Only styling and templates are scanned: fonts and other design assets are
    never field media, and skipping notes keeps media import cheap on decks
    with tens of thousands of rows.
    """
    names: set[str] = set()
    for note_type in package.note_types:
        markups = [note_type.css]
        for template in note_type.templates:
            markups.extend((template.front, template.back))
        for markup in markups:
            for raw, _dynamic in _markup_media_values(markup):
                filename = media_reference_filename(raw)
                if filename:
                    names.add(filename)
    return names


def _rewrite_media_ref_value(value: str, old_name: str, new_name: str) -> str:
    """Rewrite a single media URL/filename token when it points at old_name."""
    if media_reference_filename(value) != old_name:
        return value
    bare = html.unescape(value).strip()
    path_part = bare.split("?", 1)[0].split("#", 1)[0]
    suffix = bare[len(path_part) :]
    if unquote(path_part) != path_part or "%" in path_part:
        return quote(new_name, safe="") + suffix
    return new_name + suffix


def _rewrite_media_name_in_markup(markup: str, old_name: str, new_name: str) -> str:
    """Replace media references to old_name inside field/template/CSS markup."""
    if not markup or old_name == new_name:
        return markup

    def sound_replacer(match: re.Match[str]) -> str:
        return f"[sound:{_rewrite_media_ref_value(match.group(1), old_name, new_name)}]"

    text = SOUND_REFERENCE.sub(sound_replacer, markup)

    def attr_replacer(match: re.Match[str]) -> str:
        full = match.group(0)
        quoted = match.groupdict().get("quoted")
        bare = match.groupdict().get("bare")
        if quoted is not None:
            rewritten = _rewrite_media_ref_value(quoted, old_name, new_name)
            return full if rewritten == quoted else full.replace(quoted, rewritten, 1)
        if bare is not None:
            rewritten = _rewrite_media_ref_value(bare, old_name, new_name)
            return full if rewritten == bare else full.replace(bare, rewritten, 1)
        return full

    for pattern in (HTML_MEDIA_ATTRIBUTE, HTML_STYLESHEET_HREF, CSS_URL_REFERENCE, CSS_IMPORT_REFERENCE):
        text = pattern.sub(attr_replacer, text)

    def srcset_replacer(match: re.Match[str]) -> str:
        full = match.group(0)
        value = match.group("quoted") if match.group("quoted") is not None else match.group("bare")
        if value is None:
            return full
        parts: list[str] = []
        changed = False
        for candidate in value.split(","):
            piece = candidate.strip()
            if not piece:
                continue
            tokens = piece.split()
            url = tokens[0]
            rewritten = _rewrite_media_ref_value(url, old_name, new_name)
            changed = changed or rewritten != url
            rest = " ".join(tokens[1:])
            parts.append(f"{rewritten} {rest}".strip() if rest else rewritten)
        if not changed:
            return full
        return full.replace(value, ", ".join(parts), 1)

    text = HTML_SRCSET.sub(srcset_replacer, text)

    def script_replacer(match: re.Match[str]) -> str:
        body = match.group("body")

        def string_replacer(string_match: re.Match[str]) -> str:
            quote_char = string_match.group("quote")
            value = string_match.group("value")
            rewritten = _rewrite_media_ref_value(value, old_name, new_name)
            if rewritten == value:
                return string_match.group(0)
            return f"{quote_char}{rewritten}{quote_char}"

        new_body = SCRIPT_STRING.sub(string_replacer, body)
        return match.group(0) if new_body == body else match.group(0).replace(body, new_body, 1)

    return SCRIPT_CONTENT.sub(script_replacer, text)
