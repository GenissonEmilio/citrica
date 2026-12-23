import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading

import pytest
from PIL import Image
from PySide6.QtCore import QEventLoop, QMimeData, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from citrica import style
from citrica.core import ConversionError
from citrica.feedback import ProgressCard, human_size
from citrica.gui import MainWindow
from citrica.integration import install
from citrica.settings_ui import ShortcutField


def spin(predicate, timeout=8000):
    """Run a real event loop: unlike qWait, it lets Python worker threads progress."""
    loop, poll, limit = QEventLoop(), QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    limit.setSingleShot(True)
    limit.timeout.connect(loop.quit)
    poll.start(10)
    limit.start(timeout)
    if not predicate():
        loop.exec()
    assert predicate()


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(style.STYLE)
    window = MainWindow(wheel_state=(True, 'Roda ativa'))
    window.show()
    yield window
    window.close()


def picture(folder, name, size=(320, 200), color='orange'):
    path = folder / name
    Image.new('RGB', size, color).save(path)
    return path


def files_event(kind, path, position=QPointF(150, 150)):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    point = position if kind is QDropEvent else position.toPoint()
    event = kind(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    event.keep_alive = mime
    return event


def test_drop_files_choose_format_and_get_the_real_output(window, tmp_path):
    path = picture(tmp_path, 'imagem.png')
    assert window.stack.currentIndex() == 0 and window.tips.isVisible()
    enter = files_event(QDragEnterEvent, path)
    QApplication.sendEvent(window, enter)
    assert enter.isAccepted() and window.drop_zone.dragging
    QApplication.sendEvent(window, files_event(QDropEvent, path))
    assert not window.drop_zone.dragging
    assert window.paths == [path] and window.stack.currentIndex() == 1
    row = window.rows[path]
    spin(lambda: '320 × 200' in row.detail.text())
    QTest.mouseClick(window.format_buttons['jpg'], Qt.MouseButton.LeftButton)
    assert window.running() and window.cancel_button.isVisible() and not window.choices_scroll.isEnabled()
    spin(lambda: window.reveal_button.isVisible())
    assert window.outputs == [tmp_path / 'imagem.jpg'] and window.outputs[0].is_file()
    assert row.open_button.isVisible() and 'imagem.jpg' in row.detail.text()
    assert window.choices_scroll.isEnabled() and not window.cancel_button.isVisible()
    assert '1 cópia pronta' in window.status.text()


def test_files_accumulate_until_converted_then_a_new_drop_starts_over(window, tmp_path):
    first, second, third = [picture(tmp_path, name) for name in ('a.png', 'b.png', 'c.png')]
    window.add_files([first])
    window.add_files([second, first])
    assert window.paths == [first, second]
    window.start_conversion('webp')
    spin(lambda: window.reveal_button.isVisible())
    window.add_files([third])
    assert window.paths == [third], 'Converted files must not be converted again by the next drop'
    window.rows[third].remove_button.click()
    assert window.paths == [] and window.stack.currentIndex() == 0


def test_failure_names_the_file_and_keeps_the_other_results(window, tmp_path):
    good, bad = picture(tmp_path, 'boa.png'), tmp_path / 'quebrada.png'
    bad.write_bytes(b'not an image')
    window.set_files([bad, good])
    window.start_conversion('jpg')
    spin(lambda: not window.running() and window.reveal_button.isVisible())
    assert 'danificado' in window.rows[bad].detail.text()
    assert window.rows[bad].detail.objectName() == 'danger'
    assert window.outputs == [tmp_path / 'boa.jpg']
    assert '1 cópia pronta, 1 arquivo não foi convertido' in window.status.text()


def test_several_images_become_one_pdf_and_every_row_shows_its_page(window, tmp_path):
    paths = [picture(tmp_path, name) for name in ('foto10.png', 'foto2.png', 'foto1.png')]
    window.set_files(paths[:1])
    assert window.format_buttons['pdf'].accessibleName() == 'Converter para PDF'
    window.set_files(paths)
    assert window.format_buttons['pdf'].accessibleName() == 'Converter para PDF único'
    window.format_buttons['pdf'].click()
    assert window.progress.maximum() == 0, 'One document has no countable steps'
    spin(lambda: window.reveal_button.isVisible())
    assert window.outputs == [tmp_path / 'imagens.pdf']
    assert window.status.text() == '3 imagens reunidas em imagens.pdf.'
    assert [window.rows[path].detail.text() for path in paths] == [
        '✓ Página 3 de imagens.pdf', '✓ Página 2 de imagens.pdf', '✓ Página 1 de imagens.pdf']
    paths[1].write_bytes(b'not an image')
    window.format_buttons['pdf'].click()
    spin(lambda: 'motivo' in window.status.text())
    assert window.status.text() == 'O PDF não foi criado. Veja o motivo na lista.'
    assert window.rows[paths[1]].detail.text() == \
        'O arquivo está danificado ou não é uma imagem. Nenhum PDF foi criado.'
    assert window.rows[paths[0]].detail.text().startswith('PNG')
    assert [path.name for path in tmp_path.glob('*.pdf')] == ['imagens.pdf']


def test_cancel_and_close_wait_for_the_worker(window, tmp_path, monkeypatch):
    paths = [picture(tmp_path, f'{index}.png') for index in range(3)]
    entered = threading.Event()
    def slow(paths, fmt, output, opts, cancel, progress):
        entered.set()
        cancel.wait(10)
        progress(paths[0], [], 'Cancelado')
    monkeypatch.setattr('citrica.gui.batch', slow)
    window.set_files(paths)
    window.start_conversion('jpg')
    assert entered.wait(5)
    assert window.rows[paths[1]].detail.text() == 'Na fila'
    window.close()
    assert window.isVisible() and window.worker.cancel.is_set()
    spin(lambda: not window.isVisible())


def test_selection_without_a_common_format_says_what_to_do(window, tmp_path):
    text = tmp_path / 'legenda.srt'
    text.write_text('1\n00:00:01,000 --> 00:00:02,000\noi\n')
    window.set_files([picture(tmp_path, 'foto.png'), text])
    assert not window.format_buttons and not window.options_card.isVisible()
    assert 'copy_path' in window.action_buttons


def test_options_only_show_what_the_files_can_use(window, tmp_path):
    archive = tmp_path / 'dados.srt'
    archive.write_text('legenda')
    window.set_files([archive])
    window.toggle_options()
    assert not window.quality.isVisible() and not window.strip.isVisible() and window.destination.isVisible()
    window.set_files([picture(tmp_path, 'foto.png')])
    assert window.quality.isVisible() and window.strip.isVisible()
    window.quality.setValue(40)
    window.set_output(tmp_path)
    assert 'ualidade 40%' in window.options_summary.text() and tmp_path.name in window.options_summary.text()


@pytest.mark.parametrize('scale', [1, 1.3])
def test_window_fits_small_screens_without_clipping_choices(window, tmp_path, scale):
    """Also with the wider fonts of other systems."""
    window.setStyleSheet(f'QPushButton, QToolButton, QLabel {{ font-size: {round(13 * scale)}px; }}')
    window.set_files([picture(tmp_path, 'foto.png')])
    for width in (700, 1000, 1400):
        window.resize(width, 520)
        QApplication.processEvents()
        viewport = window.choices_scroll.viewport()
        for tile in [*window.format_buttons.values(), *window.tool_buttons.values(), *window.action_buttons.values()]:
            right = tile.mapTo(viewport, tile.rect().topRight()).x()
            assert right <= viewport.width(), (width, tile.accessibleName() or tile.text())


def test_progress_card_reports_steps_failures_and_results(tmp_path):
    app = QApplication.instance() or QApplication([])
    card = ProgressCard()
    paths = [tmp_path / name for name in ('a.png', 'b.png')]
    card.start('JPG', paths)
    assert card.cancel_button.isVisible() and card.bar.maximum() == 2
    card.step(1, 2, 'b.png')
    assert card.bar.value() == 1 and 'b.png' in card.detail.text()
    asked = []
    card.cancelled.connect(lambda: asked.append(True))
    card.cancel_button.click()
    assert asked and not card.cancel_button.isEnabled()
    card.finish([paths[0]], ['b.png: motivo'])
    assert '1 cópia pronta' in card.title.text() and 'motivo' in card.detail.text()
    assert card.reveal_button.isVisible() and not card.timer.isActive(), 'A failure must wait for the user'
    card.finish(paths, [])
    assert card.timer.isActive()
    card.close()
    app.processEvents()


def test_progress_card_describes_one_document_made_from_several_images(tmp_path):
    progress = ProgressCard()
    paths = [picture(tmp_path, 'a.png'), picture(tmp_path, 'b.png')]
    progress.start('PDF único', paths, joined=2)
    assert progress.title.text() == 'Juntando 2 imagens' and progress.bar.maximum() == 0
    progress.finish([tmp_path / 'imagens.pdf'], [], joined=2)
    assert progress.title.text() == '2 imagens reunidas em imagens.pdf'
    progress.finish([], ['a.png: ilegível'], joined=2)
    assert progress.title.text() == 'O PDF não foi criado' and progress.detail.text() == 'a.png: ilegível'
    progress.hide()


@pytest.mark.parametrize('key,modifiers,expected', [
    (Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier, 'Ctrl+Alt+K'),
    (Qt.Key.Key_F8, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier, 'Ctrl+Shift+F8'),
    (Qt.Key.Key_PageUp, Qt.KeyboardModifier.AltModifier, 'Alt+PgUp'),
    (Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier, 'Ctrl+Delete'),
])
def test_shortcut_field_records_the_pressed_combination(key, modifiers, expected):
    from citrica.windows.config import parse_shortcut
    field = ShortcutField('Ctrl+Alt+C')
    QTest.keyClick(field, key, modifiers)
    assert field.text() == expected
    parse_shortcut(field.text())


def test_shortcut_field_still_accepts_typing_and_ignores_bare_modifiers():
    field = ShortcutField('Ctrl+Alt+C')
    QTest.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(field, 'Super+F8')
    assert field.text() == 'Super+F8'
    event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Control, Qt.KeyboardModifier.ControlModifier)
    assert field.combination(event) == ''


