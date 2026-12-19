import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from kotobridge.editor_widgets import DetailPane, EntryTableModel, speaker_of, status_of
from kotobridge.models import TranslationEntry


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _entries():
    return [
        TranslationEntry.build("はい\\a\\6", "data/a.dat", [0], "Malie dialogue · Speaker: 嘉人"),
        TranslationEntry.build("いいえ", "data/a.dat", [1], "Malie dialogue", target="No"),
        TranslationEntry.build("やあ", "data/b.dat", [2], "Malie dialogue"),
    ]


def test_model_filters_by_status_file_and_query(app):
    model = EntryTableModel()
    model.set_entries(_entries())
    assert model.rowCount() == 3
    model.apply_filter("", "pending", None)
    assert [model.global_index(r) for r in range(model.rowCount())] == [0, 2]
    model.apply_filter("", "all", ("file", "data/b.dat"))
    assert model.rowCount() == 1
    model.apply_filter("嘉人", "all", ("folder", "data"))
    assert model.rowCount() == 1 and model.view_row(0) == 0 and model.view_row(2) is None


def test_status_and_speaker_helpers():
    entries = _entries()
    assert [status_of(e) for e in entries] == ["pending", "translated", "pending"]
    assert speaker_of(entries[0]) == "嘉人" and speaker_of(entries[1]) == ""


def test_detail_pane_edits_report_text_and_flag_missing_codes(app):
    pane = DetailPane(lambda: False)
    got: list[str] = []
    pane.text_edited.connect(got.append)
    entry = _entries()[0]
    pane.load(entry, 0, 0, 3, entry.file)
    assert got == []  # loading must not look like an edit
    pane.editor.setPlainText("Yes")
    assert got == ["Yes"]
    assert "differ" in pane.code_status.text()
    pane._insert_missing()
    assert pane.translation().endswith("\\a\\6")
    assert "preserved" in pane.code_status.text()
