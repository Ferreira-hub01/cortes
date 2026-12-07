import tempfile,unittest,subprocess
from pathlib import Path
import app

class Framing(unittest.TestCase):
 def test_hook_layouts_and_preserved_edges(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);src=root/'src.mp4'
   app.run(['ffmpeg','-v','error','-f','lavfi','-i','color=green:s=640x360:r=30,drawbox=x=0:y=0:w=80:h=360:color=red:t=fill,drawbox=x=560:y=0:w=80:h=360:color=blue:t=fill','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','0.5','-c:v','libx264','-c:a','aac',str(src)])
   for mode in app.LAYOUTS:
    out=app.render(src,[],{'start':0,'end':.5},root/mode,'',{'layout':mode,'presentation':'hook','hook':'Veja como essa jogada terminou'})
    ass=(out.parent/'legendas.ass').read_text();self.assertIn('pos(360,90)',ass);self.assertIn('Veja como',ass)
    if mode=='fill':
     pixels=subprocess.check_output(['ffmpeg','-v','error','-i',str(out),'-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'])
     def pixel(x,y):return pixels[(y*720+x)*3:(y*720+x)*3+3]
     r,g,b=pixel(20,730);self.assertGreater(r,150);self.assertLess(b,50)
     r,g,b=pixel(700,730);self.assertGreater(b,150);self.assertLess(r,50)
 def test_hook_limits_and_escaping(self):
  self.assertEqual(app.validate_render({})['presentation'],'complete')
  with self.assertRaises(ValueError):app.validate_render({'hook':'x'*81})
  with self.assertRaises(ValueError):app.validate_render({'presentation':'invalid'})
  text=app.hook_text([{'words':[{'word':'Antes','start':0,'end':1},{'word':'Dentro','start':2,'end':3}]}],2,3)
  self.assertEqual(text,'Dentro');self.assertLessEqual(len(app.hook_lines('x'*80)),4)
