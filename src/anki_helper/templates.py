"""Validate and rewrite field references and render Anki card templates."""

from __future__ import annotations

import html
import re

from .card_generation import cloze_numbers, render_cloze
from .models import Field, Template

FIELD_TOKEN = re.compile(r"{{\s*(?![#^/])([^{}]+?)\s*}}")
CONDITIONAL_SECTION = re.compile(
    r"{{(?P<kind>[#^])\s*(?P<name>[^{}:#]+?)\s*}}(?P<body>.*?){{/\s*(?P=name)\s*}}",
    re.DOTALL,
)


def validate_field_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("필드 이름을 입력해 주세요.")
    if name == "FrontSide" or name[0] in "#^/" or any(c in name for c in ":{}"):
        raise ValueError("필드 이름에는 FrontSide 또는 :, {, }를 쓸 수 없고 #, ^, /로 시작할 수 없습니다.")
    return name


def cloze_ordinals(template: Template, fields: list[Field], values: list[str]) -> list[int]:
    """Find preview choices for ordinary templates that use the cloze filter."""
    names: set[str] = set()
    for token in FIELD_TOKEN.findall(f"{template.front}\n{template.back}"):
        parts = [part.strip() for part in str(token).split(":")]
        if any(part.split(maxsplit=1)[0].casefold() == "cloze" for part in parts[:-1] if part):
            names.add(parts[-1])
    return cloze_numbers([values[f.order] for f in fields if f.name in names and 0 <= f.order < len(values)])


def render_template(
    template: str,
    fields: list[Field],
    values: list[str],
    front_html: str = "",
    *,
    is_answer: bool = False,
    special_values: dict[str, str] | None = None,
    cloze_ordinal: int = 1,
) -> str:
    """Render common Anki field syntax closely enough for a faithful preview.

    Unknown filters deliberately fall back to the underlying field instead of
    hiding it, so client-specific template features stay visible in the Helper.
    """
    field_values = {field.name: values[field.order] if field.order < len(values) else "" for field in fields}
    special_values = special_values or {}

    def plain_text(value: str) -> str:
        # Anki's `text:` filter strips tags and decodes entities; it does not
        # turn <br> back into a line break.
        return html.escape(html.unescape(re.sub(r"<[^>]+>", "", value)))

    def furigana(value: str, mode: str) -> str:
        def replace_ruby(match: re.Match[str]) -> str:
            base, reading = match.group("base"), match.group("reading")
            if mode == "kana":
                return reading
            if mode == "kanji":
                return base
            return f"<ruby>{base}<rt>{reading}</rt></ruby>"

        return re.sub(r"(?P<base>[^\s<>\[]+)\[(?P<reading>[^\]]+)]", replace_ruby, value)

    def apply_filter(filter_name: str, value: str) -> str:
        name = filter_name.strip().split(maxsplit=1)[0].casefold()
        if name == "text":
            return plain_text(value)
        if name == "cloze":
            return render_cloze(value, cloze_ordinal, is_answer=is_answer)
        if name in {"furigana", "kana", "kanji"}:
            return furigana(value, name)
        if name == "hint":
            return f'<details class="hint"><summary>힌트 보기</summary>{value}</details>' if value.strip() else ""
        if name == "type":
            return (
                f'<code id="typeans">{plain_text(value)}</code>'
                if is_answer
                else '<input id="typeans" type="text" autocomplete="off" aria-label="정답 입력">'
            )
        if name == "tts":
            # Anki turns {{tts}} into a replay control. The preview keeps that
            # control's place in the layout; the API marks it as unplayable.
            spoken = html.escape(re.sub(r"<[^>]+>", "", value).strip(), quote=True)
            return f'<span class="tts" data-tts="{spoken}"></span>'
        return value

    def replace(match: re.Match[str]) -> str:
        token = match.group(1).strip()
        parts = [part.strip() for part in token.split(":")]
        name, filters = parts[-1], parts[:-1]
        if name == "FrontSide":
            # Anki does not autoplay question audio copied into the answer by
            # {{FrontSide}}, but its replay control remains clickable.
            return re.sub(
                r'(<span class="sound"\s+)(data-sound=)',
                r'\1data-anki-autoplay="false" \2',
                front_html,
            )
        value = field_values.get(name, special_values.get(name, ""))
        for filter_name in reversed(filters):
            value = apply_filter(filter_name, value)
        # Anki inserts stored field HTML verbatim; a bare newline stays
        # whitespace exactly as the reviewer renders it.
        return value

    def replace_conditional(match: re.Match[str]) -> str:
        name = match.group("name").strip()
        has_value = bool(field_values.get(name, special_values.get(name, "")).strip())
        return match.group("body") if has_value == (match.group("kind") == "#") else ""

    # Anki processes sections before ordinary field replacement.  Treating an
    # opening {{#Field}} tag as {{Field}} duplicates the contents in previews.
    result = template
    while CONDITIONAL_SECTION.search(result):
        result = CONDITIONAL_SECTION.sub(replace_conditional, result)
    result = FIELD_TOKEN.sub(replace, result)
    result = result.replace("{{FrontSide}}", front_html)
    return _strip_anki_controls(result)


def _strip_anki_controls(markup: str) -> str:
    markup = re.sub(r"{{[\^#][^}]+}}", "", markup)
    markup = re.sub(r"{{/[^}]+}}", "", markup)

    def replace_sound(match: re.Match[str]) -> str:
        # Keep the source filename in a quoted attribute so the API can resolve
        # it safely even when an Anki filename contains apostrophes or ampersands.
        filename = match.group(1)
        escaped = html.escape(filename, quote=True)
        return f'<span class="sound" data-sound="{escaped}">🔊 {html.escape(filename)}</span>'

    markup = re.sub(r"\[sound:([^\]]+)\]", replace_sound, markup, flags=re.IGNORECASE)
    return markup


_SPECIAL_TEMPLATE_FIELDS = frozenset({"FrontSide", "Tags", "Type", "Deck", "Subdeck", "Card", "CardFlag"})
_TEMPLATE_FIELD = re.compile(r"\{\{\s*([#^/])?\s*([^{}]+?)\s*\}\}")


_LEGACY_FIELD = re.compile(r"<%\s*([#^/]?)\s*([^%]+?)\s*%>")


def _field_pattern(markup: str) -> re.Pattern:
    return _LEGACY_FIELD if markup.lstrip().startswith("{{=<% %>=}}") else _TEMPLATE_FIELD


def _field_reference(match: re.Match[str]) -> str:
    return match[2].partition("::")[0].rsplit(":", 1)[-1].strip()


def template_field_names(*markups: str) -> list[str]:
    """Field names written in card templates, ignoring Anki's built-in fields."""
    names = dict.fromkeys(
        _field_reference(match) for markup in markups for match in _field_pattern(markup).finditer(markup)
    )
    return [name for name in names if name and name not in _SPECIAL_TEMPLATE_FIELDS]


def rewrite_template_fields(markup: str, mapping: dict[str, str | None]) -> str:
    """Change only the field suffix, preserving filters, delimiters and spacing."""
    if not mapping:
        return markup

    def replace(match: re.Match[str]) -> str:
        field = _field_reference(match)
        if not field or field not in mapping:
            return match[0]
        renamed = mapping[field]
        if renamed is None:
            return ""
        body = match[2].partition("::")[0]
        start = match.start(2) - match.start() + body.rindex(field)
        return match[0][:start] + renamed + match[0][start + len(field) :]

    return _field_pattern(markup).sub(replace, markup)
