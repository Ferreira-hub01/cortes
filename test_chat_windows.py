import json,unittest,types
from unittest.mock import patch,Mock
from pathlib import Path
import app
import test_v060 as fixtures
from test_chat import event

class WindowsChat(unittest.TestCase):
 setUp=fixtures.NewRelease.setUp
 tearDown=fixtures.NewRelease.tearDown
 source=fixtures.NewRelease.source
 def job(self):
  self.source()
  with app.db() as c:c.execute("UPDATE jobs SET source='https://www.youtube.com/watch?v=test' WHERE id=1");return c.execute('SELECT * FROM jobs').fetchone()
 def test_cleanup_lock_preserves_valid_chat(self):
  j=self.job();folder=app.DATA/'1';folder.mkdir()
  def download(url,directory,j):
   p=directory/'chat.live_chat.json';p.write_text('\n'.join(json.dumps(event(300+i*.1,str(i),str(i))) for i in range(20)));return p
  with patch.object(app,'download_chat_replay',download),patch.object(app.shutil,'rmtree',side_effect=PermissionError('[WinError 32] locked')),patch.object(app.time,'sleep'):
   report=app.chat_summary(j,folder,900)
  self.assertEqual(report['status'],'pronto');self.assertEqual(report['messages'],20);self.assertTrue(report['peaks']);self.assertEqual(len(list(folder.glob('chat-*/limpeza-pendente'))),1)
  app.cleanup_pending_chats();self.assertEqual([p for p in folder.glob('chat-*') if p.is_dir()],[])
 def test_cleanup_lock_does_not_mask_timeout(self):
  j=self.job();folder=app.DATA/'1';folder.mkdir()
  with patch.object(app,'download_chat_replay',side_effect=TimeoutError('Tempo de chat excedido')),patch.object(app.shutil,'rmtree',side_effect=PermissionError('WinError 32')),patch.object(app.time,'sleep'):
   report=app.chat_summary(j,folder,900)
  self.assertIn('Tempo de chat excedido',report['message']);self.assertNotIn('WinError 32',report['message'])
 def test_transient_read_retries(self):
  with patch.object(app,'parse_chat_replay',side_effect=[PermissionError('locked'),{'status':'pronto'}]) as parse,patch.object(app.time,'sleep'):
   self.assertEqual(app.retry_chat_read(Path('test'),900)['status'],'pronto');self.assertEqual(parse.call_count,2)
 def test_old_lock_cache_retries_immediately(self):
  j=self.job();folder=app.DATA/'1';folder.mkdir()
  app.atomic_json(folder/'chat-resumo.json',{'schema':app.CHAT_SCHEMA,'source':j['source'],'duration':900,'checked_at':app.time.time(),'status':'indisponivel','message':'[WinError 32] file locked','peaks':[]})
  with patch.object(app,'download_chat_replay',return_value=None) as download:app.chat_summary(j,folder,900);download.assert_called_once()
 def test_downloader_waits_after_exit_and_on_timeout(self):
  self.source();folder=app.DATA/'test';folder.mkdir()
  proc=Mock(returncode=0);proc.poll.return_value=0
  with patch.object(app.subprocess,'Popen',return_value=proc):app.download_chat_replay('https://example.com',folder,1)
  proc.wait.assert_called_once();proc.kill.assert_not_called()
  proc=Mock();proc.poll.return_value=None
  with patch.object(app.subprocess,'Popen',return_value=proc),patch.object(app.time,'monotonic',side_effect=[0,121]):
   with self.assertRaises(TimeoutError):app.download_chat_replay('https://example.com',folder,1)
  proc.kill.assert_called_once();proc.wait.assert_called_once()
