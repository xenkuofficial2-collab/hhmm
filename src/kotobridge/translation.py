from __future__ import annotations

import re
from collections import Counter

from kotobridge.cleaning import prepare_for_translation, skip_reason, visible_text
from kotobridge.memory import TranslationMemory
from kotobridge.models import TranslationEntry
from kotobridge.placeholders import protect_placeholders
from kotobridge.providers import QuotaExceededError, TranslationCancelled, Translator

_WORD_RE = re.compile(r"\w", re.UNICODE)
MAX_BATCH_ITEMS = 50          # DeepL's per-request limit for the ``text`` parameter
DEFAULT_BATCH_CHARS = 60_000  # stay well below DeepL's 128 KiB request-body limit


def needs_translation(source: str, source_language: str = "JA") -> bool:
    """False for lines with nothing worth sending: codes, symbols, IDs, or foreign-script text."""
    return skip_reason(source, source_language) is None


def billable_length(source: str, drop_ruby: bool = True) -> int:
    """Characters a provider that ignores tags (DeepL XML mode) would bill for ``source``."""
    return len(visible_text(prepare_for_translation(source, drop_ruby)))


def analyze_entries(
    entries: list[TranslationEntry], source_language: str = "JA", smart_cleanup: bool = True,
) -> dict:
    """What a run would do, without calling any provider.

    Returns counts of lines to send, unique texts, skipped lines by reason, and the billed
    characters before and after cleanup so the saving can be shown to the person.
    """
    reasons: Counter[str] = Counter()
    unique: dict[str, int] = {}
    naive = 0
    pending = 0
    for entry in entries:
        if entry.target.strip() or not entry.source.strip():
            continue
        naive += len(entry.source)
        reason = skip_reason(entry.source, source_language) if smart_cleanup else (
            None if needs_plain_text(entry.source) else "symbols")
        if reason:
            reasons[reason] += 1
            continue
        pending += 1
        unique.setdefault(entry.source, billable_length(entry.source, smart_cleanup))
    return {
        "to_send": pending,
        "unique": len(unique),
        "skipped": dict(reasons),
        "billed_characters": sum(unique.values()),
        "naive_characters": naive,
    }


def needs_plain_text(source: str) -> bool:
    return bool(_WORD_RE.search(visible_text(source)))


def estimate_characters(
    entries: list[TranslationEntry], source_language: str = "JA", smart_cleanup: bool = True,
) -> int:
    """Characters the provider would bill for: unique, translatable, untranslated lines."""
    return analyze_entries(entries, source_language, smart_cleanup)["billed_characters"]


