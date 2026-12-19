"""Fast, readable translation editor widgets.

* :class:`EntryTableModel` – a virtual model over the project entries (tens of thousands of
  rows stay instant because nothing is materialised per row and filtering never touches widgets).
* :class:`EntryDelegate` – paints each row: status pill, speaker avatar, and source/translation
  text with game control codes drawn as small chips instead of raw ``\\a\\6`` noise.
* :class:`DetailPane` – a focused editor for the selected line (source on the left, translation
  on the right) with a live control-code check.
"""
from __future__ import annotations

import hashlib

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen,
    QSyntaxHighlighter, QTextCharFormat, QTextDocument,
)
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QStyle, QStyledItemDelegate,
    QTextBrowser, QVBoxLayout, QWidget,
)

from kotobridge import textcodes

ROW_HEIGHT = 78
EntryRole = Qt.ItemDataRole.UserRole
IndexRole = Qt.ItemDataRole.UserRole + 1

COLUMNS = ("#", "STATUS", "SPEAKER", "SOURCE", "TRANSLATION")

# --------------------------------------------------------------------------- palette

_LIGHT = {
    "bg": "#ffffff", "alt": "#fafafc", "sel": "#f0efff", "hover": "#f7f7fb", "line": "#eeeef2",
    "text": "#2b2c38", "muted": "#8a8d99", "accent": "#5b58d6", "card": "#f7f8fc", "card_line": "#e5e7ef",
    "ctrl_bg": "#ece9ff", "ctrl_fg": "#5a46c9", "name_bg": "#fde6f0", "name_fg": "#b02a6b",
    "var_bg": "#e2f2ff", "var_fg": "#1b6ea8", "tag_bg": "#fff0d6", "tag_fg": "#9a5b00",
    "empty_bg": "#eef0f5", "empty_fg": "#6b7287",
    "st_translated": ("#16724f", "#e2f6ec"), "st_edited": ("#8a5a0b", "#fff2d9"),
    "st_pending": ("#6b7287", "#eff0f6"), "st_failed": ("#b42318", "#fde7e5"),
    "warn": "#c2410c", "ok": "#15803d",
}
_DARK = {
    "bg": "#16171c", "alt": "#1a1b21", "sel": "#25244d", "hover": "#1d1f27", "line": "#262833",
    "text": "#e3e4ec", "muted": "#8f94a8", "accent": "#9a96ff", "card": "#1c1e26", "card_line": "#2e303b",
    "ctrl_bg": "#312d68", "ctrl_fg": "#c9c4ff", "name_bg": "#4b2139", "name_fg": "#ffa6cd",
    "var_bg": "#1c3b53", "var_fg": "#93d3ff", "tag_bg": "#4a3410", "tag_fg": "#ffd28a",
    "empty_bg": "#262833", "empty_fg": "#9aa0b4",
    "st_translated": ("#6fe0ae", "#173a2c"), "st_edited": ("#ffcf7d", "#41300f"),
    "st_pending": ("#a3a9bd", "#262833"), "st_failed": ("#ff9c92", "#47201d"),
    "warn": "#fb923c", "ok": "#4ade80",
}


def palette(dark: bool) -> dict:
    return _DARK if dark else _LIGHT


def status_of(entry) -> str:
    if not entry.target.strip():
        return "failed" if getattr(entry, "status", "") == "failed" else "pending"
    return "edited" if getattr(entry, "status", "") == "edited" else "translated"


def speaker_of(entry) -> str:
    marker = "Speaker: "
    if marker in entry.context:
        return entry.context.split(marker, 1)[1].split(" · ", 1)[0]
    return ""


def context_tags(entry) -> list[str]:
    return [part for part in entry.context.split(" · ") if part and not part.startswith("Malie ")]


def _avatar_color(name: str, dark: bool) -> QColor:
    hue = int(hashlib.md5(name.encode("utf-8")).hexdigest()[:4], 16) % 360
    return QColor.fromHsl(hue, 120 if dark else 130, 95 if dark else 150)


# --------------------------------------------------------------------------- model

