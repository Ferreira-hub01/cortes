import unittest, os, time, json, xml.etree.ElementTree as ET
from unittest.mock import patch
import app
import test_v060 as fixtures

class Radar(unittest.TestCase):
 setUp=fixtures.NewRelease.setUp
 tearDown=fixtures.NewRelease.tearDown
 def test_rights_discovery_and_revoke(self):
  app.radar_init()
  channel=app.profile()['channel_id']
  url='https://www.youtube.com/watch?v=AbCd_12-123'
  with self.assertRaises(ValueError):app._radar_queue(url)
  data=ET.fromstring(f'<feed><entry><channelId>{channel}</channelId><videoId>AbCd_12-123</videoId><published>2020-01-01T11:12:33Z</published><title>Um título</title></entry><entry><channelId>Outro</channelId><videoId>AbCd_12-124</videoId></entry></feed>')
  app.radar_action(dict(cmd='allow',profile_id='default',confirmed=True))
  with patch.dict(os.environ,{},clear=True),patch.object(app,'_radar_get',return_value=data) as g:
   app._radar_scan(True);app._radar_scan(True)
   self.assertEqual(g.call_count,2)
  self.assertEqual([r['url'] for r in app.radar_state()['videos']],[url])
  with self.assertRaises(ValueError):app._radar_queue(url,True)
  self.assertTrue(app._radar_queue(url)['ok'])
  self.assertTrue(app.radar_permitted('default',url))
  with self.assertRaises(ValueError):app._radar_queue(url)
  app.radar_action(dict(cmd='allow',profile_id='default',confirmed=False))
  self.assertFalse(app.radar_permitted('default',url))
  self.assertFalse(app.radar_state()['videos'])
 def test_auto_once_after_cancel(self):
  app.radar_init()
  url='https://www.youtube.com/watch?v=AbCd_12-123'
  now=int(time.time())
  app.radar_action(dict(cmd='allow',profile_id='default',confirmed=True))
  with app.db() as c:
   c.execute('UPDATE radar_rights SET since=since-60')
   c.execute("INSERT INTO radar_recordings VALUES (?,?,?,'Live',NULL,?)",(url,app.profile()['channel_id'],now,now))
  with patch.object(app,'automation_config',return_value={'mode':'semi'}),patch.object(app,'auto_room',return_value=1),patch.object(app,'_radar_scan'):
   app.radar_tick();app.control(1,'cancel');app.radar_tick()
  with app.db() as c:self.assertEqual(c.execute('SELECT status FROM jobs').fetchone()[0],'aguardando')
 def test_samples_growth_and_limits(self):
  app.radar_init()
  data=ET.fromstring('<rss xmlns:ht="urn:test"><channel><item><title>Dois</title><ht:approx_traffic>2,000+</ht:approx_traffic></item></channel></rss>')
  now=int(time.time())
  with patch.dict(os.environ,{},clear=True),patch.object(app,'_radar_get',return_value=data):
   with patch.object(time,'time',return_value=now-1800):app._radar_scan(True)
   data.find('./channel/item/{*}approx_traffic').text='3,000+'
   app._radar_scan(True)
  items=app.radar_state()['items']
  self.assertTrue(any(p['kind']=='Oportunidades' and p['value']==50 for p in items))
  self.assertTrue(any(p['kind']=='Assuntos' and abs(p['change']-2000)<3 for p in items))
  self.assertNotIn('CORTES_YOUTUBE_API_KEY',json.dumps(items))
 def test_live_adapters(self):
  payload={'data':[dict(user_login='canal',channel=dict(slug='canal'),viewer_count=12,game_name='GTA',category=dict(name='GTA'),title='Exemplo')]}
  with patch.dict(os.environ,{key:'private' for keys in app._RADAR_ENV.values() for key in keys}),patch.object(app,'_radar_get',return_value=payload):
   for platform in ['Twitch','Kick']:
    items=list(app._radar_samples(platform))
    self.assertEqual([x['kind'] for x in items],['Streamers','Conteúdos','Jogos'])
    self.assertNotIn('private',json.dumps(items))
  self.assertEqual(app._radar_duration('PT1H2M3S'),3723)
