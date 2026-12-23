"""The Cítrica window: add files, choose a format or tool, open the result.

The desktop wheel is the shortest path. This window offers the same operations
to people who prefer to see their files first, and to desktops without a wheel.
"""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QThread, QUrl, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMenu, QProgressBar,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from citrica.core import LABELS, Options, batch, by_name, common_formats, family, joins_images
from citrica.feedback import copies_ready, human_size, plural, result_title, reveal
from citrica.style import ICON, STYLE as STYLE, color, line_icon

FORMAT_HINTS = {
    'png': 'sem perda', 'jpg': 'fotos', 'webp': 'para sites', 'avif': 'bem leve', 'heic': 'iPhone',
    'tiff': 'impressão', 'bmp': 'sem compressão', 'gif': '256 cores', 'pdf': 'documento',
    'docx': 'Word', 'odt': 'LibreOffice', 'txt': 'só o texto', 'xlsx': 'Excel', 'ods': 'LibreOffice',
    'csv': 'dados simples', 'pptx': 'PowerPoint', 'odp': 'LibreOffice', 'mp4': 'abre em tudo',
    'webm': 'para sites', 'mkv': 'para guardar', 'mov': 'Apple', 'mp3': 'abre em tudo', 'wav': 'sem compressão',
    'flac': 'sem perda', 'ogg': 'aberto', 'opus': 'bem leve', 'm4a': 'Apple', 'aiff': 'sem compressão',
    'srt': 'legenda comum', 'vtt': 'legenda para web', 'zip': 'abre em tudo', 'tar': 'sem compressão',
    'tar.gz': 'comum no Linux', 'stl': 'modelo 3D',
}
VIDEO_HINTS = {'gif': 'animação curta', 'mp3': 'só o áudio', 'wav': 'só o áudio'}
FAMILY_ICONS = {'image': 'background', 'video': 'video', 'audio': 'normalize', 'archive': 'archive',
                'sheet': 'sheet', 'gcode': 'model'}
# Above this, one widget per file would cost more than the list helps.
MAX_ROWS = 200


def label(text='', name=None, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)  # File names are never markup.
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback, name=None, icon=None):
    widget = QPushButton(text)
    if name:
        widget.setObjectName(name)
    if icon:
        widget.setIcon(line_icon(icon, 'accent_text' if name == 'quiet' else 'text', 18))
        widget.setIconSize(QSize(18, 18))
    widget.clicked.connect(lambda _checked=False: callback())
    return widget


def paths_from_mime(mime) -> list[Path]:
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile() and Path(url.toLocalFile()).is_file()]


def set_property(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class Worker(QThread):
    item_done = Signal(object, list, str)

    def __init__(self, paths, fmt, output, opts):
        super().__init__()
        self.paths, self.fmt, self.output, self.opts = paths, fmt, output, opts
        self.cancel = threading.Event()

    def run(self):
        batch(self.paths, self.fmt, self.output, self.opts, self.cancel,
              lambda source, result, error: self.item_done.emit(source, result, error))


class DetailsWorker(QThread):
    """Thumbnails and dimensions, read away from the interface thread."""
    ready = Signal(object, str, str)

    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.cancel = threading.Event()

    def run(self):
        from PIL import Image
        from citrica.preview import selection_info
        for path in self.paths:
            if self.cancel.is_set():
                return
            preview, size = '', ''
            try:
                preview = selection_info([path])['preview'] or ''
                if family(path) == 'image':
                    with Image.open(path) as image:
                        turned = image.getexif().get(274, 1) >= 5
                        width, height = image.size[::-1] if turned else image.size
                    size = f'{width} × {height}'
            except Exception:
                pass  # The engine reports an unreadable file when it is converted.
            self.ready.emit(path, preview, size)


class StateWorker(QThread):
    """Ask the desktop about the wheel without delaying the first paint."""
    ready = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.cancel = threading.Event()

    def run(self):
        from citrica.desktop import SHELL_REVISION, SHELL_VERSION, extension_status, gnome_environment
        if not gnome_environment()['supported']:
            self.ready.emit(False, 'Roda indisponível neste desktop')
            return
        state = extension_status()
        if (state.get('version'), state.get('revision')) == (SHELL_VERSION, SHELL_REVISION):
            self.ready.emit(True, 'Roda ativa')
        elif state.get('version') or state.get('installed'):
            self.ready.emit(False, 'Roda: saia e entre na sessão')
        else:
            self.ready.emit(False, 'Ativar a roda')


class ElidedLabel(QLabel):
    """Keep the start and the extension of a long file name visible."""

    def __init__(self, text):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, self.width()))


