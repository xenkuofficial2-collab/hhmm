"""Full settings window: section sidebar + provider list with a key/test panel.

Layout mirrors RuneTranslate's Settings: a left navigation column (Providers,
Translation, Appearance, App) and, on the Providers page, a grouped provider list
beside a detail card with status pill, API key field, Save / Test and
"Set as default". Everything applies immediately; there is no Save/Cancel footer.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from kotobridge.providers import ArgosTranslator, DeepLTranslator

KEYRING_SERVICE = "KotoBridge"
KEYRING_USER = "deepl"

SOURCE_LANGUAGES = (("Japanese", "JA"), ("Chinese", "ZH"), ("Korean", "KO"), ("English", "EN"), ("Auto detect", "auto"))
TARGET_LANGUAGES = (
    ("English", "EN-US"), ("Japanese", "JA"), ("Chinese", "ZH"), ("Korean", "KO"),
    ("Spanish", "ES"), ("French", "FR"), ("German", "DE"),
)

PROVIDERS = (
    {
        "id": "deepl", "name": "DeepL", "group": "CLOUD · API KEY", "title": "DeepL (API key)",
        "blurb": "Online · best quality. Your key is kept in the system credential store, never in the project file. "
                 "Keys without the :fx suffix are checked against DeepL's free Developer allowance before each batch.",
    },
    {
        "id": "argos", "name": "Argos Translate", "group": "OFFLINE · NO KEY", "title": "Argos Translate (offline)",
        "blurb": "Free · runs entirely on this PC, so nothing is sent anywhere. Quality is lower than DeepL and each "
                 "language pair has to be installed in Argos first.",
    },
)

DOT_COLORS = {"ok": "#42c59b", "off": "#c4c6d2", "warn": "#f0b429"}


def _restyle(widget: QWidget, state: str) -> None:
    widget.setProperty("state", state)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _keyring_key() -> str:
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER) or ""
    except Exception:
        return ""


def _page(heading: str, note: str) -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    page.setObjectName("settingsPage")
    page.setAutoFillBackground(False)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    title = QLabel(heading)
    title.setObjectName("dialogHeading")
    layout.addWidget(title)
    sub = QLabel(note)
    sub.setObjectName("dialogNote")
    sub.setWordWrap(True)
    layout.addWidget(sub)
    layout.addSpacing(6)
    return page, layout


def _card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("settingsCard")
    inner = QVBoxLayout(frame)
    inner.setContentsMargins(20, 18, 20, 20)
    inner.setSpacing(10)
    if title:
        label = QLabel(title)
        label.setObjectName("cardTitle")
        inner.addWidget(label)
    return frame, inner


class SettingsDialog(QDialog):
    SECTIONS = ("Providers", "Translation", "Appearance", "App")

    def __init__(self, window, run_in_background, app_dir: Path):
        super().__init__(window)
        self.window_ref = window
        self._run = run_in_background
        self._app_dir = app_dir
        self._selected = str(window.provider.currentData() or "deepl")
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Settings")
        self.resize(1040, 680)
        self.setMinimumSize(860, 560)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        side = QFrame()
        side.setObjectName("settingsSide")
        side.setFixedWidth(230)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(14, 22, 14, 14)
        side_layout.setSpacing(6)
        caption = QLabel("SETTINGS")
        caption.setObjectName("settingsCaption")
        side_layout.addWidget(caption)
        self.nav = QListWidget()
        self.nav.setObjectName("settingsNav")
        self.nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for name in self.SECTIONS:
            self.nav.addItem(name)
        side_layout.addWidget(self.nav, 1)
        root.addWidget(side)

        body = QVBoxLayout()
        body.setContentsMargins(40, 30, 40, 22)
        body.setSpacing(14)
        self.stack = QStackedWidget()
        self.stack.setObjectName("settingsStack")
        self.stack.setAutoFillBackground(False)
        self.stack.addWidget(self._build_providers_page())
        self.stack.addWidget(self._build_translation_page())
        self.stack.addWidget(self._build_appearance_page())
        self.stack.addWidget(self._build_app_page())
        body.addWidget(self.stack, 1)
        footer = QHBoxLayout()
        footer.addStretch()
        close = QPushButton("Done")
        close.setObjectName("primaryButton")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        body.addLayout(footer)
        root.addLayout(body, 1)

        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        self._refresh_providers()

    # ---- providers --------------------------------------------------------
    def _build_providers_page(self) -> QWidget:
        page, layout = _page(
            "Translation providers",
            "API keys, a test button per provider, and which one KotoBridge uses by default. Keys stay on this PC.",
        )
        row = QHBoxLayout()
        row.setSpacing(18)

        list_card, list_layout = _card()
        list_card.setFixedWidth(280)
        self.provider_list = QListWidget()
        self.provider_list.setObjectName("providerList")
        self.provider_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.provider_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.provider_list.currentItemChanged.connect(self._provider_picked)
        list_layout.addWidget(self.provider_list)
        row.addWidget(list_card)

        detail_col = QVBoxLayout()
        detail_col.setSpacing(0)
        top = QHBoxLayout()
        top.addStretch()
        self.default_button = QPushButton("☆  Set as default")
        self.default_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.default_button.clicked.connect(self._make_default)
        top.addWidget(self.default_button)
        detail_col.addLayout(top)
        detail_col.addSpacing(10)

        detail, inner = _card()
        inner.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        self.detail_title = QLabel()
        self.detail_title.setObjectName("detailTitle")
        self.detail_pill = QLabel()
        self.detail_pill.setObjectName("statusPill")
        title_row.addWidget(self.detail_title)
        title_row.addWidget(self.detail_pill)
        title_row.addStretch()
        inner.addLayout(title_row)
        self.detail_blurb = QLabel()
        self.detail_blurb.setObjectName("dialogNote")
        self.detail_blurb.setWordWrap(True)
        inner.addWidget(self.detail_blurb)

        self.key_box = QWidget()
        self.key_box.setObjectName("transparentBox")
        key_layout = QVBoxLayout(self.key_box)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(8)
        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Paste your DeepL API key")
        self.key_edit.setText(self.window_ref.api_key.text())
        self.key_edit.textChanged.connect(self._key_edited)
        self.key_edit.returnPressed.connect(self._save_key)
        self.show_key = QPushButton("Show")
        self.show_key.setCheckable(True)
        self.show_key.setObjectName("secondaryButton")
        self.show_key.toggled.connect(self._toggle_key_visible)
        self.save_key = QPushButton("Save")
        self.save_key.setObjectName("primaryButton")
        self.save_key.clicked.connect(self._save_key)
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.show_key)
        key_row.addWidget(self.save_key)
        key_layout.addLayout(key_row)
        hint = QLabel('Get a free key at deepl.com/pro-api — 500,000 characters/month. Free keys end in ":fx".')
        hint.setObjectName("dialogNote")
        hint.setWordWrap(True)
        key_layout.addWidget(hint)
        inner.addWidget(self.key_box)

        test_row = QHBoxLayout()
        test_row.setSpacing(10)
        self.test_button = QPushButton("Test connection")
        self.test_button.setObjectName("secondaryButton")
        self.test_button.clicked.connect(self._test_provider)
        self.test_result = QLabel("")
        self.test_result.setObjectName("testResult")
        self.test_result.setWordWrap(True)
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.test_result, 1)
        inner.addLayout(test_row)
        inner.addStretch()
        detail_col.addWidget(detail, 1)
        row.addLayout(detail_col, 1)
        layout.addLayout(row, 1)
        return page

    def _deepl_state(self) -> tuple[str, str]:
        typed = self.key_edit.text().strip()
        stored = _keyring_key().strip()
        env = os.environ.get("DEEPL_AUTH_KEY", "").strip()
        if typed and typed == stored:
            return "ok", "Key saved"
        if typed and typed == env:
            return "ok", "Using DEEPL_AUTH_KEY"
        if typed:
            return "warn", "Not saved yet"
        return "off", "No key"

    def _argos_state(self) -> tuple[str, str]:
        if importlib.util.find_spec("argostranslate") is not None:
            return "ok", "Installed"
        return "warn", "Not installed"

    def _state(self, provider_id: str) -> tuple[str, str]:
        return self._deepl_state() if provider_id == "deepl" else self._argos_state()

    def _refresh_providers(self) -> None:
        default_id = str(self.window_ref.provider.currentData() or "deepl")
        self.provider_list.blockSignals(True)
        self.provider_list.clear()
        select_row = 0
        group = None
        for provider in PROVIDERS:
            if provider["group"] != group:
                group = provider["group"]
                header = QListWidgetItem()
                header.setFlags(Qt.ItemFlag.NoItemFlags)
                header_label = QLabel(group)
                header_label.setObjectName("settingsCaption")
                header_label.setContentsMargins(8, 10, 0, 2)
                header.setSizeHint(header_label.sizeHint())
                self.provider_list.addItem(header)
                self.provider_list.setItemWidget(header, header_label)
            state, text = self._state(provider["id"])
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, provider["id"])
            item.setSizeHint(item.sizeHint().expandedTo(self._row_size()))
            self.provider_list.addItem(item)
            self.provider_list.setItemWidget(item, self._row_widget(provider, state, text, provider["id"] == default_id))
            if provider["id"] == self._selected:
                select_row = self.provider_list.count() - 1
        self.provider_list.setCurrentRow(select_row)
        self.provider_list.blockSignals(False)
        self._show_detail()

    @staticmethod
    def _row_size():
        return QSize(100, 58)

    @staticmethod
    def _row_widget(provider: dict, state: str, text: str, is_default: bool) -> QWidget:
        box = QWidget()
        box.setObjectName("transparentBox")
        box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QHBoxLayout(box)
        layout.setContentsMargins(10, 6, 12, 6)
        layout.setSpacing(10)
        badge = QLabel(provider["name"][0])
        badge.setObjectName("providerBadge")
        badge.setFixedSize(34, 34)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(badge)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        name = QLabel(provider["name"] + ("  ★" if is_default else ""))
        name.setObjectName("sectionTitle")
        status = QLabel(text)
        status.setObjectName("muted")
        texts.addWidget(name)
        texts.addWidget(status)
        layout.addLayout(texts, 1)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {DOT_COLORS[state]}; font-size: 9pt; background: transparent;")
        layout.addWidget(dot)
        return box

    def _provider_picked(self, current, _previous) -> None:
        if current is None:
            return
        provider_id = current.data(Qt.ItemDataRole.UserRole)
        if provider_id:
            self._selected = str(provider_id)
            self.test_result.setText("")
            self._show_detail()

    def _show_detail(self) -> None:
        provider = next(item for item in PROVIDERS if item["id"] == self._selected)
        state, text = self._state(provider["id"])
        self.detail_title.setText(provider["title"])
        self.detail_pill.setText(text)
        _restyle(self.detail_pill, state)
        self.detail_blurb.setText(provider["blurb"])
        self.key_box.setVisible(provider["id"] == "deepl")
        is_default = str(self.window_ref.provider.currentData()) == provider["id"]
        self.default_button.setText("✓  Default provider" if is_default else "☆  Set as default")
        self.default_button.setEnabled(not is_default)

    def _key_edited(self, _text: str) -> None:
        if self._selected == "deepl":
            state, text = self._deepl_state()
            self.detail_pill.setText(text)
            _restyle(self.detail_pill, state)

    def _toggle_key_visible(self, shown: bool) -> None:
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        self.show_key.setText("Hide" if shown else "Show")

    def _save_key(self) -> None:
        key = self.key_edit.text().strip()
        window = self.window_ref
        window.api_key.setText(key)
        try:
            import keyring
            if key:
                keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key)
                window.status.setText("DeepL key saved in your system credential store")
            else:
                try:
                    keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
                except Exception:
                    pass
                window.status.setText("DeepL key removed")
        except Exception as exc:
            QMessageBox.warning(
                self, "Secure storage unavailable",
                f"Could not save the key securely. You can still use it for this session or set DEEPL_AUTH_KEY.\n\n{exc}",
            )
        self._refresh_providers()

    def _make_default(self) -> None:
        window = self.window_ref
        window._set_combo_data(window.provider, self._selected)
        window._ui_settings["default_provider"] = self._selected
        window._save_ui_settings()
        self._refresh_providers()

    def _test_provider(self) -> None:
        sample = ["こんにちは、元気ですか？"]
        self.test_button.setEnabled(False)
        self.test_result.setText("Testing…")
        _restyle(self.test_result, "off")
        try:
            if self._selected == "deepl":
                key = self.key_edit.text().strip() or os.environ.get("DEEPL_AUTH_KEY", "")
                translator = DeepLTranslator(key)
                # Reading usage is free and proves the key works without spending characters.
                used, limit = self._run(translator.usage)
                left = max(0, limit - used)
                if left <= 0:
                    self.test_result.setText(
                        f"Key is valid, but its allowance is used up: {used:,} of {limit:,} characters. "
                        "Translating will fail until DeepL resets it. The key may be shared with other apps."
                    )
                    _restyle(self.test_result, "warn")
                else:
                    self.test_result.setText(
                        f"Key works — {used:,} of {limit:,} characters used, {left:,} left this period."
                    )
                    _restyle(self.test_result, "ok")
            else:
                translator = ArgosTranslator()
                target = str(self.window_ref.target_language.currentData() or "EN-US")
                if target.upper().startswith("JA"):
                    target = "EN-US"
                output = self._run(translator.translate, sample, "JA", target)
                self.test_result.setText(f"Works — “{sample[0]}” → “{output[0]}”")
                _restyle(self.test_result, "ok")
        except BaseException as exc:  # shown to the user, never raised out of the dialog
            self.test_result.setText(str(exc) or exc.__class__.__name__)
            _restyle(self.test_result, "warn")
        finally:
            self.test_button.setEnabled(True)

    # ---- translation ------------------------------------------------------
    def _build_translation_page(self) -> QWidget:
        window = self.window_ref
        page, layout = _page("Translation", "Languages a project translates between, and how long a translated line may get.")

        lang_card, lang_layout = _card("Languages")
        lang_row = QHBoxLayout()
        lang_row.setSpacing(12)
        for label_text, options, source_combo, attr in (
            ("FROM", SOURCE_LANGUAGES, window.source_language, "_from_combo"),
            ("TO", TARGET_LANGUAGES, window.target_language, "_to_combo"),
        ):
            column = QVBoxLayout()
            column.setSpacing(4)
            label = QLabel(label_text)
            label.setObjectName("dialogLabel")
            combo = QComboBox()
            for text, code in options:
                combo.addItem(text, code)
            window._set_combo_data(combo, source_combo.currentData())
            combo.currentIndexChanged.connect(
                lambda _i, c=combo, target=source_combo: window._set_combo_data(target, c.currentData())
            )
            setattr(self, attr, combo)
            column.addWidget(label)
            column.addWidget(combo)
            lang_row.addLayout(column, 1)
            if attr == "_from_combo":
                arrow = QLabel("→")
                arrow.setObjectName("arrowLabel")
                lang_row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignBottom)
        lang_layout.addLayout(lang_row)
        layout.addWidget(lang_card)

        qa_card, qa_layout = _card("Line length")
        qa_note = QLabel("Quality check warns when a translated line is longer than this many characters (game tags are ignored).")
        qa_note.setObjectName("dialogNote")
        qa_note.setWordWrap(True)
        qa_layout.addWidget(qa_note)
        spin_row = QHBoxLayout()
        spin = QSpinBox()
        spin.setRange(0, 400)
        spin.setSpecialValueText("Off")
        spin.setValue(int(window._ui_settings.get("max_line_chars", 0)))
        spin.setFixedWidth(110)

        def store_limit(value: int) -> None:
            window._ui_settings["max_line_chars"] = value
            window._save_ui_settings()

        spin.valueChanged.connect(store_limit)
        spin_row.addWidget(QLabel("Max characters per line"))
        spin_row.addWidget(spin)
        spin_row.addStretch()
        qa_layout.addLayout(spin_row)
        layout.addWidget(qa_card)
        layout.addStretch()
        return page

    # ---- appearance -------------------------------------------------------
    def _build_appearance_page(self) -> QWidget:
        window = self.window_ref
        page, layout = _page("Appearance", "Pick a look for the whole app. You can also press Ctrl+Shift+D anywhere to cycle themes.")
        card, inner = _card("Theme")
        row = QHBoxLayout()
        row.setSpacing(10)
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        current = window._ui_settings.get("theme", "system")
        for mode, label in (("system", "System"), ("light", "Light"), ("dark", "Dark")):
            button = QPushButton(label)
            button.setObjectName("themeChoice")
            button.setCheckable(True)
            button.setChecked(mode == current)
            button.setMinimumHeight(44)
            button.clicked.connect(lambda _checked=False, m=mode: self._set_theme(m))
            self._theme_group.addButton(button)
            row.addWidget(button, 1)
        inner.addLayout(row)
        layout.addWidget(card)
        layout.addStretch()
        return page

    def _set_theme(self, mode: str) -> None:
        window = self.window_ref
        window._ui_settings["theme"] = mode
        window._save_ui_settings()
        window._apply_theme()

    # ---- app --------------------------------------------------------------
    def _build_app_page(self) -> QWidget:
        window = self.window_ref
        page, layout = _page("App", "Imports, local data and version information.")

        data_card, data_layout = _card("Local data")
        path_label = QLabel(str(self._app_dir))
        path_label.setObjectName("dialogNote")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        data_layout.addWidget(path_label)
        open_folder = QPushButton("Open data folder")
        open_folder.setObjectName("secondaryButton")
        open_folder.clicked.connect(lambda: (
            self._app_dir.mkdir(parents=True, exist_ok=True),
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._app_dir))),
        ))
        data_layout.addWidget(open_folder, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(data_card)

        tools_card, tools_layout = _card("Tools")
        import_button = QPushButton("Import CSV/JSON strings…")
        import_button.setObjectName("secondaryButton")
        import_button.clicked.connect(lambda: (self.accept(), window.import_strings_file()))
        about_button = QPushButton("About KotoBridge")
        about_button.setObjectName("secondaryButton")
        about_button.clicked.connect(window.show_about)
        tools_row = QHBoxLayout()
        tools_row.setSpacing(8)
        tools_row.addWidget(import_button)
        tools_row.addWidget(about_button)
        tools_row.addStretch()
        tools_layout.addLayout(tools_row)
        layout.addWidget(tools_card)
        layout.addStretch()
        return page
