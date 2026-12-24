"""Integration tests, entirely synthetic. No credentials or external posts."""
import json
import http.client
import threading
import time
import unittest
from unittest.mock import patch, Mock
from pathlib import Path
import app
import test_v060

class CampaignIntegration(unittest.TestCase):
    def setUp(self):
        test_v060.NewRelease.setUp(self)
        self.addCleanup(test_v060.NewRelease.tearDown,self)
        self.enterContext(patch.object(app,'OAUTH',{}))
        self.enterContext(patch.dict(app.os.environ,{},clear=True))
        self.enterContext(patch.object(app,'probe',return_value={'streams':[{'codec_type':'video','width':720,'height':1280}],'format':{'duration':'15'}}))
        self.client=self.enterContext(patch.object(app,'BufferClient')).return_value
        self.client.list_organizations.return_value=[{'id':'org','name':'Equipe'}]
        self.client.list_channels.return_value=[{'id':'male','organizationId':'org','name':'homem','service':'tiktok','isDisconnected':False,'isLocked':False}]
        self.client.upload_video.return_value={'id':'asset','status':'ready'}
        self.client.create_post.return_value={'id':'post','status':'scheduled'}
        test_v060.NewRelease.source(self)
        (app.ROOT/'saida'/'one.mp4').write_bytes(b'test synthetic')
        with app.db() as c:
            c.execute("INSERT INTO clips(job,file,title,start,end,status) VALUES (1,'one.mp4','Teste',1,30,'aprovado')")
        self.enqueue={'cmd':'enqueue','profile_id':1,'clip_id':1,'channel_id':'male','scheduled_at':int(time.time())+3600,
                      'rights':'owned','rights_evidence':'Arquivo próprio; fixture','caption':'Teste','approved':True,
                      'is_ai_generated':True,'is_branded_content':False}
    def action(self,cmd,**kwargs):return app.campaign_action({'cmd':cmd,**kwargs})
    def connect(self):
        self.action('key',key='very-private-key')
        self.action('organization',organization_id='org')
        self.action('bind',profile_id=1,channel_id='male',confirmed=True)
        self.action('profile',profile_id=1,paused=False,daily_limit=4)
    def test_defaults_and_no_secret(self):
        d=app.campaign_state()
        self.assertEqual([p['slug'] for p in d['profiles']],['masculino','feminino','achadinhos'])
        self.assertTrue(all(p['paused'] and p['followers'] is None for p in d['profiles']))
        self.assertFalse(d['settings']['enabled'])
        self.connect()
        self.action('followers',profile_id=1,followers=40)
        d=app.campaign_state()
        self.assertEqual(d['profiles'][0]['followers'],40)
        self.assertNotIn('very-private-key',json.dumps(d))
        self.assertEqual(d['profiles'][0]['daily_limit'],4)
    def test_schedule_and_status(self):
        self.connect()
        app.campaign_action(self.enqueue)
        app.campaign_tick();self.client.create_post.assert_not_called()
        self.action('enabled',enabled=True,confirmed=True)
        app.campaign_tick();app.campaign_tick()
        self.client.create_post.assert_called_once()
        args,kw=self.client.create_post.call_args
        self.assertEqual(args[:2],('male','asset'));self.assertFalse(kw['draft'])
        self.assertTrue(kw['is_ai_generated']);self.assertEqual(kw['organization_id'],'org')
        d=app.campaign_state();row=d['queue'][0]
        self.assertEqual(row['status'],'scheduled');self.assertEqual(row['remote_id'],'post')
        for field in ('reservation_token','video_path','rights_evidence','source_id'):
            self.assertNotIn(field,row)
        self.client.get_post.return_value={'id':'post','channelId':'male','status':'sent'}
        self.action('status',id=row['id'])
        self.assertEqual(app.campaign_state()['queue'][0]['remote_status'],'sent')
    def test_inconclusive_no_retry(self):
        self.connect();self.action('enabled',enabled=True,confirmed=True)
        app.campaign_action(self.enqueue)
        self.client.create_post.side_effect=app.BufferAmbiguousError('timeout',remote_id='maybe')
        app.campaign_tick();app.campaign_tick()
        self.client.create_post.assert_called_once()
        self.assertEqual(app.campaign_state()['queue'][0]['status'],'needs_review')
        with self.assertRaises(ValueError):app.campaign_action(self.enqueue)
    def test_account_and_approval_checks(self):
        self.connect()
        with self.assertRaises(ValueError):app.campaign_action(self.enqueue|{'channel_id':'other'})
        with self.assertRaises(ValueError):app.campaign_action(self.enqueue|{'approved':False})
        with self.assertRaises(ValueError):app.campaign_action(self.enqueue|{'rights_evidence':''})
        app.campaign_action(self.enqueue)
        self.action('enabled',enabled=True,confirmed=True)
        with app.db() as c:c.execute("UPDATE clips SET status='rejeitado'")
        app.campaign_tick();self.client.create_post.assert_not_called()
        self.assertEqual(app.campaign_state()['queue'][0]['status'],'failed')
    def test_authenticated_http_state(self):
        with app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler) as server:
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            try:
                for auth,expected in [(False,403),(True,200)]:
                    c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                    headers={'Host':'127.0.0.1:8765'}
                    if auth:headers['X-Token']=app.TOKEN
                    c.request('GET','/api/campaign',headers=headers);r=c.getresponse()
                    self.assertEqual(r.status,expected);data=json.loads(r.read())
                    if auth:self.assertEqual(len(data['profiles']),3)
                    c.close()
            finally:server.shutdown();t.join(5)
    def test_read_only_three_destinations(self):
        channels=[dict(id=slug,organizationId='org',name=slug,displayName=slug,service='tiktok',
                       isDisconnected=False,isLocked=False,isQueuePaused=False,allowedActions=['scheduleUpdates'])
                  for slug in ('male','female','general')]
        self.client.list_channels.return_value=channels
        with patch.object(app,'HOMOLOGATION',True):
            self.action('key',key='private')
            self.action('organization',organization_id='org')
            mappings=[{'profile_id':i,'channel_id':slug,'name':'Profile '+str(i),'followers':100*i}
                      for i,slug in enumerate(('male','female','general'),1)]
            with self.assertRaises(ValueError):
                self.action('bind_all',mappings=mappings[:2]+[dict(mappings[2],channel_id='male')],confirmed=True)
            with self.assertRaises(ValueError):
                self.action('bind_all',mappings=mappings[:2]+[dict(mappings[2],followers=-1)],confirmed=True)
            self.assertTrue(all(not x['buffer_channel_id'] for x in app.campaign_state()['profiles']))
            r=self.action('bind_all',mappings=mappings,confirmed=True)
            self.assertTrue(r['all_ready'])
            self.assertTrue(self.action('check_connections')['all_ready'])
            profiles=app.campaign_state()['profiles']
            self.assertEqual([x['followers'] for x in profiles],[100,200,300])
            self.assertTrue(all(x['paused'] for x in profiles))
            channels[1]['allowedActions']=[]
            self.assertFalse(self.action('check_connections')['all_ready'])
            with self.assertRaises(ValueError):self.action('enabled',enabled=True,confirmed=True)
            with self.assertRaises(ValueError):app.campaign_action(self.enqueue)
            app.campaign_tick()
            self.client.upload_video.assert_not_called()
            self.client.create_post.assert_not_called()
    def test_private_draft_only_once(self):
        self.client.list_channels.return_value=[dict(id=slug,organizationId='org',name=slug,service='tiktok',isDisconnected=False,isLocked=False,isQueuePaused=False,allowedActions=['scheduleUpdates']) for slug in ('male','female','general')]
        self.client.create_post.return_value={'id':'draft1','channelId':'general','status':'draft'}
        self.client.get_post.return_value={'id':'draft1','channelId':'general','status':'draft'}
        with patch.object(app,'HOMOLOGATION',True),patch.object(app,'_draft_generate',side_effect=lambda path:path.write_bytes(b'synthetic')):
            self.action('key',key='private')
            self.action('organization',organization_id='org')
            self.action('bind_all',mappings=[{'profile_id':i,'channel_id':slug} for i,slug in enumerate(('male','female','general'),1)],confirmed=True)
            d=self.action('draft_prepare')
            fields={'confirmed':True,'channel_id':'general','sha256':d['sha256']}
            with self.assertRaises(ValueError):self.action('draft_send',**(fields|{'channel_id':'male'}))
            with self.assertRaises(ValueError):self.action('draft_send',**(fields|{'confirmed':False}))
            self.client.upload_video.assert_not_called()
            self.assertEqual(self.action('draft_send',**fields)['status'],'draft')
            self.assertTrue(self.client.create_post.call_args.kwargs['draft'])
            self.assertNotIn('due_at',self.client.create_post.call_args.kwargs)
            self.assertEqual(self.client.create_post.call_args.args[0],'general')
            with self.assertRaises(ValueError):self.action('draft_send',**fields)
            self.client.create_post.assert_called_once()
            self.assertFalse(app.campaign_state()['queue'])
    def test_private_draft_ambiguous_never_retried(self):
        self.client.list_channels.return_value=[dict(id=slug,organizationId='org',name=slug,service='tiktok',isDisconnected=False,isLocked=False) for slug in ('male','female','general')]
        self.client.create_post.side_effect=app.BufferAmbiguousError('timeout')
        with patch.object(app,'HOMOLOGATION',True),patch.object(app,'_draft_generate',side_effect=lambda path:path.write_bytes(b'synthetic')):
            self.action('key',key='private')
            self.action('organization',organization_id='org')
            self.action('bind_all',mappings=[{'profile_id':i,'channel_id':slug} for i,slug in enumerate(('male','female','general'),1)],confirmed=True)
            d=self.action('draft_prepare')
            fields={'confirmed':True,'channel_id':'general','sha256':d['sha256']}
            self.assertEqual(self.action('draft_send',**fields)['status'],'needs_review')
            with self.assertRaises(ValueError):self.action('draft_send',**fields)
            self.client.create_post.assert_called_once()
    def test_invalid_media_never_enqueued(self):
        self.connect()
        with patch.object(app,'probe',return_value={'streams':[],'format':{'duration':'3'}}):
            with self.assertRaisesRegex(ValueError,'FFprobe'):app.campaign_action(self.enqueue)
        self.assertFalse(app.campaign_state()['queue'])
        self.client.create_post.assert_not_called()
    def test_reject_legacy_distribution(self):
        self.connect()
        app.campaign_action(self.enqueue)
        with app.db() as c:self.assertTrue(app._campaign_reserved(c,1))
        self.action('cancel',id=1)
        with app.db() as c:self.assertFalse(app._campaign_reserved(c,1))

if __name__=='__main__':unittest.main()
