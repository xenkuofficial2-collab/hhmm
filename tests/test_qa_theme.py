from kotobridge.models import TranslationEntry
from kotobridge import qa, theme


def E(source, target="", i=[0]):
    i[0] += 1
    return TranslationEntry(entry_id=f"e{i[0]}", source=source, target=target, file="a")


def codes(issues):
    return {(i.row, i.code) for i in issues}


def test_token_mismatch_is_an_error():
    issues = qa.check_entries([E("今日は\\C[2]魔王\\C[0]だ", "Today is the Demon Lord")])
    assert (0, "tokens") in codes(issues) and issues[0].severity == "error"


def test_matching_tokens_pass():
    assert not qa.check_entries([E("こんにちは%s", "Hello %s")])


def test_leftover_cjk_and_cjk_target_allowed():
    assert (0, "leftover") in codes(qa.check_entries([E("魔王", "Demon 魔王")]))
    assert not qa.check_entries([E("hello", "こんにちは")], target_language="JA")


def test_glossary_and_length():
    entries = [E("魔王が来る", "The monster comes"), E("おはよう", "x" * 50)]
    got = codes(qa.check_entries(entries, {"魔王": "Demon Lord"}, max_line_chars=40))
    assert (0, "glossary") in got and (1, "length") in got


def test_length_ignores_tags_and_checks_each_line():
    ok = E("a", "short\n" + "y" * 30 + "\\C[2]")
    assert not [i for i in qa.check_entries([ok], max_line_chars=32) if i.code == "length"]


def test_unbalanced_brackets_only_when_source_balanced():
    assert (0, "brackets") in codes(qa.check_entries([E("「はい」", "“Yes")]))


def test_untranslated_lines_are_skipped():
    assert qa.check_entries([E("魔王", "")]) == []


def test_inconsistent_and_unify():
    entries = [E("魔王", "Demon Lord"), E("魔王", "Demon Lord"), E("魔王", "Maou")]
    assert (2, "inconsistent") in codes(qa.check_entries(entries))
    best = qa.most_common_target(entries, "魔王")
    assert best == "Demon Lord"
    assert qa.unify_translation(entries, "魔王", best) == 1
    assert entries[2].target == "Demon Lord" and entries[2].status == "edited"
    assert not [i for i in qa.check_entries(entries) if i.code == "inconsistent"]


def test_issues_sorted_errors_first():
    entries = [E("a b", "a  b"), E("\\n[1]x", "x")]
    assert qa.check_entries(entries)[0].severity == "error"


def test_theme_inverts_backgrounds_and_keeps_accents_vivid():
    assert int(theme.invert_hex("#ffffff")[1:3], 16) < 0x30
    assert int(theme.invert_hex("#252630")[1:3], 16) > 0xB0
    accent = theme.invert_hex("#5b58d6")
    assert int(accent[5:7], 16) > 0xB0  # blue channel stays bright
    dark = theme.build_stylesheet("QWidget { background: #ffffff; }", True)
    assert "#ffffff" not in dark.split("QToolTip")[0]
    assert theme.build_stylesheet("QWidget { color: #111111; }", False).startswith("QWidget")
