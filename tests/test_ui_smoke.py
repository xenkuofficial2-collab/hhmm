import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_window_builds_in_both_themes_with_brand_assets(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    from kotobridge import branding, ui

    monkeypatch.setattr(ui, "APP_DIR", tmp_path / ".kotobridge")
    monkeypatch.setattr(ui, "PROJECT_DIR", tmp_path / "Projects")
    window = ui.MainWindow()
    for mode in ("light", "dark", "system"):
        window._ui_settings["theme"] = mode
        window._apply_theme()
        assert window.styleSheet()
        assert all(not button.icon().isNull() for button in window._theme_buttons)
    assert window.no_projects_label.isVisibleTo(window.projects_page)  # empty state shown with no projects
    assert not branding.logo_pixmap(34).isNull() and not branding.app_icon().isNull()
    assert not window.recent_panel.isVisibleTo(window.projects_page)


def test_settings_dialog_builds_and_switches_provider(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    from kotobridge import ui
    from kotobridge.settings_dialog import SettingsDialog

    monkeypatch.setattr(ui, "APP_DIR", tmp_path / ".kotobridge")
    monkeypatch.setattr(ui, "PROJECT_DIR", tmp_path / "Projects")
    window = ui.MainWindow()
    dialog = SettingsDialog(window, ui.run_in_background, tmp_path / ".kotobridge")
    assert dialog.nav.count() == 4 and dialog.stack.count() == 4
    dialog._selected = "argos"
    dialog._make_default()
    assert window.provider.currentData() == "argos"
    assert window._ui_settings["default_provider"] == "argos"
    dialog._set_theme("dark")
    assert window._dark
