"""Decide what is worth sending to a translator, and strip what only wastes characters.

Nothing here edits the stored source text. These helpers only shape (a) the text handed to a
provider and (b) which lines are left alone entirely.
"""
from __future__ import annotations

import re

from kotobridge.placeholders import PROTECTED_RE

# Malie furigana: \a\1 BASE <newline> READING \0   e.g. \a\1杏理\nあんり\0
RUBY_RE = re.compile(r"\\a\\1(?P<base>[^\\\r\n]{0,60})\r?\n(?P<ruby>[^\\\r\n]{0,80})\\0")

_KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_HANGUL = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_LETTER = re.compile(r"[^\W_]", re.UNICODE)
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_\-./:%#$@+=~*\\]+$")
# Simplified-only forms that Japanese never uses; a few of these means the text is Chinese.
_SIMPLIFIED = set("们这说时个么吗该让给还对见过样现种进开关问东书买发电车长门马为产")

SKIP_REASONS = {
    "no_text": "markers or codes only",
    "symbols": "punctuation or symbols only",
    "identifier": "an identifier (file, voice, label or variable name)",
    "not_source_language": "not written in the source language",
    "already_chinese": "already Chinese",
}


def strip_ruby(text: str) -> str:
    """Replace furigana groups with their base word: ``\\a\\1杏理\\nあんり\\0`` → ``杏理``."""
    return RUBY_RE.sub(lambda match: match.group("base"), text)


def has_ruby(text: str) -> bool:
    return RUBY_RE.search(text) is not None


def comparable_source(source: str, target: str) -> str:
    """The source as it should be compared with ``target`` for code checks.

    A translation without furigana is valid, so when the target carries no ruby code the
    furigana groups are removed from the source before comparing.
    """
    if "\\a\\1" not in target and has_ruby(source):
        return strip_ruby(source)
    return source


def visible_text(text: str) -> str:
    """Text with every control code and bracket marker removed."""
    return PROTECTED_RE.sub("", text)


def looks_chinese(text: str) -> bool:
    han = len(_HAN.findall(text))
    if han < 4 or _KANA.search(text) and len(_KANA.findall(text)) > max(1, han // 25):
        return False
    simplified = sum(1 for char in text if char in _SIMPLIFIED)
    return simplified >= 2 or (han >= 12 and not _KANA.search(text))


def skip_reason(source: str, source_language: str = "JA") -> str | None:
    """Why ``source`` should not be sent to a translator, or ``None`` if it should."""
    plain = visible_text(strip_ruby(source)).strip()
    if not plain:
        return "no_text"
    if not _LETTER.search(plain):
        return "symbols"
    if _IDENTIFIER.match(plain):
        return "identifier"
    language = (source_language or "").split("-")[0].upper()
    if language == "JA":
        if not (_KANA.search(plain) or _HAN.search(plain)):
            return "not_source_language"
        if looks_chinese(plain):
            return "already_chinese"
    elif language == "ZH":
        if not _HAN.search(plain):
            return "not_source_language"
    elif language == "KO":
        if not (_HANGUL.search(plain) or _HAN.search(plain)):
            return "not_source_language"
    return None


def prepare_for_translation(source: str, drop_ruby: bool = True) -> str:
    return strip_ruby(source) if drop_ruby else source
