"""Inspect duplicate and incomplete notes, and prepare reversible field transformations."""

from __future__ import annotations

import html
import math
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable

import regex

from .bulk_edit import Planner, _CLOZE_SPLIT, _TEXT_SPLIT, _validate
from .card_sync import plans
from .edit_history import BatchEdit, stamp
from .models import DeckPackage, NoteType
from .note_editing import CardRemovalRequired
from .row_editing import RowEdit, plan_rows

_MEDIA = re.compile(r"<(?:/?(?:audio|video|picture)|img|source|object|svg|math|anki-mathjax)\b|\[sound:", re.I)
_BREAK = re.compile(r"<br\s*/?>", re.I)
_BLOCK = re.compile(r"</?(?:p|div|li|tr|h[1-6])\b", re.I)


def _indices(values: list[int], size: int, *, optional: bool = False) -> None:
    if (not values and not optional) or len(set(values)) != len(values) or any(not 0 <= v < size for v in values):
        raise ValueError("대상 행과 필드를 다시 선택해 주세요.")


def _value(row: list[str], index: int) -> str:
    return row[index] if index < len(row) else ""


def _empty(value: str) -> bool:
    # Markup-only padding does not satisfy a required field, but media-only answers do.
    if _MEDIA.search(value):
        return False
    if "<" in value:
        value = "".join(
            part for index, part in enumerate(_TEXT_SPLIT.split(value)) if index % 2 == 0 or part.startswith("&")
        )
    return not html.unescape(value).strip()


def _key(values: list[str], keys: list[int], trim: bool, ignore_case: bool) -> tuple[str, ...] | None:
    fields = []
    for index in keys:
        raw = _value(values, index)
        if _empty(raw):
            return None
        name = unicodedata.normalize("NFC", raw.strip() if trim else raw)
        fields.append(name.casefold() if ignore_case else name)
    return tuple(fields)


def inspect(
    package: DeckPackage, item: NoteType, rows: list[int], keys: list[int], required: list[int],
    trim: bool, ignore_case: bool,
) -> dict:
    _indices(rows, len(item.notes))
    _indices(keys, len(item.fields))
    _indices(required, len(item.fields), optional=True)
    candidates: dict[tuple[str, ...], list[int]] = {}
    selected = set(rows)
    issues, history = [], {}
    for plan in plans(package, item):
        pos = plan.pos
        if pos not in selected:
            continue
        values = item.notes[pos]
        key = _key(values, keys, trim, ignore_case)
        if key is not None:
            candidates.setdefault(key, []).append(pos)
        empty = [k for k in required if _empty(_value(values, k))]
        if empty or plan.blank or not (plan.keep or plan.add):
            issues.append({"row": pos, "empty": empty, "blank": plan.blank, "no_cards": not (plan.keep or plan.add)})
        history[pos] = sum(card.reviews for card in plan.keep)
    groups = [
        {"rows": group, "reviews": [history[pos] for pos in group]}
        for group in candidates.values() if len(group) > 1
    ]
    return {"groups": groups, "issues": issues, "revision": stamp(package, item).hex()}


@dataclass
class MergeDelete(BatchEdit):
    """Keep the chosen note's identity. Donors are deleted only after card-removal approval."""

    keep: int
    old: list[str]
    new: list[str]
    donors: list[int]
    deletion: RowEdit | None = None

    def apply(self, package: DeckPackage, item: NoteType, undo: bool) -> None:
        if self.deletion is None:
            raise ValueError("노트 삭제 확인이 필요합니다.")
        self.deletion.apply(package, item, undo)
        if undo:
            item.notes[self.keep] = self.old[:]
        else:
            # The kept row may follow donors that have just been removed.
            item.notes[self.keep - sum(pos < self.keep for pos in self.donors)] = self.new[:]


