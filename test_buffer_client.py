"""Offline unit tests for official Buffer integration. No real API calls."""
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import requests

import buffer_client as bc


def response(body=None, status=200, **headers):
    r = Mock(status_code=status, headers=headers)
    r.json.return_value = body
    return r


def gql(**data):
    return response({'data': data})


def channel(**changes):
    return dict(id='ch1', service='tiktok', name='teste', organizationId='org1',
                isLocked=False, isDisconnected=False, isQueuePaused=False, allowedActions=['scheduleUpdates'], **changes)


def created(**changes):
    base = dict(id='post1', channelId='ch1', status='draft', dueAt=None, schedulingType='automatic')
    base.update(changes)
    return gql(createPost={'__typename': 'PostActionSuccess', 'post': base})


def asset(size=6):
    return {'id': 'asset1', 'status': 'ready', 'type': 'video', 'size': size}


class BufferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'vídeo.mp4'
        self.path.write_bytes(b'abcdef')
        self.session = Mock(spec=requests.Session)
        self.req = self.session.request
        self.client = bc.BufferClient('FAKE_KEY_ONLY', self.session)

    def test_organizations_and_tiktok_filter(self):
        self.req.side_effect = [gql(account={'organizations': [{'id': 'org1', 'name': 'Teste'}]}),
                                gql(channels=[channel(), {'id': 'ig', 'service': 'instagram'}])]
        self.assertEqual(self.client.list_organizations()[0]['id'], 'org1')
        self.assertEqual(len(self.client.list_channels('org1')), 1)
        self.assertEqual(self.req.call_args.kwargs['json']['variables'], {'input': {'organizationId': 'org1'}})
        self.assertFalse(self.req.call_args.kwargs['allow_redirects'])

    def test_small_upload(self):
        def check(method, url, **kwargs):
            self.assertEqual((method, url), ('POST', bc.UPLOAD_URL))
            self.assertEqual(kwargs['headers']['Upload-Length'], '6')
            self.assertEqual(kwargs['headers']['Upload-Metadata'], 'filename dsOtZGVvLm1wNA==,organizationId b3JnMQ==')
            self.assertEqual(kwargs['headers']['Tus-Resumable'], '1.0.0')
            self.assertEqual(kwargs['data'].read(), b'abcdef')
            return response(asset(), 201)
        self.req.side_effect = check
        self.assertEqual(self.client.upload_video(self.path, 'org1')['id'], 'asset1')
        self.assertEqual(self.req.call_count, 1)

    def test_large_chunks(self):
        self.req.side_effect = [response(None, 201, Location='/uploads/u1'),
                                response(None, 204, **{'Upload-Offset': '3'}), response(asset(), 200)]
        with patch.object(bc, 'SINGLE_UPLOAD_LIMIT', 4), patch.object(bc, 'CHUNK_SIZE', 3):
            self.assertEqual(self.client.upload_video(self.path, 'org1')['id'], 'asset1')
        calls = self.req.call_args_list
        self.assertEqual([x.args[0] for x in calls], ['POST', 'PATCH', 'PATCH'])
        self.assertEqual([x.kwargs['data'] for x in calls], [b'', b'abc', b'def'])
        self.assertEqual(calls[1].kwargs['headers']['Upload-Offset'], '0')
        self.assertEqual(calls[2].kwargs['headers']['Upload-Offset'], '3')

    def test_large_resume_after_partial_accept(self):
        self.req.side_effect = [response(None, 201, Location='/uploads/u1'), requests.Timeout(),
                                response(None, 200, **{'Upload-Offset': '2'}),
                                response(None, 204, **{'Upload-Offset': '5'}), response(asset(), 200)]
        with patch.object(bc, 'SINGLE_UPLOAD_LIMIT', 4), patch.object(bc, 'CHUNK_SIZE', 3):
            self.assertEqual(self.client.upload_video(self.path, 'org1')['id'], 'asset1')
        calls = self.req.call_args_list
        self.assertEqual([x.args[0] for x in calls], ['POST','PATCH','HEAD','PATCH','PATCH'])
        self.assertEqual(calls[3].kwargs['data'], b'cde')
        self.assertEqual(calls[4].kwargs['data'], b'f')

    def test_final_lost_response_never_reuploads(self):
        self.req.side_effect = [response(None, 201, Location='/uploads/u1'), response(None, 204, **{'Upload-Offset': '3'}),
                                requests.Timeout(), response(None, 200, **{'Upload-Offset': '6'})]
        with patch.object(bc, 'SINGLE_UPLOAD_LIMIT', 4), patch.object(bc, 'CHUNK_SIZE', 3):
            with self.assertRaises(bc.BufferAmbiguousError):
                self.client.upload_video(self.path, 'org1')
        self.assertEqual(self.req.call_count, 4)

    def test_untrusted_upload_location_rejected(self):
        self.req.return_value = response(None, 201, Location='https://uploads.buffer.com.evil.invalid/uploads/u1')
        with patch.object(bc, 'SINGLE_UPLOAD_LIMIT', 4):
            with self.assertRaises(bc.BufferAmbiguousError):
                self.client.upload_video(self.path, 'org1')
        self.assertEqual(self.req.call_count, 1)

    def test_small_upload_lost_response(self):
        self.req.side_effect = requests.Timeout('FAKE_KEY_ONLY secret')
        with self.assertRaises(bc.BufferAmbiguousError) as err:
            self.client.upload_video(self.path, 'org1')
        self.assertNotIn('FAKE_KEY_ONLY', str(err.exception))
        self.assertEqual(self.req.call_count, 1)

    def test_missing_ready_confirmation(self):
        self.req.return_value = response({'id':'asset1','status':'processing','type':'video'}, 201)
        with self.assertRaises(bc.BufferAmbiguousError) as err:
            self.client.upload_video(self.path, 'org1')
        self.assertEqual(err.exception.remote_id,'asset1')

    def test_upload_rate_limit(self):
        self.req.return_value = response({}, 429, **{'Retry-After':'8'})
        with self.assertRaises(bc.BufferError) as err:
            self.client.upload_video(self.path, 'org1')
        self.assertFalse(err.exception.ambiguous)
        self.assertEqual(err.exception.retry_after, 8)

    def test_bad_file_rejected(self):
        bad = self.path.with_suffix('.exe'); bad.write_bytes(b'x')
        with self.assertRaises(bc.BufferError):
            self.client.upload_video(bad, 'org1')
        self.req.assert_not_called()

    def test_create_default_is_draft(self):
        self.req.side_effect = [gql(channel=channel()), created()]
        self.assertEqual(self.client.create_post('ch1','asset1','Legenda')['id'], 'post1')
        data = self.req.call_args.kwargs['json']['variables']['input']
        self.assertIs(data['saveToDraft'], True)
        self.assertEqual(data['mode'], 'addToQueue')
        self.assertEqual(data['assets'], [{'video': {'id': 'asset1'}}])
        self.assertNotIn('dueAt', data)

    def test_create_scheduled_utc_and_metadata(self):
        due_at = datetime.now(timezone(timedelta(hours=-3))) + timedelta(hours=1)
        utc = due_at.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
        self.req.side_effect = [gql(channel=channel()), created(status='scheduled',dueAt=utc)]
        self.assertEqual(self.client.create_post('ch1','asset1','Legenda',draft=False,due_at=due_at,
                                                 organization_id='org1',is_ai_generated=True,
                                                 is_brand_organic=True)['status'],'scheduled')
        data = self.req.call_args.kwargs['json']['variables']['input']
        self.assertEqual(data['dueAt'], utc)
        self.assertEqual(data['mode'], 'customScheduled')
        self.assertFalse(data['saveToDraft'])
        self.assertEqual(data['metadata'], {'tiktok': {'isAiGenerated': True, 'isBrandOrganic':True}})

    def test_schedule_requires_future_with_timezone(self):
        for value in [None, '2020-01-01T00:00:00Z', datetime(2090,1,1), 'not a date']:
            with self.subTest(value=value), self.assertRaises(bc.BufferError):
                self.client.create_post('ch1','asset1',draft=False,due_at=value)
        self.req.assert_not_called()

    def test_locked_wrong_or_disconnected_channel(self):
        for change in ({'isLocked':True},{'service':'instagram'},{'isDisconnected':True},{'organizationId':'other'}):
            self.req.reset_mock()
            self.req.return_value = gql(channel={**channel(), **change})
            with self.assertRaises(bc.BufferError):
                self.client.create_post('ch1','asset1',organization_id='org1')
            self.assertEqual(self.req.call_count,1)

    def test_ambiguous_create_no_retry(self):
        for outcome in (requests.Timeout(), response({},500), response(None,200), gql(createPost={'__typename':'UnexpectedError'}),
                        gql(createPost={'__typename':'PostActionSuccess','post':{}})):
            self.req.reset_mock(); self.req.side_effect = [gql(channel=channel()), outcome]
            with self.subTest(outcome=outcome), self.assertRaises(bc.BufferAmbiguousError):
                self.client.create_post('ch1','asset1')
            self.assertEqual(self.req.call_count, 2)

    def test_graphql_partial_error_remote_id_retained(self):
        self.req.side_effect = [gql(channel=channel()), response({'data':{'createPost':{'post':{'id':'maybe'}}},'errors':[{'message':'oops'}]})]
        with self.assertRaises(bc.BufferAmbiguousError) as err:
            self.client.create_post('ch1','asset1')
        self.assertEqual(err.exception.remote_id,'maybe')

    def test_explicit_invalid_input_redaction(self):
        self.req.side_effect = [gql(channel=channel()), gql(createPost={'__typename':'InvalidInputError','message':'FAKE_KEY_ONLY invalid caption'})]
        with self.assertRaises(bc.BufferError) as err:
            self.client.create_post('ch1','asset1')
        self.assertFalse(err.exception.ambiguous)
        self.assertNotIn('FAKE_KEY_ONLY',str(err.exception))
        self.assertIn('invalid caption',str(err.exception))

    def test_draft_returned_scheduled_is_not_success(self):
        self.req.side_effect = [gql(channel=channel()), created(status='scheduled')]
        with self.assertRaises(bc.BufferAmbiguousError) as err:
            self.client.create_post('ch1','asset1')
        self.assertEqual(err.exception.remote_id,'post1')

    def test_status_read_only(self):
        self.req.return_value = gql(post={'id':'post1','status':'error','error':{'message':'FAKE_KEY_ONLY fail'}})
        result=self.client.get_post('post1')
        self.assertEqual(result['status'],'error')
        self.assertNotIn('FAKE_KEY_ONLY', str(result))


if __name__ == '__main__':
    unittest.main()
