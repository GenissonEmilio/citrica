"""Check that every native dependency loads on this Windows PC, one per process.

A package that only works because another one was imported first (for example
PyMuPDF finding the C++ runtime that Qt had already loaded) fails here. Use
--hide-system-runtime on a disposable machine to reproduce a Windows that never
received the Visual C++ Redistributable, or --system-runtime FOLDER to replace
it with an older copy.
"""
import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

RUNTIME = ['msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'msvcp140_atomic_wait.dll',
           'msvcp140_codecvt_ids.dll', 'concrt140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll']
MODULES = ['PIL._imaging', 'PIL._avif', 'PIL._webp', 'pillow_heif', 'pypdf', 'pymupdf', 'zxingcpp', 'numpy',
           'cv2', 'lxml.etree', 'docx', 'pdf2docx', 'pythoncom', 'win32com.client', 'PySide6.QtCore',
           'PySide6.QtWidgets', 'PySide6.QtNetwork', 'PySide6.QtSvg', 'PySide6.QtMultimedia',
           'PySide6.QtMultimediaWidgets']


@contextmanager
def replaced_system_runtime(source=None):
    folder = Path(os.environ['SystemRoot']) / 'System32'
    moved, copied = [], []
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
        for file in source.iterdir() if source else []:
            if file.name.lower() in RUNTIME:
                copied.append(Path(shutil.copy2(file, folder / file.name)))
        yield {'hidden': [file.name for _, file in moved], 'copied': [file.name for file in copied]}
    finally:
        for file in copied:
            file.unlink()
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
                result = run([sys.executable, '-c', f'import importlib; importlib.import_module({name!r})'], env, folder)
                report[f'import {name}'] = 'ok' if result.returncode == 0 else last_line(result)
        (folder / 'texto.txt').write_text('Citrica ação de compatibilidade', encoding='utf-8')
        steps = [('texto.txt', 'docx'), ('texto.docx', 'pdf'), ('texto.pdf', 'png'), ('texto.pdf', 'txt'),
                 ('texto-p001.png', 'heic'), ('texto-p001.png', 'avif'), ('texto-p001.png', 'jpg')]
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
    parser.add_argument('--system-runtime', type=Path, metavar='PASTA',
                        help='além de ocultar, usa as DLLs do Visual C++ desta pasta')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('Execute este teste no Windows.')
    app = [str(args.app.resolve())] if args.app else [sys.executable, '-m', 'citrica']
    changed = None
    if args.hide_system_runtime or args.system_runtime:
        if os.environ.get('GITHUB_ACTIONS') != 'true' or not ctypes.windll.shell32.IsUserAnAdmin():
            parser.error('Trocar o Visual C++ altera o Windows e só roda como administrador no GitHub Actions.')
        with replaced_system_runtime(args.system_runtime) as changed:
            results = check(app)
    else:
        results = check(app)
    failures = {name: value for name, value in results.items() if isinstance(value, str) and value != 'ok'}
    data = {'windows': platform.platform(), 'machine': platform.machine(), 'python': sys.version,
            'app': str(args.app or 'source'), 'system_runtime': changed or 'original', 'results': results,
            'passed': not failures}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + '\n', encoding='utf-8')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
