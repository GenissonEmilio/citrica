"""Resident Windows app, tray, preferences, IPC and asynchronous wheel actions."""
import json
import faulthandler
import logging
import os
import platform
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QCursor, QIcon
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QLabel, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSystemTrayIcon,
)

from citrica import __version__
from citrica.appearance import WheelAppearancePicker
from citrica.companion import Shelf, ToolDialog, file_action
from citrica.core import Options, batch, dependencies, joins_images
from citrica.desktop import request
from citrica.feedback import ProgressCard, result_title
from citrica.gui import MainWindow
from citrica.runtime import package_report
from citrica.settings_ui import ShortcutField, card, gesture_card, scroll_page, settings_frame
from citrica.style import ICON, apply_style
from citrica.windows import config, package
from citrica.windows.ipc import MAX_REQUEST, send, server_name
from citrica.windows.wheel import CENTER, MODES, SIZE, Wheel, hit_test

QA = logging.getLogger('citrica.qa')


@contextmanager
def qa_tracebacks(args):
    """Opt-in fatal crash capture and operation boundaries for desktop QA.

    Only a resident launched explicitly by the desktop harness enables this.
    No input paths or file contents are recorded by the boundary events.
    Never walk live frames from an asynchronous periodic watchdog: CPython3.12
    can crash in that diagnostic itself while Qt/Python threads change frames.
    """
    destination = os.environ.get('CITRICA_QA_TRACEBACK_LOG')
    if not destination or not args.background:
        yield
        return
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path.with_suffix('.events.log'), encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(threadName)s %(message)s'))
    previous_level, previous_propagate = QA.level, QA.propagate
    QA.setLevel(logging.DEBUG)
    QA.propagate = False
    QA.addHandler(handler)
    try:
        with path.open('ab', buffering=0) as traces:
            fatal_was_enabled = faulthandler.is_enabled()
            try:
                # Preserve an existing fatal handler and its destination. A
                # frozen GUI normally has none; capture native crashes there.
                if not fatal_was_enabled:
                    faulthandler.enable(file=traces, all_threads=True)
                QA.debug('resident.qa_fatal_capture start pid=%s', os.getpid())
                yield
            finally:
                if not fatal_was_enabled:
                    faulthandler.disable()
                QA.debug('resident.qa_fatal_capture stop')
    finally:
        QA.removeHandler(handler)
        QA.setLevel(previous_level)
        QA.propagate = previous_propagate
        handler.close()


class Job(QThread):
    result = Signal(object)
    failed = Signal(str)
    step = Signal(int, int, str)

    def __init__(self, operation, reports=False):
        super().__init__()
        self.operation, self.reports, self.cancel = operation, reports, threading.Event()

    def run(self):
        try:
            report = (self.step.emit,) if self.reports else ()
            self.result.emit(self.operation(self.cancel, *report))
        except Exception as error:
            logging.getLogger('citrica').exception('Operação local falhou')
            self.failed.emit(str(error))