def test_every_text_role_is_readable_in_both_schemes():
    def luminance(color):
        rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        rgb = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4 for value in rgb]
        return sum(value * weight for value, weight in zip(rgb, (.2126, .7152, .0722)))

    def contrast(a, b):
        low, high = sorted((luminance(a), luminance(b)))
        return (high + .05) / (low + .05)

    for tokens in (style.LIGHT, style.DARK):
        for text, surfaces in {'text': ['window', 'surface', 'sunken', 'accent_soft'],
                               'muted': ['window', 'surface', 'sunken'], 'accent_text': ['window', 'accent_soft'],
                               'on_accent': ['accent', 'accent_hover', 'accent_press'],
                               'success': ['surface', 'success_soft'], 'danger': ['surface', 'danger_soft']}.items():
            for surface in surfaces:
                assert contrast(tokens[text], tokens[surface]) >= 4.5, (text, surface)
        for edge in ('field_line', 'focus', 'accent'):
            assert contrast(tokens[edge], tokens['surface']) >= 3, edge
    assert '$' not in style.stylesheet() and '$' not in style.stylesheet(dark=True)


def test_sizes_use_portuguese_decimals():
    assert [human_size(value) for value in (12, 2048, 1_300_000, 5 * 1024 ** 3)] == \
        ['12 bytes', '2 KB', '1,2 MB', '5 GB']


def test_damaged_image_error_is_actionable(tmp_path):
    from citrica.core import convert
    source = tmp_path / 'foto.png'
    source.write_bytes(b'nope')
    with pytest.raises(ConversionError, match='danificado'):
        convert(source, 'jpg')


def test_integrations_are_user_scoped(tmp_path):
    paths = install(tmp_path)
    assert len(paths) == 6
    assert all(p.is_relative_to(tmp_path) for p in paths)
    extension = tmp_path / "nautilus-python/extensions/citrica.py"
    compile(extension.read_text(), str(extension), "exec")
    assert "--wheel" in extension.read_text()
