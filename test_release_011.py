"""Real SQLite migration, local HTTP checks, no external account access."""
import gc, http.client, json, runpy, shutil, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
import app

class Release011(unittest.TestCase):
 def test_migrate_010_twice(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)
   shutil.copyfile(Path(__file__).parent/'releases/0.10.0/app.py',root/'app.py')
   old=runpy.run_path(str(root/'app.py'))
   old['init']()
   src=root/'entrada'/'vídeo.mp4'
   src.write_bytes(b'original')
   clip=root/'saida'/'corte.mp4'
   clip.write_bytes(b'export')
   old['add'](str(src),'Transmissão')
   cfg=root/'config.json'
   cfg.write_text(json.dumps({**old['DEFAULT'],'watermark':'@teste'}),encoding='utf8')
   original=cfg.read_bytes()
   c=old['db']()
   with c:
    c.execute("INSERT INTO clips(job,file,title,start,end,status,series_id,part) VALUES(1,'corte.mp4','Teste',12,33,'rejeitado','lote',2)")
    c.execute("INSERT INTO analyses(job,summary) VALUES(1,'{}')")
   c.close()
   with patch.multiple(app,ROOT=root,DATA=root/'dados',CFG=cfg):
    app.init();app.init()
    c=app.db()
    try:
     self.assertEqual(tuple(c.execute("SELECT start,end,status,series_id,part,created_at FROM clips").fetchone()),(12,33,'rejeitado','lote',2,None))
     self.assertEqual(c.execute('SELECT count(*) FROM analyses').fetchone()[0],1)
     self.assertEqual(c.execute('SELECT count(*) FROM publications').fetchone()[0],0)
     self.assertEqual(c.execute('SELECT count(*) FROM versions').fetchone()[0],1)
     self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')
     self.assertEqual(app.production_today(),0)
    finally:c.close()
   self.assertEqual(src.read_bytes(),b'original')
   self.assertEqual(clip.read_bytes(),b'export')
   self.assertEqual(cfg.read_bytes(),original)
   gc.collect()

 def test_local_boundary(self):
  with app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler) as server:
   thread=threading.Thread(target=server.serve_forever,daemon=True)
   thread.start()
   try:
    for method,host in [('GET','other.invalid'),('POST','127.0.0.1:8765')]:
     client=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
     try:
      client.request(method,'/api/pro',headers={'Host':host})
      response=client.getresponse()
      self.assertEqual(response.status,403)
      self.assertNotIn(app.TOKEN,response.read().decode())
      self.assertEqual(response.getheader('X-Frame-Options'),'DENY')
      self.assertEqual(response.getheader('Cross-Origin-Resource-Policy'),'same-origin')
      self.assertEqual(response.getheader('Cache-Control'),'no-store')
     finally:client.close()
   finally:server.shutdown();thread.join(timeout=5)
