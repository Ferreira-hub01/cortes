import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import app
class Preview(unittest.TestCase):
 def test_real_audio_fragment_is_ignored_and_merged_preferred(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   app.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440','-t','1','-c:a','libopus',str(root/'origem.f251.webm')])
   self.assertIsNone(app.cached_source(root))
   app.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=320x180:rate=10','-t','1','-c:v','libx264',str(root/'origem.f137.mp4')])
   self.assertEqual(app.cached_source(root).name,'origem.f137.mp4');self.assertIsNone(app.cached_source(root,True))
   app.run(['ffmpeg','-v','error','-i',str(root/'origem.f137.mp4'),'-i',str(root/'origem.f251.webm'),'-c:v','copy','-c:a','aac',str(root/'origem.mp4')])
   self.assertEqual(app.cached_source(root,True).name,'origem.mp4')
   jpg=app.preview_frame(app.cached_source(root),.2);self.assertTrue(jpg.startswith(b'\xff\xd8'))
   with self.assertRaisesRegex(ValueError,'só contém áudio'):app.preview_frame(root/'origem.f251.webm',0)
   with self.assertRaisesRegex(ValueError,'fim desta gravação'):app.preview_frame(root/'origem.mp4',10)
 def test_corrupt_final_falls_back_to_video_stream(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   for name in ('origem.mp4','origem.f251.webm','origem.f137.mp4'):(root/name).touch()
   def probe(p):
    if p.name=='origem.mp4':raise RuntimeError('corrupt')
    return {'format':{'duration':60},'streams':[{'codec_type':'audio' if p.suffix=='.webm' else 'video'}]}
   with patch.object(app,'probe',probe):self.assertEqual(app.cached_source(root).name,'origem.f137.mp4');self.assertIsNone(app.cached_source(root,True))
