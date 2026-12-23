"""One visual language for every Cítrica window, in light and dark desktops.

Colours are named by role and applied through a single application stylesheet.
Widgets opt into a role with an object name; they never hard-code a colour, so
the same window follows the desktop when it changes between light and dark.
"""
from __future__ import annotations

import sys
from pathlib import Path
from string import Template

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap

ASSETS = Path(__file__).parent / 'assets'
ICON = ASSETS / 'citrica.svg'
if sys.platform == 'win32' and ICON.with_suffix('.ico').is_file():
    ICON = ICON.with_suffix('.ico')

# Dark text on orange mirrors the selected sector of the wheel. White text on
# this orange would stay below the 4.5:1 contrast that small labels need.
LIGHT = {
    'window': '#f8f7f3', 'surface': '#fffefa', 'sunken': '#eeeee7', 'line': '#d9dad0', 'field_line': '#8b9184',
    'text': '#282e2a', 'muted': '#5f665c', 'accent': '#ea6b33', 'accent_hover': '#f5854f',
    'accent_press': '#db632e', 'on_accent': '#26140a', 'accent_soft': '#fdeadf', 'accent_text': '#a8410f',
    'focus': '#b8481a', 'success': '#446a2c', 'success_soft': '#eaf2de', 'danger': '#a93a26',
    'danger_soft': '#fbe7e2', 'arrow': 'ink',
}
DARK = {
    'window': '#1a1c1b', 'surface': '#242726', 'sunken': '#141615', 'line': '#3a3f3c', 'field_line': '#7c847e',
    'text': '#eef0ea', 'muted': '#a9b0a6', 'accent': '#f58a56', 'accent_hover': '#ff9f70',
    'accent_press': '#e27843', 'on_accent': '#26140a', 'accent_soft': '#43291c', 'accent_text': '#ffb08a',
    'focus': '#ffb08a', 'success': '#b2d48c', 'success_soft': '#26321d', 'danger': '#ff9d88',
    'danger_soft': '#40231d', 'arrow': 'paper',
}

_SHEET = Template("""
QWidget { background: $window; color: $text; font-family: $fonts; font-size: 13px; }
QLabel, QCheckBox { background: transparent; }
QLabel#brand { font-size: 18px; font-weight: 700; }
QLabel#title { font-size: 21px; font-weight: 700; }
QLabel#heading { font-size: 15px; font-weight: 700; }
QLabel#muted { color: $muted; }
QLabel#success { color: $success; }
QLabel#danger { color: $danger; }
QLabel#keycap { background: $surface; border: 1px solid $field_line; border-bottom-width: 3px;
    border-radius: 6px; padding: 3px 9px; font-weight: 700; }
QLabel#banner { background: $sunken; border-radius: 8px; padding: 9px 12px; }
QLabel#banner[tone="success"] { background: $success_soft; color: $success; }
QLabel#banner[tone="danger"] { background: $danger_soft; color: $danger; }

QFrame#card { background: $surface; border: 1px solid $line; border-radius: 12px; }
QFrame#card[dragging="true"] { border: 2px dashed $accent; background: $accent_soft; }
QFrame#card .QWidget { background: transparent; }
QFrame#row { background: transparent; border: none; border-bottom: 1px solid $line; }
QWidget#progressCard { background: $surface; border: 1px solid $field_line; }

QPushButton, QToolButton { background: $surface; color: $text; border: 1px solid $line;
    border-radius: 8px; padding: 8px 14px; }
QPushButton:hover, QToolButton:hover { background: $accent_soft; border-color: $accent; }
QPushButton:pressed, QToolButton:pressed { background: $accent; color: $on_accent; }
QPushButton:focus, QToolButton:focus { border: 2px solid $focus; padding: 7px 13px; }
QPushButton:disabled, QToolButton:disabled { color: $muted; background: $sunken; border-color: $line; }
QPushButton#primary, QPushButton[primary="true"] { background: $accent; color: $on_accent; border: 1px solid $accent; font-weight: 700; }
QPushButton#primary:hover, QPushButton[primary="true"]:hover { background: $accent_hover; }
QPushButton#primary:pressed, QPushButton[primary="true"]:pressed { background: $accent_press; }
QPushButton#primary:focus, QPushButton[primary="true"]:focus { border: 2px solid $focus; }
QPushButton#primary:disabled, QPushButton[primary="true"]:disabled { background: $sunken; color: $muted; border-color: $line; }
QPushButton#quiet, QToolButton#quiet { background: transparent; border: 1px solid transparent;
    color: $accent_text; font-weight: 600; padding: 6px 9px; text-align: left; }
QPushButton#quiet:hover, QToolButton#quiet:hover { background: $accent_soft; }
QPushButton#quiet:focus, QToolButton#quiet:focus { border: 1px solid $focus; }
QPushButton#quiet:disabled, QToolButton#quiet:disabled { color: $muted; background: transparent; }
QToolButton#tool { padding: 9px 4px 7px 4px; font-size: 12px; }
QToolButton#tool:focus { padding: 8px 3px 6px 3px; }
QPushButton#format { padding: 0; border-radius: 10px; }
QPushButton#format:focus { padding: 0; }
QPushButton#format QLabel { background: transparent; }
QPushButton#format QLabel#formatName { font-size: 16px; font-weight: 700; }
QPushButton#format QLabel#formatHint { font-size: 11px; color: $muted; }
QPushButton#format:pressed { background: $accent_soft; border: 2px solid $accent; }

QLineEdit, QComboBox, QSpinBox { background: $surface; color: $text; border: 1px solid $field_line;
    border-radius: 7px; padding: 7px 10px; selection-background-color: $accent;
    selection-color: $on_accent; min-height: 18px; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 2px solid $focus; padding: 6px 9px; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox::down-arrow { image: url("$assets/ui-down-$arrow.png"); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: $surface; color: $text; border: 1px solid $line;
    selection-background-color: $accent; selection-color: $on_accent; outline: none; }
QSpinBox::up-button, QSpinBox::down-button { background: transparent; border: none; width: 22px; }
QSpinBox::up-arrow { image: url("$assets/ui-up-$arrow.png"); width: 10px; height: 10px; }
QSpinBox::down-arrow { image: url("$assets/ui-down-$arrow.png"); width: 10px; height: 10px; }
QCheckBox { spacing: 9px; padding: 3px 0; }
QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid $field_line; border-radius: 5px;
    background: $surface; }
QCheckBox::indicator:hover, QCheckBox::indicator:focus { border: 2px solid $focus; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent;
    image: url("$assets/ui-check.png"); }
QCheckBox::indicator:checked:focus { border: 2px solid $focus; }
QSlider { min-height: 24px; background: transparent; }
QSlider::groove:horizontal { height: 5px; background: $line; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal { background: $accent; border: 2px solid $surface; width: 16px;
    margin: -8px 0; border-radius: 10px; }
QSlider::handle:horizontal:focus { border-color: $focus; }
QProgressBar { background: $line; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; }
QProgressBar::chunk { background: $accent; border-radius: 4px; }

QTabWidget::pane { border: none; border-top: 1px solid $line; }
QTabBar { background: transparent; }
QTabBar::tab { background: transparent; color: $muted; border: none; border-bottom: 3px solid transparent;
    padding: 9px 14px; font-weight: 600; }
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { color: $text; border-bottom: 3px solid $accent; }
QTabBar::tab:focus { color: $accent_text; }

QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 11px; margin: 0; }
QScrollBar::handle:vertical { background: $field_line; border-radius: 4px; min-height: 32px; margin: 0 2px 0 1px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMenu { background: $surface; border: 1px solid $line; border-radius: 8px; padding: 5px; }
QMenu::item { background: transparent; padding: 7px 22px 7px 14px; border-radius: 5px; }
QMenu::item:selected { background: $accent; color: $on_accent; }
QMenu::item:disabled { color: $muted; }
QToolTip { color: $text; background: $surface; border: 1px solid $line; padding: 5px; }

#WheelAppearancePicker QToolButton { background: $sunken; border: 2px solid transparent;
    border-radius: 12px; padding: 4px; font-size: 12px; font-weight: 600; }
#WheelAppearancePicker QToolButton:hover { border-color: $field_line; }
#WheelAppearancePicker QToolButton:checked { border-color: $accent; background: $accent_soft; }
#WheelAppearancePicker QToolButton:focus { border-color: $focus; }
""")


