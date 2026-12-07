import tempfile,unittest,json,threading,http.client
from pathlib import Path
import app
class Features(unittest.TestCase):
 def test_layouts_render(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);src=root/'src.mp4'
   app.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=30','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','1','-c:v','libx264','-c:a','aac',str(src)])
   for mode in app.LAYOUTS:
    with self.subTest(mode=mode):
     out=app.render(src,[],{'start':0,'end':1},root/mode,'@meuperfil',{'layout':mode})
     self.assertTrue(out.exists());self.assertIn('@meuperfil',(out.parent/'legendas.ass').read_text());self.assertNotIn('LOUDCoringa',(out.parent/'legendas.ass').read_text())
 def test_invalid_crop(self):
  for box in [[0,0,2,1],[0,0,float('nan'),1],[-1,0,.5,.5],[0,0,0,.3]]:
   with self.assertRaises(ValueError):app.validate_render({'cam':box})
 def test_no_repeat_and_series(self):
  seg=[{'start':i*5,'end':i*5+5,'text':'Olha o que aconteceu!'} for i in range(80)]
  a=app.candidates(seg,3);b=app.candidates(seg,3,a);self.assertEqual(len(b),3)
  for x in a:
   for y in b:self.assertTrue(x['end']<=y['start'] or x['start']>=y['end'])
  cuts=app.sequence(seg,10,30,3);self.assertEqual(len(cuts),3);self.assertEqual(cuts[0]['end'],cuts[1]['start']);self.assertEqual(cuts[1]['end'],cuts[2]['start'])
 def test_api_batch_reject_restore_caption(self):
  old=(app.ROOT,app.DATA,app.CFG)
  with tempfile.TemporaryDirectory() as d:
   try:
    app.ROOT=Path(d);app.DATA=app.ROOT/'dados';app.DATA.mkdir();app.CFG=app.ROOT/'config.json';app.CFG.write_text(json.dumps(app.DEFAULT));app.init();app.add('https://example.com/video','Teste')
    folder=app.ROOT/'saida'/'clip';folder.mkdir(parents=True)
    with app.db() as c:c.execute("INSERT INTO clips(job,file,title,start,end) VALUES (1,'clip/corte.mp4','Olha essa jogada',0,25)")
    server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    def post(body,token=app.TOKEN):
     conn=http.client.HTTPConnection('127.0.0.1',server.server_port);conn.request('POST','/api/action',json.dumps(body),{'Host':'127.0.0.1:8765','X-Token':token,'Content-Type':'application/json'});r=conn.getresponse();data=json.loads(r.read());conn.close();return r.status,data
    try:
     self.assertEqual(post({'action':'reject','id':1},'bad')[0],403)
     self.assertEqual(post({'action':'reject','id':1})[0],200)
     with app.db() as c:self.assertEqual(c.execute('SELECT status FROM clips').fetchone()[0],'rejeitado')
     self.assertEqual(post({'action':'restore','id':1})[0],200)
     with app.db() as c:self.assertEqual(c.execute('SELECT status FROM clips').fetchone()[0],'revisao')
     for network in ('TikTok','Instagram','YouTube'):
      code,result=post({'action':'caption','id':1,'network':network,'topic':'Jogada no GTA'});self.assertEqual(code,200);self.assertIn('#JogadanoGTA',result['hashtags']);self.assertIn('Créditos:',result['caption']);self.assertTrue((folder/('postagem-'+network.lower()+'.txt')).exists())
     self.assertEqual(post({'action':'generate','id':1,'count':5,'render':{'layout':'split50','watermark':'teste'}})[0],200)
     request=json.loads((app.DATA/'1'/'request.json').read_text());self.assertEqual(request['count'],5);self.assertEqual(request['render']['watermark'],'@teste');self.assertEqual(post({'action':'generate','id':1})[0],400)
    finally:server.shutdown();server.server_close();thread.join()
   finally:app.ROOT,app.DATA,app.CFG=old
if __name__=='__main__':unittest.main()
