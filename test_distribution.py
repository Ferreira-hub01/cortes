"""Calendar tests use temporary storage, synthetic media and mocked social adapters."""
import datetime as dt
from unittest.mock import patch
import unittest, time
import app
import test_v060 as fixtures

class Calendar(unittest.TestCase):
 tearDown=fixtures.NewRelease.tearDown
 def setUp(self):
  fixtures.NewRelease.setUp(self)
  fixtures.NewRelease.source(self)
  app.distribution_init()
  self.accounts=[dict(id=k,name=k,status='conectada',network=k) for k in ['youtube','instagram','tiktok','facebook']]
  self.enterContext(patch.object(app,'social_accounts',return_value=self.accounts))
  self.enterContext(patch.object(app,'best_hours',return_value=[]))
  self.enterContext(patch.object(app,'_dist_research'))
  self.send=self.enterContext(patch.object(app,'social_publish',return_value=dict(status='nativo',remote_id='mock')))
  with app.db() as c:
   for cid in range(1,31):
    (app.ROOT/'saida'/f'{cid}.mp4').write_bytes(b'x')
    c.execute("INSERT INTO clips(job,file,title,start,end,status) VALUES(1,?,'A jogada mais incrível!',1,32,'aprovado')",(f'{cid}.mp4',))
  self.tomorrow=(dt.datetime.now(app._BRT).date()+dt.timedelta(days=1)).isoformat()
 def plan(self,**args):
  return app.distribution_action(dict(op='plan',clips=[1],start=self.tomorrow,accounts=['youtube'])|args)['items']
 def save(self,items):
  return app.distribution_action(dict(op='schedule',confirmed=True,items=items))
 def state(self):
  return app.distribution_state()['publications']
 def test_30_and_split(self):
  ids=list(range(1,31))
  plan=self.plan(clips=ids,accounts=['youtube','facebook'])
  self.assertEqual(len(plan),60)
  self.assertEqual(len(self.plan(clips=ids,accounts=['youtube','facebook'],split=True)),30)
  self.assertFalse((app.ROOT/'saida'/'postagem-youtube.txt').exists())
  self.save(plan)
  self.assertEqual(len(self.state()),60)
  self.assertRaises(ValueError,self.save,plan)
  self.assertEqual(len(self.state()),60)
 def test_edit_and_cancel(self):
  self.save(self.plan(mode='custom',hours='12:42'))
  x=self.state()[0]
  self.assertEqual(dt.datetime.fromtimestamp(x['scheduled'],app._BRT).strftime('%H:%M'),'12:42')
  app.distribution_action(dict(op='edit',id=x['id'],caption='Nova edição',confirmed=True))
  self.assertEqual(self.state()[0]['caption'],'Nova edição')
  app.distribution_action(dict(op='cancel',id=x['id']))
  self.save(self.plan())
  app.distribution_tick();app.distribution_tick()
  self.send.assert_called_once()
  self.assertEqual(self.state()[0]['status'],'nativo')
  self.assertRaises(ValueError,app.distribution_action,dict(op='cancel',id=self.state()[0]['id']))
 def test_batch_rollback_and_gate(self):
  x=self.plan(clips=[1,2])
  self.assertRaises(ValueError,app.distribution_action,dict(op='schedule',items=x))
  with app.db() as c:c.execute("UPDATE clips SET status='rejeitado' WHERE id=2")
  self.assertRaises(ValueError,self.save,x)
  self.assertEqual(self.state(),[])
  self.save(x[:1])
  with app.db() as c:c.execute("UPDATE clips SET status='rejeitado'")
  app.distribution_tick();self.send.assert_not_called()
  self.assertEqual(self.state()[0]['status'],'cancelado')
 def test_desired_times_and_limits(self):
  self.assertRaises(ValueError,self.plan,mode='custom',hours='13:00,13:30',clips=[1,2],gap=60,days=1)
  self.assertRaises(ValueError,self.plan,mode='intensive',clips=[1,2,3,4,5,6],accounts=['tiktok'],days=1,daily=20)
  self.assertRaises(ValueError,self.save,self.plan(accounts=['instagram']))
  self.save(self.plan(accounts=['tiktok'],mode='now'))
  self.send.return_value=dict(status='enviado',remote_id='fake')
  app.distribution_tick()
  self.assertEqual(self.state()[0]['status'],'enviado')
 def test_ambiguous_and_crash(self):
  self.save(self.plan(clips=[1,2]))
  self.send.side_effect=TimeoutError('token-secret')
  app.distribution_tick()
  with app.db() as c:c.execute("UPDATE publications SET status='enviando' WHERE id=2")
  app.distribution_init();app.distribution_tick()
  self.assertTrue(all(x['status']=='conferir' and 'token' not in x['error'] for x in self.state()))
  self.send.assert_called_once()
 def test_transient(self):
  self.save(self.plan())
  self.send.side_effect=app.SocialRetry('falha')
  for _ in range(3):
   with app.db() as c:c.execute("UPDATE publications SET next_try=0")
   app.distribution_tick()
  self.assertEqual(self.state()[0]['status'],'falhou')
  self.assertEqual(self.send.call_count,3)
 def test_expired(self):
  self.save(self.plan())
  with app.db() as c:c.execute("UPDATE publications SET scheduled=?",(int(time.time())-999,))
  app.distribution_tick();self.send.assert_not_called()
  self.assertEqual(self.state()[0]['status'],'falhou')
 def test_account_expiry(self):
  self.save(self.plan());self.accounts[0]['status']='renovar'
  app.distribution_tick()
  self.send.assert_not_called()
  self.assertEqual(self.state()[0]['status'],'falhou')
 def test_gap_after_outage(self):
  self.save(self.plan(clips=[1,2],accounts=['facebook'],gap=15))
  now=int(time.time())
  with app.db() as c:
   c.execute("UPDATE publications SET status='publicado',sent_at=?,scheduled=? WHERE id=1",(now,now-1020))
   c.execute("UPDATE publications SET scheduled=? WHERE id=2",(now-120,))
  app.distribution_tick()
  self.send.assert_not_called()
  self.assertIn('intervalo',self.state()[0]['error'])
 def test_file_changed_requires_review(self):
  self.save(self.plan())
  (app.ROOT/'saida'/'1.mp4').write_bytes(b'replaced')
  app.distribution_tick()
  self.send.assert_not_called()
  self.assertEqual(self.state()[0]['status'],'falhou')
