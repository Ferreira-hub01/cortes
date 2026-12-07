import json,tempfile,unittest,types
from pathlib import Path
from unittest.mock import patch
import app
class NewRelease(unittest.TestCase):
 def setUp(self):
  self.old=(app.ROOT,app.DATA,app.CFG,app.MODEL,app.MODEL_NAME);self.tmp=tempfile.TemporaryDirectory();app.ROOT=Path(self.tmp.name);app.DATA=app.ROOT/'dados';app.DATA.mkdir();app.CFG=app.ROOT/'config.json';app.CFG.write_text(json.dumps({**app.DEFAULT,'max_source_minutes':720}),encoding='utf-8');(app.ROOT/'entrada').mkdir();(app.ROOT/'saida').mkdir();app.init();app.PROGRESS.clear()
 def tearDown(self):
  app.ROOT,app.DATA,app.CFG,app.MODEL,app.MODEL_NAME=self.old;self.tmp.cleanup()
 def source(self):
  p=app.ROOT/'entrada'/'teste.mp4';p.write_bytes(b'video');app.add(str(p),'Teste')
  with app.db() as c:return c.execute('SELECT * FROM jobs').fetchone()
 def test_counts_validation_and_queue_survives_restart(self):
  j=self.source()
  for count in (0,11):
   with self.assertRaises(ValueError):app.queue_request({'action':'generate','id':j['id'],'count':count})
  app.queue_request({'action':'generate','id':j['id'],'count':10});app.init()
  with app.db() as c:self.assertEqual(c.execute('SELECT status FROM jobs').fetchone()[0],'fila')
  self.assertEqual(json.loads((app.DATA/'1'/'request.json').read_text())['count'],10)
 def test_continuation_retains_render_and_prevents_branch_duplicates(self):
  j=self.source();opts=app.validate_render({'layout':'split30','watermark':'meucanal','position':'bottom-left','opacity':80})
  with app.db() as c:c.execute('INSERT INTO clips(job,file,title,start,end,render_json) VALUES (1,?,?,?,?,?)',('a/corte.mp4','Um corte',10,40,json.dumps(opts)))
  app.queue_request({'action':'continue','clip_id':1,'count':4,'render':{'layout':'fill'}})
  req=json.loads((app.DATA/'1'/'request.json').read_text());self.assertEqual(req['start'],40);self.assertEqual(req['part'],2);self.assertEqual(req['count'],4);self.assertEqual(req['render'],opts)
  app.status(1,'revisao')
  with app.db() as c:c.execute("INSERT INTO clips(job,file,title,start,end,series_id,part) VALUES (1,'b/corte.mp4','Parte 2',40,70,'clip-1',2)")
  with self.assertRaisesRegex(ValueError,'última parte'):app.queue_request({'action':'continue','clip_id':1})
 def test_continuous_cut_bounds(self):
  cuts=app.continuous_cuts([],40,30,10,105);self.assertEqual(len(cuts),3);self.assertEqual(cuts[-1]['end'],105)
  self.assertEqual([x['start'] for x in cuts],[40,70,100]);self.assertEqual(app.continuous_cuts([],104,30,2,105),[])
 def test_watermark_geometry_and_utf8(self):
  for pos,an,x,y in [('top-left',7,60,60),('top-right',9,660,60),('bottom-left',1,60,1220),('bottom-right',3,660,1220),('center',5,360,640)]:
   f=app.ROOT/'legenda.ass';app.captions([],0,2,f,'@teste',{'position':pos,'opacity':100});text=f.read_text(encoding='utf-8');self.assertIn(f'\\an{an}\\pos({x},{y})',text);self.assertIn('\\1a&H00&',text)
 def test_progress_is_stage_measured(self):
  app.progress(1,'modelo',None,detail='Carregando');self.assertIsNone(app.progress_snapshot()['1']['eta_stage'])
  app.progress(1,'editando',50)
  app.PROGRESS[1]['phase_started']-=10
  self.assertAlmostEqual(app.progress_snapshot()['1']['eta_stage'],10,delta=1)
  app.progress(1,'editando',100);self.assertIsNone(app.progress_snapshot()['1']['eta_stage'])
 def test_post_varies_by_cut_network_and_variant(self):
  self.source();d=app.ROOT/'saida'/'a';d.mkdir();app.atomic_json(d/'contexto.json',{'text':'A partida de Minecraft terminou depois de construir o castelo. O dragão apareceu na montanha!','source':'https://example.com/v','credit':'Criador'})
  with app.db() as c:c.execute("INSERT INTO clips(job,file,title,start,end) VALUES (1,'a/corte.mp4','Corte',0,30)")
  texts=[app.make_post(1,n)['caption'] for n in ('TikTok','Instagram','YouTube')];self.assertEqual(len(set(texts)),3);self.assertTrue(all('#Minecraft' in x for x in texts));self.assertNotEqual(app.make_post(1,'TikTok',variant=0)['caption'],app.make_post(1,'TikTok',variant=1)['caption'])
 def test_first_batch_stops_early_and_cache_reused(self):
  j=self.source();calls=[]
  class Fake:
   def transcribe(self,path,**kw):
    calls.append(path);segs=[types.SimpleNamespace(start=i*5,end=i*5+5,text='Olha como aconteceu!',words=[]) for i in range(36)];return iter(segs),None
  app.MODEL=Fake();app.MODEL_NAME='base'
  def fake_run(args,*a,**kw):
   if args[-1].endswith('.wav'):Path(args[-1]).write_bytes(b'audio')
   return ''
  def fake_render(src,segs,cut,folder,credit,options,on_progress):
   folder.mkdir(parents=True);out=folder/'corte.mp4';out.write_bytes(b'ok');on_progress(100);return out
  app.queue_request({'action':'generate','id':1,'count':3,'start':8000})
  with patch.object(app,'probe',return_value={'format':{'duration':'7200'},'streams':[{'codec_type':'audio'}]}),patch.object(app,'run',fake_run),patch.object(app,'render',fake_render):
   app.process(j);self.assertEqual(len(calls),1)
   with app.db() as c:clips=list(c.execute('SELECT * FROM clips'));self.assertEqual(len(clips),3);self.assertTrue(all(x['end']<=180 for x in clips))
   app.queue_request({'action':'generate','id':1,'count':1});app.process(j);self.assertEqual(len(calls),1)
  self.assertEqual(app.progress_snapshot()['1']['phase'],'concluido')
if __name__=='__main__':unittest.main()
