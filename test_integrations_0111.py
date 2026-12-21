"""Tests for local credential setup, TikTok Desktop OAuth and independent YouTube live sampling."""
import hashlib,json,time,os,urllib.parse,unittest
from unittest.mock import patch, Mock
import app
import test_v060 as fixtures

class Integrations(unittest.TestCase):
 def setUp(self):
  fixtures.NewRelease.setUp(self)
  self.addCleanup(fixtures.NewRelease.tearDown,self)
  for p in (patch.object(app,'OAUTH',{}),patch.dict(os.environ,{},clear=True)):
   p.start();self.addCleanup(p.stop)
 def response(self,body,status=200):
  r=Mock(status_code=status);r.json.return_value=body;return r
 def test_tiktok_pkce_and_rotating_refresh(self):
  url=app.tiktok_auth_start(dict(client_key='clientkey',client_secret='veryprivate',metrics=True))['url']
  q=urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
  pending=app.OAUTH['tiktok_pending']
  self.assertEqual(q['code_challenge'][0],hashlib.sha256(pending['verifier'].encode()).hexdigest())
  self.assertEqual(q['redirect_uri'],[app.TIKTOK_REDIRECT])
  self.assertNotIn('veryprivate',url)
  with self.assertRaises(ValueError):app.tiktok_auth_finish(dict(state=['forged'],code=['code']))
  with patch('requests.request') as req:
   req.side_effect=[self.response(dict(access_token='access-secret',refresh_token='refresh-secret',expires_in=60,scope='user.info.basic,video.upload',open_id='account')),self.response(dict(data=dict(user=dict(open_id='account',display_name='Teste')))),self.response(dict(access_token='rotated-access',refresh_token='rotated-refresh',expires_in=3600,scope='user.info.basic,video.upload',open_id='account'))]
   aid=app.tiktok_auth_finish(dict(state=q['state'],code=['code']))
   self.assertEqual(req.call_args_list[0].kwargs['data']['code_verifier'],pending['verifier'])
   self.assertEqual(app._credential(aid)[1],'rotated-access')
   self.assertEqual(app._profiles()[aid]['refresh'],'rotated-refresh')
   self.assertNotIn('secret',json.dumps(app.social_accounts()))
   self.assertNotIn('rotated',json.dumps(app.pro_state()))
   with self.assertRaises(ValueError):app.tiktok_auth_finish(dict(state=q['state'],code=['code']))
 def test_tiktok_rejects_missing_scope_and_canceled_callback(self):
  app.tiktok_auth_start(dict(client_key='key',client_secret='secret'))
  with patch('requests.request') as req:
   with self.assertRaises(ValueError):app.tiktok_auth_finish(dict(state=[app.OAUTH['tiktok_pending']['state']],error=['access_denied']))
   self.assertFalse(req.called)
  app._connect('tiktok','test','Teste','read',access='token',expires=time.time()+3600,scopes=['user.info.basic'])
  row=app.social_accounts()[0];self.assertFalse(row['can_upload'])
  with self.assertRaises(ValueError):app._dist_account({row['id']:row},row['id'])
 def test_manual_tokens_not_exposed_and_removable(self):
  with patch('requests.request',return_value=self.response(dict(user_id='123',username='perfil'))):
   app.social_action(dict(cmd='add_token',network='instagram',token='local-token'))
  row=app.social_accounts()[0]
  self.assertEqual(row['name'],'perfil')
  self.assertEqual(app._credential(row['id'])[1],'local-token')
  self.assertNotIn('local-token',json.dumps(app.pro_state()))
  app.social_action(dict(cmd='disconnect',id=row['id']))
  self.assertFalse(app.social_accounts())
  self.assertFalse(app._secret('CORTES_IG_TOKEN'))
 def test_radar_credentials_and_live_sampling(self):
  app.radar_action(dict(cmd='credentials',provider='YouTube',CORTES_YOUTUBE_API_KEY='private-key'))
  self.assertTrue(app.radar_state()['credentials']['CORTES_YOUTUBE_API_KEY'])
  self.assertNotIn('private-key',json.dumps(app.radar_state()))
  ch='UC'+'a'*22
  video=dict(id='abcDEF12345',snippet=dict(channelId=ch,channelTitle='Canal',title='Live',defaultAudioLanguage='pt'),liveStreamingDetails=dict(concurrentViewers='123'))
  with patch.object(app,'_radar_get',side_effect=[dict(items=[dict(id=dict(videoId=video['id']))]),dict(items=[video])]) as req:
   result=list(app._radar_samples('YouTube ao vivo'))
  self.assertEqual(req.call_args_list[0].args[1]['eventType'],'live')
  self.assertEqual(result[0]['kind'],'Streamers')
  self.assertEqual(result[0]['value'],123)
  self.assertEqual(result[0]['platform'],'YouTube')
  self.assertEqual(result[0]['country'],'')
 def test_partial_failure_retains_other_source(self):
  app.radar_action(dict(cmd='credentials',provider='YouTube',CORTES_YOUTUBE_API_KEY='key'))
  row=dict(kind='Vídeos',name='Vídeo',platform='YouTube',url='https://www.youtube.com/watch?v=abcDEF12345',value=123,metric='visualizações',reason='amostra',category='',country='BR',language='',image='')
  def samples(provider):
   if provider=='YouTube ao vivo':raise ValueError('HTTP 403')
   return [row] if provider=='YouTube' else []
  with patch.object(app,'_radar_samples',side_effect=samples):app._radar_scan(True)
  radar=app.radar_state()
  self.assertTrue(any(x['kind']=='Vídeos' for x in radar['items']))
  statuses={x['name']:x['status'] for x in radar['sources']}
  self.assertIn('403',statuses['YouTube ao vivo'])
  self.assertIn('1 itens',statuses['YouTube'])
 def test_database_closes_transaction(self):
  with app.db() as conn:conn.execute('SELECT 1')
  with self.assertRaises(app.sqlite3.ProgrammingError):conn.execute('SELECT 1')
