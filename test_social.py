"""No live credentials or social requests. Verify request shapes with offline fixtures."""
import unittest,time,tempfile,os
from pathlib import Path
from unittest.mock import patch,Mock
import app

class Social(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
  self.path=Path(tmp.name)/'clip.mp4';self.path.write_bytes(b'video')
  for p in [patch.object(app,'DATA',Path(tmp.name)),patch.object(app,'OAUTH',{}),patch.object(app,'clip_path',return_value=({'title':'Clip','status':'aprovado'},self.path)),patch.dict(os.environ,{},clear=True)]:
   p.start();self.addCleanup(p.stop)
  self.google=app._connect('youtube','channel','Nome','upload',access='placeholder-secret',expires=time.time()+3600)
 def response(self,body,status=200,**headers):
  r=Mock(status_code=status,headers=headers);r.json.return_value=body;return r
 def test_oauth(self):
  with patch.object(app,'google_client',return_value={'client_id':'example'}),patch('requests.request') as req:
   app.auth_start();state=app.OAUTH['pending'][0]
   req.side_effect=[self.response(dict(access_token='placeholder-secret',expires_in=60,refresh_token='hiddenrefresh')),self.response(dict(items=[dict(id='channel',snippet=dict(title='Cortes'))])),self.response(dict(access_token='newtoken',expires_in=3600))]
   args=dict(code=['auth-code'],state=[state]);app.auth_finish(args)
   with self.assertRaises(ValueError):app.auth_finish(args)
   self.assertEqual(app._credential(self.google)[1],'newtoken')
   self.assertNotIn('hiddenrefresh',str(app.social_accounts()))
   self.assertNotIn('newtoken',str(app.social_accounts()))
   app.social_logout();self.assertEqual(app.social_accounts(),[])
 def test_native(self):
  when=int(time.time())+3600
  with patch('requests.request') as req:
   req.side_effect=[self.response({},Location='https://www.googleapis.com/upload/'),self.response(dict(id='v1',status={'publishAt':'2027-01-01T00:00:00Z'}))]
   result=app.social_publish(self.google,1,'descrição',when,dict(public=True))
   self.assertEqual(result['status'],'nativo')
   status=req.call_args_list[0].kwargs['json']['status']
   self.assertEqual(status['privacyStatus'],'private')
   self.assertEqual(status['publishAt'],time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(when)))
 def test_tiktok(self):
  os.environ['CORTES_TIKTOK_TOKEN']='private-token'
  with patch('requests.request') as req:
   req.side_effect=[self.response(dict(data={'user':dict(open_id='usr',display_name='User')})),self.response(dict(data=dict(upload_url='https://upload.us.tiktokapis.com/upload',publish_id='pub'))),self.response({}),self.response(dict(data=dict(status='PUBLISH_COMPLETE',publicaly_available_post_id=[123]))),self.response(dict(data={'videos':[dict(create_time=10,view_count=18)]}))]
   app.social_action(dict(cmd='sync'))
   key=app.social_accounts()[1]['id']
   self.assertNotIn('private-token',str(app.social_accounts()))
   self.assertEqual(app.social_publish(key,1,'',0,{})['status'],'enviado')
   self.assertEqual(app.social_metrics(key,'pub')['views'],18)
   os.environ['CORTES_TIKTOK_TOKEN']='changed'
   with self.assertRaises(ValueError):app.social_publish(key,1,'',0,{})
 def test_guard(self):
  with patch('requests.request') as req:
   req.return_value=self.response({},Location='https://www.googleapis.com.bad.invalid')
   with self.assertRaises(ValueError):app.social_publish(self.google,1,'',0,{})
   self.assertEqual(req.call_count,1)
   req.return_value=self.response({},status=503)
   with self.assertRaises(app.SocialRetry):app.social_publish(self.google,1,'',0,{})
   req.side_effect=[self.response({},Location='https://www.googleapis.com/upload'),self.response({},status=503)]
   with self.assertRaises(ValueError) as error:app.social_publish(self.google,1,'',0,{})
   self.assertNotIsInstance(error.exception,app.SocialRetry)
 def test_meta(self):
  os.environ['CORTES_FB_TOKEN']='page-token'
  with patch('requests.request') as req:
   req.side_effect=[self.response(x) for x in [dict(id='1',category='test',name='Page'),dict(instagram_business_account=dict(id='2',username='insta')),dict(id='37'),dict(success=True),dict(status_code='FINISHED'),dict(id='52'),dict(video_id='15',upload_url='https://rupload.facebook.com/upload'),dict(success=True),dict(success=True)]]
   app.social_action(dict(cmd='sync'))
   self.assertEqual(app.social_publish('instagram:2',1,'',0,dict(public=True))['remote_id'],'52')
   self.assertEqual(app.social_publish('facebook:1',1,'',0,dict(public=True))['status'],'processando')
 def test_metrics(self):
  comment=dict(snippet={'topLevelComment':{'snippet':dict(authorChannelId={'value':'author'},textDisplay='Parte 2')}})
  video=dict(status=dict(privacyStatus='public',uploadStatus='processed'),statistics=dict(viewCount='120'),snippet=dict(channelId='channel',publishedAt='2025-01-02T00:01:00Z'))
  with patch('requests.request',side_effect=[self.response(dict(items=[video])),self.response(dict(items=[comment]))]):
   m=app.social_metrics(self.google,'v1')
   self.assertEqual(m['comment_list'][0]['author'],'author')
   self.assertEqual(m['views'],120);self.assertNotIn('likes',m)
