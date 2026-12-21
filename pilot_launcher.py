"""Launch the pilot in an independent extracted directory using an existing venv.
Never copies or updates the stable installation; never installs packages.
"""
from pathlib import Path
import argparse
import subprocess
import sys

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
    args=parser.parse_args()
    studio=args.studio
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
    print('Abrindo piloto separado, sem workers de producao ou envio.')
    print('A instalacao anterior nao sera alterada. Feche a instancia anterior antes de usar a porta 8765.')
    return subprocess.call([str(executable),str(ROOT/'app.py'),'--homologar'],cwd=ROOT)

if __name__=='__main__':sys.exit(main())
