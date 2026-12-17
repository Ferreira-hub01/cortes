"""Release manifest over HTTPS; only allowlisted application files may be replaced."""
import hashlib,json,shutil,urllib.request,urllib.parse,time,sys,threading,re
LOCK=threading.RLock()
from pathlib import Path
FILES={'app.py','templates/index.html','updater.py'}
def fetch(url,limit):
 if urllib.parse.urlparse(url).scheme!='https':raise ValueError('Atualizações exigem HTTPS')
 with urllib.request.urlopen(url,timeout=30) as r:
  if urllib.parse.urlparse(r.url).scheme!='https':raise ValueError('Redirecionamento inseguro')
  b=r.read(limit+1)
 if len(b)>limit:raise ValueError('Arquivo acima do limite')
 return b
def _check(root):
 cfg=root/'updates.json'
 if not cfg.exists():return {'message':'Canal de versões não conectado. Nenhuma atualização foi instalada.'}
 url=json.loads(cfg.read_text(encoding='utf-8'))['manifest_url']
 if url!='https://raw.githubusercontent.com/Ferreira-hub01/cortes/main/manifest.json':raise ValueError('Origem de atualizações não confiável')
 manifest=json.loads(fetch(url,100000))
 current=re.search(r"VERSION='([0-9.]+)'",(root/'app.py').read_text(encoding='utf-8')).group(1)
 def version(v):
  if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',v):raise ValueError('Versão inválida')
  return tuple(map(int,v.split('.')))
 if version(manifest['version'])<=version(current):return {'message':'Você está na versão atual.'}
 items=manifest['files']
 if set(items)!=FILES:raise ValueError('Pacote incompleto ou arquivos não permitidos')
 payload={}
 for name,entry in items.items():
  if not entry['url'].startswith('https://raw.githubusercontent.com/Ferreira-hub01/cortes/'):raise ValueError('Arquivo fora do repositório confiável')
  b=fetch(entry['url'],2_000_000)
  if hashlib.sha256(b).hexdigest()!=entry['sha256']:raise ValueError('Integridade inválida')
  if name.endswith('.py'):compile(b,name,'exec')
  payload[name]=b
 stage=root/'atualizacao_pendente';shutil.rmtree(stage,ignore_errors=True);stage.mkdir()
 for name,b in payload.items():
  p=stage/name;p.parent.mkdir(exist_ok=True,parents=True);p.write_bytes(b)
 (stage/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
 return {'ready':True,'message':'Atualização baixada e conferida. Será instalada entre trabalhos na próxima verificação automática, ou ao reabrir INICIAR, com backup.'}
def _apply(root):
 stage=root/'atualizacao_pendente'
 if not (stage/'manifest.json').exists():return
 m=json.loads((stage/'manifest.json').read_text(encoding='utf-8'))
 if set(m['files'])!=FILES:raise ValueError('Pacote inválido')
 for name,e in m['files'].items():
  if hashlib.sha256((stage/name).read_bytes()).hexdigest()!=e['sha256']:raise ValueError('Arquivo alterado')
 backup=root/'backups'/str(time.time_ns());backup.mkdir(parents=True)
 import sqlite3
 if (root/'config.json').exists():shutil.copy2(root/'config.json',backup/'config.json')
 if (root/'dados'/'fila.sqlite').exists():
  import contextlib
  with contextlib.closing(sqlite3.connect(root/'dados'/'fila.sqlite',timeout=15)) as src,contextlib.closing(sqlite3.connect(backup/'fila.sqlite')) as dst:src.backup(dst)
 for name in FILES:
  p=backup/name;p.parent.mkdir(exist_ok=True,parents=True);shutil.copy2(root/name,p)
 try:
  for name in FILES:shutil.copy2(stage/name,root/name)
 except Exception:
  for name in FILES:shutil.copy2(backup/name,root/name)
  raise
 shutil.rmtree(stage)
def check(root):
 with LOCK:return _check(root)
def apply(root):
 with LOCK:return _apply(root)
if __name__=='__main__':apply(Path(__file__).resolve().parent)
