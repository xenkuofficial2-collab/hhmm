"""KotoBridge visual identity, drawn in code (no image assets to ship).

The mark is a bridge arch on an indigo-to-teal tile: "koto" (words) bridging two languages.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

_DPR = 2.0


def _canvas(size: int, dpr: float = _DPR) -> QPixmap:
    pixmap = QPixmap(int(size * dpr), int(size * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    return pixmap


def _painter(pixmap: QPixmap) -> QPainter:
    painter = QPainter(pixmap)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    return painter


def logo_pixmap(size: int = 34, dpr: float = _DPR) -> QPixmap:
    """The app mark at ``size`` logical pixels."""
    pixmap = _canvas(size, dpr)
    painter = _painter(pixmap)
    painter.scale(size / 100.0, size / 100.0)

    gradient = QLinearGradient(0, 0, 100, 100)
    gradient.setColorAt(0.0, QColor("#6a5cff"))
    gradient.setColorAt(1.0, QColor("#22b5c4"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(gradient))
    painter.drawRoundedRect(QRectF(0, 0, 100, 100), 27, 27)

    white = QColor("#ffffff")
    arch = QPainterPath(QPointF(22, 68))
    arch.cubicTo(QPointF(30, 28), QPointF(70, 28), QPointF(78, 68))

    painter.setBrush(Qt.BrushStyle.NoBrush)
    thin = QPen(QColor(255, 255, 255, 190), 4.2)
    thin.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(thin)
    for hanger_x in (38, 50, 62):
        top = min((arch.pointAtPercent(i / 200) for i in range(201)), key=lambda p: abs(p.x() - hanger_x))
        painter.drawLine(QPointF(hanger_x, top.y() + 3), QPointF(hanger_x, 68))

    heavy = QPen(white, 7.2)
    heavy.setCapStyle(Qt.PenCapStyle.RoundCap)
    heavy.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(heavy)
    painter.drawPath(arch)
    painter.drawLine(QPointF(13, 68), QPointF(87, 68))
    painter.drawLine(QPointF(22, 68), QPointF(22, 82))
    painter.drawLine(QPointF(78, 68), QPointF(78, 82))
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(logo_pixmap(size, 1.0))
    return icon


def theme_icon(mode: str, color: str, size: int = 18) -> QIcon:
    """Sun (light), moon (dark) or monitor (follow system) glyph in ``color``."""
    pixmap = _canvas(size)
    painter = _painter(pixmap)
    painter.scale(size / 24.0, size / 24.0)
    pen = QPen(QColor(color), 1.9)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if mode == "light":
        painter.drawEllipse(QPointF(12, 12), 4.2, 4.2)
        for step in range(8):
            painter.save()
            painter.translate(12, 12)
            painter.rotate(step * 45)
            painter.drawLine(QPointF(0, -7.6), QPointF(0, -10.2))
            painter.restore()
    elif mode == "dark":
        moon = QPainterPath()
        moon.addEllipse(QPointF(12, 12), 8.2, 8.2)
        bite = QPainterPath()
        bite.addEllipse(QPointF(16.2, 8.6), 7.2, 7.2)
        painter.drawPath(moon.subtracted(bite))
    else:
        painter.drawRoundedRect(QRectF(3.5, 4.5, 17, 11.5), 2.2, 2.2)
        painter.drawLine(QPointF(9, 20), QPointF(15, 20))
        painter.drawLine(QPointF(12, 16), QPointF(12, 20))
    painter.end()
    return QIcon(pixmap)


def write_chevrons(folder: Path) -> dict[str, str]:
    """Write combo-box arrow images (light/dark variants); returns QSS-ready posix paths."""
    folder.mkdir(parents=True, exist_ok=True)
    result: dict[str, str] = {}
    for name, color in (("light", "#6b6f85"), ("dark", "#aab0c8")):
        target = folder / f"chevron-{name}.png"
        pixmap = _canvas(12)
        painter = _painter(pixmap)
        pen = QPen(QColor(color), 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(2.5, 4.3), QPointF(6, 7.8), QPointF(9.5, 4.3)])
        painter.end()
        pixmap.save(str(target), "PNG")
        result[name] = target.as_posix()
    return result
