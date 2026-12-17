import unittest, tempfile, json, time, subprocess, threading, http.client, io, zipfile
from pathlib import Path
import app
from unittest.mock import patch
import test_v060 as fixtures
class Studio(unittest.TestCase):
 setUp=fixtures.NewRelease.setUp
 tearDown=fixtures.NewRelease.tearDown
 def source(self):
  src=app.ROOT/'entrada'/'film.mp4'
  app.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=480x270:rate=15','-f','lavfi','-i','sine=frequency=440','-t','3','-c:v','libx264','-c:a','aac',str(src)])
  app.add(str(src),'Film')
  with app.db() as c:return c.execute('SELECT * FROM jobs').fetchone()
 def test_edit_export(self):
  j=self.source();folder=app.DATA/'1';folder.mkdir()
  app.atomic_json(folder/'transcricao.json',[dict(start=0,end=2,text='Oi mundo',words=[dict(start=0,end=1,word='Oi'),dict(start=1,end=2,word='mundo')])])
  app.queue_request(dict(action='generate',mode='series',id=1,count=1));app.process(j)
  r,p=app.clip_path(1);before=p.read_bytes();info=app.edit_info(1);info['cues'][0]['text']='Fala corrigida'
  app.queue_request(dict(action='edit',clip_id=1,trimStart=.2,trimEnd=1.8,cues=info['cues'],render=dict(aspect='square',style='focus',resolution=540)));app.process(j)
  r2,p2=app.clip_path(2);self.assertEqual(before,p.read_bytes());self.assertAlmostEqual(r2['start'],.2);self.assertIn('corrigida',(p2.parent/'legendas.srt').read_text());self.assertEqual(app.probe(p2)['streams'][0]['height'],540)
  server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
  try:
   conn=http.client.HTTPConnection('127.0.0.1',server.server_port);conn.request('GET','/bundle/1,2',headers={'Host':'127.0.0.1:8765'});data=conn.getresponse().read();conn.close()
   with zipfile.ZipFile(io.BytesIO(data)) as z:self.assertEqual(z.read('corte-1.mp4'),before);self.assertIn('corte-2.srt',z.namelist())
  finally:server.shutdown();server.server_close()
 def test_shapes(self):
  j=self.source()
  for i,style in enumerate(['focus','game','podcast','white','pop','box']):
   o=dict(aspect=['square','wide','vertical'][i%3],resolution=[540,720,1080][i%3],style=style,presentation='hook',band='bottom',layout=['duo','pip','cover','split30','blur','fill'][i])
   started=time.monotonic();app.render(j['source'],[dict(start=0,end=.6,text='Conseguiu acertar?')],dict(start=0,end=.6),app.ROOT/str(i),'@teste',o);print(style,round(time.monotonic()-started,2))
 def test_pause(self):
  j=self.source();app.queue_request(dict(action='prepare',id=1));app.control(1,'pause')
  with app.db() as c:self.assertEqual(c.execute('select status from jobs').fetchone()[0],'pausado')
  app.control(1,'resume');app.work(j);self.assertFalse((app.DATA/'1'/'request.json').exists())
 def test_resume_mid_series(self):
  j=self.source();folder=app.DATA/'1';folder.mkdir();app.atomic_json(folder/'transcricao.json',[])
  app.queue_request(dict(action='generate',id=1,count=3,seconds=20,mode='series'))
  def stub(src,segments,cut,folder,credit,options,on_frame):
   folder.mkdir(parents=True);p=folder/'corte.mp4';p.write_bytes(b'clip')
   if cut['start']==0:app.CONTROL[1]='pause'
   return p
  with patch.object(app,'probe',return_value={'format':{'duration':90},'streams':[{'codec_type':'audio'}]}),patch.object(app,'render',stub):
   app.work(j)
   self.assertEqual(len(app.used_intervals(1)),1)
   app.control(1,'resume');app.work(j)
   self.assertEqual([x['start'] for x in app.used_intervals(1)],[0,20,40])
 def test_approval_gate_and_oauth_state(self):
  self.source()
  with app.db() as c:c.execute("INSERT INTO clips(job,file,title,start,end) VALUES(1,'a.mp4','Teste',0,1)")
  with self.assertRaisesRegex(ValueError,'Aprove'):app.send_reviewed(dict(id=1,confirmed=True,network='Instagram'))
  with patch.object(app,'google_client',return_value={'client_id':'example'}):
   self.assertIn('code_challenge_method=S256',app.auth_start()['url'])
   with self.assertRaises(ValueError):app.auth_finish({'state':['errado']})
   app.OAUTH.clear()
 def test_rollback(self):
  import updater,hashlib,shutil
  root=app.ROOT;stage=root/'atualizacao_pendente';files={}
  for n in updater.FILES:
   for base,data in [(root,b'original'),(stage,b'novo')]:
    p=base/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
   files[n]={'sha256':hashlib.sha256(b'novo').hexdigest()}
  app.atomic_json(stage/'manifest.json',{'files':files})
  copy=shutil.copy2;calls=[]
  def fail(src,dst):
   if Path(src).is_relative_to(stage):
    calls.append(src)
    if len(calls)==2:raise PermissionError('WinError 32')
   return copy(src,dst)
  with patch.object(shutil,'copy2',fail):
   with self.assertRaises(PermissionError):updater.apply(root)
  for n in files:self.assertEqual((root/n).read_bytes(),b'original')
  self.assertTrue(list((root/'backups').glob('*/fila.sqlite')))
