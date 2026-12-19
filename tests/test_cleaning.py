import pytest

from kotobridge.cleaning import (
    comparable_source, has_ruby, looks_chinese, skip_reason, strip_ruby, visible_text,
)
from kotobridge.models import TranslationEntry
from kotobridge.placeholders import protect_placeholders, validate_protected_tokens
from kotobridge.providers import QuotaExceededError
from kotobridge.translation import TranslationService, analyze_entries, billable_length

RUBY = "（\\a\\1杏理\nあんり\\0の奴が誘ってくれれば）\\a\\6"


def test_ruby_is_collapsed_to_its_base_word():
    assert has_ruby(RUBY)
    assert strip_ruby(RUBY) == "（杏理の奴が誘ってくれれば）\\a\\6"


def test_a_translation_without_ruby_codes_is_valid_but_dropping_other_codes_is_not():
    validate_protected_tokens(RUBY, "(That Anri, if only she'd invite me)\\a\\6")
    assert comparable_source(RUBY, "no codes") == strip_ruby(RUBY)
    with pytest.raises(ValueError):
        validate_protected_tokens(RUBY, "(That Anri, if only she'd invite me)")


@pytest.mark.parametrize("text,reason", [
    ("[EMPTY]", "no_text"),
    ("\\a\\6", "no_text"),
    ("……", "symbols"),
    ("♪", "symbols"),
    ("r01_e3sentaku2", "identifier"),
    ("v_tok0784", "identifier"),
    ("Just English words", "not_source_language"),
    ("硬汉风格，不错不错。男人嘛，还是调皮捣蛋点好啊", "already_chinese"),
])
def test_skip_reasons(text, reason):
    assert skip_reason(text, "JA") == reason


@pytest.mark.parametrize("text", [
    "イチマカセの誤解を解く", "杏理", "やあ！", "第二話予告", "戦闘と銭湯と大人な誘惑", RUBY,
    "ええと、今日は何の話をしようか。",
])
def test_real_japanese_is_never_skipped(text):
    assert skip_reason(text, "JA") is None


def test_chinese_detector_requires_real_evidence():
    assert looks_chinese("这个时候我们没有办法说什么了")
    assert not looks_chinese("戦闘と銭湯と大人な誘惑")
    assert not looks_chinese("電光石火")  # short kanji-only Japanese


def test_digit_control_codes_are_protected_as_one_code():
    masked = protect_placeholders("あ\\a\\6\nい\\0")
    assert list(masked.tokens.values()) == ["\\a\\6", "\\0"]


def test_xml_masking_hides_codes_costs_nothing_and_survives_escaping():
    masked = protect_placeholders("A & B <b>\\a\\6[EMPTY]", xml=True)
    assert masked.text == 'A &amp; B <x i="0"/><x i="1"/><x i="2"/>'
    assert masked.restore('Tom &amp; Jerry <x i="1"/> <x i="0"/><x i="2"/>') == "Tom & Jerry \\a\\6 <b>[EMPTY]"


def test_xml_restore_rejects_a_lost_or_duplicated_code():
    masked = protect_placeholders("あ\\a\\6い\\0", xml=True)
    with pytest.raises(ValueError):
        masked.restore('A <x i="0"/> B')
    with pytest.raises(ValueError):
        masked.restore('A <x i="0"/><x i="0"/> B <x i="1"/>')


def test_billable_length_ignores_codes_and_furigana():
    assert billable_length(RUBY) == len("（杏理の奴が誘ってくれれば）")
    assert billable_length(RUBY, drop_ruby=False) > billable_length(RUBY)


def entries_for(*sources):
    return [TranslationEntry.build(text, "a.dat", [i], "") for i, text in enumerate(sources)]


class XmlTranslator:
    max_batch_size = 50
    uses_xml_tags = True

    def __init__(self):
        self.sent = []

    def translate(self, texts, source, target):
        self.sent.extend(texts)
        return [text.replace("杏理", "Anri").replace("硬", "") for text in texts]


def test_service_sends_xml_codes_drops_ruby_and_keeps_useless_lines():
    translator = XmlTranslator()
    entries = entries_for(RUBY, "r01_e3sentaku2", "[EMPTY]", "硬汉风格，不错不错。男人嘛，还是调皮捣蛋点好啊")
    service = TranslationService(translator)
    translated, _ = service.translate_entries(entries, "JA", "EN-US")

    assert translator.sent == ['（杏理の奴が誘ってくれれば）<x i="0"/>']
    assert translated == 1
    assert entries[0].target == "（AnriのAnriが誘ってくれれば）\\a\\6".replace("AnriのAnri", "Anriの奴")
    assert [e.status for e in entries[1:]] == ["kept", "kept", "kept"]
    assert [e.target for e in entries[1:]] == [e.source for e in entries[1:]]
    assert service.kept_reasons == {"identifier": 1, "no_text": 1, "already_chinese": 1}


def test_smart_cleanup_can_be_switched_off():
    translator = XmlTranslator()
    entries = entries_for("r01_e3sentaku2")
    TranslationService(translator, smart_cleanup=False).translate_entries(entries, "JA", "EN-US")
    assert translator.sent == ["r01_e3sentaku2"]


def test_analyze_reports_the_saving():
    entries = entries_for(RUBY, RUBY, "v_tok0784", "……")
    info = analyze_entries(entries, "JA")
    assert info["to_send"] == 2 and info["unique"] == 1
    assert info["billed_characters"] == len("（杏理の奴が誘ってくれれば）")
    assert info["skipped"] == {"identifier": 1, "symbols": 1}
    assert info["naive_characters"] > info["billed_characters"]