class FileRow(QFrame):
    removed = Signal(object)

    def __init__(self, path):
        super().__init__()
        self.path, self.output, self.dimensions = path, None, ''
        self.setObjectName('row')
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 9, 8, 9)
        row.setSpacing(11)
        self.thumb = QLabel()
        self.thumb.setFixedSize(42, 42)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.thumb)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.name = ElidedLabel(path.name)
        self.name.setToolTip(str(path))
        font = QFont(self.name.font())
        font.setBold(True)
        self.name.setFont(font)
        texts.addWidget(self.name)
        self.detail = label('', 'muted', wrap=True)
        texts.addWidget(self.detail)
        row.addLayout(texts, 1)
        self.open_button = button('Abrir', self.open_output, 'quiet')
        self.open_button.setAccessibleName(f'Abrir a cópia de {path.name}')
        self.open_button.hide()
        row.addWidget(self.open_button)
        self.remove_button = QToolButton()
        self.remove_button.setObjectName('quiet')
        self.remove_button.setFixedSize(30, 30)
        self.remove_button.setToolTip('Tirar da lista')
        self.remove_button.setAccessibleName(f'Tirar {path.name} da lista')
        self.remove_button.clicked.connect(lambda: self.removed.emit(self.path))
        row.addWidget(self.remove_button)
        self.refresh_icons()
        self.describe()

    def refresh_icons(self):
        if self.thumb.property('photo') is None:
            self.thumb.setPixmap(line_icon(FAMILY_ICONS.get(family(self.path), 'document'), 'muted', 30).pixmap(30, 30))
        self.remove_button.setIcon(line_icon('close', 'muted', 18))

    def describe(self):
        extension = self.path.name.lower().endswith('.tar.gz') and 'TAR.GZ' or self.path.suffix[1:].upper()
        try:
            size = human_size(self.path.stat().st_size)
        except OSError:
            size = 'arquivo não encontrado'
        self.set_detail(' · '.join(filter(None, [extension or 'Sem extensão', self.dimensions, size])), 'muted')

    def set_detail(self, text, role):
        self.detail.setText(text)
        self.detail.setObjectName(role)
        self.detail.style().unpolish(self.detail)
        self.detail.style().polish(self.detail)

    def details_ready(self, preview, dimensions):
        self.dimensions = dimensions
        pixmap = QPixmap(preview) if preview else QPixmap()
        if not pixmap.isNull():
            ratio = self.devicePixelRatioF()
            pixmap = pixmap.scaled(QSize(42, 42) * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            pixmap.setDevicePixelRatio(ratio)
            self.thumb.setProperty('photo', True)
            self.thumb.setPixmap(pixmap)
        if self.output is None and self.detail.objectName() == 'muted':
            self.describe()

    def waiting(self, active):
        self.output = None
        self.open_button.hide()
        self.set_detail('Convertendo…' if active else 'Na fila', 'muted')

    def done(self, outputs):
        self.output = outputs[0]
        before, after = self.path.stat().st_size, sum(path.stat().st_size for path in outputs)
        text = f'{outputs[0].name} · {human_size(after)}'
        if len(outputs) > 1:
            text = f'{copies_ready(len(outputs))} · {human_size(after)}'
        elif family(self.path) == family(outputs[0]) and after < before * .99:
            text += f' ({round((before - after) / before * 100)}% menor)'
        self.set_detail('✓ ' + text, 'success')
        self.open_button.show()

    def joined(self, output, page):
        """This image became one page of a document shared with the other rows."""
        self.output = output
        self.set_detail(f'✓ Página {page} de {output.name}', 'success')
        self.open_button.setVisible(page == 1)

    def failed(self, error):
        self.set_detail(error if len(error) <= 240 else error[:239] + '…', 'danger')
        self.detail.setToolTip(error)

    def open_output(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output)))


