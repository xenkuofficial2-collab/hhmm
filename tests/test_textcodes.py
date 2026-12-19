from kotobridge.textcodes import codes_in, compare_codes, plain_text, to_html, tokenize

COLORS = {"muted": "#888", "ctrl_bg": "#eee", "ctrl_fg": "#333"}


def test_malie_control_codes_group_into_chips():
    kinds = [(s.kind, s.text) for s in tokenize("(\\a\\1杏理\nあんり\\0の奴)\\a\\6...")]
    assert ("ctrl", "\\a\\1") in kinds and ("ctrl", "\\0") in kinds and ("ctrl", "\\a\\6") in kinds
    assert plain_text("(\\a\\1杏理)\\a\\6") == "(杏理)"


def test_placeholders_and_markup_are_codes():
    assert codes_in("[NAME]さん {count} <b>x</b> \\C[2]") == ["[NAME]", "{count}", "<b>", "</b>", "\\C[2]"]


def test_compare_reports_missing_and_extra():
    assert compare_codes("a\\a\\6 b\\0", "a\\0 [NAME]") == (["\\a\\6"], ["[NAME]"])
    assert compare_codes("x\\a\\6", "y\\a\\6") == ([], [])


def test_html_never_leaks_raw_codes_and_escapes_text():
    html = to_html("<tag> & \\a\\6\nline", COLORS)
    assert "\\a" not in html and "&amp;" in html and "<br/>" in html
    assert "empty line" in to_html("[EMPTY]", COLORS)
