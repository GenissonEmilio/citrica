"""Pieces shared by the Linux and Windows settings windows."""
import sys

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QIcon, QKeySequence
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from citrica import __version__
from citrica.style import ICON


def _label(text, name=None):
    widget = QLabel(text)
    widget.setWordWrap(True)
    if name:
        widget.setObjectName(name)
    return widget


class ShortcutField(QLineEdit):
    """Press the combination, or type it: ``Ctrl+Alt+C``."""
    EDITING = {Qt.Key.Key_A, Qt.Key.Key_C, Qt.Key.Key_V, Qt.Key.Key_X, Qt.Key.Key_Z}
    NAMES = {'Ins': 'Insert', 'Del': 'Delete'}
    NAMED = {'Space', 'Esc', 'Return', 'Enter', 'Left', 'Up', 'Right', 'Down', 'Home', 'End',
             'PgUp', 'PgDown', 'Insert', 'Delete'}

    def __init__(self, text=''):
        super().__init__(text)
        self.setAccessibleName('Atalho global para mostrar a roda')
        self.setToolTip('Clique aqui e pressione a combinação desejada. Também é possível digitar.')

    def combination(self, event):
        """The pressed chord as text, or an empty string for ordinary typing."""
        modifiers, key = event.modifiers(), event.key()
        control = Qt.KeyboardModifier.ControlModifier
        if modifiers == control and key in self.EDITING:
            return ''
        parts = [name for flag, name in [(Qt.KeyboardModifier.MetaModifier, 'Win' if sys.platform == 'win32' else 'Super'),
                                         (control, 'Ctrl'), (Qt.KeyboardModifier.AltModifier, 'Alt')] if modifiers & flag]
        if not parts or key in {Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_Shift,
                                Qt.Key.Key_AltGr, Qt.Key.Key_unknown}:
            return ''
        name = QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText)
        name = self.NAMES.get(name, name)
        letter = len(name) == 1 and name.isascii() and name.isalnum()
        if not (letter or name in self.NAMED or name[:1] == 'F' and name[1:].isdigit()):
            return ''
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            parts.append('Shift')
        return '+'.join([*parts, name])

    def event(self, event):
        # Claim the chord before a window shortcut or menu mnemonic uses it.
        if event.type() == QEvent.Type.ShortcutOverride and self.combination(event):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        text = self.combination(event)
        if text:
            self.setText(text)
            event.accept()
        else:
            super().keyPressEvent(event)


class StatusBanner(QLabel):
    def __init__(self):
        super().__init__()
        self.setObjectName('banner')
        self.setWordWrap(True)

    def show_status(self, text, tone=''):
        self.setText(text)
        self.setProperty('tone', tone)
        self.style().unpolish(self)
        self.style().polish(self)


def card(title):
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 13, 16, 14)
    layout.setSpacing(10)
    layout.addWidget(_label(title, 'heading'))
    return frame, layout


def gesture_card():
    """The three keys are the whole product: show them, do not describe them."""
    frame, layout = card('Enquanto arrasta um arquivo')
    grid = QGridLayout()
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(8)
    grid.setColumnStretch(1, 1)
    keys = {}
    for row, (key, meaning) in enumerate([('Shift', 'Converter: solte no formato que você quer'),
                                          ('Alt', 'Ferramentas: comprimir, recortar, juntar'),
                                          ('Ctrl', 'Ações: copiar, mover, compartilhar')]):
        cap = QLabel(key)
        cap.setObjectName('keycap')
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        keys[key] = cap
        grid.addWidget(cap, row, 0)
        grid.addWidget(_label(meaning), row, 1)
    layout.addLayout(grid)
    return frame, keys


def scroll_page():
    """A settings tab stays reachable on small screens and large scales."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(2, 12, 10, 8)
    layout.setSpacing(12)
    scroll.setWidget(page)
    return scroll, layout


def settings_frame(dialog, general, appearance, *, save, test):
    """Lay out title, tabs, status and the two actions of a settings window."""
    dialog.setWindowTitle('Cítrica · configurações')
    available = dialog.screen().availableGeometry()
    dialog.resize(min(590, available.width() - 32), min(700, available.height() - 64))
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 16, 20, 18)
    layout.setSpacing(12)
    header = QHBoxLayout()
    logo = QLabel()
    logo.setPixmap(QIcon(str(ICON)).pixmap(28, 28))
    header.addWidget(logo)
    title = QLabel('Configurações')
    title.setObjectName('title')
    header.addWidget(title)
    header.addStretch()
    version = QLabel(f'Cítrica {__version__}')
    version.setObjectName('muted')
    header.addWidget(version)
    layout.addLayout(header)
    tabs = QTabWidget()
    tabs.setObjectName('SettingsTabs')
    tabs.addTab(general, 'Geral e atalhos')
    tabs.addTab(appearance, 'Personalizar a roda')
    layout.addWidget(tabs, 1)
    status = StatusBanner()
    layout.addWidget(status)
    row = QHBoxLayout()
    row.addStretch()
    try_button = QPushButton('Salvar e testar roda')
    try_button.setObjectName('SaveAndTestWheel')
    try_button.setAutoDefault(False)
    try_button.clicked.connect(lambda _checked=False: test())
    row.addWidget(try_button)
    save_button = QPushButton('Salvar preferências')
    save_button.setObjectName('SavePreferences')
    save_button.setProperty('primary', True)
    save_button.setDefault(True)
    save_button.clicked.connect(lambda _checked=False: save())
    row.addWidget(save_button)
    layout.addLayout(row)
    return tabs, status
