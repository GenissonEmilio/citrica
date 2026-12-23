"""Check that every native dependency loads on this Windows PC, one per process.

A package that only works because another one was imported first (for example
PyMuPDF finding the C++ runtime that Qt had already loaded) fails here. Use
--hide-system-runtime on a disposable machine to reproduce a Windows that never
received the Visual C++ Redistributable.
"""
import argparse
import ctypes
import json
import os
import platform
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

RUNTIME = ['msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'msvcp140_atomic_wait.dll',
           'msvcp140_codecvt_ids.dll', 'concrt140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll']
MODULES = ['PIL._imaging', 'PIL._webp', 'pillow_heif', 'pypdf', 'pymupdf', 'zxingcpp', 'numpy',
           'cv2', 'manifold3d', 'lxml.etree', 'docx', 'pdf2docx', 'pythoncom', 'win32com.client', 'PySide6.QtCore',
           'PySide6.QtWidgets', 'PySide6.QtNetwork', 'PySide6.QtSvg', 'PySide6.QtMultimedia',
           'PySide6.QtMultimediaWidgets']


@contextmanager
def hidden_system_runtime():
    folder = Path(os.environ['SystemRoot']) / 'System32'
    moved = []
    try:
        for name in RUNTIME:
            file = folder / name
            if not file.is_file():
                continue
            subprocess.run(['takeown', '/f', str(file)], check=True, capture_output=True)
            subprocess.run(['icacls', str(file), '/grant', '*S-1-5-32-544:F'], check=True, capture_output=True)
            hidden = file.with_name(name + '.citrica-hidden')
            file.rename(hidden)
            moved.append((hidden, file))
        yield [file.name for _, file in moved]
    finally:
        for hidden, file in moved:
            hidden.rename(file)


def last_line(result):
    lines = (result.stderr or result.stdout).strip().splitlines()
    return lines[-1] if lines else f'código {result.returncode}'


def run(command, env, folder):
    return subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=180, env=env, cwd=folder)


def check(app):
    env = dict(os.environ, PYTHONUTF8='1', QT_QPA_PLATFORM='offscreen', CITRICA_OFFICE_ENGINE='builtin')
    report = {}
    with tempfile.TemporaryDirectory(prefix='citrica-compat-') as directory:
        folder = Path(directory)
        if app[0] == sys.executable:
            for name in MODULES:
                # The application always imports citrica first, which loads the shared C++ runtime.
                code = f'import citrica, importlib; importlib.import_module({name!r})'
                result = run([sys.executable, '-c', code], env, folder)
                report[f'import {name}'] = 'ok' if result.returncode == 0 else last_line(result)
        (folder / 'texto.txt').write_text('Citrica ação de compatibilidade', encoding='utf-8')
        block = Path(__file__).resolve().parents[1] / 'fixtures/block.gcode'
        (folder / 'bloco.gcode').write_bytes(block.read_bytes())
        steps = [('texto.txt', 'docx'), ('texto.docx', 'pdf'), ('texto.pdf', 'png'), ('texto.pdf', 'txt'),
                 ('texto-p001.png', 'heic'), ('texto-p001.png', 'jpg'), ('bloco.gcode', 'stl')]
        # Pillow's Windows ARM64 wheel has no AVIF codec, so Cítrica does not offer it there.
        if app[0] != sys.executable or platform.machine() != 'ARM64':
            steps.append(('texto-p001.png', 'avif'))
        docx = folder / 'pdf-docx'
        docx.mkdir()
        for name, fmt, *output in [*steps, ('texto.pdf', 'docx', '--output', str(docx))]:
            result = run([*app, str(folder / name), '--to', fmt, *output], env, folder)
            report[f'{Path(name).suffix[1:]} -> {fmt}'] = 'ok' if result.returncode == 0 else last_line(result)
        result = run([*app, '--doctor'], env, folder)
        report['doctor'] = 'ok' if result.returncode == 0 else last_line(result)
        if result.returncode == 0:
            doctor = json.loads(result.stdout)
            report['tools'] = doctor['tools']
            for name, state in doctor.get('packages', {}).items():
                report[f'doctor {name}'] = state if state.startswith('falha') else 'ok'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, help='citrica-cli.exe empacotado; padrão: Python atual')
    parser.add_argument('--hide-system-runtime', action='store_true',
                        help='renomeia temporariamente o Visual C++ do sistema; somente em máquina descartável')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('Execute este teste no Windows.')
    app = [str(args.app.resolve())] if args.app else [sys.executable, '-m', 'citrica']
    hidden = []
    if args.hide_system_runtime:
        if os.environ.get('GITHUB_ACTIONS') != 'true' or not ctypes.windll.shell32.IsUserAnAdmin():
            parser.error('--hide-system-runtime altera o Windows e só roda como administrador no GitHub Actions.')
        with hidden_system_runtime() as hidden:
            results = check(app)
    else:
        results = check(app)
    failures = {name: value for name, value in results.items() if isinstance(value, str) and value != 'ok'}
    data = {'windows': platform.platform(), 'machine': platform.machine(), 'python': sys.version,
            'app': str(args.app or 'source'), 'hidden_runtime': hidden, 'results': results,
            'passed': not failures}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + '\n', encoding='utf-8')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
