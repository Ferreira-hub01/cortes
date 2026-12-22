"""Opt-in pilot updates, before app startup only. Never touches the stable root."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid
import tempfile
import urllib.request
from contextlib import contextmanager
from pathlib import Path

BASE = 'https://raw.githubusercontent.com/Ferreira-hub01/cortes/'
MANIFEST = BASE + 'central-tiktok-buffer/pilot-manifest.json'
FILES = frozenset({'app.py', 'templates/index.html', 'buffer_client.py',
                   'growth_profiles.py', 'growth_queue.py', 'niche_radar.py',
                   'updater.py', 'pilot_launcher.py', 'pilot_updater.py'})
TX = '.pilot-update'

def fetch(url, limit):
    with urllib.request.urlopen(url, timeout=8) as response:
        if response.geturl() != url:
            raise ValueError('Redirecionamento inesperado')
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Arquivo acima do limite')
    return data

def version(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', value):
        raise ValueError('Versão inválida')
    return tuple(map(int, value.split('.')))

def app_version(data):
    match = re.search(rb"(?m)^VERSION='([0-9.]+)'$", data)
    if not match:
        raise ValueError('Versão do aplicativo ausente')
    return match.group(1).decode()

def safe_path(root, name):
    path = root / name
    if path.resolve() != path or not path.is_file():
        raise ValueError('Arquivo do piloto ausente ou redirecionado: ' + name)
    return path

@contextmanager
def lock(root):
    """Exclusive launcher lock is released by the OS even after a crash."""
    path = root / '.pilot.lock'
    if path.is_symlink():
        raise ValueError('Bloqueio do piloto inválido')
    with path.open('a+b') as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b'0'); stream.flush()
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)

def replace_bytes(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def recover(root):
    """A transaction without a commit marker must restore every old code file."""
    tx = root / TX
    if not tx.exists():
        return
    if tx.is_symlink() or tx.resolve() != tx:
        raise ValueError('Pasta de atualização inválida')
    if (tx / 'prepared').exists() and not (tx / 'committed').exists():
        old = {name: safe_path(tx / 'old', name).read_bytes() for name in FILES}
        for name, data in old.items():
            replace_bytes(safe_path(root, name), data)
    retired = root / (TX + '-retired-' + uuid.uuid4().hex)
    os.replace(tx, retired)
    shutil.rmtree(retired, ignore_errors=True)

def update(root, executable=None):
    root = root.resolve()
    recover(root)
    current = version(app_version(safe_path(root, 'app.py').read_bytes()))
    manifest = json.loads(fetch(MANIFEST, 100_000))
    target = version(manifest['version'])
    if target <= current:
        return False
    commit = manifest['commit']
    if not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Commit não fixado')
    items = manifest['files']
    if set(items) != FILES:
        raise ValueError('Pacote piloto incompleto ou não permitido')
    payload = {}
    for name, digest in items.items():
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Hash inválido')
        data = fetch(BASE + commit + '/' + name, 2_000_000)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Integridade inválida: ' + name)
        if name.endswith('.py'):
            compile(data, name, 'exec')
        payload[name] = data
    if version(app_version(payload['app.py'])) != target:
        raise ValueError('Versão do pacote divergente')
    if executable is not None:
        # Import in scratch space, with no settings, credentials or production workers.
        with tempfile.TemporaryDirectory() as d:
            sandbox = Path(d)
            for name, data in payload.items():
                path = sandbox / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            result = subprocess.run([str(executable), '-c',
                "import sys; sys.argv.append('--homologar'); import app; assert app.HOMOLOGATION"],
                cwd=sandbox, capture_output=True, timeout=30)
            if result.returncode:
                raise ValueError('Falha na pré-validação isolada do piloto')
    old = {name: safe_path(root, name).read_bytes() for name in FILES}
    tx = root / TX
    tx.mkdir()
    try:
        for name, data in old.items():
            path = tx / 'old' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            replace_bytes(path, data)
        replace_bytes(tx / 'prepared', b'1')
        # Keep recovery implementation compatible with an interrupted update.
        for name in sorted(FILES - {'pilot_updater.py'}) + ['pilot_updater.py']:
            replace_bytes(root / name, payload[name])
        replace_bytes(tx / 'committed', b'1')
    except BaseException:
        recover(root)
        raise
    recover(root)
    return True