def merge(
    planner: Planner, rows: list[int], keys: list[int], trim: bool, ignore_case: bool, revision: str,
    keep: int, sources: list[int], remove: list[int],
) -> tuple[BatchEdit, dict]:
    item, package = planner.item, planner.package
    if revision != planner.edit.before.hex():
        raise ValueError("검사 이후 노트가 바뀌었습니다. 다시 검사해 주세요.")
    _indices(keys, len(item.fields))
    _indices(rows, len(item.notes))
    _indices(remove, len(item.notes), optional=True)
    allowed = set(rows)
    if (len(rows) < 2 or keep not in allowed or len(sources) != len(item.fields)
            or not allowed.issuperset(sources) or keep in remove or not allowed.issuperset(remove)):
        raise ValueError("기준 노트와 필드 출처, 삭제할 노트를 다시 선택해 주세요.")
    identity = _key(item.notes[keep], keys, trim, ignore_case)
    if identity is None or any(_key(item.notes[pos], keys, trim, ignore_case) != identity for pos in rows):
        raise ValueError("같은 중복 후보 묶음 안에서만 합칠 수 있습니다.")
    values = {index: _value(item.notes[pos], index) for index, pos in enumerate(sources)}
    planner.propose(keep + 1, keep, values, f"{keep + 1}행에 선택한 필드 합치기")
    info = planner.summary()
    if not remove:
        return planner.edit, info

    # Reuse the exact confirmation nonce, card counts and verified APKG backup from row deletion.
    try:
        plan_rows(package, item, "delete", remove, None, None, None)
    except CardRemovalRequired as prompt:
        info["removal"] = prompt.detail
        info["card_delta"] -= prompt.detail["cards"]
    else:
        raise ValueError("삭제할 노트의 복구 정보를 확인할 수 없습니다.")
    removed = set(remove)
    info["blank_delta"] -= sum(p.blank for p in plans(package, item) if p.pos in removed)
    before = item.notes[keep][:]
    after = planner.edit.updated.get(keep, (before, before))[1]
    return MergeDelete(item.id, planner.edit.before, keep, before, after, remove), info


def _regex_transform(pattern: str, replacement: str) -> Callable[[str], str]:
    if not pattern or len(pattern) > 512 or len(replacement) > 4096:
        raise ValueError("정규식은 1~512자, 바꿀 내용은 4,096자 이내로 입력하세요.")
    # Large fixed repetitions consume memory while compiling, before match timeouts apply.
    repeats = re.findall(r"\{(\d*)(?:,(\d*))?\}", pattern)
    if math.prod(max(1, int(a or "0"), int(b or "0")) for a, b in repeats) > 10000:
        raise ValueError("정규식의 반복 횟수를 줄여 주세요.")
    try:
        # Restrict the grammar to normal Python regexes (no reverse traversal, recursion
        # or fuzzy patterns) and validate backreferences even for rows with no matches.
        re.compile(pattern).sub(replacement, "")
        compiled = regex.compile(pattern)
    except (re.error, regex.error, IndexError, OverflowError, RecursionError) as exc:
        raise ValueError("정규식 문법과 바꿀 내용의 그룹 번호를 확인해 주세요.") from exc
    refs = len(re.findall(r"\\(?:[1-9]|g<)", replacement))
    deadline = time.monotonic() + 5
    budget = 16_000_000

    def transform(text: str) -> str:
        nonlocal budget
        if len(text) > 1_000_000 or len(text) * refs > 16_000_000:
            raise ValueError("정규식 처리 범위가 너무 깁니다. 더 짧은 필드를 선택하세요.")
        output = []
        last = 0
        try:
            for match in compiled.finditer(text, timeout=0.05):
                if len(output) >= 40000 or time.monotonic() > deadline:
                    raise TimeoutError
                change = match.expand(replacement)
                budget -= len(change)
                if budget < 0:
                    raise ValueError("정규식 결과가 너무 큽니다. 대상 행이나 바꿀 내용을 줄이세요.")
                output.extend((text[last:match.start()], change))
                last = match.end()
        except TimeoutError as exc:
            raise ValueError("정규식 실행 시간이 길어 중단했습니다. 패턴이나 대상 행을 줄이세요.") from exc
        except (regex.error, IndexError, OverflowError) as exc:
            raise ValueError("정규식의 바꿀 내용과 그룹 번호를 확인해 주세요.") from exc
        if time.monotonic() > deadline:
            raise ValueError("정규식 실행 시간이 길어 중단했습니다. 대상 행을 줄이세요.")
        return "".join(output) + text[last:]
    return transform


