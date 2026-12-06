import json, tempfile, unittest
from pathlib import Path
import app
class PipelineTests(unittest.TestCase):
 def test_no_overlaps(self):
  segments=[{'start':i*5,'end':i*5+5,'text':'Olha como isso aconteceu!'} for i in range(40)]
  cuts=app.candidates(segments,3)
  self.assertEqual(len(cuts),3)
  for a in cuts:
   self.assertTrue(18<=a['end']-a['start']<=45)
   for b in cuts:
    if a is not b:self.assertTrue(a['end']<=b['start'] or a['start']>=b['end'])
 def test_render_and_captions(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);source=root/'source.mp4'
   app.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=30','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','3','-c:v','libx264','-c:a','aac',str(source)])
   seg=[{'start':0,'end':3,'text':'Teste de legenda','words':[{'start':0,'end':1,'word':'Teste'},{'start':1,'end':2,'word':'de'},{'start':2,'end':3,'word':'legenda'}]}]
   out=app.render(source,seg,{'start':0,'end':3},root/'out','TESTE TÉCNICO')
   self.assertTrue(out.stat().st_size>10000)
   self.assertIn('Teste de legenda',(out.parent/'legendas.ass').read_text())
 def test_db_dedupe_and_recovery(self):
  old=app.DATA
  try:
   with tempfile.TemporaryDirectory() as d:
    app.DATA=Path(d);app.init();app.add('https://example.test/1','Teste');app.add('https://example.test/1','Teste')
    with app.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
    app.status(1,'transcrevendo')
    with app.db() as c:self.assertIsNotNone(c.execute('SELECT started FROM jobs').fetchone()[0])
    app.init()
    with app.db() as c:self.assertEqual(c.execute('SELECT status FROM jobs').fetchone()[0],'interrompido')
  finally:app.DATA=old
if __name__=='__main__':unittest.main()
