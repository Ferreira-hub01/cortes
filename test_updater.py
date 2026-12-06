import tempfile,unittest,json,hashlib
from pathlib import Path
from unittest.mock import patch
import updater
class Updates(unittest.TestCase):
 def test_valid_update_and_tamper(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);(root/'templates').mkdir();(root/'app.py').write_text("VERSION='0.4.0'\n");(root/'updater.py').write_text('# old\n');(root/'templates/index.html').write_text('old');(root/'config.json').write_text('{"preservar":true}')
   base='https://raw.githubusercontent.com/Ferreira-hub01/cortes/main/'
   (root/'updates.json').write_text(json.dumps({'manifest_url':base+'manifest.json'}))
   files={'app.py':b"VERSION='0.5.0'\n",'updater.py':b'# new\n','templates/index.html':b'new'}
   manifest={'version':'0.5.0','files':{n:{'url':base+n,'sha256':hashlib.sha256(b).hexdigest()} for n,b in files.items()}}
   def fetch(url,limit):return json.dumps(manifest).encode() if url.endswith('manifest.json') else files[url[len(base):]]
   with patch.object(updater,'fetch',fetch):self.assertTrue(updater.check(root)['ready'])
   (root/'atualizacao_pendente/app.py').write_text('tampered')
   with self.assertRaises(ValueError):updater.apply(root)
   self.assertIn('0.4.0',(root/'app.py').read_text())
   with patch.object(updater,'fetch',fetch):updater.check(root)
   updater.apply(root);self.assertIn('0.5.0',(root/'app.py').read_text());self.assertEqual((root/'config.json').read_text(),'{"preservar":true}');self.assertEqual(len(list((root/'backups').iterdir())),1)
if __name__=='__main__':unittest.main()