class TranslationService:
    def __init__(
        self,
        translator: Translator,
        memory: TranslationMemory | None = None,
        glossary: dict[str, str] | None = None,
        style_notes: str = "",
        smart_cleanup: bool = True,
    ):
        self.smart_cleanup = smart_cleanup
        self.kept_reasons: Counter[str] = Counter()
        self.translator = translator
        self.memory = memory
        self.glossary = dict(glossary or {})
        self.style_notes = style_notes
        self.failed_count = 0
        self.skipped_count = 0
        self.duplicate_count = 0
        self.cancelled = False
        self.stop_reason = ""
        self._rules_context = self.style_notes + "\n" + repr(sorted(self.glossary.items()))

    @staticmethod
    def _context_window(entries: list[TranslationEntry], index: int) -> str:
        current = entries[index]
        neighbors: list[str] = []
        for offset in (-2, -1, 1, 2):
            other_index = index + offset
            if 0 <= other_index < len(entries):
                other = entries[other_index]
                if other.file == current.file and other.source.strip():
                    label = "Before" if offset < 0 else "After"
                    neighbors.append(f"{label}: {other.source[:350]}")
        details = [current.context.strip()] if current.context.strip() else []
        details.extend(neighbors)
        return "\n".join(details)

    def _memory_context(self, entry: TranslationEntry) -> str:
        return entry.context + "\n" + self._rules_context

    def _call_translator(self, texts, contexts, source_language, target_language):
        contextual = getattr(self.translator, "translate_with_context", None)
        if callable(contextual):
            return contextual(
                texts, contexts, source_language, target_language,
                glossary=self.glossary, style_notes=self.style_notes,
            )
        return self.translator.translate(texts, source_language, target_language)

    def translate_entries(
        self,
        entries: list[TranslationEntry],
        source_language: str,
        target_language: str,
        progress=None,
        should_cancel=None,
        max_characters: int | None = None,
    ) -> tuple[int, int]:
        self.failed_count = self.skipped_count = self.duplicate_count = 0
        self.kept_reasons = Counter()
        self.cancelled = False
        self.stop_reason = ""
        xml_tags = bool(getattr(self.translator, "uses_xml_tags", False))

        candidates: list[int] = []
        for index, entry in enumerate(entries):
            if entry.target.strip() or not entry.source.strip():
                continue
            reason = skip_reason(entry.source, source_language) if self.smart_cleanup else (
                None if needs_plain_text(entry.source) else "symbols")
            if reason:
                # Nothing worth translating (codes, IDs, symbols, already-foreign text): keep the
                # original, never send it, and never write it back differently.
                entry.target = entry.source
                entry.status = "kept"
                self.kept_reasons[reason] += 1
                self.skipped_count += 1
                continue
            candidates.append(index)

        # One bulk memory lookup instead of one database connection per line.
        cache_hits = 0
        pending: list[int] = []
        if self.memory and candidates:
            cached = self.memory.get_many(
                [(entries[i].source, self._memory_context(entries[i])) for i in candidates],
                source_language, target_language,
            )
        else:
            cached = [None] * len(candidates)
        for index, hit in zip(candidates, cached):
            if hit:
                entries[index].target = hit
                entries[index].status = "translated"
                cache_hits += 1
            else:
                pending.append(index)

        # Identical lines ("……", "はい", names) are sent once and shared: saves time and quota.
        groups: dict[str, list[int]] = {}
        for index in pending:
            groups.setdefault(entries[index].source, []).append(index)
        unique_sources = list(groups)
        self.duplicate_count = len(pending) - len(unique_sources)

        total = len(pending)
        done = 0
        translated_count = 0
        provider_batch = int(getattr(self.translator, "max_batch_size", 12))
        batch_items = max(1, min(MAX_BATCH_ITEMS, provider_batch))
        char_budget = int(getattr(self.translator, "max_request_chars", DEFAULT_BATCH_CHARS))
        sent_characters = 0

        position = 0
        while position < len(unique_sources):
            if should_cancel and should_cancel():
                self.cancelled = True
                self.stop_reason = "Stopped by you."
                break

            batch_sources: list[str] = []
            batch_chars = 0
            while position < len(unique_sources) and len(batch_sources) < batch_items:
                text = unique_sources[position]
                size = billable_length(text, self.smart_cleanup) if xml_tags else len(text)
                if batch_sources and batch_chars + size > char_budget:
                    break
                if max_characters is not None and sent_characters + batch_chars + size > max_characters:
                    break
                batch_sources.append(text)
                batch_chars += size
                position += 1
            if not batch_sources:
                self.stop_reason = "Stopped before using more than the characters you allowed."
                break

            representatives = [groups[text][0] for text in batch_sources]
            masked = [
                protect_placeholders(prepare_for_translation(text, self.smart_cleanup), xml=xml_tags)
                for text in batch_sources
            ]
            contexts = [self._context_window(entries, index) for index in representatives]
            try:
                results = self._call_translator(
                    [item.text for item in masked], contexts, source_language, target_language)
            except TranslationCancelled:
                self.cancelled = True
                self.stop_reason = "Stopped by you."
                break
            except QuotaExceededError as exc:
                self.stop_reason = str(exc)
                raise
            if len(results) != len(batch_sources):
                raise RuntimeError("The translator returned a mismatched batch length.")
            sent_characters += batch_chars

            memory_rows: list[tuple[str, str, str]] = []
            for source_text, mask, result in zip(batch_sources, masked, results):
                members = groups[source_text]
                try:
                    restored = mask.restore(result)
                except ValueError:
                    # One mangled line used to abort the entire run. Mark just that line.
                    for index in members:
                        entries[index].status = "failed"
                    self.failed_count += len(members)
                    done += len(members)
                    continue
                for index in members:
                    entry = entries[index]
                    entry.target = restored
                    entry.status = "translated" if restored.strip() else "untranslated"
                    translated_count += 1
                    done += 1
                if restored.strip():
                    for context in dict.fromkeys(self._memory_context(entries[i]) for i in members):
                        memory_rows.append((source_text, restored, context))
            if self.memory and memory_rows:
                self.memory.put_many(memory_rows, source_language, target_language)
            if progress:
                progress(done, total)

        if progress and not self.cancelled:
            progress(done, total)
        return translated_count, cache_hits
