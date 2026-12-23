"""What the user sees during and after a conversion, wherever it was started."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget


def human_size(size):
    """Sizes as people read them in Portuguese: 840 bytes, 240 KB, 1,2 MB."""
    if size < 1024:
        return f'{size} bytes'
    for unit in ('KB', 'MB', 'GB'):
        size /= 1024
        if size < 1000 or unit == 'GB':
            return f'{size:.1f}'.replace('.', ',').removesuffix(',0') + f' {unit}'


def plural(count, one, many):
    return f'{count} {one if count == 1 else many}'


def copies_ready(count):
    return plural(count, 'cópia pronta', 'cópias prontas')


def result_title(outputs, joined=0):
    """What was created: one copy per file, or one PDF from ``joined`` images."""
    if joined and outputs:
        return f'{joined} imagens reunidas em {Path(outputs[0]).name}'
    return copies_ready(len(outputs))


def reveal(path):
    """Show the finished file selected in the file manager, or at least its folder."""
    path = Path(path)
    if path.exists() and sys.platform == 'win32':
        from citrica.runtime import popen_external
        explorer = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'explorer.exe'
        # Explorer parses this argument itself and needs the quotes around the path only.
        popen_external(f'"{explorer}" /select,"{path}"')
        return
    if path.exists():
        from citrica.runtime import external_environment
        try:
            result = subprocess.run(
                ['gdbus', 'call', '--session', '--dest', 'org.freedesktop.FileManager1',
                 '--object-path', '/org/freedesktop/FileManager1',
                 '--method', 'org.freedesktop.FileManager1.ShowItems',
                 '[' + repr(path.as_uri()) + ']', ''],
                capture_output=True, timeout=3, env=external_environment())
            if result.returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class ProgressCard(QWidget):
    """A small corner window for conversions started from the wheel.

    It never takes the keyboard focus, so the user keeps working in Explorer.
    A finished result leaves by itself; a failure stays until it is dismissed.
    """
    cancelled = Signal()
    DISMISS_AFTER = 8000

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setObjectName('progressCard')
        self.setWindowTitle('Cítrica · andamento')
        self.setFixedWidth(360)
        self.outputs = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 15)
        layout.setSpacing(8)
        self.title = QLabel()
        self.title.setObjectName('heading')
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.title)
        self.detail = QLabel()
        self.detail.setObjectName('muted')
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)  # File names are never markup.
        layout.addWidget(self.detail)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName('Andamento da conversão')
        layout.addWidget(self.bar)
        layout.addSpacing(3)
        row = QHBoxLayout()
        row.addStretch()
        self.cancel_button = QPushButton('Cancelar')
        self.cancel_button.clicked.connect(self._cancel)
        self.close_button = QPushButton('Fechar')
        self.close_button.clicked.connect(self.hide)
        self.reveal_button = QPushButton('Mostrar na pasta')
        self.reveal_button.setObjectName('primary')
        self.reveal_button.clicked.connect(self._reveal)
        for widget in (self.cancel_button, self.close_button, self.reveal_button):
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(widget)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def start(self, label, paths, joined=0):
        self.timer.stop()
        self.outputs = []
        self.title.setText(f'Juntando {joined} imagens' if joined else f'Convertendo para {label}')
        steps = 1 if joined else len(paths)
        self.detail.setText('Um PDF, com uma página por imagem' if joined else
                            paths[0].name if steps == 1 else f'0 de {steps} arquivos')
        # A single result has no measurable steps: show activity instead of a fake 0%.
        self.bar.setRange(0, steps if steps > 1 else 0)
        self.bar.setValue(0)
        self.bar.show()
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.close_button.hide()
        self.reveal_button.hide()
        self._place()

    def step(self, done, total, name):
        if self.bar.maximum() > 1:
            self.bar.setValue(done)
            self.detail.setText(f'{done} de {total} · {name}')

    def finish(self, outputs, errors, was_cancelled=False, joined=0):
        self.outputs = list(outputs)
        self.bar.hide()
        self.cancel_button.hide()
        self.close_button.show()
        self.reveal_button.setVisible(bool(self.outputs))
        if was_cancelled:
            self.title.setText('Conversão cancelada')
            self.detail.setText(f'{copies_ready(len(outputs))} antes do cancelamento.' if outputs else
                                'Nenhuma cópia foi criada.')
        elif errors:
            failed = plural(len(errors), 'arquivo não foi convertido', 'arquivos não foram convertidos')
            self.title.setText('O PDF não foi criado' if joined else
                               f'{copies_ready(len(outputs))}, {failed}' if outputs else failed.capitalize())
            shown = [error if len(error) <= 180 else error[:179] + '…' for error in errors[:3]]
            if len(errors) > 3:
                shown.append(f'e mais {len(errors) - 3}.')
            self.detail.setText('\n'.join(shown))
        else:
            self.title.setText(result_title(outputs, joined))
            self.detail.setText(outputs[0].name if len(outputs) == 1 and not joined else
                                f'Em {outputs[0].parent.name}' if outputs else '')
        self._place()
        if not errors:
            self.timer.start(self.DISMISS_AFTER)

    def _place(self):
        self.layout().activate()
        self.setFixedHeight(self.layout().heightForWidth(self.width()))
        area = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(area.right() - self.width() - 16, area.bottom() - self.height() - 16)
        self.show()

    def _cancel(self):
        self.cancel_button.setEnabled(False)
        self.detail.setText('Cancelando…')
        self.cancelled.emit()

    def _reveal(self):
        if self.outputs:
            reveal(self.outputs[-1])
        self.hide()

    def enterEvent(self, event):
        self.timer.stop()  # Reading it, or about to press a button.
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.bar.isHidden() and self.reveal_button.isVisible():
            self.timer.start(self.DISMISS_AFTER)
        super().leaveEvent(event)
