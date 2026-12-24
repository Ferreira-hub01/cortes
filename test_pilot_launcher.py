import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
import pilot_launcher as launcher

class PilotLauncherTests(unittest.TestCase):
    def test_existing_environment_reused_without_copy_or_install(self):
        with tempfile.TemporaryDirectory() as d:
            old=Path(d)/'old';old.mkdir()
            (old/'app.py').write_text('original')
            venv=old/'.venv'/'Scripts';venv.mkdir(parents=True)
            executable=venv/'python.exe';executable.write_text('stub')
            with patch.object(launcher,'ROOT',Path(d)),patch.object(launcher.pilot_updater,'update',return_value=False),patch('sys.argv',['pilot_launcher.py','--studio',str(old)]),patch.object(launcher.subprocess,'run',return_value=Mock(returncode=0)) as check,patch.object(launcher.subprocess,'call',return_value=0) as call:
                self.assertEqual(launcher.main(),0)
                self.assertEqual(check.call_args.args[0][0],str(executable))
                self.assertEqual(call.call_args.args[0],[str(executable),str(launcher.ROOT/'app.py'),'--homologar'])
                self.assertEqual((old/'app.py').read_text(),'original')
    def test_reject_missing_environment(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'app.py').write_text('old')
            with self.assertRaises(ValueError):launcher.python_executable(p)

if __name__=='__main__':unittest.main()
