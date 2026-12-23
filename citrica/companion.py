"""Settings, tool dialogs and the shelf, and the Linux entry point for every window."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDrag, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from citrica.appearance import WheelAppearancePicker
from citrica.desktop import (
    SHELL_REVISION, SHELL_VERSION, desktop_call, extension_dir, extension_status, gnome_environment, install_gnome,
)
from citrica.editors import EditorDialog, ImageSelection as ImageSelection
from citrica.feedback import human_size
from citrica.preview import selection_info
from citrica.runtime import external_environment
from citrica.settings_ui import ShortcutField, card, gesture_card, scroll_page, settings_frame
from citrica.style import ICON, apply_style, line_icon
from citrica.tools import TOOLS, execute

KEY_NAMES = {'Esc': 'Escape', 'Enter': 'Return', 'Return': 'Return', 'Space': 'space',
             'Backspace': 'BackSpace', 'Del': 'Delete', 'Ins': 'Insert', 'PgUp': 'Page_Up',
             'PgDown': 'Page_Down', 'Backtab': 'ISO_Left_Tab', 'Home': 'Home', 'End': 'End',
             'Left': 'Left', 'Right': 'Right', 'Up': 'Up', 'Down': 'Down', 'Tab': 'Tab',
             'Pause': 'Pause', 'Print': 'Print', 'Menu': 'Menu', 'CapsLock': 'Caps_Lock',
             'NumLock': 'Num_Lock', 'ScrollLock': 'Scroll_Lock', ',': 'comma', '.': 'period',
             '-': 'minus', '=': 'equal', '/': 'slash', '\\': 'backslash', '[': 'bracketleft',
             ']': 'bracketright', ';': 'semicolon', "'": 'apostrophe', '`': 'grave'}


def readable_shortcut(accelerator):
    import re
    modifiers = {'Super': 'Super', 'Control': 'Ctrl', 'Alt': 'Alt', 'Shift': 'Shift'}
    mods = [modifiers.get(m, m) for m in re.findall(r'<([^>]+)>', accelerator)]
    key = accelerator.rsplit('>', 1)[-1]
    reverse = {value: name for name, value in KEY_NAMES.items()}
    key = reverse.get(key, key.upper() if len(key) == 1 else key)
    return '+'.join([*mods, key])


def show_wheel(paths):
    quoted = '[' + ','.join(json.dumps(str(Path(p).resolve())) for p in paths) + ']'
    result = desktop_call('Show', quoted, 'convert')
    if result.returncode:
        raise RuntimeError('A integração GNOME ainda não está ativa. Abra as configurações do Cítrica.')


def shell_settings(key, value=None):
    script = """import gi,json,sys
from gi.repository import Gio
source=Gio.SettingsSchemaSource.new_from_directory(sys.argv[1],Gio.SettingsSchemaSource.get_default(),False)
schema=source.lookup('org.gnome.shell.extensions.citrica',False)
settings=Gio.Settings.new_full(schema,None,None)
key=sys.argv[2]
if len(sys.argv)>3:
 value=json.loads(sys.argv[3])
 if key=='toggle-wheel': settings.set_strv(key,value)
 elif key=='animations': settings.set_boolean(key,value)
 else: settings.set_string(key,value)
 Gio.Settings.sync()
else:
 print(json.dumps(settings.get_value(key).unpack()))
