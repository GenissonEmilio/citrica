"""Wheel tabs, conversion notifications and cancelling in the isolated compositor."""
import json
import subprocess
import time
from pathlib import Path

from run_flow import ENV, STATE, call, point_at, start_drag, step, wait_for

TABS = ['convert', 'tools', 'actions']


def tap(key):
    step('Key', key, 'true')
    step('Key', key, 'false')


def point_tab(wheel, mode):
    x, y = wheel['origin']
    step('Pointer', x + 28 + 54 + 108 * TABS.index(mode), y + 391)


def notification(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = json.loads(call('Test', 'Notifications')[0])
        match = next((n for n in found if predicate(n)), None)
        if match:
            return match
        time.sleep(.05)
    raise AssertionError(found)


def main():
    call('Desktop', 'Hide')
    step('Prepare')
    sample = str(STATE / 'sample.png')
    for path in STATE.glob('sample*.jpg'):
        path.unlink()
    # Reaching the tools without knowing about Alt: the pointer passes over a tab.
    start_drag()
    step('Key', 65505, 'true')
    wheel = wait_for(lambda s: s['visible'] and s.get('items') and (s.get('motion') or {}).get('settled'))
    step('Key', 65505, 'false')
    assert wheel['mode'] == 'convert' and wheel['modes'] == TABS
    point_tab(wheel, 'tools')
    tools = wait_for(lambda s: s['mode'] == 'tools' and any(i['id'] == 'crop' for i in s['items']))
    assert tools['dragging'] and tools['paths'] == [sample]
    call('Test', 'Screenshot', str(STATE / 'tabs-drag.png'))
    point_tab(tools, 'actions')
    actions = wait_for(lambda s: s['mode'] == 'actions' and any(i['id'] == 'copy_path' for i in s['items']))
    point_at(actions, 'copy_path')
    step('Button', 'false')
    wait_for(lambda s: not s['visible'])
    assert call('Test', 'Clipboard')[0] == sample
    # Without a drag the same tabs answer to a click and to the arrow keys.
    call('Desktop', 'Show', json.dumps([sample]), 'convert')
    wheel = wait_for(lambda s: s['visible'] and s.get('items') and (s.get('motion') or {}).get('settled'))
    point_tab(wheel, 'actions')
    step('Button', 'true')
    step('Button', 'false')
    wait_for(lambda s: s['mode'] == 'actions' and s['visible'])
    tap(65364)  # Down wraps around to Converter.
    wait_for(lambda s: s['mode'] == 'convert')
    tap(65362)  # Up
    wait_for(lambda s: s['mode'] == 'actions')
    tap(65364)
    wheel = wait_for(lambda s: s['mode'] == 'convert' and any(i['id'] == 'jpg' for i in s['items']))
    before = wheel['counts']
    point_at(wheel, 'jpg')
    step('Button', 'true')
    step('Button', 'false')
    ready = notification(lambda n: n['title'] == '1 cópia pronta')
    assert ready['body'].startswith('sample') and ready['actions'] == ['Mostrar na pasta'], ready
    time.sleep(1)
    call('Test', 'Screenshot', str(STATE / 'tabs-notification.png'))
    # Several images become one document, and the notification says so.
    folder = STATE / 'juntar'
    folder.mkdir(exist_ok=True)
    for path in folder.iterdir():
        path.unlink()
    pages = [folder / 'pagina1.png', folder / 'pagina2.png']
    for page in pages:
        page.write_bytes(Path(sample).read_bytes())
    call('Desktop', 'Show', json.dumps([str(page) for page in pages]), 'convert')
    wheel = wait_for(lambda s: s['visible'] and any(i['label'] == 'PDF único' for i in s.get('items', [])))
    point_at(wheel, 'pdf')
    step('Button', 'true')
    step('Button', 'false')
    assert notification(lambda n: n['title'] == '2 imagens reunidas em um PDF')['body'] == 'imagens.pdf'
    # Cancelling a long conversion ends FFmpeg and leaves only the original.
    folder = STATE / 'cancelar'
    folder.mkdir(exist_ok=True)
    for path in folder.iterdir():
        path.unlink()
    video = folder / 'video.mp4'
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
                    'testsrc2=size=1280x720:rate=30:duration=60', '-c:v', 'libx264', '-preset', 'ultrafast',
                    str(video)], env=ENV, check=True)
    call('Desktop', 'Show', json.dumps([str(video)]), 'convert')
    wheel = wait_for(lambda s: s['visible'] and any(i['id'] == 'webm' for i in s.get('items', [])))
    point_at(wheel, 'webm')
    step('Button', 'true')
    step('Button', 'false')
    running = notification(lambda n: n['actions'] == ['Cancelar'])
    assert running['body'] == 'video.mp4', running
    time.sleep(1)
    assert call('Test', 'NotificationAction', 'Cancelar')[0]
    notification(lambda n: n['title'] == 'Conversão cancelada')
    done = wait_for(lambda s: not s['busy'])
    assert (done['counts']['converted'], done['counts']['errors']) == (before['converted'] + 2, before['errors'])
    assert [path.name for path in folder.iterdir()] == ['video.mp4']
    (STATE / 'tabs-result.json').write_text(json.dumps({'tab_during_drag': True, 'tab_click': True,
        'tab_keys': True, 'result_notification': ready, 'joined_images': True,
        'cancelled_from_notification': True}))
    print('Abas da roda no arraste, no clique e no teclado; aviso de conclusão e cancelamento validados.')


if __name__ == '__main__':
    try:
        main()
    finally:
        for key in [65505, 65307]:
            call('Test', 'Key', key, 'false')
        call('Test', 'Button', 'false')
