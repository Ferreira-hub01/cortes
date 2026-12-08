import json,unittest,threading,http.client
from unittest.mock import patch
import app
import test_v060 as fixtures

class ReviewFixes(unittest.TestCase):
 setUp=fixtures.NewRelease.setUp
 tearDown=fixtures.NewRelease.tearDown
 source=fixtures.NewRelease.source
 def test_coverage_union_and_aliases_include_rejected(self):
  app.add('https://www.youtube.com/watch?v=ABC&t=12','Live');app.add('https://youtu.be/ABC','Mesma live')
  with app.db() as c:
   c.execute('UPDATE jobs SET duration=100')
   c.execute("INSERT INTO clips(job,file,start,end,status) VALUES (1,'a',0,30,'rejeitado'),(2,'b',20,40,'aprovado')")
  t=app.timeline(1);self.assertEqual(t['percent'],40);self.assertEqual(t['used'],[{'start':0,'end':40}]);self.assertEqual(app.timeline(2),t)
 def test_remove_keeps_clips_and_input_and_cannot_remove_active(self):
  self.source();f=app.DATA/'1';f.mkdir();(f/'origem.mp4').write_bytes(b'download');out=app.ROOT/'saida'/'keep.mp4';out.write_bytes(b'clip')
  with app.db() as c:c.execute("INSERT INTO clips(job,file,start,end) VALUES (1,'keep.mp4',0,10)")
  app.status(1,'fila')
  with self.assertRaises(ValueError):app.remove_source(1,True)
  app.status(1,'revisao');app.remove_source(1,True);self.assertFalse((f/'origem.mp4').exists());self.assertTrue(out.exists());self.assertTrue((app.ROOT/'entrada'/'teste.mp4').exists())
  app.local_files()
  with app.db() as c:self.assertEqual(c.execute('SELECT archived FROM jobs').fetchone()[0],1);self.assertEqual(c.execute('SELECT count(*) FROM clips').fetchone()[0],1)
  with self.assertRaises(ValueError):app.queue_request({'action':'generate','id':1})
 def test_http_ranges_and_persisted_framing(self):
  self.source();p=app.ROOT/'saida'/'test.mp4';p.write_bytes(bytes(range(256))*4)
  with app.db() as c:c.execute("INSERT INTO clips(job,file,start,end) VALUES (1,'test.mp4',0,20)")
  server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
  def request(method,path,headers=None,body=None):
   conn=http.client.HTTPConnection('127.0.0.1',server.server_port);conn.request(method,path,body,{'Host':'127.0.0.1:8765',**(headers or {})});r=conn.getresponse();result=(r.status,dict(r.getheaders()),r.read());conn.close();return result
  try:
   for value,a,b in [('bytes=100-199',100,200),('bytes=900-',900,1024),('bytes=-20',1004,1024)]:
    code,h,data=request('GET','/video/1',{'Range':value});self.assertEqual(code,206);self.assertEqual(data,p.read_bytes()[a:b]);self.assertEqual(h['Content-Range'],f'bytes {a}-{b-1}/1024')
   for value in ('bytes=1024-','bytes=20-10','bytes=-0','broken'):
    self.assertEqual(request('GET','/video/1',{'Range':value})[0],416)
   code,h,data=request('HEAD','/video/1');self.assertEqual(code,200);self.assertEqual(h['Accept-Ranges'],'bytes');self.assertEqual(data,b'')
   body=json.dumps({'action':'framing','id':1,'render':{'cam':[.1,.1,.2,.2]},'confirmed':True})
   self.assertEqual(request('POST','/api/action',{'X-Token':app.TOKEN,'Content-Type':'application/json'},body)[0],200)
   app.init()
   with app.db() as c:saved=json.loads(c.execute('SELECT framing FROM jobs').fetchone()[0]);self.assertTrue(saved['confirmed']);self.assertEqual(saved['cam'],[.1,.1,.2,.2])
  finally:server.shutdown();server.server_close()
 def test_chat_alignment_does_not_overlap_used(self):
  cut={'start':100,'end':145,'chat':{'time':125}}
  app.align_chat_cut(cut,[{'start':95,'end':150,'text':'Acabou!'}],[{'start':90,'end':100}],200)
  self.assertEqual((cut['start'],cut['end']),(100,145))
  app.align_chat_cut(cut,[{'start':95,'end':150,'text':'Acabou!'}],[],200)
  self.assertEqual((cut['start'],cut['end']),(95,150))
 def test_repeat_protection_and_manual_search_start(self):
  j=self.source()
  def window(src,folder,a,b,speed,j):return [{'start':i,'end':i+5,'text':'Olha isso!','words':[]} for i in range(int(a),int(b)-5,5)]
  def render(src,segs,cut,folder,credit,options,cb):folder.mkdir(parents=True);p=folder/'corte.mp4';p.write_bytes(b'video');return p
  with patch.object(app,'probe',return_value={'format':{'duration':'600'},'streams':[{'codec_type':'audio'}]}),patch.object(app,'transcribe_window',window),patch.object(app,'render',render):
   app.queue_request({'action':'generate','id':1,'count':1,'use_chat':False});app.process(j)
   with app.db() as c:c.execute("UPDATE clips SET status='rejeitado'")
   app.queue_request({'action':'generate','id':1,'count':1,'use_chat':False});app.process(j)
   used=app.used_intervals(1);self.assertEqual(len(used),2);self.assertGreaterEqual(used[1]['start'],used[0]['end'])
   app.queue_request({'action':'generate','id':1,'count':1,'use_chat':False,'search_start':300});app.process(j);self.assertGreaterEqual(app.used_intervals(1)[-1]['start'],300)
   app.queue_request({'action':'generate','id':1,'mode':'series','start':0,'count':1})
   with self.assertRaisesRegex(RuntimeError,'já usado'):app.process(j)
   app.status(1,'revisao');app.queue_request({'action':'generate','id':1,'mode':'series','start':0,'count':1,'allow_repeat':True});app.process(j)
   self.assertEqual(app.used_intervals(1)[-1]['start'],0)
