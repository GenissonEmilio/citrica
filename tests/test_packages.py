"""Dependency compatibility that must hold for every supported Windows PC."""
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from PIL import Image

import citrica
from citrica import core, runtime, tools, vision

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = {'sys_platform': 'win32', 'platform_system': 'Windows', 'os_name': 'nt'}


@pytest.mark.parametrize('environment', [
    {**WINDOWS, 'platform_machine': 'AMD64'},
    {**WINDOWS, 'platform_machine': 'ARM64'},
    {'sys_platform': 'linux', 'platform_system': 'Linux', 'os_name': 'posix', 'platform_machine': 'x86_64'},
])
def test_lock_pins_one_allowed_version_of_each_dependency(environment):
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
    declared = [*project['dependencies'], *project['optional-dependencies']['dev']]
    lines = (ROOT / 'requirements.lock').read_text(encoding='utf-8').splitlines()
    pins = {}
    for requirement in map(Requirement, filter(None, lines)):
        if requirement.marker is None or requirement.marker.evaluate(environment):
            name = canonicalize_name(requirement.name)
            assert name not in pins, f'{name} has two versions for the same computer'
            pins[name] = next(iter(requirement.specifier)).version
    for requirement in map(Requirement, declared):
        if requirement.marker is None or requirement.marker.evaluate(environment):
            assert requirement.specifier.contains(pins[canonicalize_name(requirement.name)]), requirement


def test_installer_refuses_windows_that_qt_cannot_run_on():
    script = (ROOT / 'packaging/windows.iss').read_text(encoding='utf-8')
    assert '\nMinVersion=10.0.17763\n' in script


def test_cpp_runtime_comes_from_qt_and_tolerates_a_bad_copy(tmp_path, monkeypatch):
    import ctypes
    import importlib.util
    for name in ['msvcp140.dll', 'msvcp140_1.dll']:
        (tmp_path / name).write_bytes(b'locator fixture')
    loaded = []

    def load(path):
        loaded.append(Path(path))
        if path.endswith('msvcp140.dll'):
            raise OSError('damaged copy')
    monkeypatch.setattr(ctypes, 'WinDLL', load, raising=False)
    monkeypatch.setattr(importlib.util, 'find_spec',
                        lambda name: SimpleNamespace(submodule_search_locations=[str(tmp_path)]))
    citrica._share_cpp_runtime()
    assert loaded == [tmp_path / 'msvcp140.dll', tmp_path / 'msvcp140_1.dll']
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None)
    citrica._share_cpp_runtime()
    assert len(loaded) == 2


def test_face_tool_is_not_offered_without_the_opencv_4_model(tmp_path, monkeypatch):
    source = tmp_path / 'photo.png'
    Image.new('RGB', (40, 40), 'white').save(source)
    spec = SimpleNamespace(submodule_search_locations=[str(tmp_path / 'cv2')])
    monkeypatch.setattr(vision.importlib.util, 'find_spec', lambda name: spec)
    offered = {item['id'] for item in tools.available_tools([source])}
    assert 'redact_faces' not in offered and 'redact' in offered
    with pytest.raises(core.ConversionError, match='não inclui a detecção de rostos'):
        vision.face_boxes(Image.new('RGB', (40, 40)))


def test_package_report_names_the_package_that_does_not_load(monkeypatch):
    real = runtime.importlib.import_module

    def load(module):
        if module == 'pymupdf':
            raise ImportError('DLL load failed while importing _extra')
        return real(module)
    monkeypatch.setattr(runtime.importlib, 'import_module', load)
    report = runtime.package_report()
    assert report['PyMuPDF'] == 'falha: DLL load failed while importing _extra'
    assert report['Pillow'][0].isdigit() and not report['pypdf'].startswith('falha')
    assert ('pywin32' in report) == (sys.platform == 'win32')


def test_conversion_explains_a_package_that_does_not_load(tmp_path, monkeypatch):
    source = tmp_path / 'text.txt'
    source.write_text('original', encoding='utf-8')
    monkeypatch.setitem(sys.modules, 'pymupdf', None)
    with pytest.raises(core.ConversionError, match='pacote necessário não carregou'):
        core.convert(source, 'pdf')
    assert [path.name for path in tmp_path.iterdir()] == ['text.txt']