class Settings(QDialog):
    def __init__(self, desktop):
        super().__init__()
        self.desktop = desktop
        general, layout = scroll_page()
        gestures, keycaps = gesture_card()
        layout.addWidget(gestures)
        wheel, wheel_layout = card('Roda')
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        self.shortcut = ShortcutField(desktop.settings['shortcut'])
        form.addRow('Abrir a roda com', self.shortcut)
        self.modifier = QComboBox()
        self.modifier.addItems(['Shift', 'Win'])
        self.modifier.setAccessibleName('Tecla para converter durante o arraste')
        self.modifier.currentTextChanged.connect(keycaps['Shift'].setText)
        self.modifier.setCurrentText(desktop.settings['drag_key'])
        form.addRow('Converter ao arrastar', self.modifier)
        self.animations = QCheckBox('Animar a roda')
        self.animations.setChecked(desktop.settings['animations'])
        form.addRow('', self.animations)
        self.startup = QCheckBox('Iniciar na bandeja ao entrar no Windows')
        self.startup.setChecked(config.startup_enabled() if sys.platform == 'win32' else False)
        form.addRow('', self.startup)
        wheel_layout.addLayout(form)
        layout.addWidget(wheel)
        support, support_layout = card('Motores e suporte')
        info = dependencies()
        details = QLabel('Tudo é processado neste computador e os originais são preservados.\n'
                         f"FFmpeg: {'disponível' if info['ffmpeg'] else 'não encontrado'} · "
                         f"LibreOffice: {'disponível' if info['libreoffice'] else 'opcional, não encontrado'}")
        details.setObjectName('muted')
        details.setWordWrap(True)
        support_layout.addWidget(details)
        diagnostics = QPushButton('Salvar diagnóstico para suporte')
        diagnostics.setAutoDefault(False)
        diagnostics.clicked.connect(self.diagnostics)
        support_layout.addWidget(diagnostics, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(support)
        layout.addStretch()
        self.appearance = WheelAppearancePicker(desktop.settings.get('wheel_theme', 'classic'))
        appearance_scroll = QScrollArea()
        appearance_scroll.setWidgetResizable(True)
        appearance_scroll.setWidget(self.appearance)
        self.tabs, self.status = settings_frame(self, general, appearance_scroll, save=self.save, test=self.test)
        if getattr(desktop.native, 'elevated', False):
            self.status.show_status('Executando como administrador: o Windows pode bloquear arrastes do Explorer. '
                                    'Feche pela bandeja e abra o Cítrica com permissões normais.', 'danger')
        elif desktop.hotkey_error:
            self.status.show_status(desktop.hotkey_error, 'danger')
        else:
            self.status.show_status('O Cítrica continua na bandeja ao fechar esta janela.')

    def save(self):
        try:
            self.desktop.apply_settings({'shortcut': self.shortcut.text().strip(),
                'drag_key': self.modifier.currentText(), 'animations': self.animations.isChecked(),
                'wheel_theme': self.appearance.theme_id()})
            if sys.platform == 'win32':
                config.set_startup(self.startup.isChecked())
            self.status.show_status('Preferências salvas. O atalho e a tecla de arraste já estão ativos.', 'success')
            return True
        except Exception as error:
            QMessageBox.warning(self, 'Verifique as preferências', str(error))
            return False

    def test(self):
        if not self.save():
            return
        self.hide()
        self.desktop.show_wheel([])

    def diagnostics(self):
        name, _ = QFileDialog.getSaveFileName(self, 'Salvar diagnóstico',
                                              str(Path.home() / 'citrica-diagnostico.json'), 'JSON (*.json)')
        if name:
            data = {'version': __version__, 'platform': platform.platform(),
                    'dependencies': dependencies(), 'packages': package_report(),
                    'desktop': self.desktop.status(),
                    'preferences': self.desktop.settings}
            data['desktop'].pop('paths', None)
            Path(name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            self.status.show_status('Diagnóstico salvo.', 'success')


class Desktop(QObject):
    def __init__(self, app, native_factory=None, listen=True):
        super().__init__()
        self.app, self.settings = app, config.load()
        self.paths, self.palette, self.mode, self.page = [], None, 'convert', 0
        self.generation, self.busy, self.active, self.dragging = 0, False, False, False
        self.armed = False
        self.drag_epoch, self.drag_candidates, self.drag_verified = 0, [], False
        self.pending_drop = None
        self.offer_formats = []
        self.preview_error = ''
        self.jobs, self.windows = set(), set()
        self.counts = {'converted': 0, 'errors': 0}
        self.last_message, self.hotkey_error = '', ''
        self._quitting = False
        self.wheel = Wheel(lambda: self.settings['animations'])
        self.wheel.set_theme(self.settings.get('wheel_theme', 'classic'))
        self.wheel.filesOffered.connect(self.offer)
        self.wheel.dropped.connect(self.drop)
        self.wheel.offerObserved.connect(self.observe_offer)
        self.wheel.chosen.connect(self.apply)
        self.wheel.cancelled.connect(self.hide_wheel)
        self.wheel.pickFiles.connect(self.pick)
        self.wheel.modeChosen.connect(self.choose_mode)
        self.progress = ProgressCard()
        self.progress.cancelled.connect(self.cancel_conversion)
        self.conversion = None
        if native_factory is None:
            from citrica.windows.native import NativeDesktop
            native_factory = NativeDesktop
        self.native = native_factory(app, self.settings)
        self.native.toggle.connect(self.toggle)
        self.native.mode.connect(self.drag_mode)
        self.native.released.connect(self.release)
        self.native.key.connect(lambda key: self.wheel.keyboard(key, QCursor.pos()))
        if hasattr(self.native, 'dragStarted'):
            self.native.dragStarted.connect(self.prepare_drag)
        try:
            self.native.register(self.settings['shortcut'])
        except ValueError as error:
            self.hotkey_error = str(error)
        self.tray = QSystemTrayIcon(QIcon(str(ICON)), self)
        self.tray.setToolTip('Cítrica · arraste e pressione Shift')
        menu = QMenu()
        for title, action in [('Abrir o Cítrica', self.show_home), ('Mostrar roda', lambda: self.show_wheel([])),
                              ('Escolher arquivos para a roda', self.pick),
                              ('Configurações', self.show_settings), ('Sair', self.quit)]:
            item = QAction(title, menu)
            item.triggered.connect(action)
            menu.addAction(item)
        self.tray.setContextMenu(menu)
        self.menu = menu
        self.tray.activated.connect(lambda reason: self.show_home()
                                   if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.show()
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        if listen and not self.server.listen(server_name()):
            raise RuntimeError('Já existe uma instância do Cítrica. Aguarde e tente novamente.')
        self.pointer_timer = QTimer(self)
        self.pointer_timer.timeout.connect(self.poll_pointer)
        self.drag_release_timer = QTimer(self)
        self.drag_release_timer.setSingleShot(True)
        self.drag_release_timer.timeout.connect(self.finish_release)
        self._released_epoch = None
        self.pointer_timer.start(20)

    def _accept(self):
        QA.debug('ipc.accept')
        socket = self.server.nextPendingConnection()
        buffer = bytearray()
        def read():
            buffer.extend(bytes(socket.readAll()))
            if len(buffer) > MAX_REQUEST:
                socket.abort()
                return
            if b'\n' not in buffer:
                return
            try:
                payload = json.loads(buffer.split(b'\n', 1)[0])
                QA.debug('ipc.dispatch begin op=%s', payload.get('op'))
                result = self.dispatch(payload)
                QA.debug('ipc.dispatch end')
            except Exception as error:
                result = {'error': str(error)}
            socket.write(json.dumps(result, ensure_ascii=False).encode('utf-8') + b'\n')
            socket.disconnectFromServer()
        socket.readyRead.connect(read)
        socket.disconnected.connect(socket.deleteLater)
        if socket.bytesAvailable():
            read()

    def dispatch(self, payload):
        op = payload.get('op')
        if op == 'status':
            return self.status()
        if op == 'show':
            paths = payload.get('paths', [])
            if not isinstance(paths, list) or len(paths) > 1000 or not all(isinstance(p, str) for p in paths):
                raise ValueError('Seleção inválida.')
            self.show_wheel([Path(p).resolve() for p in paths])
        elif op == 'pick':
            QTimer.singleShot(0, self.pick)
        elif op == 'settings':
            QTimer.singleShot(0, self.show_settings)
        elif op == 'home':
            QTimer.singleShot(0, self.show_home)
        elif op == 'quit':
            QTimer.singleShot(0, self.quit)
        else:
            raise ValueError('Comando desconhecido.')
        return {'ok': True}

    def status(self):
        return {'platform': 'windows', 'version': __version__, 'visible': self.active, 'armed': self.armed,
                'origin': [self.wheel.x(), self.wheel.y()],
                'paths': [str(p) for p in self.paths], 'items': self.wheel.items,
                'selection': self.wheel.info, 'selected': self.wheel.selected,
                'cachedSelection': self.palette is not None, 'dragging': self.dragging,
                'busy': self.busy, 'mode': self.mode, 'counts': dict(self.counts),
                'offer_verified': self.drag_verified, 'offer_formats': self.offer_formats,
                'elevated': getattr(self.native, 'elevated', False),
                'preview_error': self.preview_error,
                'shortcut': self.settings['shortcut'], 'hotkey_active': not bool(self.hotkey_error),
                'hotkey_error': self.hotkey_error, 'last_message': self.last_message}

    def job(self, operation, done, failed=None, step=None):
        """``step`` receives (done, total, name); its operation takes a reporter too."""
        job = Job(operation, bool(step))
        if step:
            job.step.connect(step)
        job.on_done = done
        job.on_failed = failed or (lambda error: self.notify('Cítrica · falha', error))
        self.jobs.add(job)
        job.result.connect(self._job_result)
        job.failed.connect(self._job_error)
        job.finished.connect(self._job_finished)
        job.start()
        return job

    @Slot(object)
    def _job_result(self, result):
        self.sender().on_done(result)

    @Slot(str)
    def _job_error(self, error):
        self.sender().on_failed(error)

    @Slot()
    def _job_finished(self):
        QA.debug('job.finished begin')
        job = self.sender()
        self.jobs.discard(job)
        job.deleteLater()
        QA.debug('job.finished deleteLater queued')

    def notify(self, title, message):
        self.last_message = message
        self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 6000)

    def toggle(self):
        if self.active or self.armed:
            self.hide_wheel()
            return
        window = self.native.foreground()
        self.show_wheel([])
        if self.active:
            self.load_selection(window)

    def load_selection(self, hwnd):
        """Fill the wheel just opened by the shortcut with the files selected in that Explorer window."""
        from citrica.windows.explorer import preview_files
        token = self.generation
        def done(paths):
            # A drag, a pick or a dismissal in the meantime owns the wheel.
            if paths and token == self.generation and self.active and not self.dragging:
                self.show_wheel(paths)
        def failed(error):
            logging.getLogger('citrica').info('Seleção do Explorer indisponível: %s', error)
        self.job(lambda _cancel: preview_files(hwnd), done, failed)

    def show_wheel(self, paths, mode='convert', dragging=False, verified=True):
        if self.busy or self._quitting:
            self.notify('Cítrica', 'Aguarde a conversão em andamento ou cancele no canto da tela.')
            return
        self.progress.hide()
        paths = list(dict.fromkeys(Path(p).resolve() for p in paths))
        if len(paths) > 1000 or any(not p.is_file() for p in paths):
            self.notify('Cítrica', 'Selecione até 1000 arquivos locais existentes.')
            return
        changed = paths != self.paths
        if changed or not self.active:
            self.generation += 1
            self.palette = None
            self.wheel.clear()
        self.paths, self.mode, self.dragging, self.page = paths, mode, dragging, 0
        self.drag_verified = verified
        if not self.active:
            cursor = QCursor.pos()
            screen = self.app.screenAt(cursor) or self.app.primaryScreen()
            rect = screen.availableGeometry()
            position = QPoint(max(rect.left(), min(cursor.x()-CENTER, rect.right()-SIZE+1)),
                              max(rect.top(), min(cursor.y()-CENTER, rect.bottom()-SIZE-35)))
            self.wheel.present(self.wheel.pos() if self.armed else position)
        self.armed = False
        self.active = self.native.visible = True
        if self.palette:
            self.render()
        elif paths:
            self.load_palette()

    def load_palette(self):
        token, paths = self.generation, list(self.paths)
        QA.debug('palette.begin generation=%s files=%s', token, len(paths))
        def done(palette):
            QA.debug('palette.done generation=%s current=%s active=%s', token, self.generation, self.active)
            if token != self.generation or not self.active:
                return
            self.palette = palette
            self.render()
        def failed(error):
            QA.debug('palette.failed generation=%s', token)
            if token == self.generation and self.active:
                self.hide_wheel()
                self.notify('Cítrica · seleção inválida', error)
        self.job(lambda _cancel: request({'op': 'palette', 'paths': [str(p) for p in paths]}), done, failed)

    def render(self):
        if not self.palette:
            return
        items = self.palette['modes'].get(self.mode, [])
        pages = max(1, math_ceil(len(items), 7))
        if pages > 1:
            current = items[self.page*7:self.page*7+7] + [{'id': str((self.page+1) % pages),
                'label': f'Mais · {self.page+1}/{pages}', 'kind': 'page'}]
        else:
            current = items
        modes = [mode for mode, _title in MODES if self.palette['modes'].get(mode)]
        self.wheel.set_palette(self.paths, current, self.palette['selection'], self.mode, modes)
        if not items:
            self.notify('Cítrica', 'Nenhuma operação disponível para este tipo de arquivo.')
        if self.pending_drop and self.pending_drop[0] == self.generation:
            _token, point = self.pending_drop
            self.pending_drop = None
            selected = hit_test(point.x(), point.y(), len(current))
            if selected >= 0:
                self.apply(current[selected])
            else:
                self.hide_wheel()

    def choose_mode(self, mode):
        """A tab of the open wheel, by click, keyboard or while dragging over it."""
        self.mode, self.page = mode, 0
        self.render()

    def observe_offer(self, formats):
        self.offer_formats = [str(f)[:200] for f in formats[:64]]

    def prepare_drag(self, hwnd):
        self.drag_epoch += 1
        epoch = self.drag_epoch
        QA.debug('preview.begin epoch=%s hwnd=%s', epoch, hwnd)
        self.drag_candidates = []
        self.preview_error = ''
        from citrica.windows.explorer import preview_files
        def done(paths):
            QA.debug('preview.done epoch=%s current=%s files=%s', epoch, self.drag_epoch, len(paths))
            if epoch != self.drag_epoch or not self.native.left_down():
                return
            self.drag_candidates = paths
            if paths and self.armed:
                self.show_wheel(paths, self.mode, dragging=True, verified=False)
        def failed(error):
            QA.debug('preview.failed epoch=%s', epoch)
            if epoch == self.drag_epoch:
                self.preview_error = error
            logging.getLogger('citrica').info('Prévia Explorer indisponível: %s', error)
        self.job(lambda _cancel: preview_files(hwnd), done, failed)

    def offer(self, paths):
        if paths != self.paths or not self.active:
            self.show_wheel(paths, self.mode, dragging=True)
        else:
            self.dragging = True
        self.drag_verified = True

    def drop(self, paths, point):
        QA.debug('drop.begin generation=%s files=%s', self.generation, len(paths))
        self.offer(paths)  # An actual OLE drop always supersedes a selection preview.
        self.dragging = False
        self.pending_drop = (self.generation, point)
        if self.palette:
            self.render()
        QA.debug('drop.end generation=%s', self.generation)

    def drag_mode(self, mode):
        QA.debug('drag_mode.begin mode=%s active=%s armed=%s', mode, self.active, self.armed)
        if self.active and not self.dragging and self.native.left_down():
            # A wheel left open by More or the global shortcut is not the new
            # physical drag. Discard that selection before probing this gesture;
            # prepare_drag already owns any pending Explorer preview for it.
            self.active = self.armed = False
            self.pending_drop = None
            self.drag_release_timer.stop()
        if not self.active:
            if self.busy or self._quitting:
                return
            self.mode = mode
            if not self.armed:
                self.generation += 1
                self.paths, self.palette = [], None
                self.wheel.clear()
            if not self.armed or self.wheel.probing:
                cursor = QCursor.pos()
                screen = self.app.screenAt(cursor) or self.app.primaryScreen()
                rect = screen.availableGeometry()
                position = QPoint(max(rect.left(), min(cursor.x()-CENTER, rect.right()-SIZE+1)),
                                  max(rect.top(), min(cursor.y()-CENTER, rect.bottom()-SIZE-35)))
                # Only reveal the ring once Qt receives a real local-file OLE
                # offer. Text selection and moving windows stay invisible.
                self.wheel.present(position, probing=True)
                self.armed = self.dragging = self.native.visible = True
            if self.drag_candidates:
                self.show_wheel(self.drag_candidates, mode, dragging=True, verified=False)
        elif mode != self.mode:
            self.mode, self.page = mode, 0
            self.render()
        QA.debug('drag_mode.end mode=%s active=%s armed=%s', self.mode, self.active, self.armed)

    def release(self):
        if not (self.dragging or self.armed) or self.drag_release_timer.isActive():
            return
        self._released_epoch = self.drag_epoch
        # OLE may dispatch Drop just after the physical button-up. Let its
        # validated file offer commit first. A late offer changes the palette
        # generation, but must not cancel dismissal of this physical drag.
        self.drag_release_timer.start(250)

    def finish_release(self):
        if (self._released_epoch == self.drag_epoch and (self.dragging or self.armed)
                and not self.native.left_down()):
            self.hide_wheel()

    def poll_pointer(self):
        if self.active:
            self.wheel.pointer(QCursor.pos())
        if self.dragging or self.armed:
            # Explorer's native OLE loop can consume the button-up notification.
            # Check its real state as well, without closing manually opened wheels
            # or a committed drop that is waiting for asynchronous file analysis.
            if self.native.left_down():
                self.drag_release_timer.stop()
            else:
                self.release()

    def hide_wheel(self):
        QA.debug('hide.begin generation=%s', self.generation)
        self.drag_release_timer.stop()
        self.generation += 1
        self.paths, self.palette, self.dragging, self.active = [], None, False, False
        self.armed = False
        self.drag_epoch += 1
        self.drag_candidates, self.drag_verified, self.pending_drop = [], False, None
        self.page = 0
        self.native.visible = False
        self.native.reset_drag()
        self.wheel.dismiss()
        QA.debug('hide.end generation=%s', self.generation)

    def apply(self, item):
        if self.dragging and not self.drag_verified:
            self.notify('Cítrica', 'Mova o arquivo sobre a opção e solte para confirmar o arraste.')
            return
        if item['kind'] == 'page':
            # Dropping on More ends OLE, but keeps this selection available for
            # the next click. A subsequent fresh opening still clears it.
            self.dragging = False
            self.native.reset_drag()
            self.page = int(item['id'])
            self.render()
            return
        paths = list(self.paths)
        self.hide_wheel()
        if not paths:
            return
        if item['kind'] == 'tool':
            # Return to OLE before touching the clipboard or opening a dialog.
            # Explorer can still own its data object while Drop is on our stack.
            def action():
                if self._quitting:
                    return
                try:
                    if item['id'] == 'float':
                        self.keep_window(Shelf(paths))
                    elif item['id'] in {'copy', 'copy_path', 'terminal', 'move', 'share'}:
                        file_action(item['id'], paths, resident=True)
                    else:
                        self.keep_window(ToolDialog(item['id'], paths))
                except Exception as error:
                    self.notify('Cítrica · falha', str(error))
            QTimer.singleShot(0, action)
            return
        self.busy = True
        joined = len(paths) if joins_images(paths, item['id']) else 0
        self.progress.start(item['label'], paths, joined)
        def work(cancel, report):
            outputs, errors, done = [], [], 0
            def progress(source, results, error):
                nonlocal done
                done += 1
                outputs.extend(results)
                if error and not cancel.is_set():
                    errors.append(f'{source.name}: {error}')
                report(done, len(paths), source.name)
            batch(paths, item['id'], None, Options(), cancel, progress)
            return {'outputs': outputs, 'errors': errors, 'cancelled': cancel.is_set()}
        def done(result):
            outputs, errors = result['outputs'], result['errors']
            self.busy, self.conversion = False, None
            self.counts['converted'] += len(outputs)
            self.counts['errors'] += len(errors)
            self.last_message = '\n'.join(errors) or result_title(outputs, joined)
            if not self._quitting:
                self.progress.finish(outputs, errors, result['cancelled'], joined)
        def failed(error):
            self.busy, self.conversion = False, None
            self.counts['errors'] += 1
            self.last_message = error
            if not self._quitting:
                self.progress.finish([], [error])
        self.conversion = self.job(work, done, failed, self.progress.step)

    def cancel_conversion(self):
        if self.conversion:
            self.conversion.cancel.set()

    def keep_window(self, window):
        self.windows.add(window)
        # Retain the wrapper until Qt destroys the widget tree, outside the
        # finished signal's call stack. Dropping it here can leave child
        # wrappers to PySide's unsafe interpreter-exit destruction order.
        window.finished.connect(window.deleteLater)
        window.destroyed.connect(lambda: self.windows.discard(window))
        window.show()
        window.raise_()
        window.activateWindow()

    def show_home(self):
        """The full window: the same operations, with the files in view."""
        existing = next((w for w in self.windows if isinstance(w, MainWindow)), None)
        if existing:
            existing.showNormal()
            existing.raise_()
            existing.activateWindow()
            return
        state = (False, 'Atalho indisponível') if self.hotkey_error else (True, f"Roda: {self.settings['shortcut']}")
        self.keep_window(MainWindow(keep=self.keep_window, wheel_state=state, show_settings=self.show_settings))

    def show_settings(self):
        if self.hotkey_error:
            self.notify('Cítrica · atalho indisponível', self.hotkey_error)
        existing = next((w for w in self.windows if isinstance(w, Settings)), None)
        if existing:
            existing.show()
            existing.raise_()
            existing.activateWindow()
        else:
            self.keep_window(Settings(self))

    def pick(self):
        self.hide_wheel()
        names, _ = QFileDialog.getOpenFileNames(None, 'Escolher arquivos para a roda')
        if names:
            self.show_wheel([Path(name) for name in names])

    def apply_settings(self, settings):
        previous = dict(self.settings)
        self.native.register(settings['shortcut'])
        try:
            config.save(settings)
        except Exception:
            self.native.register(previous['shortcut'])
            raise
        self.settings.update(settings)
        self.wheel.set_theme(self.settings.get('wheel_theme', 'classic'))
        self.hotkey_error = ''

    def quit(self):
        self._quitting = True
        self.hide_wheel()
        for job in self.jobs:
            job.cancel.set()
        for window in list(self.windows):
            window.close()
            # QDialog.close() does not emit finished when it was already
            # hidden by Save and test. Still dispose it on quit, after any
            # editor threads have stopped, so the resident cannot wait forever.
            if not window.isVisible() and not getattr(window, 'busy', lambda: False)():
                if hasattr(window, 'prepare_shutdown'):
                    window.prepare_shutdown()
                window.deleteLater()
        if self.jobs or self.windows:
            QTimer.singleShot(100, self.quit)
            return
        self.close()
        self.app.quit()

    def close(self):
        self.native.close()
        self.pointer_timer.stop()
        self.drag_release_timer.stop()
        self.server.close()
        self.tray.hide()
        self.wheel.hide()
        self.progress.hide()

    def prepare_shutdown(self):
        """Join editor threads and destroy widgets before QApplication teardown."""
        self.close()
        for job in list(self.jobs):
            job.cancel.set()
            job.wait()
            job.deleteLater()
        self.jobs.clear()
        for window in list(self.windows):
            if hasattr(window, 'prepare_shutdown'):
                window.prepare_shutdown()
            window.deleteLater()
        self.wheel.deleteLater()
        self.progress.deleteLater()
        self.menu.deleteLater()
        self.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def math_ceil(value, divisor):
    return (value + divisor - 1) // divisor


def launch(args):
    with qa_tracebacks(args):
        return _launch(args)


def _launch(args):
    if args.quit:
        from citrica.windows.ipc import quit_resident
        return quit_resident()
    app = QApplication.instance() or QApplication([])
    app.setApplicationName('Cítrica')
    app.setOrganizationName('GenissonEmilio')
    app.setWindowIcon(QIcon(str(ICON)))
    apply_style(app)
    app.setQuitOnLastWindowClosed(False)
    from logging.handlers import RotatingFileHandler
    log_dir = (package.application_paths()['local_cache'] / 'Citrica/Logs' if package.package_family_name()
               else Path(os.environ.get('LOCALAPPDATA', config.config_dir().parent)) / 'Citrica/Logs')
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / 'citrica.log', maxBytes=1024*1024, backupCount=2, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logging.getLogger('citrica').addHandler(handler)
    logging.getLogger('citrica').setLevel(logging.INFO)
    def report_exception(kind, error, traceback):
        logging.getLogger('citrica').error('Falha na interface', exc_info=(kind, error, traceback))
        QMessageBox.warning(None, 'Cítrica · falha', str(error) + '\nUse as configurações para salvar um diagnóstico.')
    sys.excepthook = report_exception
    payload = ({'op': 'show', 'paths': [str(p.resolve()) for p in args.files]} if args.files or args.wheel or args.dock
               else {'op': 'pick'} if args.pick else {'op': 'status'} if args.background
               else {'op': 'settings'} if args.settings else {'op': 'home'})
    existing = send(payload)
    if existing is not None:
        return 1 if existing.get('error') else 0
    desktop = Desktop(app)
    app.aboutToQuit.connect(desktop.close)
    if payload['op'] != 'status':
        desktop.dispatch(payload)
    if args.screenshot:
        def capture():
            window = next((w for w in desktop.windows if isinstance(w, (Settings, MainWindow))), None)
            if window:
                window.grab().save(str(args.screenshot))
            desktop.quit()
        QTimer.singleShot(600, capture)
    try:
        return app.exec()
    finally:
        desktop.prepare_shutdown()
