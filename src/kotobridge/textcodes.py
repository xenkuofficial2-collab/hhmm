"""Readable rendering of game-script control codes.

Malie (and other engines) store dialogue with embedded control codes such as ``\\a\\6``,
``\\0``, ``[NAME]`` or ``[EMPTY]``.  Shown raw they bury the actual sentence.  This module
splits a string into plain text and *code* segments so the editor can draw codes as small
chips, and so a translation can be checked for dropped or invented codes.

Nothing here changes the stored text: it is display and validation only.
"""
from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass

from kotobridge.placeholders import PROTECTED_RE

# Consecutive backslash escapes (``\a\6``, ``\0``) form one code.  A backslash macro with a
# bracket argument (``\C[2]``) is left to the shared PROTECTED_RE so both agree on what counts
# as protected.
CODE_RE = re.compile(
    r"(?P<ctrl>(?:\\[abfnrt0-9])+(?![A-Za-z]+\[))"
    r"|(?P<prot>" + PROTECTED_RE.pattern + r")"
)

_NEWLINE_MARK = "↵"


@dataclass(frozen=True)
class Segment:
    kind: str  # "text", "ctrl", "name", "empty", "var" or "tag"
    text: str

    @property
    def is_code(self) -> bool:
        return self.kind != "text"

    @property
    def label(self) -> str:
        """Short chip caption."""
        if self.kind == "ctrl":
            return "·".join(part for part in self.text.split("\\") if part)
        if self.kind == "name":
            return "NAME"
        if self.kind == "empty":
            return "empty"
        if self.kind == "var":
            return self.text.strip("[]{}") or self.text
        return self.text

    @property
    def description(self) -> str:
        if self.kind == "ctrl":
            return f"Control code {self.text} — keep it in the translation"
        if self.kind == "name":
            return "Character-name placeholder — keep it in the translation"
        if self.kind == "empty":
            return "Marks an intentionally empty line"
        if self.kind == "tag":
            return f"Markup tag {self.text} — keep it in the translation"
        return f"Game variable or format token {self.text} — keep it in the translation"


def _classify(match: re.Match[str]) -> str:
    if match.group("ctrl") is not None:
        return "ctrl"
    token = match.group(0)
    if token.startswith("[") and token in ("[NAME]",):
        return "name"
    if token in ("[EMPTY]", "[EMPTY_LINE]"):
        return "empty"
    if token.startswith("<"):
        return "tag"
    return "var"


def tokenize(text: str) -> list[Segment]:
    segments: list[Segment] = []
    position = 0
    for match in CODE_RE.finditer(text):
        if match.start() > position:
            segments.append(Segment("text", text[position:match.start()]))
        segments.append(Segment(_classify(match), match.group(0)))
        position = match.end()
    if position < len(text):
        segments.append(Segment("text", text[position:]))
    return segments


def codes_in(text: str) -> list[str]:
    return [segment.text for segment in tokenize(text) if segment.is_code]


def compare_codes(source: str, target: str) -> tuple[list[str], list[str]]:
    """Return (missing, extra) codes of ``target`` relative to ``source``."""
    wanted, found = Counter(codes_in(source)), Counter(codes_in(target))
    missing = list((wanted - found).elements())
    extra = list((found - wanted).elements())
    return missing, extra


def plain_text(text: str) -> str:
    """The text with every code removed (for length and emptiness checks)."""
    return "".join(segment.text for segment in tokenize(text) if not segment.is_code)


def is_blank_marker(text: str) -> bool:
    return text.strip() in ("[EMPTY]", "[EMPTY_LINE]")


def chip_html(segment: Segment, colors: dict[str, str], *, size_pt: float = 8.0) -> str:
    bg, fg = colors.get(f"{segment.kind}_bg", colors["ctrl_bg"]), colors.get(f"{segment.kind}_fg", colors["ctrl_fg"])
    return (
        f'<span style="background-color:{bg}; color:{fg}; font-family:Consolas,\'Cascadia Mono\',monospace; '
        f'font-size:{size_pt}pt; font-weight:600;">&nbsp;{html.escape(segment.label)}&nbsp;</span>'
    )


def to_html(text: str, colors: dict[str, str], *, chip_size_pt: float = 8.0) -> str:
    """Render ``text`` as Qt rich text with codes drawn as chips and newlines marked."""
    if is_blank_marker(text):
        return f'<span style="color:{colors["muted"]}; font-style:italic;">empty line</span>'
    parts: list[str] = []
    for segment in tokenize(text):
        if segment.is_code:
            parts.append(chip_html(segment, colors, size_pt=chip_size_pt))
            continue
        escaped = html.escape(segment.text).replace("\r\n", "\n").replace("\r", "\n")
        escaped = escaped.replace("\n", f'<span style="color:{colors["muted"]};">&nbsp;{_NEWLINE_MARK}</span><br/>')
        parts.append(escaped.replace("  ", "&nbsp; "))
    return "".join(parts)
