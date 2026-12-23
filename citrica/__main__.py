from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

from citrica import __version__


def main():
    if sys.platform == 'win32':
        for stream in [sys.stdout, sys.stderr]:
            if stream is not None and hasattr(stream, 'reconfigure'):
                stream.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description="Cítrica — conversor de arquivos local para Linux e Windows")
    parser.add_argument("files", type=Path, nargs="*")
    parser.add_argument("--version", action="version", version=f"Cítrica {__version__}")
    parser.add_argument("--to", metavar="FORMATO", help="converte sem abrir a interface")
    parser.add_argument('--internal-pdf-docx', nargs=2, type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--internal-gcode-stl', nargs=2, type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--internal-explorer-selection', type=int, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path, help="pasta de saída; padrão: junto ao original")
    parser.add_argument("--quality", type=int, default=85)
    parser.add_argument("--max-width", type=int, default=0)
    parser.add_argument("--keep-metadata", action="store_true")
    parser.add_argument("--dock", action="store_true", help="abre a roda nativa no desktop")
    parser.add_argument("--wheel", action="store_true", help="abre o menu radial para os arquivos")
    parser.add_argument("--formats", action="store_true", help="lista saídas disponíveis para os arquivos")
    parser.add_argument("--doctor", action="store_true", help="mostra dependências e ambiente")
    parser.add_argument("--merge-pdf", action="store_true",
                        help="une PDFs, ou junta imagens em um único PDF, na ordem informada")
    parser.add_argument("--install-integrations", action="store_true")
    parser.add_argument("--screenshot", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--settings", action="store_true", help="configurações e atalhos do desktop")
    parser.add_argument("--setup", action="store_true", help="Linux: configura a integração na primeira abertura")
    parser.add_argument("--install-gnome", action="store_true", help="instala a roda global para GNOME 46/50/51 Wayland")
    parser.add_argument("--desktop-request", help=argparse.SUPPRESS)
    parser.add_argument("--tool", help="abre uma ferramenta para os arquivos selecionados")
    parser.add_argument("--pick", action="store_true", help="escolhe arquivos para a roda")
    parser.add_argument("--background", action="store_true", help="Windows: inicia somente na bandeja")
    parser.add_argument("--quit", action="store_true", help="Windows: encerra a instância na bandeja")
    args = parser.parse_args()
    if args.quit and sys.platform == 'win32':
        from citrica.windows.ipc import quit_resident
        return quit_resident()
    if args.setup and sys.platform != 'win32':
        from citrica.desktop import setup_desktop
        try:
            setup_desktop()
        except Exception as error:
            # Still open settings so the user can inspect/retry a failed setup.
            print(f'Configuração do desktop: {error}', file=sys.stderr)
    if args.internal_explorer_selection is not None:
        from citrica.windows.explorer import selected_files
        try:
            print(json.dumps([str(p) for p in selected_files(args.internal_explorer_selection)], ensure_ascii=False))
            return 0
        except Exception as error:
            print(str(error), file=sys.stderr)
            return 1
    if args.desktop_request:
        import signal
        from citrica.desktop import request
        # "Cancelar" in the desktop notification: finish cleanly, without partial files.
        cancel = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: cancel.set())
        try:
            print(json.dumps(request(json.loads(args.desktop_request), cancel), ensure_ascii=False))
            return 0
        except Exception as e:
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
            return 1
    if args.install_gnome:
        if sys.platform == 'win32':
            parser.error('A integração GNOME é exclusiva do Linux. No Windows, execute Citrica.exe.')
        from citrica.desktop import install_gnome
        print(json.dumps(install_gnome(), ensure_ascii=False, indent=2))
        return 0
    if args.settings or args.tool or args.pick:
        if sys.platform == 'win32' and not args.tool:
            from citrica.windows.app import launch
            return launch(args)
        from citrica.companion import launch_companion
        return launch_companion(args)
    if args.install_integrations:
        if sys.platform == 'win32':
            parser.error('Use o instalador Windows para criar os atalhos e a entrada Enviar para.')
        from citrica.integration import install
        for path in install():
            print(path)
        return 0
    from citrica.core import Options, common_formats, convert, dependencies, merge_pdfs
    if args.internal_pdf_docx or args.internal_gcode_stl:
        try:
            if args.internal_pdf_docx:
                from citrica.documents import pdf_to_docx
                pdf_to_docx(*args.internal_pdf_docx)
            else:
                from citrica.gcode import gcode_to_stl
                gcode_to_stl(*args.internal_gcode_stl)
            return 0
        except Exception as error:
            print(str(error), file=sys.stderr)
            return 1
    if args.doctor:
        import importlib.util
        import platform
        from citrica.runtime import localsend_command, package_report
        from citrica.vision import faces_available, text_available
        if sys.platform == 'win32':
            from citrica.windows.ipc import send
            state = send({'op': 'status'}) or {'platform': 'windows', 'active': False}
        else:
            from citrica.desktop import extension_status
            state = extension_status()
        print(json.dumps({"version": __version__, "platform": platform.platform(),
                          "dependencies": dependencies(),
                          "packages": package_report(),
                          "tools": {"faces": faces_available(),
                                    "text": text_available(),
                                    "qr": importlib.util.find_spec('zxingcpp') is not None,
                                    "share": localsend_command() is not None},
                          "desktop": state}, ensure_ascii=False, indent=2))
        return 0
    if args.formats:
        print(json.dumps(common_formats(args.files), ensure_ascii=False))
        return 0
    if args.to or args.merge_pdf:
        if not args.files:
            parser.error("informe ao menos um arquivo")
        try:
            opts = Options(args.quality, args.max_width, not args.keep_metadata)
        except ValueError as error:
            parser.error(str(error))
        cancel = threading.Event()
        failures = 0
        try:
            if args.merge_pdf:
                from citrica.core import family, images_to_pdf
                images = all(family(path) == "image" for path in args.files)
                for path in (images_to_pdf(args.files, args.output, opts, cancel) if images else
                             merge_pdfs(args.files, args.output, cancel)):
                    print(path)
            else:
                for source in args.files:
                    try:
                        for path in convert(source, args.to, args.output, opts, cancel):
                            print(path)
                    except Exception as error:
                        failures += 1
                        print(f"{source.name}: {error}", file=sys.stderr)
        except KeyboardInterrupt:
            cancel.set()
            return 130
        except Exception as error:
            print(str(error), file=sys.stderr)
            return 1
        return 1 if failures else 0
    if sys.platform == 'win32':
        from citrica.windows.app import launch
        return launch(args)
    if (args.dock or args.wheel or args.files) and not args.screenshot:
        from citrica.companion import show_wheel
        try:
            show_wheel(args.files)
            return 0
        except RuntimeError as error:
            print(str(error), file=sys.stderr)
    from citrica.companion import launch_companion
    return launch_companion(args)


if __name__ == "__main__":
    raise SystemExit(main())
