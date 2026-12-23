import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from citrica.windows.explorer import front_tab, preview_files


def test_explorer_preview_is_an_isolated_bounded_worker(tmp_path, monkeypatch):
    source = tmp_path/'document.docx'
    source.write_bytes(b'locator test')
    monkeypatch.setattr('citrica.windows.explorer.explorer_window', lambda hwnd: True)
    calls = []
    class Process:
        returncode, timed_out, killed = 0, False, False
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def communicate(self, timeout=None):
            calls.append(timeout)
            if self.timed_out and timeout is not None:
                raise subprocess.TimeoutExpired('selection worker', timeout)
            return json.dumps([str(source)]), ''
        def kill(self):
            self.killed = True
    process = Process()
    def worker(args, **kwargs):
        calls.append((args, kwargs))
        return process
    monkeypatch.setattr('citrica.runtime.popen_external', worker)
    assert preview_files(123) == [source]
    assert calls[0][0][-2:] == ['--internal-explorer-selection', '123']
    assert calls[1] == 2.5
    process.timed_out = True
    with pytest.raises(RuntimeError, match='2,5 segundos'):
        preview_files(123)
    assert process.killed


def test_only_the_front_tab_of_a_shared_explorer_window_is_read(monkeypatch):
    class ComError(Exception):
        pass
    def tab(handle):
        def service(*_ids):
            if handle is None:
                raise ComError()
            return SimpleNamespace(GetWindow=lambda: handle)
        return SimpleNamespace(_oleobj_=SimpleNamespace(
            QueryInterface=lambda _iid: SimpleNamespace(QueryService=service)))
    front = SimpleNamespace(handle=22)
    shell = SimpleNamespace(IID_IShellBrowser='browser')
    monkeypatch.setitem(sys.modules, 'pythoncom', SimpleNamespace(IID_IServiceProvider='provider', com_error=ComError))
    monkeypatch.setitem(sys.modules, 'win32gui', SimpleNamespace(FindWindowEx=lambda *_args: front.handle))
    monkeypatch.setitem(sys.modules, 'win32com', SimpleNamespace(shell=SimpleNamespace(shell=shell)))
    monkeypatch.setitem(sys.modules, 'win32com.shell', SimpleNamespace(shell=shell))
    background, visible, closing = tab(11), tab(22), tab(None)
    assert front_tab([background], 123) == [background], 'A window without other tabs needs no COM probing'
    assert front_tab([closing, background, visible], 123) == [visible]
    front.handle = 0
    assert front_tab([background, visible], 123) == [], 'Never guess whose selection to convert'
