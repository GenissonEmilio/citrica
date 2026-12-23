"""Cítrica — arquivos em outro formato, sem sair do desktop."""
import sys

__version__ = "0.7.0"


def _share_cpp_runtime():
    """Load the C++ runtime shipped with Qt before any other native package.

    PyMuPDF and zxing-cpp wheels need MSVCP140.dll but do not carry it. Windows
    does not include it either: it comes with the Visual C++ Redistributable,
    which many PCs lack or have in an older version. The first copy loaded in a
    process serves every later module, so conversions without a window use the
    same runtime as the interface.
    """
    import ctypes
    import importlib.util
    from pathlib import Path
    spec = importlib.util.find_spec('PySide6')
    for folder in (spec.submodule_search_locations or []) if spec else []:
        for name in ['msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll']:
            library = Path(folder) / name
            if library.is_file():
                try:
                    ctypes.WinDLL(str(library))
                except OSError:
                    pass  # The package that needs it reports the actual failure.


if sys.platform == 'win32':
    _share_cpp_runtime()

