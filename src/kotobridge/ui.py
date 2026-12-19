from __future__ import annotations

import json
import os
import sys
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QEventLoop, QObject, QRunnable, QSize, QThreadPool, Signal, Slot, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPushButton, QProgressBar, QTableWidget, QInputDialog,
    QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView, QAbstractItemView,
    QSplitter, QTreeWidget, QTreeWidgetItem, QButtonGroup, QMenu,
    QStackedWidget, QListWidget, QListWidgetItem, QTabWidget, QProgressDialog, QSpinBox, QStyledItemDelegate, QStyle,
    QTableView,
)

from kotobridge import branding, qa, theme
from kotobridge.editor_widgets import DetailPane, EntryDelegate, EntryTableModel, ROW_HEIGHT
from kotobridge.memory import TranslationMemory
from kotobridge.project import Project
from kotobridge.engines.native_engine import AmbiguousEngineError, ENGINE_DEFINITIONS
from kotobridge.engines import detect_engine
from kotobridge.engines.malie_probe import inspect_malie_game_folder
from kotobridge.engines import malie_keyfinder
from kotobridge.engines.archive_inspector import scan_folder as scan_archive_folder
from kotobridge.engines.archive_inspector import load_source_inventory
from kotobridge.garbro import inspect_archive as inspect_garbro_archive
from kotobridge.garbro import extract_selected as extract_garbro_entries
from kotobridge.patch_installer import apply_game_patch_zip as apply_installable_patch
from kotobridge.providers import ArgosTranslator, DeepLTranslator, QuotaExceededError
from kotobridge.cleaning import SKIP_REASONS, skip_reason
from kotobridge.engines.pe_text import ExeTextError, extract_exe_text, is_exe_entry, write_translated_exe
from kotobridge.translation import TranslationService, analyze_entries, estimate_characters

APP_DIR = Path.home() / ".kotobridge"
PROJECT_DIR = Path.home() / "Documents" / "KotoBridge Projects"


class WorkerSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    quota = Signal(str)
    progress = Signal(int, int)


class TranslationWorker(QRunnable):
    def __init__(self, service: TranslationService, entries, source: str, target: str,
                 max_characters: int | None = None):
        super().__init__()
        self.service = service
        self.entries = entries
        self.source = source
        self.target = target
        self.max_characters = max_characters
        self._cancelled = False
        self.signals = WorkerSignals()

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            if hasattr(self.service.translator, "cancel_check"):
                self.service.translator.cancel_check = lambda: self._cancelled
            result = self.service.translate_entries(
                self.entries, self.source, self.target,
                progress=lambda done, total: self.signals.progress.emit(done, total),
                should_cancel=lambda: self._cancelled,
                max_characters=self.max_characters,
            )
            self.signals.finished.emit(result)
        except QuotaExceededError as exc:
            self.signals.quota.emit(str(exc))
        except Exception as exc:
            self.signals.failed.emit(str(exc))


class _CallSignals(QObject):
    done = Signal(object, object)  # (result, exception)


class _CallWorker(QRunnable):
    def __init__(self, func, args, kwargs):
        super().__init__()
        self.func, self.args, self.kwargs = func, args, kwargs
        self.signals = _CallSignals()

    def run(self):
        try:
            result, error = self.func(*self.args, **self.kwargs), None
        except BaseException as exc:  # re-raised on the UI thread with its original type
            result, error = None, exc
        self.signals.done.emit(result, error)


class _CallWaiter(QObject):
    def __init__(self):
        super().__init__()
        self.loop = QEventLoop()
        self.finished = False
        self.result = None
        self.error = None

    @Slot(object, object)
    def finish(self, result, error):
        self.result, self.error, self.finished = result, error, True
        self.loop.quit()


_background_call_active = False


def run_in_background(func, *args, **kwargs):
    """Run ``func`` on a worker thread while keeping the window responsive.

    Behaves like a plain call (returns the result, or re-raises the original
    exception), so long scans no longer freeze the UI into "Not Responding".
    """
    global _background_call_active
    if _background_call_active:
        raise RuntimeError("Another scan is still running. Wait for it to finish.")
    _background_call_active = True
    waiter = _CallWaiter()
    worker = _CallWorker(func, args, kwargs)
    worker.signals.done.connect(waiter.finish)
    QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
    try:
        QThreadPool.globalInstance().start(worker)
        if not waiter.finished:
            waiter.loop.exec()
    finally:
        QApplication.restoreOverrideCursor()
        _background_call_active = False
    if waiter.error is not None:
        raise waiter.error
    return waiter.result


class ProjectItemDelegate(QStyledItemDelegate):
    """Draws a saved project as a bold name over a muted detail line."""

    title_color = QColor("#1f2030")
    detail_color = QColor("#7b8094")
    selected_color = QColor("#3a37a8")

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 66)

    def paint(self, painter, option, index):
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        name, _, detail = text.partition("\n")
        shell = type(option)(option)
        shell.text = ""
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, shell, painter, option.widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        rect = option.rect.adjusted(18, 11, -18, -11)
        painter.save()
        title_font = QFont(option.font)
        title_font.setPointSizeF(option.font.pointSizeF() + 0.7)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(self.selected_color if selected else self.title_color)
        painter.drawText(rect.adjusted(0, 0, 0, -22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                         painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, rect.width()))
        painter.setFont(option.font)
        painter.setPen(self.detail_color)
        painter.drawText(rect.adjusted(0, 22, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                         painter.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, rect.width()))
        painter.restore()


class ArchiveScanWorker(QRunnable):
    def __init__(self, root: Path):
        super().__init__()
        self.root = root
        self.signals = WorkerSignals()

    def run(self):
        try:
            self.signals.finished.emit(scan_archive_folder(self.root))
        except Exception as exc:
            self.signals.failed.emit(str(exc))


class GarbroInspectWorker(QRunnable):
    def __init__(self, archive_path: Path):
        super().__init__()
        self.archive_path = archive_path
        self.signals = WorkerSignals()

    def run(self):
        try:
            self.signals.finished.emit(inspect_garbro_archive(self.archive_path))
        except Exception as exc:
            self.signals.failed.emit(str(exc))


