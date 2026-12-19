from __future__ import annotations

from kotobridge.memory import TranslationMemory
from kotobridge.models import TranslationEntry
from kotobridge.placeholders import protect_placeholders
from kotobridge.providers import Translator


class TranslationService:
    def __init__(
        self,
        translator: Translator,
        memory: TranslationMemory | None = None,
        glossary: dict[str, str] | None = None,
        style_notes: str = "",
    ):
        self.translator = translator
        self.memory = memory
        self.glossary = dict(glossary or {})
        self.style_notes = style_notes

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

    def translate_entries(
        self,
        entries: list[TranslationEntry],
        source_language: str,
        target_language: str,
        progress=None,
    ) -> tuple[int, int]:
        pending: list[tuple[int, TranslationEntry]] = []
        cache_hits = 0
        for index, entry in enumerate(entries):
            if entry.target.strip() or not entry.source.strip():
                continue
            memory_context = entry.context + "\n" + self.style_notes + "\n" + repr(sorted(self.glossary.items()))
            cached = self.memory.get(entry.source, source_language, target_language, memory_context) if self.memory else None
            if cached:
                entry.target = cached
                entry.status = "translated"
                cache_hits += 1
            else:
                pending.append((index, entry))

        translated_count = 0
        batch_size = max(1, min(32, int(getattr(self.translator, "max_batch_size", 12))))
        for start in range(0, len(pending), batch_size):
            batch_with_indices = pending[start:start + batch_size]
            batch = [item[1] for item in batch_with_indices]
            masked = [protect_placeholders(entry.source) for entry in batch]
            texts = [item.text for item in masked]
            contexts = [self._context_window(entries, index) for index, _entry in batch_with_indices]
            contextual = getattr(self.translator, "translate_with_context", None)
            if callable(contextual):
                results = contextual(
                    texts, contexts, source_language, target_language,
                    glossary=self.glossary, style_notes=self.style_notes,
                )
            else:
                results = self.translator.translate(texts, source_language, target_language)
            if len(results) != len(batch):
                raise RuntimeError("The translator returned a mismatched batch length.")
            restored = [mask.restore(result) for mask, result in zip(masked, results)]
            for entry, target in zip(batch, restored):
                entry.target = target
                entry.status = "translated" if entry.target.strip() else "untranslated"
                if self.memory and entry.target.strip():
                    memory_context = entry.context + "\n" + self.style_notes + "\n" + repr(sorted(self.glossary.items()))
                    self.memory.put(entry.source, entry.target, source_language, target_language, memory_context)
                translated_count += 1
                if progress:
                    progress(translated_count, len(pending))
        return translated_count, cache_hits