def stylesheet(dark=False):
    fonts = "'Segoe UI'" if sys.platform == 'win32' else "'Noto Sans', 'DejaVu Sans'"
    return _SHEET.substitute(DARK if dark else LIGHT, fonts=fonts, assets=ASSETS.as_posix())


STYLE = stylesheet()


def is_dark():
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def color(role):
    """A palette role for the few widgets that paint themselves."""
    return QColor((DARK if is_dark() else LIGHT)[role])


def _palette(tokens):
    palette = QPalette()
    for role, name in [(QPalette.ColorRole.Window, 'window'), (QPalette.ColorRole.WindowText, 'text'),
                       (QPalette.ColorRole.Base, 'surface'), (QPalette.ColorRole.AlternateBase, 'sunken'),
                       (QPalette.ColorRole.Text, 'text'), (QPalette.ColorRole.Button, 'surface'),
                       (QPalette.ColorRole.ButtonText, 'text'), (QPalette.ColorRole.Highlight, 'accent'),
                       (QPalette.ColorRole.HighlightedText, 'on_accent'),
                       (QPalette.ColorRole.PlaceholderText, 'muted'), (QPalette.ColorRole.Link, 'accent_text')]:
        palette.setColor(role, QColor(tokens[name]))
    return palette


def apply_style(app):
    """Style the application now and again whenever the desktop changes scheme."""
    def refresh(*_):
        dark = is_dark()
        app.setPalette(_palette(DARK if dark else LIGHT))
        app.setStyleSheet(stylesheet(dark))
    app.setStyle('Fusion')
    refresh()
    app.styleHints().colorSchemeChanged.connect(refresh)


def line_icon(name, role='text', size=22):
    """The wheel's own vector icons as a QIcon, crisp at 1× and 2×."""
    from citrica.windows.icons import draw_icon
    icon = QIcon()
    for ratio in (1, 2):
        pixmap = QPixmap(size * ratio, size * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_icon(painter, name, QRectF(0, 0, size, size), color(role))
        painter.end()
        icon.addPixmap(pixmap)
    return icon
