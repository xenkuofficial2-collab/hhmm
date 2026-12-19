"""Quality checks for a translation project (no UI, fully testable)."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Iterable, Sequence

from kotobridge.models import TranslationEntry
from kotobridge.placeholders import PROTECTED_RE

CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")
_CJK_TARGETS = ("ja", "zh", "ko")
_PAIRS = (("(", ")"), ("[", "]"), ("{", "}"), ("「", "」"), ("『", "』"), ("“", "”"))
SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass(frozen=True, slots=True)
class Issue:
    row: int
    entry_id: str
    severity: str  # error | warning | info
    code: str
    message: str


def target_is_cjk(language_code: str) -> bool:
    return (language_code or "").strip().casefold().startswith(_CJK_TARGETS)


def _unbalanced(text: str) -> str | None:
    for left, right in _PAIRS:
        if text.count(left) != text.count(right):
            return f"{left}{right}"
    if text.count('"') % 2:
        return '"'
    return None


def group_inconsistent(entries: Sequence[TranslationEntry]) -> dict[str, Counter]:
    """Sources (2+ characters) that were translated more than one way."""
    groups: dict[str, Counter] = defaultdict(Counter)
    for entry in entries:
        source, target = entry.source.strip(), entry.target.strip()
        if len(source) >= 2 and target:
            groups[source][target] += 1
    return {source: counts for source, counts in groups.items() if len(counts) > 1}


def check_entries(
    entries: Sequence[TranslationEntry],
    glossary: dict[str, str] | None = None,
    *,
    max_line_chars: int = 0,
    target_language: str = "EN",
) -> list[Issue]:
    issues: list[Issue] = []
    glossary = glossary or {}
    flag_cjk = not target_is_cjk(target_language)
    inconsistent = group_inconsistent(entries)

    def add(row: int, entry: TranslationEntry, severity: str, code: str, message: str) -> None:
        issues.append(Issue(row, entry.entry_id, severity, code, message))

    for row, entry in enumerate(entries):
        source, target = entry.source, entry.target
        if not target.strip():
            continue
        if PROTECTED_RE.findall(source) != PROTECTED_RE.findall(target):
            add(row, entry, "error", "tokens",
                "Game tags or variables differ from the original (changed, missing or reordered).")
        if flag_cjk and CJK_RE.search(target):
            add(row, entry, "warning", "leftover",
                "The translation still contains untranslated Japanese/Chinese/Korean text.")
        elif flag_cjk and target.strip() == source.strip() and CJK_RE.search(source):
            add(row, entry, "warning", "unchanged", "The translation is identical to the source.")
        for term, preferred in glossary.items():
            if term and term in source and preferred.casefold() not in target.casefold():
                add(row, entry, "warning", "glossary", f"Glossary: “{term}” should appear as “{preferred}”.")
        if max_line_chars > 0:
            visible = PROTECTED_RE.sub("", target)
            for number, line in enumerate(visible.split("\n"), start=1):
                if len(line) > max_line_chars:
                    add(row, entry, "warning", "length",
                        f"Line {number} has {len(line)} characters (limit {max_line_chars}); it may overflow the textbox.")
                    break
        pair = _unbalanced(target)
        if pair and _unbalanced(source) is None:
            add(row, entry, "warning", "brackets", f"Unbalanced {pair} in the translation.")
        if "  " in target or (source[:1].isspace() != target[:1].isspace()) or (source[-1:].isspace() != target[-1:].isspace()):
            add(row, entry, "info", "spacing", "Odd spacing (double spaces or leading/trailing space differs).")
        counts = inconsistent.get(source.strip())
        if counts and target.strip() != counts.most_common(1)[0][0]:
            best = counts.most_common(1)[0][0]
            add(row, entry, "info", "inconsistent",
                f"The same source is translated {len(counts)} ways; most common: “{best[:60]}”.")
    issues.sort(key=lambda i: (SEVERITY_ORDER.get(i.severity, 9), i.row))
    return issues


def unify_translation(entries: Iterable[TranslationEntry], source: str, target: str) -> int:
    """Give every entry with this exact source the same translation. Returns rows changed."""
    changed = 0
    for entry in entries:
        if entry.source.strip() == source.strip() and entry.target.strip() != target.strip():
            entry.target = target
            entry.status = "edited"
            changed += 1
    return changed


def most_common_target(entries: Sequence[TranslationEntry], source: str) -> str | None:
    counts = group_inconsistent(entries).get(source.strip())
    return counts.most_common(1)[0][0] if counts else None


def summarize(issues: Sequence[Issue]) -> dict[str, int]:
    summary = Counter(issue.severity for issue in issues)
    return {key: summary.get(key, 0) for key in SEVERITY_ORDER}
