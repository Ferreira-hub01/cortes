import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
import app

class PreviewCache(unittest.TestCase):
 def test_replace_and_failure(self):
  with tempfile.TemporaryDirectory() as folder:
   p=Path(folder)/'origem.mp4'
   p.write_bytes(b'video')
   with patch.object(app,'_decode_preview',side_effect=[ValueError('Falhou'),b'primeiro',b'outro',b'novo']) as decode:
    with self.assertRaises(ValueError):app.preview_frame(p,1)
    self.assertEqual(app.preview_frame(p,1),b'primeiro')
    self.assertEqual(app.preview_frame(str(p),1.0),b'primeiro')
    self.assertEqual(app.preview_frame(p,2),b'outro')
    p.write_bytes(b'video substituido')
    self.assertEqual(app.preview_frame(p,1),b'novo')
    self.assertEqual(decode.call_count,4)
