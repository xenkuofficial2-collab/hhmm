"""Light/dark theming: derives the dark stylesheet from the light one by colour inversion."""
from __future__ import annotations

import colorsys
import re

_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")

EXTRA_QSS = """
QToolTip { background: %(panel)s; color: %(text)s; border: 1px solid %(border)s; padding: 5px 8px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: %(handle)s; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: %(handle_hover)s; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: %(handle)s; border-radius: 4px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: %(handle_hover)s; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; border: 0; width: 0; height: 0; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus { border-color: %(accent)s; }
#appTitle { color: #ffffff; }
QDialog, QMessageBox, QInputDialog { background: %(panel)s; }
"""

_LIGHT = {"panel": "#ffffff", "text": "#252630", "border": "#e0e1e8", "handle": "#d4d5de", "handle_hover": "#b9bac7", "accent": "#5b58d6"}
_DARK = {"panel": "#1b1c21", "text": "#e6e7ee", "border": "#34363f", "handle": "#3a3c46", "handle_hover": "#505364", "accent": "#9a96ff"}


def invert_hex(color: str) -> str:
    """Map a light-theme colour to its dark-theme counterpart (accents stay vivid)."""
    r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    if sat > 0.35 and 0.3 <= light <= 0.75:
        light = max(light, 0.72)  # accent text/borders: lighten for dark backgrounds
    elif sat > 0.3 and light > 0.9:
        light, sat = 0.24, 0.45  # tinted highlights (selection, hover) stay visible
    else:
        light = min(0.92, max(0.09, 1 - light))
        sat *= 0.8
    r, g, b = colorsys.hls_to_rgb(hue, light, sat)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


# Hand-tuned dark counterparts for the colours that carry the visual hierarchy
# (page vs. card, borders, tinted chips); everything else is inverted automatically.
_DARK_OVERRIDES = {
    "#f5f6fb": "#0f1015",  # page background (darker than cards)
    "#e5e7ef": "#2b2d38",  # card / divider borders
    "#d6d9e6": "#3d4050",  # stronger borders, hover outlines
    "#efeefe": "#26244f",  # tinted chips
    "#f0f1f7": "#1f212b",  # neutral hover surfaces
    "#7b8094": "#9298ad",  # muted text
    "#5b58d6": "#8c88ff",  # accent fill
    "#4a47c4": "#a29fff",  # accent hover
}


def _dark_color(match: "re.Match[str]") -> str:
    color = match.group(0).lower()
    return _DARK_OVERRIDES.get(color) or invert_hex(color)


def build_stylesheet(light_qss: str, dark: bool) -> str:
    if not dark:
        return light_qss + EXTRA_QSS % _LIGHT
    return _HEX.sub(_dark_color, light_qss) + EXTRA_QSS % _DARK


def adapt_color(color: str, dark: bool) -> str:
    if not dark:
        return color
    return _DARK_OVERRIDES.get(color.lower()) or invert_hex(color)
