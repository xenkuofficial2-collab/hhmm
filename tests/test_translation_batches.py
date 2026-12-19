import pytest

from kotobridge.memory import TranslationMemory
from kotobridge.models import TranslationEntry
from kotobridge.providers import QuotaExceededError
from kotobridge.translation import TranslationService, estimate_characters, needs_translation


def entries_for(*sources):
    return [TranslationEntry.build(text, "script.ks", [i], "Dialogue") for i, text in enumerate(sources)]


def test_translation_service_honors_provider_batch_size():
    class BatchTranslator:
        max_batch_size = 2

        def __init__(self):
            self.calls = []

        def translate_with_context(self, texts, contexts, source, target, glossary=None, style_notes=""):
            self.calls.append(list(texts))
            return [f"EN:{text}" for text in texts]

    translator = BatchTranslator()
    entries = entries_for(*[f"日本語{i}" for i in range(5)])
    translated, cache_hits = TranslationService(translator).translate_entries(entries, "JA", "EN-US")

    assert (translated, cache_hits) == (5, 0)
    assert [len(batch) for batch in translator.calls] == [2, 2, 1]
    assert [entry.target for entry in entries] == [f"EN:日本語{i}" for i in range(5)]


def test_one_mangled_line_no_longer_aborts_the_whole_run():
    class Translator:
        max_batch_size = 3

        def translate(self, texts, source_language, target_language):
            # Drops the protected token of the first line only.
            return ["Hello [player]", texts[1].replace("さようなら", "Goodbye"), "Fine"]

    entries = entries_for("こんにちは [player]", "さようなら", "元気")
    service = TranslationService(Translator())
    translated, _ = service.translate_entries(entries, "JA", "EN-US")

    assert translated == 2
    assert service.failed_count == 1
    assert entries[0].target == "" and entries[0].status == "failed"
    assert [entry.target for entry in entries[1:]] == ["Goodbye", "Fine"]


def test_repeated_and_punctuation_only_lines_are_not_sent():
    sent = []

    class Translator:
        max_batch_size = 50

        def translate(self, texts, source_language, target_language):
            sent.extend(texts)
            return [f"EN:{text}" for text in texts]

    entries = entries_for("はい", "……", "はい", "♪", "いいえ", "はい")
    service = TranslationService(Translator())
    translated, _ = service.translate_entries(entries, "JA", "EN-US")

    assert sent == ["はい", "いいえ"]
    assert translated == 4  # three "はい" share one request, plus "いいえ"
    assert service.duplicate_count == 2
    assert service.skipped_count == 2
    assert entries[1].target == "……" and entries[3].target == "♪"
    assert [entries[i].target for i in (0, 2, 5)] == ["EN:はい"] * 3


def test_memory_is_reused_between_runs(tmp_path):
    memory = TranslationMemory(tmp_path / "tm.sqlite3")

    class Translator:
        max_batch_size = 50
        calls = 0

        def translate(self, texts, s, t):
            Translator.calls += 1
            return [f"EN:{x}" for x in texts]

    first = entries_for("おはよう", "こんばんは")
    TranslationService(Translator(), memory).translate_entries(first, "JA", "EN-US")
    second = entries_for("おはよう", "こんばんは")
    translated, cache_hits = TranslationService(Translator(), memory).translate_entries(second, "JA", "EN-US")
    memory.close()

    assert (translated, cache_hits) == (0, 2)
    assert Translator.calls == 1
    assert [entry.target for entry in second] == ["EN:おはよう", "EN:こんばんは"]


def test_quota_error_keeps_work_done_so_far_and_propagates():
    class Translator:
        max_batch_size = 1

        def __init__(self):
            self.n = 0

        def translate(self, texts, s, t):
            self.n += 1
            if self.n == 3:
                raise QuotaExceededError("allowance reached")
            return [f"EN:{x}" for x in texts]

    entries = entries_for("あ", "い", "う", "え")
    with pytest.raises(QuotaExceededError):
        TranslationService(Translator()).translate_entries(entries, "JA", "EN-US")
    assert [entry.target for entry in entries] == ["EN:あ", "EN:い", "", ""]


def test_stop_button_ends_the_run_between_batches():
    class Translator:
        max_batch_size = 1

        def translate(self, texts, s, t):
            return [f"EN:{x}" for x in texts]

    entries = entries_for("あ", "い", "う", "え")
    batches = {"n": 0}

    def should_cancel():
        batches["n"] += 1
        return batches["n"] > 2

    service = TranslationService(Translator())
    translated, _ = service.translate_entries(entries, "JA", "EN-US", should_cancel=should_cancel)
    assert translated == 2 and service.cancelled
    assert [entry.target for entry in entries] == ["EN:あ", "EN:い", "", ""]


def test_character_cap_stops_before_going_over():
    class Translator:
        max_batch_size = 50

        def translate(self, texts, s, t):
            return [f"EN:{x}" for x in texts]

    entries = entries_for("ああああ", "いいいい", "うううう")
    service = TranslationService(Translator())
    translated, _ = service.translate_entries(entries, "JA", "EN-US", max_characters=8)
    assert translated == 2
    assert entries[2].target == ""
    assert service.stop_reason


def test_estimate_counts_only_what_would_be_billed():
    entries = entries_for("はい", "はい", "……", "いいえ")
    assert estimate_characters(entries) == len("はい") + len("いいえ")
    assert needs_translation("はい") and not needs_translation("……")