class CitrusRing(QWidget):
    """The empty wheel, drawn with the same sectors the user meets on the desktop."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(176, 176)
        self.lit = False

    def paintEvent(self, _event):
        from citrica.windows.icons import draw_icon
        from citrica.windows.wheel import CENTER, SIZE, sector_path
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / SIZE, self.height() / SIZE)
        accent = color('accent')
        for index in range(8):
            fill = QColor(accent)
            fill.setAlphaF(.95 if self.lit else .26 + .05 * (index % 2))
            painter.fillPath(sector_path(index, 8), fill)
        draw_icon(painter, 'add', QRectF(CENTER - 34, CENTER - 34, 68, 68), color('text'))


class DropZone(QFrame):
    """The empty state is one large target and one button."""

    def __init__(self, browse):
        super().__init__()
        self.dragging = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 26)
        layout.setSpacing(10)
        layout.addStretch()
        self.ring = CitrusRing()
        layout.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(8)
        self.title = label('Solte seus arquivos aqui', 'title')
        layout.addWidget(self.title, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(label('Imagens, vídeos, áudios, PDF, documentos, G-code, legendas e arquivos compactados.', 'muted'),
                         0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(8)
        self.browse_button = button('Escolher arquivos', browse, 'primary')
        self.browse_button.setMinimumWidth(190)
        layout.addWidget(self.browse_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()

    def set_dragging(self, dragging):
        self.dragging = self.ring.lit = dragging
        self.title.setText('Pode soltar' if dragging else 'Solte seus arquivos aqui')
        self.ring.update()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), 16, 16)
        painter.fillPath(outline, color('accent_soft' if self.dragging else 'surface'))
        pen = QPen(color('accent' if self.dragging else 'field_line'), 2 if self.dragging else 1.4)
        pen.setDashPattern([5, 5])
        painter.setPen(pen)
        painter.drawPath(outline)


class TileGrid(QWidget):
    """Equal tiles in as many columns as the window can show without clipping."""
    GAP = 8

    def __init__(self, tiles, minimum, height):
        super().__init__()
        self.tiles, self.minimum, self.tile_height = tiles, minimum, height
        for tile in tiles:
            tile.setParent(self)
        self.setMinimumWidth(minimum)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        columns = max(1, min(5, (self.width() + self.GAP) // (self.minimum + self.GAP)))
        width = (self.width() - self.GAP * (columns - 1)) // columns
        for index, tile in enumerate(self.tiles):
            tile.setGeometry(index % columns * (width + self.GAP),
                             index // columns * (self.tile_height + self.GAP), width, self.tile_height)
        rows = -(-len(self.tiles) // columns)
        self.setFixedHeight(rows * (self.tile_height + self.GAP) - self.GAP)


class FormatButton(QPushButton):
    def __init__(self, fmt, kind, joined=False):
        super().__init__()
        self.setObjectName('format')
        title = 'PDF único' if joined else fmt.upper()
        hint = 'junta todas' if joined else \
            (VIDEO_HINTS if kind == 'video' else {}).get(fmt) or FORMAT_HINTS.get(fmt, '')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 7, 2, 7)
        layout.setSpacing(1)
        for text, name in [(title, 'formatName'), (hint, 'formatHint')]:
            if text:
                part = label(text, name)
                part.setAlignment(Qt.AlignmentFlag.AlignCenter)
                part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                layout.addWidget(part)
        self.setAccessibleName(f'Converter para {title}')
        if joined:
            self.setToolTip('Uma página por imagem, na ordem dos nomes. Para escolher a ordem, use Criar PDF.')
        self.setAccessibleDescription(hint)


class MainWindow(QMainWindow):
    """Owned by the resident on Windows and by the application itself on Linux.

    ``keep`` retains the tool dialogs. ``wheel_state`` gives the resident's own
    status; without it, the window asks the GNOME integration in the background.
    """
    finished = Signal(int)

    def __init__(self, *, keep=None, wheel_state=None, show_settings=None):
        super().__init__()
        self.paths, self.outputs, self.rows = [], [], {}
        self.format_buttons, self.tool_buttons, self.action_buttons = {}, {}, {}
        self.worker, self.output_dir = None, None
        self.preview_threads, self.windows = [], set()
        self.keep = keep or self._keep
        self._show_settings = show_settings or self._open_settings
        self._converted, self._errors, self._closing = False, [], False
        self.setWindowTitle('Cítrica')
        self.setWindowIcon(QIcon(str(ICON)))
        self.setAcceptDrops(True)
        self.setMinimumSize(700, 500)
        area = self.screen().availableGeometry()
        self.resize(min(1000, area.width() - 32), min(700, area.height() - 64))
        root = QWidget()
        self.setCentralWidget(root)
        page = QVBoxLayout(root)
        page.setContentsMargins(22, 14, 22, 18)
        page.setSpacing(14)
        page.addLayout(self._header())
        self.stack = QStackedWidget()
        self.stack.addWidget(self._empty_page())
        self.stack.addWidget(self._files_page())
        page.addWidget(self.stack, 1)
        for key, callback in [(QKeySequence.StandardKey.Open, self.browse),
                              (QKeySequence.StandardKey.Paste, self.paste), (QKeySequence('Escape'), self.cancel)]:
            QShortcut(key, self, callback)
        self.set_files([])
        if wheel_state:
            self._wheel_state(*wheel_state)
        else:
            state = StateWorker()
            state.ready.connect(self._wheel_state)
            self._start_background(state)

    # Structure -----------------------------------------------------------

    def _header(self):
        header = QHBoxLayout()
        header.setSpacing(9)
        logo = QLabel()
        logo.setPixmap(QIcon(str(ICON)).pixmap(30, 30))
        header.addWidget(logo)
        header.addWidget(label('Cítrica', 'brand'))
        header.addStretch()
        self.wheel_button = button('Verificando a roda…', self._show_settings, 'quiet')
        self.wheel_button.setToolTip('Atalhos, estilo e situação da roda no desktop')
        header.addWidget(self.wheel_button)
        self.settings_button = button('Configurações', self._show_settings, icon='settings')
        header.addWidget(self.settings_button)
        return header

    def _empty_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        self.drop_zone = DropZone(self.browse)
        layout.addWidget(self.drop_zone, 1)
        self.tips = QWidget()
        tips = QHBoxLayout(self.tips)
        tips.setContentsMargins(4, 0, 4, 0)
        tips.setSpacing(8)
        tips.addWidget(label('Sem abrir esta janela: arraste um arquivo e toque', 'muted'))
        for key, meaning in [('Shift', 'converter'), ('Alt', 'ferramentas'), ('Ctrl', 'ações')]:
            tips.addWidget(label(key, 'keycap'))
            tips.addWidget(label(meaning, 'muted'))
            tips.addSpacing(6)
        tips.addStretch()
        layout.addWidget(self.tips)
        return page

    def _files_page(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)
        columns = QHBoxLayout()
        columns.setSpacing(20)
        outer.addLayout(columns, 1)

        left = QVBoxLayout()
        left.setSpacing(8)
        top = QHBoxLayout()
        self.selection = label('', 'heading')
        top.addWidget(self.selection)
        self.total = label('', 'muted')
        # With wide system fonts the size gives way before the format tiles do.
        self.total.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.total, 1)
        self.add_button = button('Adicionar', self.browse, 'quiet')
        top.addWidget(self.add_button)
        self.clear_button = button('Limpar', self.clear_files, 'quiet')
        top.addWidget(self.clear_button)
        left.addLayout(top)
        self.files_card = QFrame()
        self.files_card.setObjectName('card')
        card = QVBoxLayout(self.files_card)
        card.setContentsMargins(1, 4, 1, 4)
        self.files_scroll = QScrollArea()
        self.files_scroll.setWidgetResizable(True)
        self.files_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files_scroll.setAccessibleName('Arquivos selecionados')
        card.addWidget(self.files_scroll)
        left.addWidget(self.files_card, 1)
        columns.addLayout(left, 5)

        right = QVBoxLayout()
        right.setSpacing(10)
        self.choices_scroll = QScrollArea()
        self.choices_scroll.setWidgetResizable(True)
        self.choices_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right.addWidget(self.choices_scroll, 1)
        right.addWidget(self._options())
        columns.addLayout(right, 6)
        outer.addWidget(self._footer())
        return page

    def _options(self):
        self.options_card = QFrame()
        self.options_card.setObjectName('card')
        card = QVBoxLayout(self.options_card)
        card.setContentsMargins(14, 6, 8, 6)
        card.setSpacing(8)
        row = QHBoxLayout()
        self.options_summary = label('', 'muted', wrap=True)
        row.addWidget(self.options_summary, 1)
        self.options_button = button('Ajustar', self.toggle_options, 'quiet')
        row.addWidget(self.options_button)
        card.addLayout(row)
        self.options_panel = QWidget()
        form = QGridLayout(self.options_panel)
        form.setContentsMargins(0, 0, 6, 8)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(9)
        form.setColumnStretch(1, 1)
        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(1, 100)
        self.quality.setValue(85)
        self.quality.setAccessibleName('Qualidade')
        self.quality_value = label('85%')
        self.quality_value.setMinimumWidth(38)
        self.quality_title = label('Qualidade')
        form.addWidget(self.quality_title, 0, 0)
        form.addWidget(self.quality, 0, 1)
        form.addWidget(self.quality_value, 0, 2)
        self.width_box = QSpinBox()
        self.width_box.setRange(0, 16384)
        self.width_box.setSingleStep(100)
        self.width_box.setSpecialValueText('Original')
        self.width_box.setSuffix(' px')
        self.width_box.setAccessibleName('Largura máxima em pixels')
        self.width_title = label('Largura máxima')
        form.addWidget(self.width_title, 1, 0)
        form.addWidget(self.width_box, 1, 1, 1, 2)
        self.strip = QCheckBox('Remover localização, câmera e outros metadados')
        self.strip.setChecked(True)
        form.addWidget(self.strip, 2, 0, 1, 3)
        form.addWidget(label('Salvar em'), 3, 0)
        self.destination = button('Mesma pasta do original', self.choose_output)
        form.addWidget(self.destination, 3, 1, 1, 2)
        card.addWidget(self.options_panel)
        self.options_panel.hide()
        self.quality.valueChanged.connect(self._summarize)
        self.width_box.valueChanged.connect(self._summarize)
        self.strip.toggled.connect(self._summarize)
        return self.options_card

    def _footer(self):
        self.footer = QFrame()
        self.footer.setObjectName('card')
        row = QHBoxLayout(self.footer)
        row.setContentsMargins(16, 10, 10, 10)
        row.setSpacing(14)
        self.status = label('', wrap=True)
        row.addWidget(self.status, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(210)
        self.progress.setAccessibleName('Andamento da conversão')
        row.addWidget(self.progress)
        self.cancel_button = button('Cancelar', self.cancel)
        row.addWidget(self.cancel_button)
        self.reveal_button = button('Mostrar na pasta', self.reveal, 'primary')
        row.addWidget(self.reveal_button)
        self.footer.hide()
        return self.footer

    def _choices(self):
        """Rebuild only what the current selection can really do."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 8, 4)
        layout.setSpacing(10)
        self.format_buttons, self.tool_buttons, self.action_buttons = {}, {}, {}
        kinds = {family(path) for path in self.paths}
        formats = common_formats(self.paths)
        layout.addWidget(label('Converter para', 'heading'))
        if formats:
            for fmt in formats:
                choice = FormatButton(fmt, next(iter(kinds)), joins_images(self.paths, fmt))
                choice.clicked.connect(lambda _checked=False, fmt=fmt: self.start_conversion(fmt))
                self.format_buttons[fmt] = choice
            layout.addWidget(TileGrid(list(self.format_buttons.values()), 104, 58))
        else:
            layout.addWidget(self._no_formats(kinds))
        from citrica.tools import available_tools
        tools = available_tools(self.paths)
        if tools:
            layout.addSpacing(6)
            layout.addWidget(label('Ferramentas', 'heading'))
            for tool in tools:
                choice = QToolButton()
                choice.setObjectName('tool')
                choice.setText(tool['label'])
                choice.setIcon(line_icon(tool['id']))
                choice.setIconSize(QSize(22, 22))
                choice.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                choice.clicked.connect(lambda _checked=False, tool=tool['id']: self.open_tool(tool))
                self.tool_buttons[tool['id']] = choice
            layout.addWidget(TileGrid(list(self.tool_buttons.values()), 104, 62))
        layout.addSpacing(6)
        layout.addWidget(label('Ações', 'heading'))
        for tool in available_tools(self.paths, actions=True):
            choice = button(tool['label'], lambda tool=tool['id']: self.run_action(tool), 'quiet', tool['id'])
            self.action_buttons[tool['id']] = choice
        layout.addWidget(TileGrid(list(self.action_buttons.values()), 140, 34))
        layout.addStretch()
        self.choices_scroll.setWidget(page)
        visual, tagged = bool(kinds & {'image', 'video', 'pdf'}), bool(kinds & {'image', 'video', 'pdf', 'audio'})
        for widget in (self.quality, self.quality_title, self.quality_value, self.width_box, self.width_title):
            widget.setVisible(visual)
        self.strip.setVisible(tagged)
        self._visual, self._tagged = visual, tagged
        self.options_card.setVisible(bool(formats))
        self._summarize()

    @staticmethod
    def _no_formats(kinds):
        if 'unknown' in kinds:
            text = 'Há um arquivo que o Cítrica não converte. Tire-o da lista para ver os formatos.'
        elif len(kinds) > 1:
            names = ' e '.join(sorted(LABELS[kind].lower() for kind in kinds))
            text = f'{names.capitalize()} não têm um formato em comum. Converta um tipo de cada vez.'
        elif kinds & {'video', 'audio'}:
            text = 'Instale o FFmpeg para converter áudio e vídeo.'
        else:
            text = 'Instale o LibreOffice para converter este tipo de documento.'
        return label(text, 'banner', wrap=True)

    def _summarize(self, *_):
        self.quality_value.setText(f'{self.quality.value()}%')
        parts = []
        if self._visual:
            parts.append(f'qualidade {self.quality.value()}%')
            if self.width_box.value():
                parts.append(f'até {self.width_box.value()} px de largura')
        if self._tagged:
            parts.append('sem metadados' if self.strip.isChecked() else 'com metadados')
        parts.append(f'em {self.output_dir.name or self.output_dir}' if self.output_dir else 'na mesma pasta')
        text = ' · '.join(parts)
        self.options_summary.setText(text[0].upper() + text[1:])

    def _wheel_state(self, active, text):
        self.wheel_button.setText(('● ' if active else '○ ') + text)
        self.tips.setVisible(active)

    # Files ----------------------------------------------------------------

    def running(self):
        return bool(self.worker and self.worker.isRunning())

    def browse(self):
        if self.running():
            return
        names, _ = QFileDialog.getOpenFileNames(self, 'Escolher arquivos para converter')
        if names:
            self.add_files([Path(name) for name in names])

    def paste(self):
        self.add_files(paths_from_mime(QGuiApplication.clipboard().mimeData()))

    def add_files(self, paths):
        """Extend the current selection; a finished one is replaced instead."""
        if paths and not self.running():
            self.set_files([*([] if self._converted else self.paths), *paths])

    def set_files(self, paths):
        if self.running():
            return
        self.paths = list(dict.fromkeys(Path(p).resolve() for p in paths if Path(p).is_file()))[:1000]
        self._converted = False
        self.footer.hide()
        self.rows = {}
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for path in self.paths[:MAX_ROWS]:
            row = FileRow(path)
            row.removed.connect(self.remove_file)
            self.rows[path] = row
            layout.addWidget(row)
        if len(self.paths) > MAX_ROWS:
            more = label(f'e mais {plural(len(self.paths) - MAX_ROWS, "arquivo", "arquivos")}', 'muted')
            more.setContentsMargins(14, 12, 14, 12)
            layout.addWidget(more)
        layout.addStretch()
        self.files_scroll.setWidget(page)
        self.stack.setCurrentIndex(1 if self.paths else 0)
        if not self.paths:
            self.drop_zone.browse_button.setFocus()
            return
        self.files_scroll.setFocus()
        self.selection.setText(plural(len(self.paths), 'arquivo', 'arquivos'))
        self.total.setText(human_size(sum(path.stat().st_size for path in self.paths)))
        self._choices()
        details = DetailsWorker(self.paths[:MAX_ROWS])
        details.ready.connect(self._details_ready)
        for thread in self.preview_threads:
            if isinstance(thread, DetailsWorker):
                thread.cancel.set()
        self._start_background(details)

    def _details_ready(self, path, preview, dimensions):
        if path in self.rows:
            self.rows[path].details_ready(preview, dimensions)

    def remove_file(self, path):
        self.set_files([other for other in self.paths if other != path])

    def clear_files(self):
        self.set_files([])

    # Conversion -----------------------------------------------------------

    def toggle_options(self):
        shown = self.options_panel.isHidden()
        self.options_panel.setVisible(shown)
        self.options_button.setText('Recolher' if shown else 'Ajustar')

    def choose_output(self):
        menu = QMenu(self)
        menu.addAction('Mesma pasta do original', lambda: self.set_output(None))
        menu.addAction('Escolher outra pasta…', self.pick_output)
        menu.exec(self.destination.mapToGlobal(self.destination.rect().bottomLeft()))

    def pick_output(self):
        folder = QFileDialog.getExistingDirectory(self, 'Salvar as cópias em')
        if folder:
            self.set_output(Path(folder))

    def set_output(self, path):
        self.output_dir = path
        self.destination.setText(path.name or str(path) if path else 'Mesma pasta do original')
        self.destination.setToolTip(str(path) if path else '')
        self._summarize()

    def _set_busy(self, busy):
        for widget in (self.choices_scroll, self.options_card, self.add_button, self.clear_button):
            widget.setEnabled(not busy)
        for row in self.rows.values():
            row.remove_button.setEnabled(not busy)
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy)

    def start_conversion(self, fmt):
        fmt = fmt.lower()
        if not self.paths or self.running() or fmt not in common_formats(self.paths):
            return
        opts = Options(self.quality.value(), self.width_box.value(), self.strip.isChecked())
        self.worker = Worker(self.paths.copy(), fmt, self.output_dir, opts)
        self.worker.item_done.connect(self.result)
        self.worker.finished.connect(self.conversion_finished)
        self.outputs, self._errors, self._done = [], [], 0
        self._joined = len(self.paths) if joins_images(self.paths, fmt) else 0
        self._steps = 1 if self._joined else len(self.paths)
        for index, row in enumerate(self.rows.values()):
            row.waiting(index == 0 or self._joined)
        # A single result has no measurable steps: show activity instead of a fake 0%.
        self.progress.setRange(0, self._steps if self._steps > 1 else 0)
        self.progress.setValue(0)
        self._set_busy(True)
        self.reveal_button.hide()
        self.status.setText(f'Juntando {self._joined} imagens em um PDF…' if self._joined else
                            f'Convertendo para {fmt.upper()}…')
        self.footer.show()
        self.worker.start()

    def result(self, source, outputs, error):
        self._done += 1
        self.progress.setValue(self._done)
        row = self.rows.get(source)
        if error:
            self._errors.append(error)
            if row:
                row.failed(error)
        else:
            self.outputs += outputs
            if self._joined:
                for page, path in enumerate(by_name(self.paths), 1):
                    if path in self.rows:
                        self.rows[path].joined(outputs[0], page)
            elif row:
                row.done(outputs)
        if self._done < self._steps and not self.worker.cancel.is_set():
            following = self.rows.get(self.paths[self._done])
            if following:
                following.waiting(True)
                self.files_scroll.ensureWidgetVisible(following)
            self.status.setText(f'Convertendo para {self.worker.fmt.upper()}: {self._done} de {len(self.paths)}')

    def conversion_finished(self):
        self.worker.wait()  # ``finished`` is emitted just before the thread ends.
        cancelled = self.worker.cancel.is_set()
        self._converted = not cancelled and not self._errors
        for row in self.rows.values():
            if row.output is None and row.detail.objectName() == 'muted':
                row.describe()
        ready = result_title(self.outputs, self._joined)
        if cancelled:
            text = f'Conversão cancelada. {ready} antes do cancelamento.' if self.outputs else 'Conversão cancelada.'
        elif self._errors and self._joined:
            text = 'O PDF não foi criado. Veja o motivo na lista.'
        elif self._errors:
            failed = plural(len(self._errors), 'arquivo não foi convertido', 'arquivos não foram convertidos')
            text = f'{ready}, {failed}. Veja o motivo na lista.' if self.outputs else \
                f'{failed.capitalize()}. Veja o motivo na lista.'
        else:
            folders = {path.parent for path in self.outputs}
            where = next(iter(folders)).name if len(folders) == 1 else ''
            text = f'{ready} em {where}.' if where and not self._joined else f'{ready}.'
        self.status.setText(text)
        self._set_busy(False)
        self.reveal_button.setVisible(bool(self.outputs))
        if self.outputs:
            self.reveal_button.setFocus()
        if self._closing:
            self.close()

    def cancel(self):
        if self.running() and not self.worker.cancel.is_set():
            self.worker.cancel.set()
            self.cancel_button.setEnabled(False)
            self.status.setText('Cancelando…')

    def reveal(self):
        if self.outputs:
            reveal(self.outputs[-1])

    # Tools and other windows ------------------------------------------------

    def open_tool(self, tool):
        from citrica.companion import ToolDialog
        self.keep(ToolDialog(tool, self.paths))

    def run_action(self, action):
        from citrica.companion import Shelf, file_action
        messages = {'copy': 'Arquivos copiados. Cole na pasta de destino.', 'copy_path': 'Caminhos copiados.'}
        try:
            if action == 'float':
                self.keep(Shelf(self.paths))
                return
            file_action(action, self.paths, resident=True)
        except Exception as error:
            self._message(str(error))
            return
        if action == 'move':
            moved = [path for path in self.paths if not path.exists()]
            if moved:
                self.set_files([path for path in self.paths if path.exists()])
        elif action in messages:
            self._message(messages[action])

    def _message(self, text):
        self.status.setText(text)
        self.progress.hide()
        self.cancel_button.hide()
        self.reveal_button.hide()
        self.footer.show()

    def _open_settings(self):
        from citrica.companion import Settings
        self.keep(Settings())

    def _keep(self, window):
        """Retain a child dialog until Qt has destroyed its whole widget tree."""
        self.windows.add(window)
        window.finished.connect(window.deleteLater)
        window.destroyed.connect(lambda: self.windows.discard(window))
        window.show()
        window.raise_()
        window.activateWindow()

    # Lifetime ---------------------------------------------------------------

    def _start_background(self, thread):
        self.preview_threads.append(thread)
        thread.finished.connect(self._background_finished)
        thread.start()

    def _background_finished(self):
        thread = self.sender()
        if thread in self.preview_threads:
            thread.wait()  # ``finished`` is emitted just before the thread ends.
            self.preview_threads.remove(thread)
            thread.deleteLater()
        if self._closing and not self.busy():
            self.close()

    def busy(self):
        return self.running() or any(thread.isRunning() for thread in self.preview_threads)

    def prepare_shutdown(self):
        """Join every owned thread while QApplication is still alive."""
        for window in list(self.windows):
            if hasattr(window, 'prepare_shutdown'):
                window.prepare_shutdown()
            window.deleteLater()
        threads = [*self.preview_threads, *([self.worker] if self.worker else [])]
        for thread in threads:
            thread.cancel.set()
        for thread in threads:
            thread.wait()

    def changeEvent(self, event):
        # Painted icons do not follow the stylesheet when the desktop switches
        # between light and dark, so they are drawn again with the new roles.
        if event.type() == QEvent.Type.StyleChange and hasattr(self, 'settings_button'):
            self.settings_button.setIcon(line_icon('settings', size=18))
            for row in self.rows.values():
                row.refresh_icons()
            for name, widget in self.tool_buttons.items():
                widget.setIcon(line_icon(name))
            for name, widget in self.action_buttons.items():
                widget.setIcon(line_icon(name, 'accent_text', 18))
        super().changeEvent(event)

    def _set_dragging(self, dragging):
        self.drop_zone.set_dragging(dragging)
        set_property(self.files_card, 'dragging', dragging)

    def dragEnterEvent(self, event):
        if not self.running() and paths_from_mime(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self._set_dragging(True)

    def dragMoveEvent(self, event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self._set_dragging(False)
        event.accept()

    def dropEvent(self, event):
        self._set_dragging(False)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.add_files(paths_from_mime(event.mimeData()))

    def closeEvent(self, event):
        if self.running():
            self._closing = True
            self.cancel()
            self.status.setText('Cancelando antes de fechar…')
            event.ignore()
            return
        if self.busy():
            # Disappear now; finish closing when the background readers stop.
            self._closing = True
            for thread in self.preview_threads:
                thread.cancel.set()
            self.hide()
            event.ignore()
            return
        event.accept()
        self.finished.emit(0)
