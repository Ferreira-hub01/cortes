"""Synthetic adapter data only. Never uploads or contacts a social platform."""
import unittest,time, json
from unittest.mock import patch
import app
from test_v060 import NewRelease as _Fixture
class Growth(unittest.TestCase):
 setUp=_Fixture.setUp
 tearDown=_Fixture.tearDown
 def seed(self):
  app.growth_init()
  app.add('https://www.youtube.com/watch?v=abcdef12345','Minecraft')
  with app.db() as c:
   c.execute("UPDATE jobs SET duration=600,status='revisao'")
   noon=(int(time.time())//86400-3)*86400+15*3600
   for i in range(1,7):
    t=noon+(0 if i<4 else 7200)
    c.execute("INSERT INTO clips(job,file,title,start,end,status) VALUES(1,?,'Minecraft na montanha',0,40,'aprovado')",(str(i),))
    c.execute("""INSERT INTO publications(clip_id,account_id,network,status,caption,scheduled,remote_id,created,published,options,gap,attempts,next_try)
    VALUES(?,'A','youtube','publicado','T',?,?,?,?,'{}',30,1,0)""",(i,t,str(i),t,t))
 def test_requests(self):
  for s in ('Parte 2','Cadê a continuação?','Posta o resto','Quero ver o final','O que aconteceu depois?','Continuua!!!','parte 3','pt2','kd a continuaçao'):
   self.assertTrue(app.growth_request(s),s)
  for s in ('Não posta a parte 2','continua ruim','https://spam/pt2','segue o link parte 2','Parte 1','É uma parte legal'):
   self.assertFalse(app.growth_request(s),s)
 def test_sampling(self):
  self.seed()
  with app.db() as c:posts=c.execute('SELECT * FROM publications').fetchall()
  for dt in (84600,86400):
   for p in posts:
    with app.db() as c:c.execute("INSERT OR IGNORE INTO growth_poll VALUES(?,0,'','salt')",(p['id'],))
    app._growth_record(p,dict(views=10*p['id']+(dt-84600)//180,comment_list=[dict(author='tester',text='continua'),dict(author='tester',text='parte 2'),dict(author='bot',text='https://spam/pt2')]),p['published']+dt)
  s=app.growth_state()
  self.assertEqual(app.best_hours('A'),[14,12])
  self.assertEqual(app.best_hours('B'),[])
  top=max(s['rows'],key=lambda x:x['views'])
  self.assertEqual((top['score'],top['requests'],top['vph'],top['category']),(100,1,20,'Minecraft'))
  self.assertIsNone(top['likes'])
  self.assertNotIn('tester',json.dumps(s))
  with app.db() as c:self.assertNotIn('tester',''.join(c.iterdump()))
 def test_sync_backoff(self):
  self.seed()
  with patch.object(app,'automation_config',return_value={'mode':'semi'}),patch.object(app,'social_metrics',side_effect=RuntimeError('secret')) as calls:
   app.growth_tick();app.growth_tick()
   self.assertEqual(calls.call_count,6)
   state=app.growth_state()
   self.assertTrue(state['rows'][0]['error'])
   self.assertNotIn('secret',str(state))
 def test_continuation(self):
  self.seed()
  app.growth_action(dict(cmd='settings',auto=True,parts=1,score=90,requests=1))
  with patch.object(app,'automation_config',return_value={'mode':'auto'}),patch.object(app,'auto_room',return_value=1),patch.object(app,'social_metrics',return_value={'comment_list':[dict(author='A',text='continua')]}),patch.object(app,'radar_permitted',return_value=True):
   app.growth_tick()
   folder=app.DATA/'1'
   self.assertFalse((folder/'request.json').exists())
   folder.mkdir(exist_ok=True)
   app.atomic_json(folder/'transcricao.json',[dict(start=41,end=46,text='Olha a montanha')])
   app._growth_auto()
   req=json.loads((folder/'request.json').read_text())
   self.assertEqual((req['start'],req['count'],req['part']),(40,1,2))
 def test_platform_transition_and_hidden_metrics(self):
  self.seed()
  with app.db() as c:
   c.execute("UPDATE publications SET status='nativo',published=NULL")
  with patch.object(app,'social_metrics',return_value={'status':'processando'}):
   app.growth_tick(True)
   self.assertEqual(app.growth_state()['rows'],[])
  with patch.object(app,'social_metrics',return_value={'status':'publicado','published_at':int(time.time())-60,'views':0}):
   app.growth_tick(True)
   row=app.growth_state()['rows'][0]
   self.assertEqual(row['views'],0)
   self.assertIsNone(row['requests'])
   self.assertIsNone(row['score'])
   self.assertIsNone(row['vph'])
 def test_manual_and_limits(self):
  self.seed()
  with patch.object(app,'automation_config',return_value={'mode':'manual'}),patch.object(app,'social_metrics') as calls:
   app.growth_tick()
   calls.assert_not_called()
  with self.assertRaises(ValueError):app.growth_action(dict(cmd='settings',auto=True,parts=11,requests=5,score=95))
del _Fixture