"""
    args = ['/usr/bin/python3', '-c', script, str(extension_dir() / 'schemas'), key]
    if value is not None:
        args += [json.dumps(value)]
    result = subprocess.run(args, capture_output=True, text=True, check=True, env=external_environment())
    return json.loads(result.stdout) if value is None else None


def validate_shortcut(text):
    import re
    from PySide6.QtGui import QKeySequence
    parts = [p.strip() for p in text.split('+')]
    modifiers = {'super': '<Super>', 'ctrl': '<Control>', 'alt': '<Alt>', 'shift': '<Shift>'}
    if len(parts) < 2 or not any(p.lower() in {'super', 'ctrl', 'alt'} for p in parts[:-1]):
        raise ValueError('Use Super, Ctrl ou Alt e uma tecla. Exemplo: Super+Shift+C.')
    if any(p.lower() not in modifiers for p in parts[:-1]) or not parts[-1] or parts[-1].lower() in modifiers:
        raise ValueError('Atalho inválido.')
    if len({p.lower() for p in parts[:-1]}) != len(parts[:-1]):
        raise ValueError('Não repita um modificador.')
    sequence = QKeySequence.fromString(parts[-1])
    if sequence.count() != 1 or sequence[0].key() == Qt.Key.Key_unknown:
        raise ValueError('Tecla inválida.')
    name = sequence.toString(QKeySequence.SequenceFormat.PortableText)
    if name in KEY_NAMES:
        key = KEY_NAMES[name]
    elif len(name) == 1 and name.isascii() and name.isalnum():
        key = name.lower()
    elif re.fullmatch(r'F(?:[1-9]|[12][0-9]|3[0-5])', name):
        key = name
    else:
        raise ValueError('Use letra A–Z, número, F1–F35 ou uma tecla de navegação.')
    accelerator = ''.join(modifiers[p.lower()] for p in parts[:-1]) + key
    # Check existing GNOME and user custom bindings without changing any of them.
    listing = subprocess.run(['gsettings', 'list-recursively'], capture_output=True, text=True, timeout=15,
                             env=external_environment())
    def normalized(value):
        aliases = {'control': 'ctrl', 'primary': 'ctrl', 'mod4': 'super'}
        mods = frozenset(aliases.get(m.lower(), m.lower()) for m in re.findall(r'<([^>]+)>', value))
        return mods, re.sub(r'<[^>]+>', '', value).lower()
    for line in listing.stdout.splitlines():
        if 'org.gnome.shell.extensions.citrica' in line:
            continue
        if any(normalized(key) == normalized(accelerator) for key in re.findall(r"'([^']+)'", line)):
            raise ValueError('Este atalho já é usado pelo GNOME. Escolha outra combinação.')
    return accelerator


class Settings(QDialog):
    def __init__(self):
        super().__init__()
        general, layout = scroll_page()
        gestures, self.keycaps = gesture_card()
        layout.addWidget(gestures)
        wheel, wheel_layout = card('Roda')
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        self.shortcut = ShortcutField('Super+Shift+C')
        form.addRow('Abrir a roda com', self.shortcut)
        self.modifier = QComboBox()
        self.modifier.addItems(['Shift', 'Super'])
        self.modifier.setAccessibleName('Tecla para converter durante o arraste')
        self.modifier.currentTextChanged.connect(self.keycaps['Shift'].setText)
        form.addRow('Converter ao arrastar', self.modifier)
        self.animations = QCheckBox('Animar a abertura da roda')
        self.animations.setChecked(True)
        form.addRow('', self.animations)
        wheel_layout.addLayout(form)
        layout.addWidget(wheel)
        self.general_layout = layout
        self.integration, integration_layout = card('Integração com o GNOME')
        details = QLabel('A roda aparece sobre qualquer janela no GNOME 46, 50 ou 51 com Wayland. '
                         'Em outros desktops, use a janela do Cítrica ou o menu do gerenciador de arquivos.')
        details.setObjectName('muted')
        details.setWordWrap(True)
        integration_layout.addWidget(details)
        self.install = QPushButton('Instalar a integração')
        self.install.setAutoDefault(False)
        self.install.clicked.connect(self.install_extension)
        integration_layout.addWidget(self.install, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.integration)
        layout.addStretch()
        self.appearance = WheelAppearancePicker()
        appearance_scroll = QScrollArea()
        appearance_scroll.setWidgetResizable(True)
        appearance_scroll.setWidget(self.appearance)
        self.tabs, self.status = settings_frame(self, general, appearance_scroll, save=self.save, test=self.test)
        self.refresh()

    def refresh(self):
        state = extension_status()
        environment = gnome_environment()
        active = state.get('version') == SHELL_VERSION and state.get('revision') == SHELL_REVISION
        self.install.setEnabled(environment['supported'])
        if not environment['supported']:
            found = environment['shell'] or 'não encontrado'
            self.status.show_status(f'GNOME atual: {found}. A roda precisa do GNOME 46, 50 ou 51 com Wayland. '
                                    'No Ubuntu 24.04, escolha Ubuntu na tela de login, sem a opção Xorg. '
                                    'A janela do Cítrica converte normalmente sem a roda.')
        elif state.get('version') and not active:
            self.status.show_status('Atualização instalada, mas o GNOME ainda usa a roda anterior. '
                                    'Saia e entre na sessão para carregar a nova.')
        elif active:
            self.status.show_status('A roda está ativa no desktop.', 'success')
        else:
            self.status.show_status('A roda ainda não foi carregada nesta sessão. '
                                    'Instale a integração, depois saia e entre novamente no GNOME.')
        self.install.setText('Reinstalar a integração' if active else 'Instalar a integração')
        # Until the wheel works, its installation is the first thing to do here.
        self.general_layout.insertWidget(2 if active else 0, self.integration)
        if (extension_dir() / 'schemas/gschemas.compiled').exists():
            try:
                key = shell_settings('toggle-wheel')[0]
                self.shortcut.setText(readable_shortcut(key))
                self.modifier.setCurrentIndex(1 if shell_settings('drag-key') == 'super' else 0)
                self.animations.setChecked(shell_settings('animations'))
                self.appearance.set_theme(shell_settings('wheel-theme'))
            except Exception:
                pass

    def install_extension(self):
        try:
            result = install_gnome()
            self.refresh()
            if result['requires_login']:
                QMessageBox.information(self, 'Integração instalada',
                                        'O GNOME precisa carregar a nova extensão. Saia e entre novamente na sessão.\n'
                                        'O atalho Super+Shift+C já foi configurado na extensão.')
        except Exception as e:
            QMessageBox.warning(self, 'Falha na integração', str(e))

    def save(self):
        try:
            accelerator = validate_shortcut(self.shortcut.text())
            if not (extension_dir() / 'schemas/gschemas.compiled').exists():
                raise ValueError('Instale a integração GNOME primeiro.')
            try:
                shell_settings('wheel-theme')
            except subprocess.CalledProcessError:
                raise ValueError('Atualize a integração pelo botão Instalar a integração, em Geral e atalhos, '
                                 'para habilitar a personalização da roda.') from None
            shell_settings('toggle-wheel', [accelerator])
            shell_settings('drag-key', 'super' if self.modifier.currentIndex() else 'shift')
            shell_settings('animations', self.animations.isChecked())
            shell_settings('wheel-theme', self.appearance.theme_id())
            self.status.show_status('Preferências salvas. Já valem para o próximo arraste.', 'success')
            return True
        except Exception as e:
            QMessageBox.warning(self, 'Verifique as preferências', str(e))
            return False

    def test(self):
        try:
            if not self.save():
                return
            show_wheel([])
            self.close()
        except Exception as e:
            QMessageBox.information(self, 'Roda indisponível', str(e))


class ToolWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, tool, paths, params):
        super().__init__()
        self.tool, self.paths, self.params = tool, paths, params
        self.cancel = threading.Event()

    def run(self):
        try:
            self.done.emit(execute(self.tool, self.paths, self.params, cancel=self.cancel))
        except Exception as e:
            self.failed.emit(str(e))


class ShelfItem(QFrame):
    """Pick this up to drag its files into another application."""

    def __init__(self, paths, title, detail, icon):
        super().__init__()
        self.paths, self.origin = paths, None
        self.setObjectName('card')
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(13, 9, 13, 9)
        row.setSpacing(12)
        picture = QLabel()
        picture.setPixmap(icon)
        picture.setFixedSize(40, 40)
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(picture)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        for text, name in [(title, None), (detail, 'muted')]:
            part = QLabel(text)
            part.setTextFormat(Qt.TextFormat.PlainText)
            part.setWordWrap(True)
            if name:
                part.setObjectName(name)
            texts.addWidget(part)
        row.addLayout(texts, 1)
        self.setToolTip('\n'.join(str(path) for path in paths[:12]))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()

    def mouseReleaseEvent(self, _event):
        self.origin = None

    def mouseMoveEvent(self, event):
        if self.origin is None or (event.position().toPoint() - self.origin).manhattanLength() < \
                QApplication.startDragDistance():
            return
        self.origin = None
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in self.paths])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.findChild(QLabel).pixmap())
        drag.exec(Qt.DropAction.CopyAction)


class Shelf(QDialog):
    """A compact file shelf, kept above other windows while the user finds the destination."""

    def __init__(self, paths):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.paths = paths
        self.setWindowTitle('Cítrica · prateleira')
        self.setMinimumWidth(330)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 13, 14, 14)
        layout.setSpacing(8)
        title = QLabel('Arraste para outro aplicativo')
        title.setObjectName('heading')
        layout.addWidget(title)
        items = QWidget()
        rows = QVBoxLayout(items)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(8)
        if len(paths) > 1:
            rows.addWidget(ShelfItem(paths, f'Todos os {len(paths)} arquivos',
                                     human_size(sum(path.stat().st_size for path in paths)),
                                     line_icon('copy', 'accent_text', 28).pixmap(28, 28)))
        for path in paths[:50]:
            preview = QPixmap(selection_info([path])['preview'] or '')
            icon = preview.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation) if not preview.isNull() else \
                line_icon('document', 'muted', 28).pixmap(28, 28)
            rows.addWidget(ShelfItem([path], path.name, human_size(path.stat().st_size), icon))
        if len(paths) <= 5:
            layout.addWidget(items)
        else:
            rows.addStretch()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setMinimumHeight(360)
            scroll.setWidget(items)
            layout.addWidget(scroll, 1)


class ToolDialog(EditorDialog):
    """Bind the shared visual workspace to the existing cancellable tool worker."""
    def __init__(self, tool, paths):
        super().__init__(tool, paths, worker_factory=ToolWorker)


def file_action(tool, paths, *, resident=False):
    app = QApplication.instance()
    if tool == 'copy_path':
        app.clipboard().setText('\n'.join(str(p) for p in paths))
    elif tool == 'copy':
        mime = QMimeData()
        urls = [QUrl.fromLocalFile(str(p)) for p in paths]
        mime.setUrls(urls)
        if sys.platform == 'win32':
            mime.setData('application/x-qt-windows-mime;value="Preferred DropEffect"', (1).to_bytes(4, 'little'))
        else:
            mime.setData('x-special/gnome-copied-files', ('copy\n' + '\n'.join(u.toString() for u in urls)).encode())
        app.clipboard().setMimeData(mime)
        if resident:
            return None
        # Clipboard ownership must remain alive until the user pastes or replaces it.
        from PySide6.QtCore import QTimer
        timer = QTimer(app)
        timer.timeout.connect(lambda: app.quit() if not app.clipboard().ownsClipboard() else None)
        timer.start(1000)
        return 'resident'
    elif tool == 'terminal':
        directory = str(paths[0] if paths[0].is_dir() else paths[0].parent)
        if sys.platform == 'win32':
            from citrica.runtime import popen_external
            popen_external([__import__('os').environ.get('COMSPEC', 'cmd.exe')], cwd=directory,
                           creationflags=subprocess.CREATE_NEW_CONSOLE)
        elif shutil.which('ptyxis'):
            subprocess.Popen(['ptyxis', '--standalone', '--new-window', '--working-directory', directory],
                             env=external_environment())
        elif shutil.which('gnome-terminal'):
            subprocess.Popen(['gnome-terminal', '--working-directory', directory], env=external_environment())
        else:
            raise ValueError('Nenhum terminal compatível encontrado.')
    elif tool == 'move':
        target = QFileDialog.getExistingDirectory(None, 'Mover originais para')
        if not target:
            return
        from citrica.core import publish
        for path in paths:
            if path.parent == Path(target).resolve():
                continue
            import tempfile
            with tempfile.TemporaryDirectory(prefix='.citrica-', dir=target) as folder:
                staged = Path(folder) / path.name
                shutil.copy2(path, staged)
                publish(staged, Path(target) / path.name)
                path.unlink()
    elif tool == 'share':
        from citrica.runtime import localsend_command, popen_external
        command = localsend_command(paths)
        if not command:
            raise ValueError('Instale LocalSend para compartilhar arquivos.')
        popen_external(command)
    return None


def launch_companion(args):
    app = QApplication.instance() or QApplication([])
    app.setApplicationName('Cítrica')
    app.setDesktopFileName('io.github.GenissonEmilio.citrica')
    app.setWindowIcon(QIcon(str(ICON)))
    apply_style(app)
    paths = [p.expanduser().resolve() for p in args.files]
    if args.pick:
        files, _ = QFileDialog.getOpenFileNames(None, 'Escolher arquivos para a roda')
        if files:
            show_wheel(files)
        return 0
    if args.tool:
        if args.tool not in TOOLS:
            QMessageBox.warning(None, 'Ferramenta inválida', args.tool)
            return 1
        if TOOLS[args.tool].get('actions'):
            try:
                if args.tool == 'float':
                    window = Shelf(paths)
                    window.show()
                    return app.exec()
                result = file_action(args.tool, paths)
                if result == 'resident':
                    return app.exec()
                if args.tool == 'copy_path':
                    # Qt's Wayland clipboard needs an owner; use a tiny message dialog
                    # while the user pastes, instead of destroying the selection.
                    QMessageBox.information(None, 'Caminhos copiados', 'Caminhos copiados. Cole no destino e feche esta mensagem.')
                return 0
            except Exception as e:
                QMessageBox.warning(None, 'Cítrica', str(e))
                return 1
        window = ToolDialog(args.tool, paths)
    elif args.settings:
        window = Settings()
    else:
        from citrica.gui import MainWindow
        window = MainWindow()
        window.set_files(paths)
        # The window can finish closing after it is hidden, when its last
        # background reader stops. Open tool dialogs keep the application alive.
        window.finished.connect(lambda _code: None if any(
            other.isVisible() for other in app.topLevelWidgets() if other is not window) else app.quit())
    window.show()
    if args.screenshot:
        from PySide6.QtCore import QTimer
        def capture():
            window.grab().save(str(args.screenshot))
            app.quit()
        QTimer.singleShot(400, capture)
    result = app.exec()
    if hasattr(window, 'prepare_shutdown'):
        window.prepare_shutdown()
    # Destroy the entire widget tree before PySide's QApplication teardown.
    # Leaving Python-reference cycles for its atexit wrapper traversal can
    # delete individual PDF editor children in an unsafe order.
    from PySide6.QtCore import QCoreApplication, QEvent
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return result
