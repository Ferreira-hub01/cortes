import json,tempfile,unittest,types
from pathlib import Path
from unittest.mock import patch
import app
import test_v060 as fixtures

def event(t,author,mid,text='Mensagem'):
 return {'replayChatItemAction':{'videoOffsetTimeMsec':str(t*1000),'actions':[{'addChatItemAction':{'item':{'liveChatTextMessageRenderer':{'id':mid,'authorExternalChannelId':author,'message':{'runs':[{'text':text}]}}}}}]}}

class ChatAnalysis(unittest.TestCase):
 def parse(self,items,duration=900):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'chat.json';p.write_text('\n'.join(json.dumps(x) for x in items)+'\ninvalid-json',encoding='utf-8');return app.parse_chat_replay(p,duration)
 def test_spike_dedupe_and_single_author_spam(self):
  items=[event(i*15,'regular',f'b{i}') for i in range(60)]
  items.extend(event(300+i*.1,f'person{i}',f'p{i}',text='TEXTO_PRIVADO') for i in range(20))
  items.extend(event(600+i*.01,'spammer',f's{i}') for i in range(100));items.extend(items[-5:]);items.append(event(-10,'pre','neg'));items.append(event(950,'after','out'))
  report=self.parse(items);self.assertEqual(report['messages'],180);self.assertEqual(report['status'],'pronto');self.assertEqual(report['peaks'][0]['window_start'],300)
  self.assertFalse(any(p['window_start']==600 for p in report['peaks']));self.assertNotIn('TEXTO_PRIVADO',json.dumps(report));self.assertNotIn('person',json.dumps(report))
 def test_steady_audience_has_no_spikes(self):
  items=[event(i*15+k*.1,str(k),f'{i}-{k}') for i in range(60) for k in range(10)]
  self.assertEqual(self.parse(items)['status'],'sem_picos')
 def test_last_partial_window_stays_inside_video(self):
  r=self.parse([event(300+i*.01,str(i),str(i)) for i in range(10)],duration=301)
  self.assertLess(r['peaks'][0]['time'],301)
 def test_missing_timestamps_and_nonmessage_actions(self):
  self.assertEqual(self.parse([{}, {'replayChatItemAction':{'videoOffsetTimeMsec':'NaN','actions':[]}}, {'replayChatItemAction':{'videoOffsetTimeMsec':'100','actions':[{'addChatItemAction':{'item':{'liveChatMembershipItemRenderer':{'id':'join'}}}}]}}])['messages'],0)
 def test_context_before_spike_and_no_repeat(self):
  r={'peaks':[{'time':307.5,'messages':20},{'time':320,'messages':10},{'time':607.5,'messages':9}]}
  cuts=app.cuts_from_chat(r,[],2,900);self.assertEqual(len(cuts),2);self.assertEqual(cuts[0]['start'],282);self.assertTrue(cuts[0]['end']>307.5)
  new=app.cuts_from_chat(r,cuts,2,900);self.assertEqual(new,[])

class ChatIntegration(unittest.TestCase):
 setUp=fixtures.NewRelease.setUp
 tearDown=fixtures.NewRelease.tearDown
 source=fixtures.NewRelease.source
 # Reuse isolated project setup, but do not inherit the other release tests.
 def test_unavailable_is_cached_and_manual_retry_refreshes(self):
  self.source()
  with app.db() as c:c.execute("UPDATE jobs SET source='https://www.youtube.com/watch?v=test' WHERE id=1");j=c.execute('SELECT * FROM jobs').fetchone()
  f=app.DATA/'1';f.mkdir()
  with patch.object(app,'download_chat_replay',side_effect=RuntimeError('Histórico indisponível')) as fetch:
   r=app.chat_summary(j,f,900);self.assertEqual(r['status'],'indisponivel');app.chat_summary(j,f,900);self.assertEqual(fetch.call_count,1);app.chat_summary(j,f,900,True);self.assertEqual(fetch.call_count,2)
  with app.db() as c:self.assertIn('indisponivel',c.execute('SELECT chat_summary FROM jobs').fetchone()[0])
 def test_chat_selected_far_from_beginning_and_sequence_not_relocated(self):
  j=self.source();app.queue_request({'action':'generate','id':1,'count':1,'use_chat':True})
  report={'peaks':[{'time':6007.5,'messages':40,'participants':20,'ratio':4,'window_start':6000}]};calls=[]
  def window(src,folder,start,end,speed,j):
   calls.append((start,end));return [{'start':start,'end':end,'text':'Olha a reação!','words':[]}]
  def render(src,segs,cut,folder,credit,options,cb):
   folder.mkdir(parents=True);p=folder/'corte.mp4';p.write_bytes(b'video');cb(100);return p
  with patch.object(app,'probe',return_value={'format':{'duration':'7200'},'streams':[{'codec_type':'audio'}]}),patch.object(app,'chat_summary',return_value=report) as fetch,patch.object(app,'transcribe_window',window),patch.object(app,'render',render):
   app.process(j);self.assertEqual(calls,[(5972,6037)])
   with app.db() as c:clip=c.execute('SELECT * FROM clips').fetchone();self.assertEqual(json.loads(clip['chat_evidence'])['messages'],40)
   app.queue_request({'action':'continue','clip_id':clip['id'],'count':1});app.process(j);self.assertEqual(fetch.call_count,1);self.assertEqual(calls[-1][0],clip['end'])
 def test_youtube_downloader_flags_and_temp_filename(self):
  self.source();f=app.DATA/'test';f.mkdir();(f/'chat.live_chat.json').write_text('{}')
  proc=types.SimpleNamespace(returncode=0,poll=lambda:0,wait=lambda:0)
  with patch.object(app.subprocess,'Popen',return_value=proc) as pop:
   p=app.download_chat_replay('https://www.youtube.com/watch?v=test',f,1)
   args=pop.call_args.args[0];self.assertIn('--skip-download',args);self.assertIn('live_chat',args);self.assertEqual(p.name,'chat.live_chat.json')

if __name__=='__main__':unittest.main()
