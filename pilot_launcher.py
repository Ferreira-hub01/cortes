"""Launch the pilot in an independent extracted directory using an existing venv.
Never copies or updates the stable installation; never installs packages.
"""
from pathlib import Path
import argparse
import subprocess
import sys
import json
import pilot_updater

ROOT = Path(__file__).resolve().parent

def python_executable(studio: Path) -> Path:
    studio=studio.expanduser().resolve()
    if not (studio/'app.py').is_file():
        raise ValueError('Selecione a pasta do Cortes Studio já instalado (contém app.py).')
    options=[studio/'.venv'/'Scripts'/'python.exe',studio/'.venv'/'bin'/'python']
    for p in options:
        if p.is_file():return p
    raise ValueError('Ambiente .venv não encontrado. Selecione a instalação atual.')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--studio',type=Path,help='Pasta da instalação que contém .venv.')
    parser.add_argument('--normal',action='store_true',help='Abrir o Studio completo nesta pasta, sem modo de homologação.')
    args=parser.parse_args()
    studio=args.studio
    saved=ROOT/'.pilot-studio.json'
    if studio is None and saved.is_file():
        try:
            candidate=Path(json.loads(saved.read_text(encoding='utf-8'))['studio'])
            python_executable(candidate)
            studio=candidate
        except (ValueError, OSError, KeyError, TypeError):
            pass
    if studio is None:
        try:
            python_executable(ROOT)
            studio=ROOT
        except ValueError:
            import tkinter as tk
            from tkinter import filedialog
            ui=tk.Tk();ui.withdraw()
            try:selected=filedialog.askdirectory(title='Selecione a pasta do Cortes Studio instalado')
            finally:ui.destroy()
            if not selected:
                print('Cancelado. Nada foi alterado.');return 0
            studio=Path(selected)
    try:
        executable=python_executable(studio)
        # Verify dependencies before app import. No pip install, no network.
        check=subprocess.run([str(executable),'-c','import sys,requests; assert sys.version_info >= (3,11)'],cwd=ROOT)
        if check.returncode:raise ValueError('Python 3.11+ e requests são necessários. Confira o ambiente selecionado.')
    except (ValueError,OSError) as exc:
        print(str(exc));return 1
    try:
        with pilot_updater.lock(ROOT):
            # Recovery is mandatory; never run a partially updated package.
            pilot_updater.recover(ROOT)
            try:
                if pilot_updater.update(ROOT,executable):
                    print('Atualização do piloto instalada e conferida.')
            except Exception:
                # Offline or bad remote package: launch current verified copy only
                # if no interrupted transaction remains.
                pilot_updater.recover(ROOT)
                print('Atualização indisponível; mantendo a versão local.')
            pilot_updater.replace_bytes(saved,json.dumps({'studio':str(studio.resolve())}).encode())
            print('Abrindo Studio completo.' if args.normal else 'Abrindo piloto separado, sem workers de producao ou envio.')
            print('A instalacao anterior nao sera alterada. Feche a instancia anterior antes de usar a porta 8765.')
            return subprocess.call([str(executable),str(ROOT/'app.py')]+([] if args.normal else ['--homologar']),cwd=ROOT)
    except (ValueError,OSError) as exc:
        print('Não foi possível iniciar o piloto com segurança: '+str(exc));return 1

if __name__=='__main__':sys.exit(main())