class GarbroExtractWorker(QRunnable):
    def __init__(self, archive_path: Path, output_path: Path, entry_names: list[str]):
        super().__init__()
        self.archive_path = archive_path
        self.output_path = output_path
        self.entry_names = entry_names
        self.signals = WorkerSignals()

    def run(self):
        try:
            self.signals.finished.emit(
                extract_garbro_entries(self.archive_path, self.output_path, self.entry_names)
            )
        except Exception as exc:
            self.signals.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("KotoBridge")
        self.resize(1220, 780)
        self.project: Project | None = None
        self.project_file: Path | None = None
        self.thread_pool = QThreadPool.globalInstance()
        self._worker = None
        self._status_filter = "all"
        self._file_filter: tuple[str, str] | None = None
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(800)
        self.save_timer.timeout.connect(self._save_project_quietly)
        self._dark = False
        self._detail_index: int | None = None
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(self._apply_filter)
        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(350)
        self._stats_timer.timeout.connect(self._refresh_stats)
        self._tree_progress: dict[tuple, tuple] = {}
        self._memory = None
        self._service = None
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(1200)
        self._live_timer.timeout.connect(self._live_refresh)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(45_000)
        self._autosave_timer.timeout.connect(self._save_project_quietly)
        self._theme_buttons: list[QPushButton] = []
        self.setWindowIcon(branding.app_icon())
        self._ui_settings = self._load_ui_settings()
        self._qa_dialog = None
        self._build_ui()
        self._style()
        self._install_shortcuts()
        self._set_combo_data(self.provider, str(self._ui_settings.get("default_provider", "deepl")))


    def _build_ui(self):
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)
        self._build_projects_page()
        self._build_editor_page()
        self.stack.addWidget(self.projects_page)
        self.stack.addWidget(self.editor_page)
        self._refresh_recent_projects()
        self.stack.setCurrentWidget(self.projects_page)

    def _build_nav(self, *, editor: bool) -> QFrame:
        """Top bar shared by the projects page and the editor."""
        nav = QFrame()
        nav.setObjectName("globalNav")
        row = QHBoxLayout(nav)
        row.setContentsMargins(24, 0, 20, 0)
        row.setSpacing(2)

        mark = QLabel()
        mark.setObjectName("appMark")
        mark.setFixedSize(34, 34)
        mark.setPixmap(branding.logo_pixmap(34))
        row.addWidget(mark)
        row.addSpacing(10)
        brand = QLabel("KotoBridge")
        brand.setObjectName("brandTitle")
        row.addWidget(brand)
        row.addSpacing(26)

        def tab(text: str, object_name: str, slot=None) -> QPushButton:
            button = QPushButton(text)
            button.setObjectName(object_name)
            button.setFlat(True)
            if slot is not None:
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.clicked.connect(slot)
            row.addWidget(button)
            return button

        if editor:
            tab("Projects", "navButton", self._show_projects_page)
            tab("Editor", "navCurrent")
        else:
            tab("Projects", "navCurrent")
        tab("Settings", "navButton", self.open_settings_dialog)
        tab("About", "navButton", self.show_about)
        row.addStretch()

        if editor:
            self.glossary_button = tab("Glossary", "navButton", self.edit_glossary)
            self.import_file_button = tab("Import strings", "navButton", self.import_strings_file)
            row.addSpacing(6)
            save_button = QPushButton("Save")
            save_button.setObjectName("navAccent")
            save_button.setCursor(Qt.CursorShape.PointingHandCursor)
            save_button.clicked.connect(self.save_project)
            row.addWidget(save_button)
            row.addSpacing(8)

        theme_button = QPushButton()
        theme_button.setObjectName("iconButton")
        theme_button.setFixedSize(38, 38)
        theme_button.setIconSize(QSize(19, 19))
        theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        theme_button.clicked.connect(self.cycle_theme)
        row.addWidget(theme_button)
        self._theme_buttons.append(theme_button)
        if not editor:
            self.theme_button = theme_button
        nav.setFixedHeight(62)
        return nav

    def _build_projects_page(self):
        self.projects_page = QWidget()
        self.projects_page.setObjectName("projectsPage")
        page = QVBoxLayout(self.projects_page)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self._build_nav(editor=False))

        body = QWidget()
        body.setObjectName("pageBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(40, 32, 40, 18)
        body_layout.setSpacing(22)

        heading_row = QHBoxLayout()
        heading_row.setSpacing(10)
        heading_stack = QVBoxLayout()
        heading_stack.setSpacing(4)
        heading = QLabel("Projects")
        heading.setObjectName("pageHeading")
        subtitle = QLabel("Each project translates one game, on any supported engine.")
        subtitle.setObjectName("pageSubtitle")
        heading_stack.addWidget(heading)
        heading_stack.addWidget(subtitle)
        heading_row.addLayout(heading_stack)
        heading_row.addStretch()

        open_existing = QPushButton("Open project…")
        open_existing.setObjectName("secondaryButton")
        open_existing.clicked.connect(self.open_project)
        heading_row.addWidget(open_existing)

        tools = QPushButton("Tools")
        tools.setObjectName("secondaryButton")
        tools_menu = QMenu(tools)
        tools_menu.addAction("Import patch…", self.import_patch)
        tools_menu.addAction("Inspect archives…", self.inspect_archives_dialog)
        tools_menu.addAction("Translation queue", self.open_translation_queue)
        tools.setMenu(tools_menu)
        heading_row.addWidget(tools)

        self.new_project_home_button = QPushButton("+  New project")
        self.new_project_home_button.setObjectName("primaryButton")
        self.new_project_home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_project_home_button.clicked.connect(self.new_project_dialog)
        heading_row.addWidget(self.new_project_home_button)
        body_layout.addLayout(heading_row)

        # Saved projects (shown only when there are some).
        self.recent_panel = QFrame()
        self.recent_panel.setObjectName("recentPanel")
        recent_layout = QVBoxLayout(self.recent_panel)
        recent_layout.setContentsMargins(18, 16, 18, 18)
        recent_layout.setSpacing(12)
        recent_header = QHBoxLayout()
        recent_title = QLabel("Saved projects")
        recent_title.setObjectName("sectionTitle")
        recent_header.addWidget(recent_title)
        self.recent_count = QLabel("0 saved")
        self.recent_count.setObjectName("countPill")
        recent_header.addWidget(self.recent_count)
        recent_header.addStretch()
        recent_hint = QLabel("Double-click to open")
        recent_hint.setObjectName("muted")
        recent_header.addWidget(recent_hint)
        recent_layout.addLayout(recent_header)

        self.recent_projects = QListWidget()
        self.recent_projects.setObjectName("recentProjects")
        self.recent_projects.setSpacing(6)
        self.recent_projects.setWordWrap(True)
        self._project_delegate = ProjectItemDelegate(self.recent_projects)
        self.recent_projects.setItemDelegate(self._project_delegate)
        self.recent_projects.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.recent_projects.itemDoubleClicked.connect(self._open_recent_project)
        recent_layout.addWidget(self.recent_projects, 1)
        body_layout.addWidget(self.recent_panel, 100)

        # Empty state: explains the workflow instead of showing a blank box.
        self.no_projects_label = QFrame()
        self.no_projects_label.setObjectName("emptyCard")
        empty = QVBoxLayout(self.no_projects_label)
        empty.setContentsMargins(40, 44, 40, 44)
        empty.setSpacing(12)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        art = QLabel()
        art.setPixmap(branding.logo_pixmap(76))
        art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(art)
        empty.addSpacing(6)
        empty_title = QLabel("Translate your first game")
        empty_title.setObjectName("emptyTitle")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(empty_title)
        empty_body = QLabel(
            "Pick a game folder. KotoBridge detects the engine, extracts the text, and builds a patch "
            "you can drop straight back into the game. Your original files are never modified."
        )
        empty_body.setObjectName("emptyBody")
        empty_body.setWordWrap(True)
        empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_body.setFixedWidth(540)
        empty_body.setMinimumHeight(68)
        empty.addWidget(empty_body, 0, Qt.AlignmentFlag.AlignCenter)
        steps = QHBoxLayout()
        steps.setSpacing(8)
        steps.addStretch()
        for number, text in enumerate(("Choose game folder", "Translate", "Export patch"), 1):
            if number > 1:
                arrow = QLabel("›")
                arrow.setObjectName("muted")
                steps.addWidget(arrow)
            chip = QLabel(f"{number}   {text}")
            chip.setObjectName("stepChip")
            steps.addWidget(chip)
        steps.addStretch()
        empty.addSpacing(4)
        empty.addLayout(steps)
        empty.addSpacing(10)
        cta = QPushButton("+  New project")
        cta.setObjectName("primaryButton")
        cta.setCursor(Qt.CursorShape.PointingHandCursor)
        cta.setMinimumWidth(170)
        cta.clicked.connect(self.new_project_dialog)
        empty.addWidget(cta, 0, Qt.AlignmentFlag.AlignCenter)
        body_layout.addWidget(self.no_projects_label, 0)
        body_layout.addStretch(1)

        page.addWidget(body, 1)

        footer = QLabel("KotoBridge  ·  Built-in game parsers  ·  Everything stays on this PC")
        footer.setObjectName("footerText")
        footer.setContentsMargins(40, 0, 40, 14)
        page.addWidget(footer)

    def _build_editor_page(self):
        self.editor_page = QWidget()
        self.editor_page.setObjectName("editorPage")
        page = QVBoxLayout(self.editor_page)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)

        page.addWidget(self._build_nav(editor=True))

        project_header = QFrame()
        project_header.setObjectName("projectHeader")
        project_layout = QHBoxLayout(project_header)
        project_layout.setContentsMargins(22, 9, 22, 9)
        project_layout.setSpacing(12)
        title_stack = QVBoxLayout()
        title_stack.setSpacing(2)
        self.project_heading = QLabel("No project open")
        self.project_heading.setObjectName("projectHeading")
        self.project_subtitle = QLabel("Choose a game folder to detect its engine and extract dialogue.")
        self.project_subtitle.setObjectName("muted")
        title_stack.addWidget(self.project_heading)
        title_stack.addWidget(self.project_subtitle)
        project_layout.addLayout(title_stack)
        project_layout.addStretch()
        self.engine_label = QLabel("No engine detected")
        self.engine_label.setObjectName("engineBadge")
        project_layout.addWidget(self.engine_label)
        page.addWidget(project_header)

        controls_card = QFrame()
        controls_card.setObjectName("toolbarPanel")
        controls = QHBoxLayout(controls_card)
        controls.setContentsMargins(18, 8, 18, 8)
        controls.setSpacing(7)

        self.source_language = QComboBox()
        for label, code in (("Japanese", "JA"), ("Chinese", "ZH"), ("Korean", "KO"), ("English", "EN"), ("Auto detect", "auto")):
            self.source_language.addItem(label, code)
        self.source_language.setMinimumWidth(104)
        self.source_language.setMaximumWidth(132)
        self.target_language = QComboBox()
        for label, code in (("English", "EN-US"), ("Japanese", "JA"), ("Chinese", "ZH"), ("Korean", "KO"), ("Spanish", "ES"), ("French", "FR"), ("German", "DE")):
            self.target_language.addItem(label, code)
        self.target_language.setMinimumWidth(100)
        self.target_language.setMaximumWidth(125)

        self.provider = QComboBox()
        self.provider.addItem("DeepL API", "deepl")
        self.provider.addItem("Argos · offline", "argos")
        self.provider.setMinimumWidth(125)
        self.provider.setMaximumWidth(155)

        # The key now lives in Settings > Providers. This hidden field only carries the value
        # between the window and the settings dialog (it needs a parent or it would pop up as
        # its own window).
        self.api_key = QLineEdit(controls_card)
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.hide()
        try:
            import keyring
            self.api_key.setText(keyring.get_password("KotoBridge", "deepl") or os.environ.get("DEEPL_AUTH_KEY", ""))
        except Exception:
            self.api_key.setText(os.environ.get("DEEPL_AUTH_KEY", ""))

        self.provider_status = QPushButton("DeepL")
        self.provider_status.setObjectName("toolbarButton")
        self.provider_status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.provider_status.clicked.connect(self.open_settings_dialog)

        controls.addWidget(QLabel("From"))
        controls.addWidget(self.source_language)
        controls.addWidget(QLabel("To"))
        controls.addWidget(self.target_language)
        controls.addSpacing(4)
        controls.addWidget(self.provider)
        controls.addWidget(self.provider_status)
        controls.addStretch(1)

        self.translate_button = QPushButton("▶  Translate")
        self.translate_button.setObjectName("primaryButton")
        self.translate_button.clicked.connect(self.translate_missing)
        controls.addWidget(self.translate_button)

        self.export_button = QPushButton("Export")
        self.export_button.setObjectName("toolbarButton")
        self.export_button.clicked.connect(self.export_project)
        controls.addWidget(self.export_button)

        self.patch_button = QPushButton("Patch  ▾")
        self.patch_button.setObjectName("toolbarButton")
        self.patch_menu = QMenu(self)
        for label, callback in (
            ("Share translations (.kbpatch)", self.export_patch),
            ("Build installable ZIP patch", self.export_game_patch),
            ("Apply installable ZIP patch…", self.apply_game_patch_zip),
        ):
            action = QAction(label, self)
            action.triggered.connect(callback)
            self.patch_menu.addAction(action)
        self.patch_button.setMenu(self.patch_menu)
        controls.addWidget(self.patch_button)

        self.more_button = QPushButton("More  ▾")
        self.more_button.setObjectName("toolbarButton")
        self.more_menu = QMenu(self)
        for label, callback in (
            ("Save project", self.save_project),
            ("Import translations (.kbpatch)", self.import_patch),
            ("Inspect archive formats…", self.inspect_archives_dialog),
            ("Browse archive contents…", self.browse_archive_contents_dialog),
            ("Edit glossary and style guide…", self.edit_glossary),
            ("Add engine text from the game's .exe…", self.add_engine_text),
            ("Export translated .exe copy…", self.export_engine_exe),
        ):
            action = QAction(label, self)
            action.triggered.connect(callback)
            self.more_menu.addAction(action)
        self.more_menu.addSeparator()
        self.smart_cleanup_action = QAction("Smart cleanup (skip IDs, furigana, already-translated text)", self)
        self.smart_cleanup_action.setCheckable(True)
        self.smart_cleanup_action.setChecked(True)
        self.smart_cleanup_action.setToolTip(
            "Never sends identifiers, symbol-only lines, text already in another language, or furigana readings to the translator.")
        self.more_menu.addAction(self.smart_cleanup_action)
        preview_action = QAction("Preview what will be sent…", self)
        preview_action.triggered.connect(self.show_cleanup_report)
        self.more_menu.addAction(preview_action)
        self.more_menu.addSeparator()
        diagnostics_action = QAction("About KotoBridge", self)
        diagnostics_action.triggered.connect(
            lambda: QMessageBox.information(
                self, "About KotoBridge",
                "KotoBridge translates game text into a separate project and exports a translated copy.\\n\\nOriginal game files are left untouched during extraction and export."
            )
        )
        self.more_menu.addAction(diagnostics_action)
        self.more_button.setMenu(self.more_menu)
        controls.addWidget(self.more_button)

        self.provider.currentIndexChanged.connect(self._update_provider_controls)
        page.addWidget(controls_card)

        progress_strip = QFrame()
        progress_strip.setObjectName("progressStrip")
        progress_row = QHBoxLayout(progress_strip)
        progress_row.setContentsMargins(18, 5, 18, 5)
        progress_row.setSpacing(12)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.status = QLabel("Ready · Original game files are never edited")
        self.status.setObjectName("muted")
        self.status.setMinimumWidth(255)
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.status)
        page.addWidget(progress_strip)

        tab_bar = QFrame()
        tab_bar.setObjectName("tabBar")
        tab_layout = QHBoxLayout(tab_bar)
        tab_layout.setContentsMargins(18, 0, 18, 0)
        self.editor_tab = QLabel("Text")
        self.editor_tab.setObjectName("activeTab")
        tab_layout.addWidget(self.editor_tab)
        tab_layout.addStretch()
        self.count_label = QLabel("Open a game folder to begin.")
        self.count_label.setObjectName("muted")
        tab_layout.addWidget(self.count_label)
        page.addWidget(tab_bar)

        editor = QSplitter(Qt.Orientation.Horizontal)
        editor.setObjectName("editorSplitter")
        editor.setChildrenCollapsible(False)
        editor.setHandleWidth(1)

        file_panel = QFrame()
        file_panel.setObjectName("filePanel")
        file_layout = QVBoxLayout(file_panel)
        file_layout.setContentsMargins(0, 0, 0, 0)
        file_title_row = QHBoxLayout()
        file_title_row.setContentsMargins(13, 10, 12, 4)
        files_title = QLabel("FILES")
        files_title.setObjectName("sectionHeading")
        file_title_row.addWidget(files_title)
        file_title_row.addStretch()
        file_layout.addLayout(file_title_row)
        self.file_tree = QTreeWidget()
        self.file_tree.setObjectName("fileTree")
        self.file_tree.setColumnCount(2)
        self.file_tree.setHeaderHidden(True)
        tree_header = self.file_tree.header()
        tree_header.setStretchLastSection(False)
        tree_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.file_tree.setColumnWidth(1, 82)
        self.file_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.file_tree.setRootIsDecorated(True)
        self.file_tree.setIndentation(13)
        self.file_tree.setUniformRowHeights(False)
        self.file_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.file_tree.itemSelectionChanged.connect(self._file_selection_changed)
        file_layout.addWidget(self.file_tree, 1)
        editor.addWidget(file_panel)

        text_panel = QFrame()
        text_panel.setObjectName("textPanel")
        text_layout = QVBoxLayout(text_panel)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(0)

        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(13, 7, 13, 7)
        filter_row.setSpacing(5)
        filter_label = QLabel("Filter:")
        filter_label.setObjectName("muted")
        filter_row.addWidget(filter_label)
        self.status_filter_group = QButtonGroup(self)
        self.status_filter_group.setExclusive(True)
        self.status_buttons: dict[str, QPushButton] = {}
        for key, label in (("all", "All"), ("pending", "Pending"), ("translated", "Translated"), ("edited", "Edited"), ("failed", "Failed")):
            button = QPushButton(label)
            button.setObjectName("filterButton")
            button.setCheckable(True)
            button.setChecked(key == "all")
            button.clicked.connect(lambda _checked=False, state=key: self._set_status_filter(state))
            self.status_filter_group.addButton(button)
            self.status_buttons[key] = button
            filter_row.addWidget(button)
        filter_row.addSpacing(4)

        go_line_button = QPushButton("# Go to line")
        go_line_button.setObjectName("textToolButton")
        go_line_button.clicked.connect(self.go_to_line)
        filter_row.addWidget(go_line_button)
        find_replace_button = QPushButton("Find && replace")
        find_replace_button.setObjectName("textToolButton")
        find_replace_button.clicked.connect(self.find_replace)
        filter_row.addWidget(find_replace_button)
        quality_button = QPushButton("Quality check")
        quality_button.setObjectName("textToolButton")
        quality_button.setToolTip("Find broken tags, leftover Japanese, glossary misses, overflow and inconsistencies (Ctrl+Shift+Q)")
        quality_button.clicked.connect(self.quality_check)
        filter_row.addWidget(quality_button)

        filter_row.addStretch()
        self.filter_edit = QLineEdit()
        self.filter_edit.setObjectName("searchField")
        self.filter_edit.setPlaceholderText("Search source, translation or context…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(175)
        self.filter_edit.setMaximumWidth(275)
        self.filter_edit.textChanged.connect(lambda *_: self._filter_timer.start())
        filter_row.addWidget(self.filter_edit, 1)
        text_layout.addLayout(filter_row)

        self.table_model = EntryTableModel(self)
        self.table = QTableView()
        self.table.setObjectName("translationTable")
        self.table.setModel(self.table_model)
        self._entry_delegate = EntryDelegate(self.table, lambda: self._dark)
        self.table.setItemDelegate(self._entry_delegate)
        table_header = self.table.horizontalHeader()
        table_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        table_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        table_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        table_header.setHighlightSections(False)
        table_header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setColumnWidth(0, 58)
        self.table.setColumnWidth(1, 104)
        self.table.setColumnWidth(2, 132)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.table.setWordWrap(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setMouseTracking(True)
        self.table.setShowGrid(False)
        self.table.setFrameShape(QFrame.Shape.NoFrame)
        self.table.selectionModel().currentRowChanged.connect(self._current_row_changed)
        self.table.activated.connect(lambda *_: self.detail_pane.focus_editor())
        self.table.doubleClicked.connect(lambda *_: self.detail_pane.focus_editor())

        self.detail_pane = DetailPane(lambda: self._dark)
        self.detail_pane.text_edited.connect(self._detail_text_edited)
        self.detail_pane.previous_requested.connect(lambda: self._step_row(-1))
        self.detail_pane.next_requested.connect(lambda: self._step_row(1))
        self.detail_pane.leave_requested.connect(lambda: self.table.setFocus())

        text_split = QSplitter(Qt.Orientation.Vertical)
        text_split.setChildrenCollapsible(False)
        text_split.setHandleWidth(1)
        text_split.addWidget(self.table)
        text_split.addWidget(self.detail_pane)
        text_split.setStretchFactor(0, 3)
        text_split.setStretchFactor(1, 2)
        text_split.setSizes([480, 280])
        text_layout.addWidget(text_split, 1)

        editor.addWidget(text_panel)
        editor.setSizes([218, 1002])
        editor.setStretchFactor(0, 0)
        editor.setStretchFactor(1, 1)
        page.addWidget(editor, 1)

        self.save_button = QPushButton("Save project")
        self.export_patch_button = QPushButton("Share translations")
        self.game_patch_button = QPushButton("Build game patch")
        self.untranslated_only = QCheckBox()
        self.untranslated_only.setChecked(False)
        self.source_language.currentIndexChanged.connect(self._project_languages_changed)
        self.target_language.currentIndexChanged.connect(self._project_languages_changed)
        self._update_provider_controls()

    def _style(self):
        self._light_qss = ("""
            QMainWindow, QWidget { background: #ffffff; color: #252630; font-family: "Segoe UI Variable Text", "Segoe UI", "Arial"; font-size: 9.5pt; }
            QLabel { background: transparent; }
            #editorPage { background: #ffffff; }
            #projectsPage, #pageBody { background: #f5f6fb; }
            #globalNav { background: #ffffff; border-bottom: 1px solid #e5e7ef; }
            #appMark { background: transparent; border: 0; }
            #brandTitle { color: #1f2030; font-size: 11.5pt; font-weight: 700; letter-spacing: 0.3px; }
            #navCurrent { color: #5b58d6; background: transparent; border: 0; border-bottom: 2px solid #5b58d6; border-radius: 0; padding: 21px 12px 19px; font-weight: 650; }
            #navButton { background: transparent; border: 0; border-bottom: 2px solid transparent; border-radius: 0; color: #7b8094; padding: 21px 12px 19px; font-weight: 550; }
            #navButton:hover { color: #252630; background: transparent; border-bottom: 2px solid #d6d9e6; }
            #navAccent { background: #5b58d6; color: #ffffff; border: 0; border-radius: 9px; padding: 8px 18px; font-weight: 650; }
            #navAccent:hover { background: #4a47c4; }
            #iconButton { background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 0; }
            #iconButton:hover { background: #f0f1f7; border-color: #e5e7ef; }
            #pageHeading { color: #1f2030; font-size: 21pt; font-weight: 700; }
            #pageSubtitle { color: #7b8094; font-size: 10pt; }
            #projectHeading { color: #292936; font-size: 12.5pt; font-weight: 700; }
            #muted, #footerText { color: #7b8094; }
            #footerText { font-size: 7.5pt; }
            #sectionTitle { color: #30303d; font-size: 9.5pt; font-weight: 700; }
            #sectionHeading { color: #8a8d98; font-size: 7.5pt; font-weight: 750; letter-spacing: 1px; }
            #recentPanel { background: #ffffff; border: 1px solid #e5e7ef; border-radius: 14px; }
            #countPill { color: #5b58d6; background: #efeefe; border-radius: 9px; padding: 2px 9px; font-size: 8pt; font-weight: 650; }
            #recentProjects { background: transparent; border: 0; outline: 0; color: #2c2d37; }
            #recentProjects::item { background: #ffffff; border: 1px solid #e5e7ef; border-radius: 10px; padding: 14px 16px; margin: 1px 0; }
            #recentProjects::item:hover { border-color: #d6d9e6; background: #f5f6fb; }
            #recentProjects::item:selected { border-color: #8c88e8; background: #efeefe; color: #3a37a8; }
            #emptyCard { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 #f3f2ff); border: 1px solid #e5e7ef; border-radius: 18px; }
            #emptyTitle { color: #1f2030; font-size: 17pt; font-weight: 700; background: transparent; }
            #emptyBody { color: #6b7086; font-size: 10pt; background: transparent; }
            #stepChip { color: #4a47c4; background: #efeefe; border-radius: 13px; padding: 7px 14px; font-size: 9pt; font-weight: 600; }
            #projectHeader, #toolbarPanel, #tabBar, #progressStrip { background: #ffffff; border-bottom: 1px solid #e9eaf0; }
            #engineBadge { color: #3b8b72; background: #e9f8f2; border: 1px solid #c9ecdf; border-radius: 10px; padding: 4px 9px; font-size: 8pt; font-weight: 650; }
            #activeTab { color: #514fd1; font-weight: 700; padding: 9px 4px 7px; border-bottom: 2px solid #5b58d6; }
            #fieldLabel { color: #747987; font-size: 7.5pt; font-weight: 600; }
            QPushButton { background: #ffffff; color: #3a3d4f; border: 1px solid #e5e7ef; border-radius: 10px; padding: 9px 16px; min-height: 18px; font-weight: 550; }
            QPushButton:hover { background: #f5f6fb; border-color: #d6d9e6; }
            QPushButton:pressed { background: #efeff5; }
            QPushButton:disabled { color: #b4b5bf; background: #f6f6f8; border-color: #ededf1; }
            #primaryButton { background: #5b58d6; color: #ffffff; border: 1px solid #5b58d6; padding: 9px 18px; font-weight: 650; }
            #primaryButton:hover { background: #4a47c4; border-color: #4a47c4; }
            #secondaryButton, #toolbarButton, #textButton { background: #ffffff; color: #3a3d4f; }
            QPushButton::menu-indicator { image: none; width: 0; }
            #textButton { border: 0; background: transparent; color: #777777; padding: 5px 8px; }
            #textButton:hover { color: #292934; background: #f5f5f5; }
            #dialogHeading { color: #1f2030; font-size: 17pt; font-weight: 700; }
            #dialogLabel { color: #7b8094; font-size: 8.5pt; font-weight: 600; margin-top: 2px; }
            #dialogNote { color: #7b8094; font-size: 9pt; }
            #settingsDialog { background: #f5f6fb; }
            #settingsCard { background: #ffffff; border: 1px solid #e5e7ef; border-radius: 14px; }
            #cardTitle { color: #1f2030; font-size: 10.5pt; font-weight: 700; }
            #arrowLabel { color: #7b8094; font-size: 13pt; }
            #settingsSide { background: #ffffff; border-right: 1px solid #e5e7ef; }
            #settingsPage, #settingsStack, #transparentBox { background: transparent; border: none; }
            #settingsCaption { color: #8a8d98; font-size: 7.5pt; font-weight: 750; letter-spacing: 1px; background: transparent; padding-left: 8px; }
            #settingsNav { background: transparent; border: 0; outline: 0; }
            #settingsNav::item { padding: 10px 12px; border-radius: 9px; color: #5a5e72; margin: 1px 0; }
            #settingsNav::item:hover { background: #f5f6fb; color: #252630; }
            #settingsNav::item:selected { background: #f0f1f7; color: #1f2030; font-weight: 650; }
            #providerList { background: transparent; border: 0; outline: 0; }
            #providerList::item { border-radius: 10px; margin: 1px 0; }
            #providerList::item:hover { background: #f5f6fb; }
            #providerList::item:selected { background: #f0f1f7; }
            #providerBadge { background: #efeefe; color: #4a47c4; border-radius: 9px; font-weight: 700; font-size: 10.5pt; }
            #detailTitle { color: #1f2030; font-size: 13pt; font-weight: 700; }
            #statusPill { border-radius: 10px; padding: 2px 10px; font-size: 8pt; font-weight: 650; }
            #statusPill[state="ok"] { color: #3b8b72; background: #e9f8f2; border: 1px solid #c9ecdf; }
            #statusPill[state="warn"] { color: #b45309; background: #fff4e5; border: 1px solid #fde1b8; }
            #statusPill[state="off"] { color: #7b8094; background: #f0f1f7; border: 1px solid #e5e7ef; }
            #testResult { color: #7b8094; font-size: 9pt; }
            #testResult[state="ok"] { color: #3b8b72; }
            #testResult[state="warn"] { color: #b45309; }
            #themeChoice { font-weight: 600; }
            #themeChoice:checked { border: 1px solid #8c88e8; background: #efeefe; color: #3a37a8; }
            #closeButton { border: 0; background: transparent; color: #777777; font-size: 12pt; padding: 4px 8px; }
            #toolbarButton { padding: 6px 10px; }
            #secondaryButton:hover, #toolbarButton:hover { background: #f7f7fa; }
            #filterButton { border-color: transparent; background: transparent; color: #888c98; padding: 4px 6px; min-height: 14px; font-weight: 500; }
            #filterButton:hover { background: #f6f6fa; color: #5455b8; }
            #filterButton:checked { color: #5553ce; background: #f0efff; border-color: #e4e3ff; }
            #textToolButton { border: 0; background: transparent; color: #777b88; padding: 4px 6px; min-height: 14px; font-size: 7.7pt; }
            #textToolButton:hover { color: #514fd1; background: #f5f4ff; }
            QComboBox, QLineEdit { background: #ffffff; color: #30313c; border: 1px solid #d6d9e6; border-radius: 9px; padding: 7px 10px; min-height: 20px; }
            QComboBox { padding-right: 30px; }
            QComboBox::drop-down { border: 0; width: 28px; }
            QComboBox::down-arrow { image: url(%CHEVRON%); width: 12px; height: 12px; }
            QComboBox:hover, QLineEdit:focus { border-color: #8c88e8; }
            QComboBox QAbstractItemView { background: #ffffff; color: #30313c; selection-background-color: #eeedff; selection-color: #313087; }
            #filePanel { background: #ffffff; border-right: 1px solid #e6e7ed; }
            #fileTree { background: #ffffff; color: #3a3b47; border: 0; outline: 0; padding: 2px 5px 8px; }
            #fileTree::item { padding: 5px 4px; border-radius: 4px; }
            #fileTree::item:hover { background: #f8f8fc; }
            #fileTree::item:selected { color: #4f4dc0; background: #f1f0ff; }
            #treeProgressText { color: #8a8d99; font-size: 7pt; }
            QProgressBar#treeProgressBar { background: #ededef; border: 0; border-radius: 2px; min-height: 5px; max-height: 5px; }
            QProgressBar#treeProgressBar::chunk { background: #48c79f; border-radius: 2px; }
            #textPanel { background: #ffffff; }
            #translationTable { background: #ffffff; alternate-background-color: #ffffff; color: #31323d; border: 0; gridline-color: #f0f0f3; selection-background-color: #f3f2ff; selection-color: #313087; outline: 0; }
            #translationTable::item { padding: 9px 8px; border-bottom: 1px solid #eeeef2; }
            #translationTable::item:selected { background: #f0efff; color: #303087; }
            QHeaderView::section { background: #fafafc; color: #8a8d99; border: 0; border-bottom: 1px solid #e8e8ee; padding: 9px 10px; font-size: 7.3pt; font-weight: 700; letter-spacing: 0.6px; }
            QSplitter::handle { background: #e8e8ed; }
            #detailPane { background: #f5f6fb; border-top: 1px solid #e5e7ef; }
            #detailCard { background: #ffffff; border: 1px solid #e5e7ef; border-radius: 12px; }
            #detailText { background: transparent; border: 0; selection-background-color: #dcdaff; selection-color: #2a2870; }
            QPlainTextEdit#detailText { font-size: 11.5pt; font-family: "Segoe UI", "Yu Gothic UI", "Arial"; }
            QTextBrowser#detailText { font-family: "Yu Gothic UI", "Meiryo UI", "Segoe UI", "Arial"; }
            #detailLineTitle { color: #1f2030; font-size: 11pt; font-weight: 700; background: transparent; }
            #codeStatus { background: transparent; }
            #detailNavButton, #detailActionButton { padding: 5px 12px; border-radius: 8px; font-size: 8.7pt; min-height: 16px; }
            #detailPane #primaryButton { padding: 6px 14px; font-size: 8.7pt; border-radius: 8px; min-height: 16px; }
            #detailPane QLabel#muted { background: transparent; }
            QProgressBar { background: #ededf2; border: 0; border-radius: 2px; min-height: 4px; max-height: 4px; color: transparent; }
            QProgressBar::chunk { background: #42c59b; border-radius: 2px; }
            QMenu { background: #ffffff; color: #30313c; border: 1px solid #e0e1e8; padding: 5px; }
            QMenu::item { padding: 7px 22px 7px 12px; border-radius: 4px; }
            QMenu::item:selected { background: #f0efff; color: #403eb5; }
        """)
        try:
            self._chevrons = branding.write_chevrons(APP_DIR / "cache")
        except Exception:  # cosmetic only
            self._chevrons = {"light": "", "dark": ""}
        self._apply_theme()

    # ---- theme -------------------------------------------------------------
    _THEME_LABELS = {"system": "Theme: System", "light": "Theme: Light", "dark": "Theme: Dark"}

    def _load_ui_settings(self) -> dict:
        try:
            data = json.loads((APP_DIR / "ui-settings.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_ui_settings(self):
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            (APP_DIR / "ui-settings.json").write_text(json.dumps(self._ui_settings, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _is_dark(self) -> bool:
        mode = self._ui_settings.get("theme", "system")
        if mode == "dark":
            return True
        if mode == "light":
            return False
        try:
            return QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        except AttributeError:
            return False

    def _c(self, color: str) -> str:
        return theme.adapt_color(color, self._dark)

    def _apply_theme(self):
        self._dark = self._is_dark()
        chevron = self._chevrons["dark" if self._dark else "light"] if getattr(self, "_chevrons", None) else ""
        self.setStyleSheet(theme.build_stylesheet(self._light_qss.replace("%CHEVRON%", chevron), self._dark))
        mode = self._ui_settings.get("theme", "system")
        if hasattr(self, "_project_delegate"):
            self._project_delegate.title_color = QColor(self._c("#1f2030"))
            self._project_delegate.detail_color = QColor(self._c("#7b8094"))
            self._project_delegate.selected_color = QColor(self._c("#3a37a8"))
            self.recent_projects.viewport().update()
        glyph = "#aab0c8" if self._dark else "#575b70"
        for button in getattr(self, "_theme_buttons", []):
            button.setIcon(branding.theme_icon(mode if mode in ("light", "dark") else "system", glyph))
            button.setToolTip(f"{self._THEME_LABELS.get(mode, 'Theme')}  ·  click to change (Ctrl+Shift+D)")
        if hasattr(self, "table"):
            self._entry_delegate.clear_cache()
            self.table.viewport().update()
            self.detail_pane.refresh_theme()

    def cycle_theme(self):
        order = ["system", "light", "dark"]
        current = self._ui_settings.get("theme", "system")
        self._ui_settings["theme"] = order[(order.index(current) + 1) % 3 if current in order else 0]
        self._save_ui_settings()
        self._apply_theme()

    # ---- shortcuts and command palette -------------------------------------
    def _install_shortcuts(self):
        for keys, handler in (
            ("Ctrl+K", self.command_palette), ("Ctrl+Shift+D", self.cycle_theme),
            ("Ctrl+Shift+Q", self.quality_check), ("Ctrl+G", self.go_to_line), ("Ctrl+H", self.find_replace),
            ("Alt+Down", lambda: self._step_row(1)), ("Alt+Up", lambda: self._step_row(-1)),
            ("Ctrl+F", lambda: (self.filter_edit.setFocus(), self.filter_edit.selectAll())),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(handler)

    def command_palette(self):
        needs_project = {"Quality check", "Find & replace", "Go to line", "Edit glossary and style guide", "Translate missing lines", "Export patch", "Build game patch"}
        commands = [
            ("Open a game folder…", self.choose_folder), ("New project…", self.new_project_dialog),
            ("Open project…", self.open_project), ("Quality check", self.quality_check),
            ("Find & replace", self.find_replace), ("Go to line", self.go_to_line),
            ("Edit glossary and style guide", self.edit_glossary), ("Translate missing lines", self.translate_missing),
            ("Export patch", self.export_patch), ("Build game patch", self.export_game_patch),
            ("Translation queue", self.open_translation_queue), ("Settings", self.open_settings_dialog),
            ("Switch theme (light / dark / system)", self.cycle_theme),
        ]
        dialog = QDialog(self)
        dialog.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        dialog.setModal(True)
        dialog.resize(520, 360)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(12, 12, 12, 12)
        query = QLineEdit()
        query.setPlaceholderText("Type a command…")
        results = QListWidget()
        layout.addWidget(query)
        layout.addWidget(results)

        def refill(text: str = ""):
            results.clear()
            for label, handler in commands:
                if text.casefold() in label.casefold():
                    item = QListWidgetItem(label)
                    item.setData(Qt.ItemDataRole.UserRole, (label, handler))
                    results.addItem(item)
            if results.count():
                results.setCurrentRow(0)

        def run(_item=None):
            item = results.currentItem()
            if item is None:
                return
            label, handler = item.data(Qt.ItemDataRole.UserRole)
            dialog.accept()
            if label in needs_project and not self.project:
                QMessageBox.information(self, "No project", "Open a game project first.")
                return
            QTimer.singleShot(0, handler)

        query.textChanged.connect(refill)
        query.returnPressed.connect(run)
        results.itemActivated.connect(run)
        refill()
        dialog.exec()

    # ---- quality check -----------------------------------------------------
    def _jump_to_row(self, row: int):
        if not self.project or not 0 <= row < len(self.project.entries):
            return
        self._show_editor_page()
        self.filter_edit.clear()
        self._file_filter = None
        self._set_status_filter("all")
        self._select_entry(row)
        self.raise_()
        self.activateWindow()

    def quality_check(self):
        if not self.project:
            QMessageBox.information(self, "No project", "Open a game project first.")
            return
        if self._qa_dialog is not None:
            self._qa_dialog.close()
        dialog = QDialog(self)
        self._qa_dialog = dialog
        dialog.setWindowTitle("Quality check")
        dialog.resize(980, 600)
        layout = QVBoxLayout(dialog)
        heading = QLabel("Quality check")
        heading.setObjectName("dialogHeading")
        summary = QLabel()
        summary.setObjectName("dialogNote")
        controls = QHBoxLayout()
        limit = QSpinBox()
        limit.setRange(0, 400)
        limit.setSpecialValueText("Off")
        limit.setValue(int(self._ui_settings.get("max_line_chars", 0)))
        limit.setToolTip("Warn when a line of the translation is longer than this many characters (game tags are ignored).")
        level = QComboBox()
        for label, value in (("All issues", "all"), ("Errors only", "error"), ("Errors and warnings", "warning")):
            level.addItem(label, value)
        controls.addWidget(QLabel("Max characters per line"))
        controls.addWidget(limit)
        controls.addSpacing(12)
        controls.addWidget(level)
        controls.addStretch()
        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["", "LINE", "PROBLEM", "TRANSLATION"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setWordWrap(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        buttons = QHBoxLayout()
        unify_button = QPushButton("Use the most common translation everywhere")
        unify_button.setObjectName("primaryButton")
        unify_button.setEnabled(False)
        goto_button = QPushButton("Go to line")
        close_button = QPushButton("Close")
        buttons.addWidget(unify_button)
        buttons.addStretch()
        buttons.addWidget(goto_button)
        buttons.addWidget(close_button)
        for widget in (heading, summary):
            layout.addWidget(widget)
        layout.addLayout(controls)
        layout.addWidget(table, 1)
        layout.addLayout(buttons)

        state = {"issues": []}
        colors = {"error": "#c62828", "warning": "#b45309", "info": "#6f7885"}
        marks = {"error": "●", "warning": "▲", "info": "○"}

        def run():
            self._ui_settings["max_line_chars"] = limit.value()
            self._save_ui_settings()
            all_issues = qa.check_entries(
                self.project.entries, self.project.glossary,
                max_line_chars=limit.value(), target_language=self.project.target_language,
            )
            totals = qa.summarize(all_issues)
            keep = {"all": {"error", "warning", "info"}, "error": {"error"}, "warning": {"error", "warning"}}[level.currentData()]
            state["issues"] = [issue for issue in all_issues if issue.severity in keep]
            table.setRowCount(len(state["issues"]))
            for index, issue in enumerate(state["issues"]):
                mark = QTableWidgetItem(marks[issue.severity])
                mark.setForeground(QColor(self._c(colors[issue.severity])))
                mark.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                number = QTableWidgetItem(str(issue.row + 1))
                number.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                problem = QTableWidgetItem(issue.message)
                preview = QTableWidgetItem(self.project.entries[issue.row].target.replace("\n", " ↵ "))
                for column, item in enumerate((mark, number, problem, preview)):
                    table.setItem(index, column, item)
            if all_issues:
                summary.setText(
                    f"{totals['error']} errors · {totals['warning']} warnings · {totals['info']} notes "
                    f"across {len({i.row for i in all_issues}):,} of {len(self.project.entries):,} lines"
                )
            else:
                summary.setText("No problems found. Nice work.")
            update_buttons()

        def current_issue():
            row = table.currentRow()
            return state["issues"][row] if 0 <= row < len(state["issues"]) else None

        def update_buttons():
            issue = current_issue()
            unify_button.setEnabled(bool(issue and issue.code == "inconsistent"))
            goto_button.setEnabled(issue is not None)

        def go(*_args):
            issue = current_issue()
            if issue:
                self._jump_to_row(issue.row)

        def unify():
            issue = current_issue()
            if not issue:
                return
            source = self.project.entries[issue.row].source
            best = qa.most_common_target(self.project.entries, source)
            if best is None:
                return
            changed = qa.unify_translation(self.project.entries, source, best)
            self._refresh_table()
            self._save_project_quietly()
            self.status.setText(f"Made {changed:,} translations consistent")
            run()

        limit.valueChanged.connect(run)
        level.currentIndexChanged.connect(run)
        table.itemSelectionChanged.connect(update_buttons)
        table.cellDoubleClicked.connect(go)
        goto_button.clicked.connect(go)
        unify_button.clicked.connect(unify)
        close_button.clicked.connect(dialog.close)
        run()
        dialog.show()

    def _show_projects_page(self):
        self.stack.setCurrentWidget(self.projects_page)
        self._refresh_recent_projects()

    def _show_editor_page(self):
        if self.project is not None:
            self.stack.setCurrentWidget(self.editor_page)

    @staticmethod
    def _set_combo_data(combo: QComboBox, value: str):
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    @staticmethod
    def _safe_project_file_name(name: str) -> str:
        safe = "".join(
            char if char.isalnum() or char in " ._-" else "_"
            for char in name
        ).strip(" .")
        return safe or "Translation project"

    def _new_project_path(self, project_name: str) -> Path:
        PROJECT_DIR.mkdir(parents=True, exist_ok=True)
        base = self._safe_project_file_name(project_name)
        candidate = PROJECT_DIR / f"{base}.kotobridge.json"
        suffix = 2
        while candidate.exists():
            candidate = PROJECT_DIR / f"{base} ({suffix}).kotobridge.json"
            suffix += 1
        return candidate

    def inspect_archives_dialog(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Inspect archive formats", str(Path.home())
        )
        if not folder:
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("GARbro Archive Inspector")
        dialog.setMinimumSize(900, 560)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        heading = QLabel("Archive Inspector")
        heading.setObjectName("dialogHeading")
        layout.addWidget(heading)

        location = QLabel(folder)
        location.setObjectName("dialogNote")
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(location)

        description = QLabel(
            "This folder scan reads filenames, file sizes, and at most the first 64 bytes "
            "of each regular file. Double-click a candidate to open it with GARbro's real "
            "archive readers, or use More > Browse archive contents to choose an archive."
        )
        description.setObjectName("dialogNote")
        description.setWordWrap(True)
        layout.addWidget(description)

        tabs = QTabWidget()

        scan_page = QWidget()
        scan_layout = QVBoxLayout(scan_page)
        scan_layout.setContentsMargins(6, 8, 6, 6)
        summary = QLabel("Scanning folder metadata…")
        summary.setObjectName("muted")
        scan_layout.addWidget(summary)

        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(
            ["FILE", "SIZE", "FORMAT / CANDIDATE", "ENGINE FAMILY", "EVIDENCE"]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        table.itemDoubleClicked.connect(
            lambda item: self.browse_archive_contents_dialog(
                Path(folder) / table.item(item.row(), 0).text()
            )
        )
        scan_layout.addWidget(table, 1)
        tabs.addTab(scan_page, "Scan results")

        catalog_page = QWidget()
        catalog_layout = QVBoxLayout(catalog_page)
        catalog_layout.setContentsMargins(6, 8, 6, 6)
        catalog_filter = QLineEdit()
        catalog_filter.setPlaceholderText("Search engine family, module, or source path…")
        catalog_filter.setClearButtonEnabled(True)
        catalog_layout.addWidget(catalog_filter)
        inventory = load_source_inventory()
        catalog_table = QTableWidget(len(inventory), 4)
        catalog_table.setHorizontalHeaderLabels(
            ["ENGINE FAMILY", "MODULE", "SOURCE FILE", "UPSTREAM SOURCE"]
        )
        catalog_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        catalog_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        catalog_table.setAlternatingRowColors(True)
        catalog_table.verticalHeader().setVisible(False)
        catalog_header = catalog_table.horizontalHeader()
        catalog_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        catalog_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        catalog_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        catalog_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for row, item in enumerate(inventory):
            values = (
                item["engine_family"],
                item["handler_module"],
                item["source_file"],
                item["source_url"],
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 3:
                    cell.setToolTip(value)
                catalog_table.setItem(row, column, cell)

        def filter_catalog(query):
            query = query.casefold().strip()
            for row in range(catalog_table.rowCount()):
                matches = not query or any(
                    query in catalog_table.item(row, column).text().casefold()
                    for column in range(catalog_table.columnCount())
                )
                catalog_table.setRowHidden(row, not matches)

        catalog_filter.textChanged.connect(filter_catalog)
        catalog_layout.addWidget(catalog_table, 1)
        catalog_note = QLabel(
            f"{len(inventory):,} compiled Arc*-named source modules. This is an upstream "
            "source inventory, not a guarantee that every module is a working archive reader."
        )
        catalog_note.setObjectName("dialogNote")
        catalog_note.setWordWrap(True)
        catalog_layout.addWidget(catalog_note)
        tabs.addTab(catalog_page, "GARbro source inventory")
        layout.addWidget(tabs, 1)

        footer = QLabel(
            "Signature matches are candidates, not proof that an archive can be fully parsed. "
            "Extension-only matches are ambiguous hints. Unknown formats are left unidentified."
        )
        footer.setObjectName("dialogNote")
        footer.setWordWrap(True)
        layout.addWidget(footer)

        close_button = QPushButton("Close")
        close_button.setObjectName("secondaryButton")
        close_button.clicked.connect(dialog.close)
        layout.addWidget(close_button, 0, Qt.AlignmentFlag.AlignRight)

        worker = ArchiveScanWorker(Path(folder))
        self._archive_scan_worker = worker
        self._archive_scan_dialog = dialog

        def show_report(report):
            summary.setText(
                f"Scanned {report.files_scanned:,} files · "
                f"{len(report.candidates):,} archive candidates · "
                f"{report.source_module_count:,} GARbro ArcFormats source modules indexed"
                + (" · file limit reached" if report.limit_reached else "")
            )
            table.setRowCount(len(report.candidates))
            for row, candidate in enumerate(report.candidates):
                values = (
                    candidate.relative_path,
                    f"{candidate.size:,} bytes",
                    f"{candidate.format_name} · {candidate.confidence}",
                    candidate.engine_family,
                    candidate.evidence,
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setToolTip(str(Path(folder) / candidate.relative_path))
                    table.setItem(row, column, item)
            if not report.candidates:
                summary.setText(
                    f"Scanned {report.files_scanned:,} files · no indexed signature or "
                    "known archive-extension candidates found · "
                    f"{report.source_module_count:,} GARbro source modules indexed"
                )
            if self._archive_scan_worker is worker:
                self._archive_scan_worker = None

        def show_error(message):
            summary.setText(f"Archive scan failed: {message}")
            if self._archive_scan_worker is worker:
                self._archive_scan_worker = None

        worker.signals.finished.connect(show_report)
        worker.signals.failed.connect(show_error)
        self.thread_pool.start(worker)
        dialog.show()

    def browse_archive_contents_dialog(self, archive_path: Path | None = None):
        if archive_path is None:
            selected, _ = QFileDialog.getOpenFileName(
                self,
                "Open archive with GARbro",
                str(Path.home()),
                "All files (*.*)",
            )
            if not selected:
                return
            archive_path = Path(selected)

        archive_path = Path(archive_path)
        dialog = QDialog(self)
        dialog.setWindowTitle("Browse archive · GARbro")
        dialog.setMinimumSize(920, 610)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        heading = QLabel("Archive contents")
        heading.setObjectName("dialogHeading")
        layout.addWidget(heading)

        location = QLabel(str(archive_path))
        location.setObjectName("dialogNote")
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(location)

        summary = QLabel("Opening archive with GARbro…")
        summary.setObjectName("muted")
        layout.addWidget(summary)

        filter_edit = QLineEdit()
        filter_edit.setPlaceholderText("Filter internal file names…")
        filter_edit.setClearButtonEnabled(True)
        layout.addWidget(filter_edit)

        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["INTERNAL FILE", "SIZE", "TYPE", "OFFSET"])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(table, 1)

        note = QLabel(
            "GARbro opens the archive and reads its internal directory. Select only the files "
            "you need; extraction is streamed and leaves the original archive unchanged. "
            "Writer support depends on the individual format."
        )
        note.setObjectName("dialogNote")
        note.setWordWrap(True)
        layout.addWidget(note)

        button_row = QHBoxLayout()
        select_scripts_button = QPushButton("Select likely scripts")
        select_scripts_button.setObjectName("secondaryButton")
        select_scripts_button.setEnabled(False)
        button_row.addWidget(select_scripts_button)
        extract_button = QPushButton("Extract selected…")
        extract_button.setObjectName("primaryButton")
        extract_button.setEnabled(False)
        button_row.addWidget(extract_button)
        button_row.addStretch()
        close_button = QPushButton("Close")
        close_button.setObjectName("secondaryButton")
        close_button.clicked.connect(dialog.reject)
        button_row.addWidget(close_button)
        layout.addLayout(button_row)

        state = {"entries": [], "can_write": False, "worker": None}

        def filter_rows(query):
            needle = query.casefold().strip()
            for row in range(table.rowCount()):
                item = table.item(row, 0)
                table.setRowHidden(
                    row,
                    bool(needle) and needle not in item.text().casefold(),
                )

        filter_edit.textChanged.connect(filter_rows)

        def select_likely_scripts():
            likely_extensions = {
                ".ws2", ".asb", ".ast", ".art", ".bgi", ".cst", ".a0", ".ks",
                ".soc", ".tjs", ".mjo", ".sc", ".nut", ".msc", ".s", ".txt",
                ".hst", ".map", ".mes", ".src", ".srp", ".spt", ".nnn",
            }
            table.clearSelection()
            for row, entry in enumerate(state["entries"]):
                name = entry["name"].replace("\\", "/")
                suffix = Path(name).suffix.casefold()
                leaf = Path(name).name.casefold()
                stem = Path(leaf).stem
                is_exec = (
                    stem == "exec"
                    or stem.startswith(("exec_", "exec-"))
                    or (stem.startswith("exec") and stem[4:].isdigit())
                )
                if suffix in likely_extensions or is_exec:
                    table.selectRow(row)
            summary.setText(
                f"{len(table.selectionModel().selectedRows()):,} likely script entries selected. "
                "Review the selection before extracting."
            )

        def extract_selected():
            rows = sorted({index.row() for index in table.selectionModel().selectedRows()})
            names = [state["entries"][row]["name"] for row in rows]
            if not names:
                QMessageBox.information(dialog, "Nothing selected", "Select one or more archive entries first.")
                return
            parent = QFileDialog.getExistingDirectory(
                dialog, "Choose where to create the extracted folder", str(Path.home())
            )
            if not parent:
                return
            base = "".join(
                char if char.isalnum() or char in " ._-" else "_"
                for char in archive_path.stem
            ).strip(" .") or "archive"
            output_path = Path(parent) / f"{base} - extracted"
            suffix = 2
            while output_path.exists():
                output_path = Path(parent) / f"{base} - extracted ({suffix})"
                suffix += 1

            extract_button.setEnabled(False)
            select_scripts_button.setEnabled(False)
            summary.setText(f"Extracting {len(names):,} selected files…")
            worker = GarbroExtractWorker(archive_path, output_path, names)
            state["worker"] = worker

            def extracted(result):
                summary.setText(
                    f"Extracted {result.get('files_extracted', 0):,} files · "
                    f"{result.get('total_bytes', 0):,} bytes"
                )
                extract_button.setEnabled(True)
                select_scripts_button.setEnabled(True)
                QMessageBox.information(
                    dialog,
                    "Extraction complete",
                    "Selected archive entries were extracted to:\n"
                    + str(output_path)
                    + "\n\nYou can open that folder as a KotoBridge project when its "
                    "script format is supported. The original archive was not changed.",
                )
                state["worker"] = None

            def extraction_failed(message):
                summary.setText(f"Extraction failed: {message}")
                extract_button.setEnabled(True)
                select_scripts_button.setEnabled(True)
                QMessageBox.warning(dialog, "GARbro extraction failed", message)
                state["worker"] = None

            worker.signals.finished.connect(extracted)
            worker.signals.failed.connect(extraction_failed)
            self.thread_pool.start(worker)

        select_scripts_button.clicked.connect(select_likely_scripts)
        extract_button.clicked.connect(extract_selected)

        worker = GarbroInspectWorker(archive_path)
        state["worker"] = worker

        def inspected(report):
            archive_format = report.get("format", {})
            state["entries"] = report.get("entries", [])
            state["can_write"] = bool(archive_format.get("can_write"))
            writer_text = "rebuild supported by GARbro" if state["can_write"] else "read-only in GARbro"
            summary.setText(
                f"{archive_format.get('tag', 'Unknown')} · "
                f"{report.get('entry_count', 0):,} internal files · {writer_text}"
            )
            table.setRowCount(len(state["entries"]))
            for row, entry in enumerate(state["entries"]):
                values = (
                    entry.get("name", ""),
                    f"{entry.get('size', 0):,} bytes",
                    entry.get("type", ""),
                    str(entry.get("offset", "")),
                )
                for column, value in enumerate(values):
                    cell = QTableWidgetItem(value)
                    if column == 0:
                        cell.setData(Qt.ItemDataRole.UserRole, entry.get("name", ""))
                    table.setItem(row, column, cell)
            select_scripts_button.setEnabled(bool(state["entries"]))
            extract_button.setEnabled(bool(state["entries"]))
            if state["worker"] is worker:
                state["worker"] = None

        def inspect_failed(message):
            summary.setText(f"GARbro could not open this archive: {message}")
            if state["worker"] is worker:
                state["worker"] = None

        worker.signals.finished.connect(inspected)
        worker.signals.failed.connect(inspect_failed)
        self.thread_pool.start(worker)
        dialog.exec()

    def new_project_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("New project")
        dialog.setObjectName("newProjectDialog")
        dialog.setMinimumWidth(560)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(9)

        header = QHBoxLayout()
        heading = QLabel("New project")
        heading.setObjectName("dialogHeading")
        header.addWidget(heading)
        header.addStretch()
        close_button = QPushButton("✕")
        close_button.setObjectName("closeButton")
        close_button.clicked.connect(dialog.reject)
        header.addWidget(close_button)
        layout.addLayout(header)

        folder_label = QLabel("Game folder")
        folder_label.setObjectName("dialogLabel")
        layout.addWidget(folder_label)
        folder_row = QHBoxLayout()
        folder_edit = QLineEdit()
        folder_edit.setReadOnly(True)
        folder_edit.setPlaceholderText("Click Browse to pick the game's root folder")
        folder_row.addWidget(folder_edit, 1)
        browse_button = QPushButton("Browse")
        browse_button.setObjectName("secondaryButton")
        folder_row.addWidget(browse_button)
        layout.addLayout(folder_row)

        name_label = QLabel("Project name")
        name_label.setObjectName("dialogLabel")
        layout.addWidget(name_label)
        name_edit = QLineEdit()
        name_edit.setPlaceholderText("My translation")
        layout.addWidget(name_edit)

        language_row = QHBoxLayout()
        source_column = QVBoxLayout()
        source_label = QLabel("Source language")
        source_label.setObjectName("dialogLabel")
        source_combo = QComboBox()
        for label, code in (("Japanese", "JA"), ("Chinese", "ZH"), ("Korean", "KO"), ("English", "EN")):
            source_combo.addItem(label, code)
        source_column.addWidget(source_label)
        source_column.addWidget(source_combo)
        target_column = QVBoxLayout()
        target_label = QLabel("Target language")
        target_label.setObjectName("dialogLabel")
        target_combo = QComboBox()
        for label, code in (("English", "EN-US"), ("Spanish", "ES"), ("French", "FR"), ("German", "DE"), ("Japanese", "JA")):
            target_combo.addItem(label, code)
        target_column.addWidget(target_label)
        target_column.addWidget(target_combo)
        language_row.addLayout(source_column, 1)
        language_row.addLayout(target_column, 1)
        layout.addLayout(language_row)

        note = QLabel("Choose an installed game's root folder to detect its engine.")
        note.setObjectName("dialogNote")
        note.setWordWrap(True)
        layout.addWidget(note)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_button = QPushButton("Cancel")
        cancel_button.setObjectName("secondaryButton")
        cancel_button.clicked.connect(dialog.reject)
        footer.addWidget(cancel_button)
        create_button = QPushButton("Create project")
        create_button.setObjectName("primaryButton")
        create_button.setEnabled(False)
        footer.addWidget(create_button)
        layout.addLayout(footer)

        state = {"folder": None}

        def browse_folder():
            selected = QFileDialog.getExistingDirectory(dialog, "Choose the game's root folder")
            if not selected:
                return
            root = Path(selected)
            state["folder"] = root
            folder_edit.setText(str(root))
            if not name_edit.text().strip():
                name_edit.setText(root.name.replace("_", " "))
            try:
                adapter = detect_engine(root)
                if adapter is not None:
                    note.setText(f"Detected engine: {adapter.display_name}. Resources will be validated when you create the project.")
                else:
                    note.setText(
                        "No built-in engine was confidently detected. You can still import CSV/JSON strings from Settings."
                    )
            except AmbiguousEngineError as ambiguity:
                names = ", ".join(item.display_name for item in ambiguity.candidates)
                note.setText(f"Possible script engines found: {names}. KotoBridge will ask you to choose the correct parser.")
            except Exception as exc:
                note.setText(f"Folder selected. Engine scan needs further validation: {exc}")
            create_button.setEnabled(True)

        def create_project():
            root = state["folder"]
            project_name = name_edit.text().strip()
            source = source_combo.currentData()
            target = target_combo.currentData()
            if root is None:
                note.setText("Choose the game's root folder first.")
                return
            if not project_name:
                note.setText("Enter a project name.")
                name_edit.setFocus()
                return
            if source == target:
                note.setText("Source and target languages must be different.")
                return
            create_button.setEnabled(False)
            create_button.setText("Scanning…")
            note.setText("Detecting the engine and extracting supported script resources…")
            QApplication.processEvents()
            try:
                try:
                    project = run_in_background(
                        Project.scan,
                        root,
                        project_name=project_name,
                        source_language=source,
                        target_language=target,
                    )
                except AmbiguousEngineError as ambiguity:
                    options = [
                        f"{candidate.display_name}  ({candidate.engine_id})"
                        for candidate in ambiguity.candidates
                    ]
                    selected, accepted = QInputDialog.getItem(
                        dialog,
                        "Choose the game's script engine",
                        "This folder contains shared or generic script extensions. Choose the engine used by this game:",
                        options,
                        0,
                        False,
                    )
                    if not accepted:
                        create_button.setEnabled(True)
                        create_button.setText("Create project")
                        note.setText("Choose the correct engine to continue.")
                        return
                    chosen = ambiguity.candidates[options.index(selected)]
                    project = run_in_background(
                        Project.scan,
                        root,
                        chosen.engine_id,
                        project_name=project_name,
                        source_language=source,
                        target_language=target,
                    )

                self.project = project
                self.project_file = self._new_project_path(project_name)
                self.project.save(self.project_file)
                self._refresh_table()
                self._refresh_recent_projects()
                self._show_editor_page()
                self.status.setText(
                    f"Project created · {project.engine_name} · Original game files were not changed"
                )
                dialog.accept()
            except Exception as exc:
                create_button.setEnabled(True)
                create_button.setText("Create project")
                note.setText(
                    "Project creation failed. The full report is available in the alert's Details section."
                )

                report = str(exc)
                message = QMessageBox(dialog)
                message.setIcon(QMessageBox.Warning)
                message.setWindowTitle("Could not create project")
                message.setText(
                    "KotoBridge detected the engine, but could not find a supported script resource."
                )
                message.setInformativeText(
                    "Open Details for the technical report, or copy it to share for troubleshooting."
                )
                message.setDetailedText(report)
                copy_button = message.addButton(
                    "Copy diagnostics", QMessageBox.ActionRole
                )
                message.addButton(QMessageBox.Ok)
                message.exec()
                if message.clickedButton() is copy_button:
                    QApplication.clipboard().setText(report)
                    note.setText("Diagnostics copied. Paste the report into your message.")

        browse_button.clicked.connect(browse_folder)
        create_button.clicked.connect(create_project)
        dialog.exec()

    def open_translation_queue(self):
        if self.project is not None and self.project_file is not None:
            self._save_project_quietly()
        PROJECT_DIR.mkdir(parents=True, exist_ok=True)
        paths = sorted(
            PROJECT_DIR.glob("*.kotobridge.json"),
            key=lambda item: item.stat().st_mtime if item.exists() else 0,
            reverse=True,
        )
        dialog = QDialog(self)
        dialog.setWindowTitle("Translation queue")
        dialog.setMinimumSize(560, 390)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)

        heading = QLabel("Translation queue")
        heading.setObjectName("dialogHeading")
        layout.addWidget(heading)
        description = QLabel("Choose a saved project to continue translating its pending lines.")
        description.setObjectName("dialogNote")
        description.setWordWrap(True)
        layout.addWidget(description)

        queue_list = QListWidget()
        queue_list.setObjectName("recentProjects")
        layout.addWidget(queue_list, 1)
        pending_by_path: dict[str, int] = {}

        for path in paths:
            try:
                saved = Project.load(path)
                pending = sum(not entry.target.strip() for entry in saved.entries)
                total = len(saved.entries)
                title = saved.project_name or path.stem
                item = QListWidgetItem(
                    f"{title}    ·    {pending:,} pending of {total:,}    ·    {saved.engine_name}"
                )
                item.setToolTip(str(saved.game_folder))
                item.setData(Qt.ItemDataRole.UserRole, str(path))
                queue_list.addItem(item)
                pending_by_path[str(path)] = pending
            except Exception as exc:
                item = QListWidgetItem(f"{path.stem}    ·    Could not read project")
                item.setToolTip(str(exc))
                item.setData(Qt.ItemDataRole.UserRole, str(path))
                queue_list.addItem(item)
                pending_by_path[str(path)] = 0

        if not paths:
            empty = QLabel("No saved projects are in the queue yet. Create a project first.")
            empty.setObjectName("emptyState")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(empty)

        buttons = QHBoxLayout()
        buttons.addStretch()
        close_button = QPushButton("Close")
        close_button.setObjectName("secondaryButton")
        close_button.clicked.connect(dialog.reject)
        buttons.addWidget(close_button)
        start_button = QPushButton("Open & translate")
        start_button.setObjectName("primaryButton")
        start_button.setEnabled(False)
        buttons.addWidget(start_button)
        layout.addLayout(buttons)

        def update_selection():
            item = queue_list.currentItem()
            selected_path = item.data(Qt.ItemDataRole.UserRole) if item else None
            start_button.setEnabled(bool(selected_path and pending_by_path.get(selected_path, 0) > 0))

        def start_selected():
            item = queue_list.currentItem()
            selected_path = item.data(Qt.ItemDataRole.UserRole) if item else None
            if not selected_path or pending_by_path.get(selected_path, 0) <= 0:
                return
            try:
                path = Path(selected_path)
                self.project = Project.load(path)
                self.project_file = path
                self._refresh_table()
                self._show_editor_page()
                dialog.accept()
                self.translate_missing()
            except Exception as exc:
                QMessageBox.warning(dialog, "Could not open queued project", str(exc))

        queue_list.currentItemChanged.connect(lambda *_: update_selection())
        queue_list.itemDoubleClicked.connect(lambda *_: start_selected())
        start_button.clicked.connect(start_selected)
        if queue_list.count():
            first_pending = next(
                (index for index in range(queue_list.count())
                 if pending_by_path.get(str(queue_list.item(index).data(Qt.ItemDataRole.UserRole)), 0) > 0),
                0,
            )
            queue_list.setCurrentRow(first_pending)
        update_selection()
        dialog.exec()

    def open_settings_dialog(self):
        from kotobridge.settings_dialog import SettingsDialog

        dialog = SettingsDialog(self, run_in_background, APP_DIR)
        dialog.exec()
        self._update_provider_controls()
        self._project_languages_changed()

    def show_about(self):
        QMessageBox.about(
            self,
            "About KotoBridge",
            "KotoBridge is a visual-novel translation and patching workbench.\n\n"
            f"{len(ENGINE_DEFINITIONS)} built-in native script parser definitions are included, alongside "
            "Malie System, RPG Maker MV/MZ, Ren’Py, TyranoScript, KiriKiri/KAG and CSV/JSON adapters.\n\n"
            "Engine detection is not a guarantee that every game edition or encrypted archive is supported. "
            "KotoBridge validates resource formats before extracting or rebuilding them, and keeps original game files untouched during project creation.",
        )

    def _project_languages_changed(self, *_args):
        if not self.project:
            return
        self.project.source_language = str(self.source_language.currentData() or "JA")
        self.project.target_language = str(self.target_language.currentData() or "EN-US")
        self.table_model.set_language_headers(self.project.source_language, self.project.target_language)
        if self.project_file is not None:
            self.save_timer.start()

    def _refresh_recent_projects(self):
        if not hasattr(self, "recent_projects"):
            return
        PROJECT_DIR.mkdir(parents=True, exist_ok=True)
        paths = sorted(
            PROJECT_DIR.glob("*.kotobridge.json"),
            key=lambda item: item.stat().st_mtime if item.exists() else 0,
            reverse=True,
        )
        self.recent_projects.clear()
        for path in paths:
            try:
                info = Project.read_summary(path)
                name = info.get("project_name", "")
                detail = (
                    f"{info.get('engine_name', '')}  ·  {info.get('source_language', 'JA')} → {info.get('target_language', 'EN-US')}  ·  "
                    f"{int(info.get('pending', 0)):,} pending / {int(info.get('total', 0)):,} strings"
                )
                tooltip = str(info.get("game_folder", ""))
            except Exception as exc:
                name = path.stem.replace(".kotobridge", "")
                detail = "Project could not be read"
                tooltip = str(exc)
            item = QListWidgetItem(f"{name or 'Translation project'}\n{detail}")
            item.setToolTip(tooltip)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.recent_projects.addItem(item)
        count = len(paths)
        self.recent_count.setText(f"{count:,} saved")
        self.no_projects_label.setVisible(count == 0)
        self.recent_panel.setVisible(count > 0)

    def _open_recent_project(self, item):
        path_value = item.data(Qt.ItemDataRole.UserRole)
        if not path_value:
            return
        try:
            path = Path(path_value)
            self.project = Project.load(path)
            self.project_file = path
            self._refresh_table()
            self.status.setText("Project loaded")
            self._show_editor_page()
        except Exception as exc:
            QMessageBox.warning(self, "Could not open project", str(exc))

    def _update_provider_controls(self):
        if not hasattr(self, "provider"):
            return
        use_deepl = self.provider.currentData() == "deepl"
        if use_deepl:
            has_key = bool(self.api_key.text().strip())
            self.provider_status.setText("DeepL key ✓" if has_key else "Add DeepL key")
            self.provider_status.setToolTip("Open Settings › Providers to add, change or test your DeepL key and see your remaining characters.")
        else:
            self.provider_status.setText("Offline")
            self.provider_status.setToolTip("Argos runs on this PC. Open Settings › Providers to check that your language pair is installed.")
        self.provider.setToolTip(
            "DeepL API; usage is checked before Developer-key requests."
            if use_deepl else
            "Argos runs offline after you install its package and a compatible language pair."
        )

    def choose_folder(self, folder: str | None = None):
        if not isinstance(folder, str) or not folder:
            folder = QFileDialog.getExistingDirectory(self, "Choose a game folder")
        if not folder:
            return
        try:
            try:
                project = run_in_background(Project.scan, Path(folder))
            except AmbiguousEngineError as ambiguity:
                options = [
                    f"{candidate.display_name}  ({candidate.engine_id})"
                    for candidate in ambiguity.candidates
                ]
                selected, accepted = QInputDialog.getItem(
                    self,
                    "Choose the game's script engine",
                    "Some script files use shared or generic extensions. Choose the parser that matches this game's engine:",
                    options,
                    0,
                    False,
                )
                if not accepted:
                    return
                index = options.index(selected)
                project = run_in_background(Project.scan, Path(folder), ambiguity.candidates[index].engine_id)

            self.project = project
            safe_name = self.project.game_folder.name.replace(" ", "_") or "game"
            self.project_file = PROJECT_DIR / f"{safe_name}.kotobridge.json"
            self._refresh_table()
            self._show_editor_page()
            self.status.setText("Extracted safely · Original game files were not changed")
            self.save_project()
            self._warn_existing_translation()
        except Exception as exc:
            try:
                inspection = inspect_malie_game_folder(Path(folder))
            except Exception:
                inspection = None
            if inspection is not None and inspection.engine == "Malie System":
                self._show_malie_scan_error(Path(folder), exc, inspection)
            else:
                QMessageBox.warning(self, "Could not open game", str(exc))


    def _show_malie_scan_error(self, folder: Path, error: Exception, inspection=None):
        inspection = inspection or inspect_malie_game_folder(folder)
        candidate_lines: list[str] = []
        for relative in (inspection.resource_candidates or [])[:18]:
            try:
                candidate = folder.joinpath(*PurePosixPath(relative).parts)
                size = candidate.stat().st_size
                with candidate.open("rb") as stream:
                    header = stream.read(16)
                candidate_lines.append(
                    f"  • {relative}  ({size:,} bytes; header {header.hex(' ') or 'empty'})"
                )
            except OSError:
                candidate_lines.append(f"  • {relative}  (could not read metadata)")

        archive_names = inspection.data_archives or []
        exec_names = inspection.loose_exec_files or []
        lines = [
            "KotoBridge identified Malie System from the game's executable, but could not extract a supported script resource.",
            "",
            f"Game folder: {folder}",
            f"Data folder: {'found' if inspection.has_data_directory else 'not found'}",
            f"Loose EXEC-name candidates: {len(exec_names)}",
            f"Possible archive/container candidates: {len(archive_names)}",
        ]
        if exec_names:
            lines.extend(["", "Loose EXEC candidates:"] + [f"  • {name}" for name in exec_names[:12]])
        if archive_names:
            lines.extend(["", "Archive candidates:"] + [f"  • {name}" for name in archive_names[:18]])
        if candidate_lines:
            lines.extend(
                ["", "Other possible resource containers (not assumed to be archives):"]
                + candidate_lines
            )
        if inspection.notes:
            lines.extend(["", "Inspection notes:"] + [f"  • {note}" for note in inspection.notes[:8]])

        lines.extend([
            "",
            "What this means:",
            "• Executable detection succeeded; script extraction did not.",
            "• This build reads loose EXEC files, unencrypted LIB/LIBU, and encrypted LIBP/LIBU archives that pass a matching game-profile validation.",
            "• The Kaminoyu Camellia profile is tested against both encrypted LIBP and LIBU when the selected game folder is named Kaminoyu; other unknown encryption profiles are not guessed or rewritten.",
            "• No original game files were changed.",
            "• If the archives are encrypted with a key KotoBridge does not know, use 'Find key from running game' below: start the game, then let KotoBridge look for the key in its memory and prove it against your own files.",
            "",
            "Select the installed game directory that contains both the executable and its data resources. A disc-image folder or only the executable is not enough.",
            "",
            f"Underlying parser message: {error}",
        ])
        details = "\n".join(lines)
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("Malie detected · scripts not readable")
        dialog.setText(
            "KotoBridge identified Malie System, but none of the discovered resources passed script-format validation."
        )
        dialog.setInformativeText(
            "Engine detection succeeded; script extraction did not. Expand Details to see the resource inventory and signatures."
        )
        dialog.setDetailedText(details)
        live_button = dialog.addButton("Find key from running game…", QMessageBox.ButtonRole.ActionRole)
        dump_button = dialog.addButton("Find key from memory dump…", QMessageBox.ButtonRole.ActionRole)
        copy_button = dialog.addButton("Copy diagnostics", QMessageBox.ButtonRole.ActionRole)
        dialog.addButton(QMessageBox.StandardButton.Close)
        dialog.exec()
        clicked = dialog.clickedButton()
        if clicked is copy_button:
            QApplication.clipboard().setText(details)
        elif clicked is live_button:
            self._find_malie_key(folder, inspection, live=True)
        elif clicked is dump_button:
            self._find_malie_key(folder, inspection, live=False)

    def _find_malie_key(self, folder: Path, inspection, live: bool):
        names = list(dict.fromkeys((inspection.data_archives or []) + (inspection.resource_candidates or [])))
        archives = []
        for relative in names:
            candidate = folder.joinpath(*PurePosixPath(relative).parts)
            if candidate.is_file() and not candidate.is_symlink() and candidate.suffix.casefold() in (".dat", ".bin", ".lib", ".libp", ".libu"):
                archives.append(candidate)
        pid = dump = None
        if live:
            exe_name = Path(inspection.executable).name.casefold() if inspection.executable else ""
            processes = sorted(
                {(n, p) for n, p in malie_keyfinder.list_processes() if n.casefold().endswith(".exe")},
                key=lambda item: (item[0].casefold() != exe_name, item[0].casefold()),
            )
            if not processes:
                QMessageBox.information(self, "Find key", "No running processes could be listed. This feature needs Windows.")
                return
            labels = [f"{n}  (PID {p})" for n, p in processes]
            choice, ok = QInputDialog.getItem(
                self, "Find key from running game",
                "Start the game first and leave it at its title screen, then pick its process.\n"
                "The game's memory is only read; nothing is changed.",
                labels, 0, False,
            )
            if not ok:
                return
            pid = processes[labels.index(choice)][1]
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Choose a memory dump", "",
                "Memory dumps (*.dmp *.DMP *.mdmp *.bin *.raw);;All files (*)",
            )
            if not path:
                return
            dump = Path(path)

        progress = QProgressDialog("Looking for the key…", "Cancel", 0, 100, self)
        progress.setWindowTitle("Find key")
        progress.setMinimumDuration(0)
        progress.setWindowModality(Qt.WindowModality.WindowModal)

        def on_progress(done: int, total: int, message: str):
            progress.setLabelText(message)
            progress.setValue(min(99, int(done * 100 / max(1, total))))
            QApplication.processEvents()

        try:
            result = malie_keyfinder.find_malie_key(
                archives, dump=dump, pid=pid, progress=on_progress, cancelled=progress.wasCanceled,
            )
        except Exception as exc:
            progress.close()
            QMessageBox.warning(self, "Find key", str(exc))
            return
        progress.close()
        if result is None:
            QMessageBox.information(
                self, "Key not found",
                "No key in that memory matched your archives.\n\n"
                "Make sure the game was running and past its title screen, and that the archives are "
                "Camellia-encrypted. Newer 'CFI' protected games need a different key type.",
            )
            return
        proof = (
            f"Fully opened: {', '.join(result.verified_archives)}"
            if result.verified_archives
            else "The header decrypted correctly; the index will be checked when you open the game."
        )
        answer = QMessageBox.question(
            self, "Key found",
            f"A key matching {', '.join(result.matched_archives)} was found.\n{proof}\n\n"
            f"Save it as '{malie_keyfinder.PROFILE_FILE}' in the game folder? "
            "This adds one small file and does not change any original game file.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            saved = malie_keyfinder.write_profile(folder, result)
        except Exception as exc:
            QMessageBox.warning(self, "Find key", str(exc))
            return
        self.status.setText(f"Key saved to {saved.name}")
        self.choose_folder(str(folder))

    def import_strings_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import strings", "", "Translation files (*.csv *.json)")
        if not path:
            return
        try:
            self.project = Project.scan_file(Path(path))
            self.project_file = self._new_project_path(self.project.project_name)
            self.project.save(self.project_file)
            self._refresh_table()
            self._refresh_recent_projects()
            self._show_editor_page()
            self.status.setText("Imported structured strings · Original file is unchanged")
            self.save_project()
        except Exception as exc:
            QMessageBox.warning(self, "Could not import file", str(exc))

    def import_patch(self):
        if not self.project:
            self.open_project()
            if not self.project:
                return
        path, _ = QFileDialog.getOpenFileName(self, "Import KotoBridge translation data", "", "KotoBridge patches (*.kbpatch)")
        if not path:
            return
        try:
            matched, unmatched = self.project.apply_patch(Path(path))
            self._refresh_table()
            self._save_project_quietly()
            QMessageBox.information(
                self, "Translation data imported",
                f"Imported {matched:,} translated lines.\n{unmatched:,} lines did not match this game version and were skipped.\n\nNo game files were changed."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Could not import translation data", str(exc))

    def export_patch(self):
        if not self.project:
            QMessageBox.information(self, "No project", "Open a game project first.")
            return
        project_name = self.project.project_name
        default_path = str(PROJECT_DIR / f"{project_name}_{self.target_language.currentData().lower()}.kbpatch")
        path, _ = QFileDialog.getSaveFileName(self, "Export translation data (not an installable game patch)", default_path, "KotoBridge patches (*.kbpatch)")
        if not path:
            return
        try:
            patch_path = Path(path)
            if patch_path.suffix.lower() != ".kbpatch":
                patch_path = patch_path.with_suffix(".kbpatch")
            self.project.export_patch(patch_path, self.target_language.currentData())
            QMessageBox.information(
                self, "Translation data exported",
                f"Translation data package saved to:\n{patch_path}\n\nOnly translated strings and their source identifiers are included. No game assets, scripts, audio, or images are packaged."
            )
            self.status.setText(f"Translation data exported · {patch_path.name}")
        except Exception as exc:
            QMessageBox.warning(self, "Patch export failed", str(exc))

    def export_game_patch(self):
        if not self.project:
            QMessageBox.information(self, "No project", "Open a game folder first.")
            return
        project_name = self.project.project_name or "visual_novel"
        default_path = str(PROJECT_DIR / f"{project_name}_{self.target_language.currentData().lower()}_patch.zip")
        path, _ = QFileDialog.getSaveFileName(
            self, "Build installable translation patch", default_path, "ZIP translation patches (*.zip)"
        )
        if not path:
            return
        try:
            patch_path = Path(path)
            if patch_path.suffix.lower() != ".zip":
                patch_path = patch_path.with_suffix(".zip")
            output, count = self.project.export_game_patch(patch_path, self.target_language.currentData())
            QMessageBox.information(
                self, "Game patch built",
                f"Installable patch saved to:\n{output}\n\n"
                f"It contains {count:,} changed game files only. Unchanged game assets and executables are not included. "
                "Back up the matching game before applying it."
            )
            self.status.setText(f"Installable patch built · {output.name} · {count:,} changed files")
        except Exception as exc:
            QMessageBox.warning(self, "Game patch failed", str(exc))

    def apply_game_patch_zip(self):
        patch_file, _ = QFileDialog.getOpenFileName(
            self, "Select installable KotoBridge patch", "", "ZIP translation patches (*.zip)"
        )
        if not patch_file:
            return
        game_folder = QFileDialog.getExistingDirectory(self, "Select the matching original game folder")
        if not game_folder:
            return
        answer = QMessageBox.question(
            self,
            "Apply translation patch?",
            "KotoBridge will verify the game's original file hashes, back up every file it changes, "
            "and then apply the patch. Close the game before continuing.\n\n"
            "The original game folder will be modified. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = apply_installable_patch(Path(patch_file), Path(game_folder))
            QMessageBox.information(
                self,
                "Patch applied",
                f"Applied {result.files_applied:,} files successfully.\n\n"
                f"Backup created at:\n{result.backup_folder}\n\n"
                "Keep this backup until you have tested the translated game.",
            )
            self.status.setText(f"Patch applied · {result.files_applied:,} files · Backup created")
        except Exception as exc:
            QMessageBox.warning(self, "Patch not applied", str(exc))

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open KotoBridge project", str(PROJECT_DIR), "KotoBridge project (*.kotobridge.json)")
        if not path:
            return
        try:
            self.project = Project.load(Path(path))
            self.project_file = Path(path)
            self._refresh_table()
            self._show_editor_page()
            self.status.setText("Project loaded")
        except Exception as exc:
            QMessageBox.warning(self, "Could not open project", str(exc))

    def _refresh_table(self):
        if not self.project:
            return
        project_name = self.project.project_name
        self._set_combo_data(self.source_language, self.project.source_language)
        self._set_combo_data(self.target_language, self.project.target_language)
        self.project_heading.setText(project_name or "Translation project")
        self.project_subtitle.setText(str(self.project.game_folder))
        self.engine_label.setText(self.project.engine_name)

        keep = self._detail_index
        self.table.selectionModel().blockSignals(True)
        self.table_model.set_entries(self.project.entries)
        self.table_model.set_language_headers(
            str(self.source_language.currentData()), str(self.target_language.currentData()))
        self.table.selectionModel().blockSignals(False)
        self._entry_delegate.clear_cache()
        # Games without speaker data used to waste 132px on a column of dashes.
        has_speakers = any("Speaker: " in entry.context for entry in self.project.entries)
        self.table.setColumnHidden(2, not has_speakers)
        self._refresh_file_tree()
        self._apply_filter()
        self._refresh_stats()
        if keep is not None and not self._select_entry(keep):
            self.detail_pane.set_enabled(False)
            self._detail_index = None
        elif keep is None and self.table_model.rowCount():
            self.table.selectRow(0)

    def _refresh_stats(self):
        """Cheap counters: header text, filter chips, overall bar and per-file progress."""
        if not self.project:
            return
        entries = self.project.entries
        translated = edited = failed = 0
        file_counts: dict[str, list[int]] = {}
        for entry in entries:
            done = bool(entry.target.strip())
            values = file_counts.setdefault(entry.file, [0, 0])
            values[1] += 1
            if done:
                translated += 1
                values[0] += 1
                if getattr(entry, "status", "") == "edited":
                    edited += 1
            elif getattr(entry, "status", "") == "failed":
                failed += 1
        total = len(entries)
        pending = total - translated
        percent = round(translated * 100 / total) if total else 0
        self.count_label.setText(f"{total:,} lines · {translated:,} translated ({percent}%) · {pending:,} pending")
        if not getattr(self, "_worker", None):
            self.progress.setValue(percent)
        counts = {"all": total, "pending": pending, "translated": translated - edited, "edited": edited, "failed": failed}
        labels = {"all": "All", "pending": "Pending", "translated": "Translated", "edited": "Edited", "failed": "Failed"}
        for key, button in self.status_buttons.items():
            button.setText(f"{labels[key]}  {counts[key]:,}")
        folder_counts: dict[str, list[int]] = {}
        for relative, (done, count) in file_counts.items():
            prefix: list[str] = []
            for part in PurePosixPath(relative).parts[:-1]:
                prefix.append(part)
                bucket = folder_counts.setdefault("/".join(prefix), [0, 0])
                bucket[0] += done
                bucket[1] += count
        for (kind, value), (item, text, bar) in self._tree_progress.items():
            if kind == "all":
                done, count = translated, total
            elif kind == "folder":
                done, count = folder_counts.get(value, [0, 0])
            else:
                done, count = file_counts.get(value, [0, 0])
            text.setText(f"{round(done * 100 / count)}%" if count else "—")
            text.setToolTip(f"{done:,} of {count:,} translated")
            item.setToolTip(0, f"{item.text(0)}: {done:,} of {count:,} translated")
            bar.setValue(round(done * 100 / max(count, 1)))
            item.setForeground(0, QColor(self._c("#5553c7")) if count and done == count else QColor(self._c("#42434f")))

    def _refresh_file_tree(self):
        self.file_tree.blockSignals(True)
        self.file_tree.clear()
        self._tree_progress = {}

        files = sorted({entry.file for entry in self.project.entries}, key=str.casefold)

        def add_row(parent, label: str, key: tuple[str, str], expanded: bool = False):
            item = QTreeWidgetItem(parent, [label, ""])
            item.setData(0, Qt.ItemDataRole.UserRole, key)
            item.setToolTip(0, label)
            item.setExpanded(expanded)

            progress_cell = QWidget(self.file_tree)
            progress_layout = QHBoxLayout(progress_cell)
            progress_layout.setContentsMargins(0, 0, 6, 0)
            progress_layout.setSpacing(6)
            progress_text = QLabel("", progress_cell)
            progress_text.setObjectName("treeProgressText")
            progress_text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            progress_bar = QProgressBar(progress_cell)
            progress_bar.setObjectName("treeProgressBar")
            progress_bar.setRange(0, 100)
            progress_bar.setTextVisible(False)
            progress_bar.setFixedSize(34, 5)
            progress_layout.addStretch()
            progress_layout.addWidget(progress_text)
            progress_layout.addWidget(progress_bar)
            self.file_tree.setItemWidget(item, 1, progress_cell)
            self._tree_progress[key] = (item, progress_text, progress_bar)
            return item

        root = add_row(self.file_tree, "All files", ("all", ""), expanded=True)
        folder_nodes: dict[str, QTreeWidgetItem] = {}
        for relative in files:
            parts = PurePosixPath(relative).parts or (relative,)
            parent = root
            prefix: list[str] = []
            for part in parts[:-1]:
                prefix.append(part)
                key = "/".join(prefix)
                if key not in folder_nodes:
                    folder_nodes[key] = add_row(parent, part, ("folder", key), expanded=False)
                parent = folder_nodes[key]
            add_row(parent, parts[-1], ("file", relative))

        self.file_tree.expandToDepth(1)
        self.file_tree.setCurrentItem(root)
        self._file_filter = None
        self.file_tree.blockSignals(False)
        self._refresh_stats()

    def _file_selection_changed(self):
        items = self.file_tree.selectedItems()
        if not items:
            self._file_filter = None
        else:
            data = items[0].data(0, Qt.ItemDataRole.UserRole)
            if not data or data[0] == "all":
                self._file_filter = None
            else:
                self._file_filter = (data[0], data[1])
        self._apply_filter()

    def _set_status_filter(self, status: str):
        self._status_filter = status
        button = self.status_buttons.get(status)
        if button:
            button.setChecked(True)
        self._apply_filter()

    def _apply_filter(self, *_args):
        if not self.project:
            return
        self._filter_timer.stop()
        keep = self._detail_index
        self.table.selectionModel().blockSignals(True)
        self.table_model.apply_filter(self.filter_edit.text(), self._status_filter, self._file_filter)
        self.table.selectionModel().blockSignals(False)
        shown, total = self.table_model.rowCount(), self.table_model.entry_count()
        if shown != total:
            self.status.setText(f"Showing {shown:,} of {total:,} lines")
        elif self.status.text().startswith("Showing "):
            self.status.setText("Ready · Original game files are never edited")
        if keep is not None and self._select_entry(keep, scroll=False):
            return
        if shown:
            self.table.selectRow(0)
        else:
            self.detail_pane.set_enabled(False)
            self._detail_index = None

    # ---- selection and editing ---------------------------------------------
    def _select_entry(self, global_index: int, scroll: bool = True) -> bool:
        view_row = self.table_model.view_row(global_index)
        if view_row is None:
            return False
        self.table.selectRow(view_row)
        self.table.setCurrentIndex(self.table_model.index(view_row, 3))
        if scroll:
            self.table.scrollTo(self.table_model.index(view_row, 3), QAbstractItemView.ScrollHint.PositionAtCenter)
        return True

    def _current_row_changed(self, current, _previous):
        if not self.project or not current.isValid():
            return
        global_index = self.table_model.global_index(current.row())
        self._detail_index = global_index
        entry = self.project.entries[global_index]
        self.detail_pane.load(entry, global_index, current.row(), self.table_model.rowCount(), entry.file)

    def _step_row(self, delta: int):
        current = self.table.currentIndex()
        row = (current.row() if current.isValid() else -1) + delta
        if 0 <= row < self.table_model.rowCount():
            self.table.selectRow(row)
            self.table.setCurrentIndex(self.table_model.index(row, 3))
            self.table.scrollTo(self.table_model.index(row, 3))
            if self.detail_pane.editor.hasFocus() or delta > 0:
                self.detail_pane.focus_editor()

    def _detail_text_edited(self, text: str):
        if not self.project or self._detail_index is None:
            return
        entry = self.project.entries[self._detail_index]
        if entry.target == text:
            return
        entry.target = text
        entry.status = "edited" if text.strip() else "untranslated"
        self.table_model.entry_changed(self._detail_index)
        self._stats_timer.start()
        if self.project_file is not None:
            self.save_timer.start()

    def go_to_line(self):
        if not self.project or not self.project.entries:
            return
        line, accepted = QInputDialog.getInt(
            self, "Go to line", "Line number:",
            1, 1, len(self.project.entries), 1,
        )
        if not accepted:
            return
        self._set_status_filter("all")
        self.filter_edit.clear()
        self.file_tree.setCurrentItem(self.file_tree.topLevelItem(0))
        self._apply_filter()
        self._select_entry(line - 1)

    def find_replace(self):
        if not self.project:
            return
        find_text, accepted = QInputDialog.getText(
            self, "Find and replace", "Find in translations:"
        )
        if not accepted or not find_text:
            return
        replace_text, accepted = QInputDialog.getText(
            self, "Find and replace", f"Replace {find_text!r} with:"
        )
        if not accepted:
            return
        changed = 0
        for entry in self.project.entries:
            if find_text in entry.target:
                entry.target = entry.target.replace(find_text, replace_text)
                entry.status = "edited" if entry.target.strip() else "untranslated"
                changed += 1
        self._refresh_table()
        self._save_project_quietly()
        self.status.setText(f"Replaced text in {changed:,} translations")

    def _save_project_quietly(self):
        if not self.project or self.project_file is None:
            return
        try:
            self.project.save(self.project_file)
            self.status.setText(f"Auto-saved · {self.project_file.name}")
        except Exception as exc:
            self.status.setText(f"Auto-save failed: {exc}")

    def save_project(self):
        if not self.project:
            return
        if self.project_file is None:
            default_path = self._new_project_path(self.project.project_name)
            path, _ = QFileDialog.getSaveFileName(
                self, "Save project", str(default_path), "KotoBridge project (*.kotobridge.json)"
            )
            if not path:
                return
            self.project_file = Path(path)
        self.project.save(self.project_file)
        self._refresh_recent_projects()
        self.status.setText(f"Saved · {self.project_file.name}")

    def edit_glossary(self):
        if not self.project:
            QMessageBox.information(self, "No project", "Open a game project first.")
            return
        current = "\n".join(f"{source} = {target}" for source, target in self.project.glossary.items())
        glossary_text, accepted = QInputDialog.getMultiLineText(
            self, "Project glossary",
            "One term per line, using Source = Preferred English. These preferred names are supplied with translation requests:",
            current,
        )
        if not accepted:
            return
        glossary: dict[str, str] = {}
        for line in glossary_text.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if "=" not in line:
                QMessageBox.warning(self, "Invalid glossary line", f"Use Source = Translation format:\n{line}")
                return
            source_term, target_term = line.split("=", 1)
            source_term, target_term = source_term.strip(), target_term.strip()
            if source_term and target_term:
                glossary[source_term] = target_term
        self.project.glossary = glossary
        style_notes, style_accepted = QInputDialog.getMultiLineText(
            self, "Translation style guide",
            "Optional instructions for the selected translator (character voice, name romanization, tone, punctuation):",
            self.project.style_notes,
        )
        if style_accepted:
            self.project.style_notes = style_notes.strip()
        self._save_project_quietly()
        self.glossary_button.setText(f"Glossary ({len(glossary)})")
        self.status.setText(f"Project translation rules saved · {len(glossary)} glossary terms")

    def save_api_key(self):
        key = self.api_key.text().strip()
        if not key:
            QMessageBox.information(self, "No key", "Paste your DeepL API key first. Unmarked keys are checked against DeepL's free Developer allowance before translation.")
            return
        try:
            import keyring
            keyring.set_password("KotoBridge", "deepl", key)
            self.status.setText("DeepL key saved in your system credential store")
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Secure storage unavailable",
                f"Could not save the key securely. You can still paste it for this session or set DEEPL_AUTH_KEY.\n\n{exc}",
            )

    def _make_translator(self):
        kind = self.provider.currentData()
        if kind == "deepl":
            key = self.api_key.text().strip() or os.environ.get("DEEPL_AUTH_KEY", "")
            if not key:
                try:
                    import keyring
                    key = keyring.get_password("KotoBridge", "deepl") or ""
                except Exception:
                    key = ""
            return DeepLTranslator(key)
        if kind == "argos":
            return ArgosTranslator()
        raise ValueError("Choose a supported translation provider.")

    def translate_missing(self):
        # While a run is active this button is "Stop".
        if self._worker is not None:
            self._worker.cancel()
            self.translate_button.setEnabled(False)
            self.status.setText("Stopping after the current batch…")
            return
        if not self.project:
            QMessageBox.information(self, "No project", "Open a supported game folder first.")
            return
        source = self.source_language.currentData()
        target = self.target_language.currentData()
        if source == target:
            QMessageBox.warning(self, "Language mismatch", "Source and target languages must be different.")
            return
        pending = [entry for entry in self.project.entries if not entry.target.strip()]
        if not pending:
            QMessageBox.information(self, "Nothing to translate", "Every extracted string already has a translation.")
            return
        try:
            translator = self._make_translator()
        except Exception as exc:
            QMessageBox.warning(self, "Provider setup", str(exc))
            return

        max_characters = None
        if isinstance(translator, DeepLTranslator):
            max_characters = self._check_deepl_allowance(translator, source)
            if max_characters == 0:
                return

        self.translate_button.setText("■  Stop")
        self.status.setText(f"Preparing {len(pending):,} strings…")
        self.progress.setValue(0)
        self._memory = TranslationMemory(APP_DIR / "translation-memory.sqlite3")
        self._service = TranslationService(
            translator, self._memory,
            glossary=self.project.glossary,
            style_notes=self.project.style_notes,
            smart_cleanup=self.smart_cleanup_action.isChecked(),
        )
        # Pass all rows so the translator can read neighboring dialogue as context;
        # already translated rows are skipped by the service.
        worker = TranslationWorker(self._service, self.project.entries, source, target, max_characters)
        worker.signals.progress.connect(self._translation_progress)
        worker.signals.finished.connect(self._translation_finished)
        worker.signals.failed.connect(self._translation_failed)
        worker.signals.quota.connect(lambda message: self._translation_failed(message, "DeepL allowance used up"))
        self._worker = worker
        self._live_timer.start()
        if self.project_file is not None:
            self._autosave_timer.start()
        self.thread_pool.start(worker)

    def _check_deepl_allowance(self, translator: DeepLTranslator, source: str = "JA"):
        """Ask DeepL what is left (free, uses no quota) before sending anything.

        Returns the number of characters that may be sent, ``None`` for "no limit known / fine",
        or ``0`` when the run should not start.
        """
        self._allowance_error = False
        try:
            remaining = run_in_background(translator.remaining_characters)
            needed = run_in_background(
                estimate_characters, self.project.entries, source, self.smart_cleanup_action.isChecked())
        except Exception as exc:
            self._allowance_error = True
            QMessageBox.warning(self, "Could not check your DeepL allowance", str(exc))
            return 0
        if remaining <= 0:
            QMessageBox.warning(
                self, "DeepL allowance used up",
                "Your DeepL key has no characters left this billing period, so nothing was sent.\n\n"
                "Free keys get 500,000 characters per month, shared with every app that uses the key "
                "(RuneTranslate, browser extensions and so on). Options:\n"
                "• wait for the monthly reset (DeepL shows the date in your account),\n"
                "• switch to the offline Argos provider, or\n"
                "• use a key from a DeepL plan with more characters.",
            )
            return 0
        if needed <= remaining:
            return None
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Not enough DeepL characters for everything")
        box.setText(
            f"This project needs about {needed:,} characters, and your DeepL key has {remaining:,} left."
        )
        box.setInformativeText(
            "KotoBridge can translate as many lines as fit and stop cleanly before going over. "
            "Repeated lines and punctuation-only lines are never sent, and anything already in "
            "your local memory is reused for free."
        )
        go = box.addButton(f"Translate what fits ({remaining:,} characters)", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not go:
            self._allowance_error = True
            return 0
        return remaining

    def add_engine_text(self):
        """Add the game executable's menus and message boxes to the project as extra rows."""
        if not self.project:
            QMessageBox.information(self, "No project", "Open a game folder first.")
            return
        exes = sorted(self.project.game_folder.glob("*.exe"))
        start = str(exes[0]) if exes else str(self.project.game_folder)
        chosen, _ = QFileDialog.getOpenFileName(self, "Choose the game's .exe", start, "Programs (*.exe)")
        if not chosen:
            return
        exe = Path(chosen)
        try:
            found = run_in_background(extract_exe_text, exe, exe.name, self.project.source_language)
        except Exception as exc:
            QMessageBox.warning(self, "Could not read the executable", str(exc))
            return
        known = {entry.entry_id for entry in self.project.entries}
        fresh = [entry for entry in found if entry.entry_id not in known]
        if not found:
            QMessageBox.information(self, "No engine text found",
                                    f"{exe.name} has no menus or messages in {self.project.source_language} to translate.")
            return
        self.project.entries.extend(fresh)
        self._refresh_table()
        self.save_project()
        self.status.setText(f"Added {len(fresh):,} engine strings from {exe.name} · menus and message boxes")
        QMessageBox.information(
            self, "Engine text added",
            f"Added {len(fresh):,} strings from {exe.name}: the window menu and message boxes.\n\n"
            "Translate them like any other line. When you are done, use More › Export translated .exe copy. "
            "The original .exe is never modified.")

    def export_engine_exe(self):
        if not self.project:
            QMessageBox.information(self, "No project", "Open a game folder first.")
            return
        rows = [entry for entry in self.project.entries if is_exe_entry(entry)]
        done = [entry for entry in rows if entry.target.strip() and entry.target != entry.source]
        if not done:
            QMessageBox.information(self, "Nothing to export",
                                    "Add the engine text first (More › Add engine text…) and translate some of it.")
            return
        name = str(done[0].locator[1])
        original = self.project.game_folder / name
        if not original.is_file():
            chosen, _ = QFileDialog.getOpenFileName(self, f"Locate the original {name}", str(self.project.game_folder), "Programs (*.exe)")
            if not chosen:
                return
            original = Path(chosen)
        target, _ = QFileDialog.getSaveFileName(self, "Save the translated copy as", str(Path.home() / name), "Programs (*.exe)")
        if not target:
            return
        try:
            count = run_in_background(write_translated_exe, original, Path(target), rows)
        except (ExeTextError, OSError) as exc:
            QMessageBox.warning(self, "Could not write the translated .exe", str(exc))
            return
        self.status.setText(f"Wrote translated copy · {Path(target).name} · {len(done):,} strings")
        QMessageBox.information(
            self, "Translated .exe written",
            f"Saved {Path(target).name} with {len(done):,} translated strings ({count} resources rewritten).\n\n"
            "Copy it over the game's .exe yourself after keeping a backup. KotoBridge never changes the original.")

    def show_cleanup_report(self):
        if not self.project:
            QMessageBox.information(self, "No project", "Open a game folder first.")
            return
        source = self.source_language.currentData()
        smart = self.smart_cleanup_action.isChecked()
        info = run_in_background(analyze_entries, self.project.entries, source, smart)
        lines = [
            f"Lines that will be sent: {info['to_send']:,} ({info['unique']:,} unique)",
            f"Characters a provider would bill: about {info['billed_characters']:,}",
        ]
        if info["naive_characters"] > info["billed_characters"]:
            lines.append(f"(Without cleanup this project looks like {info['naive_characters']:,} characters.)")
        if info["skipped"]:
            lines.append("")
            lines.append("Kept as-is, never sent:")
            for reason, count in sorted(info["skipped"].items(), key=lambda item: -item[1]):
                lines.append(f"  • {count:,} × {SKIP_REASONS.get(reason, reason)}")
        if not smart:
            lines.append("\nSmart cleanup is switched off in the More menu.")
        QMessageBox.information(self, "What KotoBridge will send", "\n".join(lines))

    def _warn_existing_translation(self):
        """Tell the person if a script archive already looks translated (e.g. another patch)."""
        if not self.project:
            return
        source = self.project.source_language
        per_file: dict[str, list[int]] = {}
        for entry in self.project.entries:
            if entry.locator and entry.locator[-1] in ("Name", "Select"):
                continue
            stats = per_file.setdefault(entry.file, [0, 0])
            stats[1] += 1
            if skip_reason(entry.source, source) == "already_chinese":
                stats[0] += 1
        flagged = [(name, hits, total) for name, (hits, total) in per_file.items() if total >= 20 and hits / total >= 0.5]
        if flagged:
            detail = "\n".join(f"  • {name}: {hits:,} of {total:,} lines" for name, hits, total in flagged)
            QMessageBox.information(
                self, "This game already contains a Chinese translation",
                "These files already look translated into Chinese:\n\n" + detail +
                "\n\nKotoBridge will leave those lines alone. If an existing patch was installed over the game, "
                "restore the original files first, otherwise the old translation can override yours in-game.")

    def _live_refresh(self):
        """Show finished lines while the run is still going, instead of only at the very end."""
        if self._worker is None:
            return
        self.table_model.refresh_all()
        self._stats_timer.start()

    def _finish_run(self):
        self._live_timer.stop()
        self._autosave_timer.stop()
        self.translate_button.setText("▶  Translate")
        self.translate_button.setEnabled(True)
        self._worker = None
        if self._memory is not None:
            self._memory.close()
            self._memory = None

    def _translation_progress(self, done: int, total: int):
        self.progress.setValue(round(done * 100 / max(total, 1)))
        self.status.setText(f"Translated {done:,} / {total:,}")

    def _translation_finished(self, result):
        service = self._service
        self._finish_run()
        self._refresh_table()
        self.save_project()
        translated, cached = result
        parts = [f"{translated:,} new translations", f"{cached:,} from local memory"]
        if service is not None:
            if service.duplicate_count:
                parts.append(f"{service.duplicate_count:,} repeated lines sent only once")
            if service.skipped_count:
                parts.append(f"{service.skipped_count:,} lines kept as-is (nothing to translate)")
            if service.failed_count:
                parts.append(f"{service.failed_count:,} rejected (see the Failed filter)")
        if service is not None and service.cancelled:
            headline = "Stopped"
        elif service is not None and service.stop_reason:
            headline = "Stopped at your allowance"
        else:
            headline = "Finished"
            self.progress.setValue(100)
        billed = getattr(getattr(service, "translator", None), "billed_characters", 0) if service else 0
        if billed:
            parts.append(f"DeepL billed {billed:,} characters")
        self.status.setText(f"{headline} · " + " · ".join(parts))
        if service is not None and service.failed_count:
            QMessageBox.information(
                self, "Some lines were rejected",
                f"{service.failed_count:,} lines came back with their game codes or variables changed, "
                "so KotoBridge left them untouched to protect the game script. They are marked Failed: "
                "use the Failed filter to translate them by hand or run Translate again.",
            )

    def _translation_failed(self, message: str, title: str = "Translation failed"):
        self._finish_run()
        self._refresh_table()
        self._save_project_quietly()
        self.status.setText("Translation stopped · work so far was saved")
        QMessageBox.warning(self, title, message)

    def export_project(self):
        if not self.project:
            QMessageBox.information(self, "No project", "Open a supported game folder first.")
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose where to create the translated copy")
        if not parent:
            return
        try:
            target = self.target_language.currentData()
            project_name = self.project.project_name
            folder_name = f"{self._safe_project_file_name(project_name)}_{target.lower()}_translated"
            output_path = Path(parent) / folder_name
            self.project.export(output_path, target)
            QMessageBox.information(self, "Export complete", f"A translated copy was created at:\n{output_path}\n\nThe original game folder was not modified.")
            self.status.setText(f"Export complete · {output_path.name} · Original untouched")
        except Exception as exc:
            QMessageBox.warning(self, "Export failed", str(exc))

    def closeEvent(self, event):
        if self._worker is not None:
            self._worker.cancel()
        if self.project and self.project_file:
            self.save_timer.stop()
            self._save_project_quietly()
        super().closeEvent(event)


def launch():
    app = QApplication(sys.argv)
    app.setApplicationName("KotoBridge")
    app.setWindowIcon(branding.app_icon())
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
