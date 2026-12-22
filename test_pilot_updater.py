import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import pilot_updater as u

class PilotUpdates(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.old={n:b'# old\n' for n in u.FILES}
        self.old['app.py']=b"VERSION='0.12.2'\n"
        self.new={n:b'# new\n' for n in u.FILES}
        self.new['app.py']=b"VERSION='0.12.3'\n"
        for n,data in self.old.items():
            p=self.root/n;p.parent.mkdir(exist_ok=True,parents=True);p.write_bytes(data)
        (self.root/'config.json').write_text('preserved')
        self.manifest={'version':'0.12.3','commit':'a'*40,'files':{n:hashlib.sha256(d).hexdigest() for n,d in self.new.items()}}
    def fetch(self,url,limit):
        if url==u.MANIFEST:return json.dumps(self.manifest).encode()
        return self.new[url.split('/'+'a'*40+'/')[1]]
    def assert_code(self,files):
        self.assertEqual({n:(self.root/n).read_bytes() for n in u.FILES},files)
        self.assertEqual((self.root/'config.json').read_text(),'preserved')
    def test_update(self):
        with patch.object(u,'fetch',self.fetch):
            self.assertTrue(u.update(self.root))
            self.assertFalse(u.update(self.root))
        self.assert_code(self.new)
    def test_tamper_and_extra_file(self):
        self.new['app.py']=b'bad'
        with patch.object(u,'fetch',self.fetch), self.assertRaises(ValueError):u.update(self.root)
        self.manifest['files']['config.json']='a'*64
        with patch.object(u,'fetch',self.fetch), self.assertRaises(ValueError):u.update(self.root)
        self.assert_code(self.old)
    def test_partial_write_restores(self):
        original=u.replace_bytes
        failed=False
        def fail_once(path,data):
            nonlocal failed
            if path==self.root/'growth_queue.py' and not failed:
                failed=True;raise OSError('simulated failure')
            return original(path,data)
        with patch.object(u,'fetch',self.fetch),patch.object(u,'replace_bytes',fail_once),self.assertRaises(OSError):
            u.update(self.root)
        self.assert_code(self.old)
        self.assertFalse((self.root/u.TX).exists())
    def test_recover_interrupted_transaction(self):
        tx=self.root/u.TX
        for n,data in self.old.items():
            p=tx/'old'/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        (tx/'prepared').write_text('1')
        (self.root/'app.py').write_bytes(self.new['app.py'])
        u.recover(self.root)
        self.assert_code(self.old)
    def test_reject_unpinned_commit(self):
        self.manifest['commit']='main'
        with patch.object(u,'fetch',self.fetch),self.assertRaises(ValueError):u.update(self.root)
        self.assert_code(self.old)