class EntryTableModel(QAbstractTableModel):
    """Virtual model that exposes a filtered view over ``entries``."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries: list = []
        self._rows: list[int] = []
        self._position: dict[int, int] = {}
        self._headers = list(COLUMNS)

    # -- structure
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._headers[section]
        return None

    def set_language_headers(self, source: str, target: str):
        self._headers = ["#", "STATUS", "SPEAKER", f"SOURCE · {source}", f"TRANSLATION · {target}"]
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(COLUMNS) - 1)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        global_index = self._rows[index.row()]
        entry = self._entries[global_index]
        if role == EntryRole:
            return entry
        if role == IndexRole:
            return global_index
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                str(global_index + 1), status_of(entry), speaker_of(entry), entry.source, entry.target,
            )[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{entry.file}\n{entry.context}".strip()
        return None

    # -- data
    def set_entries(self, entries: list):
        self.beginResetModel()
        self._entries = entries
        self._rows = list(range(len(entries)))
        self._position = {i: i for i in self._rows}
        self.endResetModel()

    def entry_count(self) -> int:
        return len(self._entries)

    def entry_at_global(self, global_index: int):
        return self._entries[global_index]

    def global_index(self, view_row: int) -> int:
        return self._rows[view_row]

    def view_row(self, global_index: int) -> int | None:
        return self._position.get(global_index)

    def entry_changed(self, global_index: int):
        row = self._position.get(global_index)
        if row is not None:
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def refresh_all(self) -> None:
        """Repaint every visible row after a background run changed entries in place."""
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(COLUMNS) - 1))

    def apply_filter(self, query: str, status: str, file_filter) -> None:
        query = query.strip().casefold()
        kind, value = file_filter if file_filter else (None, None)
        prefix = value.rstrip("/") + "/" if kind == "folder" else ""
        rows: list[int] = []
        for index, entry in enumerate(self._entries):
            if kind == "file" and entry.file != value:
                continue
            if kind == "folder" and entry.file != value and not entry.file.startswith(prefix):
                continue
            if status != "all":
                state = status_of(entry)
                if status == "pending":
                    if state not in ("pending", "failed"):
                        continue
                elif state != status:
                    continue
            if query and query not in f"{entry.source}\n{entry.target}\n{entry.file}\n{entry.context}".casefold():
                continue
            rows.append(index)
        self.beginResetModel()
        self._rows = rows
        self._position = {global_index: row for row, global_index in enumerate(rows)}
        self.endResetModel()


# --------------------------------------------------------------------------- delegate

class EntryDelegate(QStyledItemDelegate):
    def __init__(self, parent, is_dark):
        super().__init__(parent)
        self._is_dark = is_dark
        self._docs: dict[tuple, QTextDocument] = {}

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), ROW_HEIGHT)

    def clear_cache(self):
        self._docs.clear()

    def _doc(self, text: str, width: int, pal: dict, font: QFont, color: str, dark: bool) -> QTextDocument:
        key = (text, width, dark, font.pointSizeF(), color)
        doc = self._docs.get(key)
        if doc is None:
            if len(self._docs) > 600:
                self._docs.clear()
            doc = QTextDocument()
            doc.setDocumentMargin(0)
            doc.setDefaultFont(font)
            doc.setTextWidth(width)
            doc.setHtml(f'<div style="color:{color}; line-height:130%;">{textcodes.to_html(text, pal)}</div>')
            self._docs[key] = doc
        return doc

    def paint(self, painter: QPainter, option, index):
        dark = self._is_dark()
        pal = palette(dark)
        rect = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        background = QColor(pal["sel"] if selected else pal["hover"] if hovered else pal["bg"])
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(rect, background)
        painter.setPen(QColor(pal["line"]))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        if selected and index.column() == 0:
            painter.fillRect(rect.left(), rect.top(), 3, rect.height(), QColor(pal["accent"]))

        entry = index.data(EntryRole)
        column = index.column()
        if column == 0:
            self._paint_number(painter, rect, index.data(IndexRole) + 1, pal, option.font)
        elif column == 1:
            self._paint_status(painter, rect, status_of(entry), pal, option.font)
        elif column == 2:
            self._paint_speaker(painter, rect, speaker_of(entry), pal, option.font, dark)
        elif column == 3:
            self._paint_text(painter, rect, entry.source, pal, option.font, background, dark, source=True)
        else:
            self._paint_text(painter, rect, entry.target, pal, option.font, background, dark,
                             placeholder="Not translated yet", compare_to=entry.source)
        painter.restore()

    # -- cells
    def _paint_number(self, painter, rect, number, pal, font):
        f = QFont(font)
        f.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
        painter.setFont(f)
        painter.setPen(QColor(pal["muted"]))
        painter.drawText(rect.adjusted(0, 0, -8, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{number:,}")

    def _paint_status(self, painter, rect, state, pal, font):
        fg, bg = pal[f"st_{state}"]
        f = QFont(font)
        f.setPointSizeF(max(7.0, font.pointSizeF() - 1.3))
        f.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f)
        label = state
        width = QFontMetrics(f).horizontalAdvance(label) + 30
        pill = QRectF(rect.left() + 10, rect.center().y() - 11, min(width, rect.width() - 16), 22)
        path = QPainterPath()
        path.addRoundedRect(pill, 11, 11)
        painter.fillPath(path, QColor(bg))
        painter.setBrush(QColor(fg))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(pill.left() + 11, pill.center().y()), 3, 3)
        painter.setPen(QColor(fg))
        painter.drawText(pill.adjusted(20, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

    def _paint_speaker(self, painter, rect, name, pal, font, dark):
        if not name:
            painter.setPen(QColor(pal["muted"]))
            painter.setFont(font)
            painter.drawText(rect.adjusted(14, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "—")
            return
        circle = QRectF(rect.left() + 10, rect.center().y() - 11, 22, 22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_avatar_color(name, dark))
        painter.drawEllipse(circle)
        initial_font = QFont(font)
        initial_font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        initial_font.setWeight(QFont.Weight.Bold)
        painter.setFont(initial_font)
        painter.setPen(QColor("#ffffff" if not dark else "#16171c"))
        painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, name.lstrip("？?")[:1] or "?")
        painter.setFont(font)
        painter.setPen(QColor(pal["text"]))
        text_rect = QRectF(circle.right() + 7, rect.top(), rect.right() - circle.right() - 10, rect.height())
        elided = QFontMetrics(font).elidedText(name, Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

    def _paint_text(self, painter, rect, text, pal, font, background, dark, *, source=False,
                    placeholder="", compare_to=""):
        area = rect.adjusted(12, 9, -14, -9)
        if not text.strip() and placeholder:
            painter.setPen(QColor(pal["muted"]))
            italic = QFont(font)
            italic.setItalic(True)
            painter.setFont(italic)
            painter.drawText(area, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, placeholder)
            return
        reading = QFont(font)
        reading.setFamilies(["Yu Gothic UI", "Meiryo UI", "Segoe UI", "Noto Sans CJK JP", "Arial"] if source
                            else ["Segoe UI", "Yu Gothic UI", "Arial"])
        reading.setPointSizeF(font.pointSizeF() + 0.3)
        doc = self._doc(text, area.width(), pal, reading, pal["text"], dark)
        height = doc.size().height()
        painter.save()
        painter.setClipRect(area)
        offset = max(0.0, (area.height() - height) / 2)
        painter.translate(area.left(), area.top() + offset)
        doc.drawContents(painter, QRectF(0, 0, area.width(), area.height()))
        painter.restore()
        if height > area.height() + 1:
            fade = QLinearGradient(0, area.bottom() - 20, 0, area.bottom())
            clear = QColor(background)
            clear.setAlpha(0)
            fade.setColorAt(0, clear)
            fade.setColorAt(1, background)
            painter.fillRect(QRectF(area.left(), area.bottom() - 20, area.width(), 21), QBrush(fade))
        if compare_to:
            missing, extra = textcodes.compare_codes(compare_to, text)
            if missing or extra:
                painter.setPen(QColor(pal["warn"]))
                warn_font = QFont(font)
                warn_font.setPointSizeF(font.pointSizeF() - 0.5)
                warn_font.setBold(True)
                painter.setFont(warn_font)
                painter.drawText(rect.adjusted(0, 4, -8, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight, "⚠ codes")


# --------------------------------------------------------------------------- editor

class CodeHighlighter(QSyntaxHighlighter):
    """Colours control codes inside the translation editor the same way the table does."""

    def __init__(self, document, is_dark):
        super().__init__(document)
        self._is_dark = is_dark

    def highlightBlock(self, text: str):
        pal = palette(self._is_dark())
        for segment_match in textcodes.CODE_RE.finditer(text):
            kind = textcodes._classify(segment_match)
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(pal.get(f"{kind}_bg", pal["ctrl_bg"])))
            fmt.setForeground(QColor(pal.get(f"{kind}_fg", pal["ctrl_fg"])))
            fmt.setFontWeight(QFont.Weight.DemiBold)
            self.setFormat(segment_match.start(), segment_match.end() - segment_match.start(), fmt)


class TranslationEdit(QPlainTextEdit):
    commit_next = Signal()
    leave_editor = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.commit_next.emit()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.leave_editor.emit()
            return
        super().keyPressEvent(event)


class DetailPane(QFrame):
    """Source and translation of the selected line, with a live control-code check."""

    text_edited = Signal(str)
    previous_requested = Signal()
    next_requested = Signal()
    leave_requested = Signal()

    def __init__(self, is_dark, parent=None):
        super().__init__(parent)
        self.setObjectName("detailPane")
        self._is_dark = is_dark
        self._source = ""
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.title = QLabel("Select a line to edit")
        self.title.setObjectName("detailLineTitle")
        self.meta = QLabel("")
        self.meta.setObjectName("muted")
        header.addWidget(self.title)
        header.addWidget(self.meta, 1)
        self.prev_button = QPushButton("↑ Prev")
        self.next_button = QPushButton("Next ↓")
        for button, tip in ((self.prev_button, "Previous line (Alt+↑)"), (self.next_button, "Next line (Alt+↓)")):
            button.setObjectName("detailNavButton")
            button.setToolTip(tip)
            header.addWidget(button)
        self.prev_button.clicked.connect(self.previous_requested)
        self.next_button.clicked.connect(self.next_requested)
        root.addLayout(header)

        columns = QHBoxLayout()
        columns.setSpacing(12)
        source_card, self.source_view = self._card("SOURCE")
        self.source_view.setReadOnly(True)
        columns.addWidget(source_card, 1)
        edit_card, self.editor = self._card("TRANSLATION", editable=True)
        self.highlighter = CodeHighlighter(self.editor.document(), is_dark)
        columns.addWidget(edit_card, 1)
        root.addLayout(columns, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.code_status = QLabel("")
        self.code_status.setObjectName("codeStatus")
        self.code_status.setTextFormat(Qt.TextFormat.RichText)
        self.counter = QLabel("")
        self.counter.setObjectName("muted")
        footer.addWidget(self.code_status, 1)
        footer.addWidget(self.counter)
        self.copy_button = QPushButton("Copy source")
        self.copy_button.setToolTip("Start from the source text (useful for names, sound effects and numbers)")
        self.insert_button = QPushButton("Insert missing codes")
        self.clear_button = QPushButton("Clear")
        self.done_button = QPushButton("Next line  ⌃↵")
        self.done_button.setObjectName("primaryButton")
        self.done_button.setToolTip("Keep this translation and go to the next line (Ctrl+Enter)")
        for button in (self.copy_button, self.insert_button, self.clear_button):
            button.setObjectName("detailActionButton")
        for button in (self.copy_button, self.insert_button, self.clear_button, self.done_button):
            footer.addWidget(button)
        root.addLayout(footer)

        self.copy_button.clicked.connect(lambda: self.set_translation(self._source, focus=True))
        self.clear_button.clicked.connect(lambda: self.set_translation("", focus=True))
        self.insert_button.clicked.connect(self._insert_missing)
        self.done_button.clicked.connect(self.next_requested)
        self.editor.textChanged.connect(self._text_changed)
        self.editor.commit_next.connect(self.next_requested)
        self.editor.leave_editor.connect(self.leave_requested)
        self.set_enabled(False)

    def _card(self, caption: str, editable: bool = False):
        card = QFrame()
        card.setObjectName("detailCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 8, 12, 10)
        layout.setSpacing(4)
        heading = QLabel(caption)
        heading.setObjectName("sectionHeading")
        layout.addWidget(heading)
        if editable:
            view = TranslationEdit()
            view.setPlaceholderText("Type the translation here — control codes are kept as chips…")
        else:
            view = QTextBrowser()
            view.setOpenLinks(False)
        view.setObjectName("detailText")
        view.setFrameShape(QFrame.Shape.NoFrame)
        layout.addWidget(view, 1)
        return card, view

    # -- state
    def set_enabled(self, enabled: bool):
        for widget in (self.editor, self.prev_button, self.next_button, self.copy_button, self.insert_button,
                       self.clear_button, self.done_button):
            widget.setEnabled(enabled)
        if not enabled:
            self.source_view.clear()
            self.editor.clear()
            self.code_status.setText("")
            self.counter.setText("")
            self.meta.setText("")
            self.title.setText("Select a line to edit")

    def load(self, entry, global_index: int, position: int, total: int, file_name: str):
        self._loading = True
        self._source = entry.source
        self.set_enabled(True)
        self.title.setText(f"Line {global_index + 1:,}")
        speaker = speaker_of(entry)
        tags = ([f"Speaker {speaker}"] if speaker else []) + context_tags(entry)
        self.meta.setText("  ·  ".join([file_name] + [t for t in tags if not t.startswith("Speaker: ")]))
        self.meta.setToolTip(entry.context)
        self.editor.setPlainText(entry.target)
        self._render_source()
        self._loading = False
        self._refresh_checks()

    def refresh_theme(self):
        if self._source:
            self._render_source()
        self.highlighter.rehighlight()
        self._refresh_checks()

    def focus_editor(self):
        self.editor.setFocus()
        cursor = self.editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.editor.setTextCursor(cursor)

    def set_translation(self, text: str, focus: bool = False):
        self.editor.setPlainText(text)
        if focus:
            self.focus_editor()

    def translation(self) -> str:
        return self.editor.toPlainText()

    # -- internals
    def _render_source(self):
        pal = palette(self._is_dark())
        font = self.source_view.font()
        self.source_view.setHtml(
            f'<div style="color:{pal["text"]}; line-height:140%; font-size:{font.pointSizeF() + 2.2}pt;">'
            f'{textcodes.to_html(self._source, pal, chip_size_pt=9)}</div>'
        )
        self.source_view.setToolTip("\n".join(
            dict.fromkeys(seg.description for seg in textcodes.tokenize(self._source) if seg.is_code)
        ))

    def _text_changed(self):
        self._refresh_checks()
        if not self._loading:
            self.text_edited.emit(self.editor.toPlainText())

    def _insert_missing(self):
        missing, _extra = textcodes.compare_codes(self._source, self.editor.toPlainText())
        if missing:
            cursor = self.editor.textCursor()
            if not self.editor.hasFocus():  # button click: game codes usually trail the line
                cursor.movePosition(cursor.MoveOperation.End)
            cursor.insertText("".join(missing))
            self.editor.setTextCursor(cursor)
            self.editor.setFocus()

    def _refresh_checks(self):
        pal = palette(self._is_dark())
        text = self.editor.toPlainText()
        source_codes = textcodes.codes_in(self._source)
        missing, extra = textcodes.compare_codes(self._source, text)
        if not text.strip():
            message = (f'<span style="color:{pal["muted"]};">{len(source_codes)} control code(s) in the source</span>'
                       if source_codes else "")
        elif missing or extra:
            def chips(codes):
                return " ".join(textcodes.chip_html(textcodes.Segment(
                    "ctrl" if c.startswith("\\") and not c.endswith("]") else "var", c), pal) for c in codes)
            parts = []
            if missing:
                parts.append(f"missing {chips(missing)}")
            if extra:
                parts.append(f"unexpected {chips(extra)}")
            message = f'<span style="color:{pal["warn"]}; font-weight:600;">⚠ Control codes differ:</span> ' + "  ·  ".join(parts)
        elif source_codes:
            message = f'<span style="color:{pal["ok"]}; font-weight:600;">✓ All {len(source_codes)} control code(s) preserved</span>'
        else:
            message = ""
        self.code_status.setText(message)
        self.insert_button.setVisible(bool(missing) and bool(text.strip()))
        source_len = len(textcodes.plain_text(self._source).replace("\n", ""))
        target_len = len(textcodes.plain_text(text).replace("\n", ""))
        self.counter.setText(f"{target_len} chars · source {source_len}" if self._source else "")
