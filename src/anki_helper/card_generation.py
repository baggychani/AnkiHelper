"""Compile Anki question templates once and evaluate them against note rows."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .anki_package import NoteType


# Anki treats only ASCII whitespace and bare br/div tags as editor padding.
_EMPTY = re.compile(r"(?:\s|</?(?:br|div) ?/?>)*", re.ASCII | re.IGNORECASE)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_REPLACEMENT = re.compile(r"{{([^{}]*)}}")
_LEGACY_REPLACEMENT = re.compile(r"<%([^%]*)%>")
_SPECIAL_FIELDS = frozenset({"Type", "Deck", "Subdeck", "Card", "CardFlag", "CardID"})
_CLOZE_TOKEN = re.compile(r"{{c([0-9,]+)::|}}")
_MAX_CLOZE_DEPTH = 10
_MAX_CLOZE_NUMBER = 65535
_MAX_CLOZE_CARDS = 500


def _deletion_numbers(raw: str) -> set[int]:
    result: set[int] = set()
    for part in raw.split(","):
        # Bound conversion even for a pasted string of thousands of digits.
        digits = part.lstrip("0") or "0"
        if not part or len(digits) > 5:
            continue
        number = int(digits)
        if number <= _MAX_CLOZE_NUMBER:
            result.add(number)
    return result


@dataclass(slots=True)
class _Cloze:
    numbers: set[int]
    parts: list[str | _Cloze] = field(default_factory=list)
    hint: str | None = None

    def append_text(self, text: str) -> None:
        if self.numbers:
            text, separator, hint = text.partition("::")
            if separator:
                self.hint = hint
        if text:
            self.parts.append(text)

    def all_numbers(self) -> Iterator[int]:
        yield from self.numbers
        for part in self.parts:
            if isinstance(part, _Cloze):
                yield from part.all_numbers()

    def render(self, ordinal: int, is_answer: bool) -> str:
        active = ordinal in self.numbers
        if active and not is_answer:
            body = f"[{self.hint if self.hint is not None else '...'}]"
        else:
            body = "".join(part if isinstance(part, str) else part.render(ordinal, is_answer) for part in self.parts)
        if not self.numbers:
            return body
        css = "cloze" if active else "cloze-inactive"
        numbers = ",".join(map(str, sorted(self.numbers)))
        return f'<span class="{css}" data-ordinal="{numbers}">{body}</span>'


def _parse_cloze(value: str) -> _Cloze:
    """Attach a deletion to its parent only once its closing braces are present."""
    root = _Cloze(set())
    stack = [root]
    cursor = 0
    for token in _CLOZE_TOKEN.finditer(value):
        if token[1] is None:
            if len(stack) == 1:
                continue
            deletion = stack.pop()
            deletion.append_text(value[cursor : token.start()])
            stack[-1].parts.append(deletion)
        else:
            numbers = _deletion_numbers(token[1])
            if not numbers or len(stack) > _MAX_CLOZE_DEPTH:
                continue
            stack[-1].append_text(value[cursor : token.start()])
            stack.append(_Cloze(numbers))
        cursor = token.end()
    if len(stack) == 1:
        root.append_text(value[cursor:])
    return root


def cloze_numbers(values: list[str]) -> list[int]:
    """Return distinct, one-based deletion numbers from complete clozes in all fields."""
    # c0 participates in nesting but never generates a card.
    return sorted({n for value in values if "{{c" in value for n in _parse_cloze(value).all_numbers() if n})


def cloze_card_ordinal(number: int) -> int:
    # Anki deduplicates numbers before limiting ordinals. Different numbers
    # above the limit can yield multiple cards with the same stored ordinal.
    return min(number, _MAX_CLOZE_CARDS) - 1


def render_cloze(value: str, ordinal: int, *, is_answer: bool) -> str:
    """The cloze filter leaves a field blank if it lacks the selected deletion."""
    root = _parse_cloze(value)
    return root.render(ordinal, is_answer) if ordinal in root.all_numbers() else ""


@dataclass(frozen=True, slots=True)
class _Clause:
    """One field replacement, including every condition enclosing it."""

    required: frozenset[str]
    excluded: frozenset[str]

    def matches(self, present: set[str]) -> bool:
        return self.required <= present and self.excluded.isdisjoint(present)


def _compile_front(front: str) -> tuple[_Clause, ...]:
    # Avoid scanning the whole remaining string for each unfinished comment.
    if (end := front.rfind("-->")) >= 0:
        front = _COMMENT.sub("", front[: end + 3]) + front[end + 3 :]
    front = front.lstrip()
    pattern = _LEGACY_REPLACEMENT if front.startswith("{{=<% %>=}}") else _REPLACEMENT
    clauses = []
    stack: list[tuple[str, str]] = []
    for token in pattern.finditer(front):
        expression = token[1].strip()
        if expression.startswith(("#", "^")):
            stack.append((expression[1:].strip(), expression[0]))
        elif expression.startswith("/"):
            if not stack or stack[-1][0] != expression[1:].strip():
                return ()
            stack.pop()
        else:
            # The final colon separates the field name from any filters.
            required = {expression.rsplit(":", 1)[-1]}
            excluded = set()
            for name, condition in stack:
                if condition == "#":
                    required.add(name)
                else:
                    excluded.add(name)
            clauses.append(_Clause(frozenset(required), frozenset(excluded)))
    return () if stack else tuple(clauses)


@dataclass(frozen=True, slots=True)
class CardRules:
    _fields: tuple[str, ...]
    _fronts: tuple[tuple[_Clause, ...], ...]
    _is_cloze: bool

    def ordinals(self, values: list[str], tags: str = "") -> list[int]:
        """Return requested card ordinals before the new-note fallback or history handling."""
        if self._is_cloze:
            return [cloze_card_ordinal(number) for number in cloze_numbers(values)]

        # Explicit fields named e.g. Deck take precedence over implicit fields.
        populated = {name for name, value in zip(self._fields, values) if not _EMPTY.fullmatch(value)}
        populated.update(_SPECIAL_FIELDS.difference(self._fields))
        if tags.strip() and "Tags" not in self._fields:
            populated.add("Tags")
        return [i for i, front in enumerate(self._fronts) if any(clause.matches(populated) for clause in front)]

    def requirements(self) -> list[list]:
        """Approximate each front in the legacy req format, which cannot encode negation."""
        fields = set(self._fields)
        result = []
        for ordinal, front in enumerate(self._fronts):
            paths = [clause.required for clause in front if clause.required <= fields]
            # Single-field alternatives take precedence. Otherwise record only
            # the fields common to every possible positive path.
            singles = {name for path in paths if len(path) == 1 for name in path}
            if singles:
                kind, names = "any", singles
            else:
                names = fields.intersection(*paths) if paths else set()
                kind = "all" if names else "none"
            result.append([ordinal, kind, [i for i, field in enumerate(self._fields) if field in names]])
        return result


def compile_rules(note_type: NoteType) -> CardRules:
    return CardRules(
        tuple(field.name for field in note_type.fields),
        tuple(_compile_front(template.front) for template in note_type.templates),
        note_type.is_cloze,
    )
