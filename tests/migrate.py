"""Validate 0.10 upgrade, isolated SQLite fixture. Pass --online for pinned GitHub files."""
import urllib.request, tempfile, shutil, sqlite3, subprocess, sys, json, hashlib, importlib.util
from pathlib import Path
from unittest.mock import patch
base=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as d:
 root=Path(d)/'instalação 你好'
 shutil.copytree(base/'releases/0.10.0',root)
 shutil.copy2(base/'updates.json',root)
 def run(script):
  subprocess.run([sys.executable,'-c','import app;app.init();'+script],cwd=root,check=True)
 run("""app.add("local","Fonte");c=app.db();c.execute("INSERT INTO clips(job,file,title,start,end,status) VALUES (1,'a.mp4','Título',0,42,'rejeitado')");c.commit();(app.ROOT/'saida/a.mp4').write_bytes(b'media');(app.ROOT/'entrada/video.mp4').write_bytes(b'original')""")
 cfg=(root/'config.json').read_bytes()
 spec=importlib.util.spec_from_file_location('old',root/'updater.py')
 old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
 manifest=json.loads((base/'manifest.json').read_bytes())
 online='--online' in sys.argv
 if not online:
  manifest['version']='0.11.0'
  for name,item in manifest['files'].items():item['sha256']=hashlib.sha256((base/name).read_bytes()).hexdigest()
 def fetch(url,limit):
  if url.endswith('manifest.json'):return json.dumps(manifest).encode()
  if online:return raw(url,limit)
  return next((base/k).read_bytes() for k,v in manifest['files'].items() if v['url']==url)
 raw=old.fetch
 with patch.object(old,'fetch',fetch):
  assert old.check(root)['ready'];old.apply(root)
 for name in old.FILES:assert (root/name).read_bytes()==(base/name).read_bytes()
 run("""app.init();assert app.VERSION=='0.11.0';assert app.pro_state()['today']==0;assert app.db().execute('SELECT status FROM clips').fetchone()[0]=='rejeitado';assert app.db().execute('SELECT title FROM jobs').fetchone()[0]=='Fonte'""")
 assert cfg==(root/'config.json').read_bytes() and (root/'saida/a.mp4').read_bytes()==b'media' and (root/'entrada/video.mp4').read_bytes()==b'original'
 assert list((root/'backups').glob('*/fila.sqlite'))
 print('OK 0.10.0 → 0.11.0', 'GitHub' if online else 'offline')