def _transform(value: str, mode: str, sub: Callable[[str], str] | None) -> str:
    if mode == "trim":
        return value.strip()
    if mode == "html" and re.search(r"<(?:svg|math|object|anki-mathjax)\b", value, re.I):
        raise ValueError("수식이나 임베디드 이미지가 있는 필드는 HTML 정리 대상에서 제외해 주세요.")
    splitter = _CLOZE_SPLIT if "{{c" in value else _TEXT_SPLIT
    parts = splitter.split(value)
    output = []
    boundary = False
    for i, part in enumerate(parts):
        if not part:
            continue
        if i % 2:
            if mode in ("html", "breaks") and _BREAK.fullmatch(part):
                part = "<br>"
            elif mode == "html" and part.startswith("<") and not _MEDIA.match(part):
                if _BLOCK.match(part) and output and output[-1] != "<br>":
                    boundary = True
                continue
        elif mode == "spaces":
            part = re.sub(r"[ \t\u00a0]+", " ", part)
        elif mode == "breaks":
            part = re.sub(r"\r\n?|\n", "<br>", part)
        elif sub is not None:
            part = sub(part)
        if boundary and part != "<br>":
            output.append("<br>")
        boundary = False
        output.append(part)
    return _validate("".join(output))


def clean(
    planner: Planner, rows: list[int], mode: str, fields: list[int], targets: list[int], separator: str,
    overwrite: bool, pattern: str, replacement: str,
) -> dict:
    item = planner.item
    _indices(rows, len(item.notes))
    _indices(fields, len(item.fields))
    _indices(targets, len(item.fields), optional=True)
    _validate(separator)
    _validate(replacement)
    if mode == "join" and (len(fields) < 2 or len(targets) != 1):
        raise ValueError("합칠 필드를 두 개 이상, 결과 필드를 한 개 선택하세요.")
    if mode == "split" and (len(fields) != 1 or len(targets) < 2 or not separator):
        raise ValueError("나눌 필드 한 개, 결과 필드 두 개 이상과 구분자를 지정하세요.")
    sub = _regex_transform(pattern, replacement) if mode == "regex" else None

    for pos in rows:
        row = item.notes[pos]
        if mode == "join":
            value = separator.join(_value(row, k) for k in fields if _value(row, k))
            if not value:
                planner.record(pos + 1, "skip", "합칠 내용이 없습니다.")
                continue
            values = {targets[0]: value}
        elif mode == "split":
            source = _value(row, fields[0])
            if _TEXT_SPLIT.search(source) or "{{c" in source:
                planner.record(pos + 1, "skip", "서식·미디어·빈칸 문법이 있는 행은 나누지 않습니다.")
                continue
            pieces = source.split(separator, len(targets))
            if len(pieces) != len(targets):
                planner.record(pos + 1, "skip", "나눈 값의 개수와 결과 필드 수가 다릅니다.")
                continue
            values = dict(zip(targets, pieces))
        else:
            values = {index: _transform(_value(row, index), mode, sub) for index in fields}
        if mode in ("join", "split") and not overwrite and any(
            _value(row, k) and _value(row, k) != text for k, text in values.items()
        ):
            planner.record(pos + 1, "skip", "기존 결과 필드 보호")
            continue
        planner.propose(pos + 1, pos, values, f"노트 {pos + 1}행")
    return planner.summary()
