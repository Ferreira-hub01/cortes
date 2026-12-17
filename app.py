"""Cortes Studio — local workers. Python 3.11+. No social publishing adapter installed."""
import math, re, tempfile, collections, unicodedata
import hashlib, json, os, secrets, shutil, sqlite3, subprocess, sys, threading, time, webbrowser
import urllib.request, urllib.parse, xml.etree.ElementTree as ET
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ROOT=Path(__file__).resolve().parent
DATA=ROOT/'dados'; DATA.mkdir(exist_ok=True)
for name in ('entrada','saida'): (ROOT/name).mkdir(exist_ok=True)
TOKEN=secrets.token_urlsafe(32)
STOP=threading.Event(); WAKE=threading.Event(); MODEL=None; MODEL_NAME=None
PROGRESS={}; PROGRESS_LOCK=threading.RLock(); CONFIG_LOCK=threading.RLock(); UPDATE_REQUEST=threading.Event()
VERSION='0.10.0'
CFG=ROOT/'config.json'
DEFAULT={'channel_id':'UCnYjd7cPNluC7Hi9AZrBNMw','monitor':False,'paused':False,'poll_minutes':30,'max_sources_per_day':1,'clips_per_video':3,'model':'small','max_source_minutes':30,'source_credit':'LOUD Coringa · @LOUDCoringa','permission':'Autorização informada pelo usuário; condições não verificadas pelo aplicativo.'}
if not CFG.exists(): CFG.write_text(json.dumps(DEFAULT,ensure_ascii=False,indent=2),encoding='utf-8')
import zipfile, functools, base64
CONTROL={}
THUMB_LOCK=threading.Lock()
class Interrupted(Exception):pass
def checkpoint(j):
 if j in CONTROL:raise Interrupted(CONTROL[j])

def control(j,cmd):
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  row=c.execute('SELECT status,archived FROM jobs WHERE id=?',(j,)).fetchone()
  if not row or row['archived']:raise ValueError('Gravação indisponível')
  st=row['status']
  if cmd in ('pause','cancel') and st=='fila':
   if cmd=='cancel':(DATA/str(j)/'request.json').unlink(missing_ok=True)
   c.execute('UPDATE jobs SET status=? WHERE id=?',('pausado' if cmd=='pause' else 'aguardando',j))
   with PROGRESS_LOCK:PROGRESS.pop(j,None)
   return {'message':'Pedido pausado.' if cmd=='pause' else 'Pedido cancelado.'}
  if cmd=='resume' and st in ('pausado','interrompido') and (DATA/str(j)/'request.json').exists():
   CONTROL.pop(j,None);c.execute("UPDATE jobs SET status='fila',error='' WHERE id=?",(j,))
  elif cmd in ('pause','cancel') and st in ('fila','baixando','transcrevendo','editando','preparando','pausado'):
   if st=='pausado' and cmd=='cancel':
    (DATA/str(j)/'request.json').unlink(missing_ok=True);c.execute("UPDATE jobs SET status='aguardando' WHERE id=?",(j,))
   else:CONTROL[j]=cmd
  else:raise ValueError('Este trabalho já mudou de estado.')
 WAKE.set()
 return {'message':'Comando recebido. A etapa pode levar alguns segundos para parar.'}

def work(job):
 j=job['id']
 try:
  checkpoint(j);process(job)
 except Interrupted as e:
  paused=str(e)=='pause'
  if not paused:(DATA/str(j)/'request.json').unlink(missing_ok=True)
  status(j,'pausado' if paused else 'aguardando')
  with PROGRESS_LOCK:PROGRESS.pop(j,None)
  log('Editor','Trabalho pausado' if paused else 'Trabalho cancelado')
 finally:CONTROL.pop(j,None)

FACE_SHA='8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'
def install_detector():
 import updater
 data=updater.fetch('https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',1000000)
 if hashlib.sha256(data).hexdigest()!=FACE_SHA:raise ValueError('Modelo de rosto diferente do validado. Instalação interrompida.')
 tmp=DATA/'yunet.tmp';tmp.write_bytes(data);tmp.replace(DATA/'yunet.onnx')

def framing_suggestion(j,t,duo):
 try:import cv2,numpy as np
 except ImportError:raise ValueError('Ative a detecção local em Configurações ou marque a área manualmente.')
 image=cv2.imdecode(np.frombuffer(preview_frame(source_for(j),t),np.uint8),1)
 h,w=image.shape[:2]
 model=DATA/'yunet.onnx'
 if not model.exists() or hashlib.sha256(model.read_bytes()).hexdigest()!=FACE_SHA:raise ValueError('Ative a detecção local nas configurações ou selecione manualmente.')
 detector=cv2.FaceDetectorYN.create(str(model),'',(w,h),.78)
 raw=detector.detect(image)[1]
 faces=[] if raw is None else [row[:4] for row in raw]
 if len(faces)<(2 if duo else 1):raise ValueError('Não encontrei rostos suficientes. Experimente outro segundo ou arraste sobre a imagem.')
 faces=sorted(faces,key=lambda f:f[2]*f[3],reverse=True)
 def box(face):
  x,y,a,b=map(float,face);u=min(w,2.2*a);v=min(h,1.85*b)
  return [max(0,min(w-u,x+a/2-u/2))/w,max(0,min(h-v,y+b*.55-v/2))/h,u/w,v/h]
 cam=box(faces[0]);x,y,a,b=cam
 choices=[[0,0,x,1],[x+a,0,1-x-a,1],[0,0,1,y],[0,y+b,1,1-y-b]]
 game=box(faces[1]) if duo else max(choices,key=lambda r:r[2]*r[3])
 if min(game[2:])<.15:game=[0,0,1,1]
 return {'cam':cam,'game':game}

@functools.lru_cache(maxsize=1)
def encoder():
 for name in ('h264_nvenc','h264_qsv','h264_amf'):
  try:
   run(['ffmpeg','-v','error','-f','lavfi','-i','color=s=320x240','-frames:v','1','-c:v',name,'-f','null','-'],8)
   return name
  except Exception:pass
 return 'libx264'

def dimensions(o):
 n=int(o['resolution'])
 return {'vertical':(n,n*16//9),'square':(n,n),'wide':(n*16//9,n)}[o['aspect']]

def extras(o):
 out={}
 for k,default,allowed in [('aspect','vertical',('vertical','square','wide')),('resolution','720',('540','720','1080')),('quality','normal',('normal','high','draft')),('style','white',('white','focus','pop','box','podcast','game')),('font','Arial',('Arial','Verdana','Impact','Trebuchet MS')),('band','top',('top','bottom')),('device','cpu',('cpu','auto'))]:
  out[k]=str(o.get(k,default))
  if out[k] not in allowed:raise ValueError('Opção de edição inválida')
 for k,d,lo,hi in [('size',42,20,72),('border',3,0,8),('words',5,1,9),('level',76,10,90),('pipSize',35,15,60),('pipX',8,0,100),('pipY',15,0,100)]:
  out[k]=int(o.get(k,d))
  if not lo<=out[k]<=hi:raise ValueError('Valor fora do limite')
 for k,d in [('color','#ffffff'),('accent','#b4ee7f')]:
  out[k]=str(o.get(k,d))
  if not re.fullmatch('#[a-fA-F0-9]{6}',out[k]):raise ValueError('Cor inválida')
 return out

def subtitle_events(lines,segments,start,end,path,o):
 def color(v):return '&H'+v[5:7]+v[3:5]+v[1:3]+'&'
 style=o['style'];n=o['words'];srt=[];cues=[]
 for s in segments:
  words=[w for w in s.get('words',[]) if w['end']>start and w['start']<end]
  if not words and s.get('text') and s['end']>start and s['start']<end:
   tokens=s['text'].split();dt=(s['end']-s['start'])/max(1,len(tokens))
   words=[dict(word=t,start=s['start']+i*dt,end=s['start']+(i+1)*dt) for i,t in enumerate(tokens)]
  for i in range(0,len(words),n):
   group=words[i:i+n];a=max(0,group[0]['start']-start);b=min(end-start,group[-1]['end']-start)
   if b<=a:continue
   tokens=[clean(w['word'].strip()) for w in group];txt=' '.join(tokens)
   cues.append(dict(start=a,end=b,text=txt))
   def stamp(t):
    ms=round(t*1000);return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}'
   srt.append(f'{len(cues)}\n{stamp(a)} --> {stamp(b)}\n{txt}\n')
   y=round(12.8*o['level'])
   if o['presentation']=='hook':y=max(245,y) if o['band']=='top' else min(1035,y)
   base=r'\an5\pos(360,%d)\fn%s\fs%d\bord%d\1c%s'%(y,o['font'],o['size'],o['border'],color(o['color']))
   if style=='game':base+=r'\i1\shad3\1c'+color(o['accent'])
   if style=='podcast':base+=r'\b0\fsp1'
   if style=='pop':base+=r'\fscx80\fscy80\t(0,130,\fscx100\fscy100)'
   if style=='box':base+=r'\bord7\3a&H38&'
   for k in range(len(group) if style=='focus' else 1):
    left,right=a,b;body=txt
    if style=='focus':
     left=max(a,group[k]['start']-start);right=min(b,group[k+1]['start']-start) if k+1<len(group) else b
     parts=tokens.copy();parts[k]=r'{\1c'+color(o['accent'])+'}'+parts[k]+r'{\1c'+color(o['color'])+'}';body=' '.join(parts)
    if right>left:lines.append(f'Dialogue: 0,{ass_time(left)},{ass_time(right)},Default,,0,0,0,,{{{base}}}'+body)
 (path.parent/'legendas.srt').write_text('\n'.join(srt),encoding='utf-8')
 atomic_json(path.parent/'cues.json',cues)

def clip_path(cid):
 with db() as c:r=c.execute('SELECT * FROM clips WHERE id=?',(int(cid),)).fetchone()
 if not r:raise ValueError('Corte não encontrado')
 p=(ROOT/'saida'/r['file']).resolve()
 if not p.is_relative_to((ROOT/'saida').resolve()):raise ValueError('Arquivo inválido')
 return r,p

def edit_info(cid):
 r,p=clip_path(cid);f=p.parent/'cues.json'
 if f.exists():cues=json.loads(f.read_text(encoding='utf-8'))
 else:
  cues=[];ass=p.parent/'legendas.ass'
  if ass.exists():
   for line in ass.read_text(encoding='utf-8').splitlines():
    parts=line.split(',',9)
    if line.startswith('Dialogue: 0,') and len(parts)==10 and parts[3]=='Default':
     def sec(v):
      h,m,t=v.split(':');return int(h)*3600+int(m)*60+float(t)
     cues.append(dict(start=sec(parts[1]),end=sec(parts[2]),text=re.sub(r'\{[^}]*\}','',parts[9])))
 return {'cues':cues,'hook':hook_text([{'words':[dict(start=x['start'],end=x['end'],word=x['text']) for x in cues]}],0,r['end']-r['start'])}

def edit_request(body):
 r,p=clip_path(body['clip_id']);a=float(body['trimStart']);b=float(body['trimEnd'])
 if not 0<=a<b<=r['end']-r['start']+.01 or b-a<.5:raise ValueError('Escolha pelo menos meio segundo dentro do corte.')
 cues=[]
 for cue in body['cues']:
  left=float(cue['start']);right=float(cue['end'])
  if not 0<=left<right<=r['end']-r['start']+.1:raise ValueError('Tempo de legenda inválido')
  if left<b and right>a:cues.append(dict(start=r['start']+max(a,left),end=r['start']+min(b,right),text=' '.join(cue['text'].split())[:240]))
 return dict(start=r['start']+a,end=r['start']+b,text=' '.join(x['text'] for x in cues) or r['title'],_segments=cues,parent=r['id'])

def rate(cut):
 t=cut['text'].lower();reasons=[];score=20
 for yes,n,reason in [(cut.get('chat'),30,'pico de chat'),('?' in t and len(t.split('?')[1].split())>3,15,'pergunta com continuação'),(re.search(r'kkk|haha|risos|nossa|caramba|não acredito',t),12,'reação na fala'),('!' in t[:90] or '?' in t[:90],10,'abertura expressiva'),(t.endswith(('.','!','?')),8,'frase concluída'),(cut.get('energy'),12,'variação de volume'),(cut.get('scene'),12,'mudança visual')]:
  if yes:score+=n;reasons.append(reason)
 return {'points':min(score,100),'reasons':reasons or ['trecho de fala']}

def signals(src,a,b,segments):
 if not Path(src).exists() or Path(src).stat().st_size<1000:return
 try:
  cmd=['ffmpeg','-v','error','-ss',str(a),'-t',str(b-a),'-i',str(src),'-filter_complex','[0:v]fps=2,scale=48:28,format=gray[v];[0:a]aresample=8000,asetnsamples=n=8000,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-[a]','-map','[a]','-f','null','-','-map','[v]','-f','rawvideo','pipe:2']
  import numpy as np
  p=subprocess.run(cmd,capture_output=True,timeout=45)
  if p.returncode:return
  frames=np.frombuffer(p.stderr,dtype=np.uint8).reshape(-1,1344).astype(float)
  visual=np.mean(np.abs(np.diff(frames,axis=0)),axis=1)
  levels=[max(-65,float(v)) for v in re.findall(rb'RMS_level=([-0-9.inf]+)',p.stdout)]
  for s in segments:
   i=max(0,int(s['start']-a));k=max(i+1,math.ceil(s['end']-a));s['scene']=bool(np.any(visual[2*i:2*k]>28));s['energy']=bool(levels and max(levels[i:k],default=-65)>np.median(levels)+6)
 except (ImportError,ValueError,OSError,subprocess.SubprocessError):pass

def config():
 c={**DEFAULT,**json.loads(CFG.read_text(encoding='utf-8'))}
 c.setdefault('profiles',[{'id':'default','name':'Coringa','channel_id':c['channel_id'],'credit':c['source_credit']}])
 c.setdefault('active_profile','default')
 c.setdefault('watermark','')
 c.setdefault('render',{})
 c.setdefault('speed','fast')
 return c
def profile(pid=None):
 c=config();return next((p for p in c['profiles'] if p['id']==(pid or c['active_profile'])),c['profiles'][0])
def db():
 c=sqlite3.connect(DATA/'fila.sqlite',timeout=30); c.row_factory=sqlite3.Row; return c
def init():
 with db() as c:
  c.executescript('CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, source TEXT UNIQUE, title TEXT, status TEXT, error TEXT DEFAULT "", created TEXT DEFAULT CURRENT_TIMESTAMP, started TEXT); CREATE TABLE IF NOT EXISTS clips(id INTEGER PRIMARY KEY, job INTEGER, file TEXT UNIQUE, title TEXT, start REAL, end REAL, status TEXT DEFAULT "revisao"); CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, time TEXT DEFAULT CURRENT_TIMESTAMP, role TEXT, message TEXT);')
  cols={r[1] for r in c.execute('PRAGMA table_info(jobs)')}
  if 'profile_id' not in cols:c.execute("ALTER TABLE jobs ADD COLUMN profile_id TEXT DEFAULT 'default'")
  if 'chat_summary' not in cols:c.execute("ALTER TABLE jobs ADD COLUMN chat_summary TEXT DEFAULT '{}'")
  for name,definition in [('duration','REAL DEFAULT 0'),('archived','INTEGER DEFAULT 0'),('framing',"TEXT DEFAULT '{}'")]:
   if name not in cols:c.execute(f'ALTER TABLE jobs ADD COLUMN {name} {definition}')
  c.execute("CREATE TABLE IF NOT EXISTS analyses(job INTEGER,created TEXT DEFAULT CURRENT_TIMESTAMP,summary TEXT)")
  columns={r[1] for r in c.execute('PRAGMA table_info(clips)')}
  for name,definition in [('interest',"TEXT DEFAULT '{}'"),('render_json' ,"TEXT DEFAULT '{}'"),('series_id',"TEXT DEFAULT ''"),('part','INTEGER DEFAULT 0'),('chat_evidence',"TEXT DEFAULT '{}'")]:
   if name not in columns:c.execute(f'ALTER TABLE clips ADD COLUMN {name} {definition}')
  c.execute("UPDATE jobs SET status='interrompido',error='Execução interrompida. Selecione a gravação e gere novamente.' WHERE status IN ('baixando','transcrevendo','editando','preparando')")
def log(role,message):
 with db() as c:c.execute('INSERT INTO events(role,message) VALUES (?,?)',(role,message[:1500]))
def add(source,title,pid=None):
 with db() as c:
  c.execute('INSERT OR IGNORE INTO jobs(source,title,status,profile_id) VALUES (?,?,?,?)',(source,title,'aguardando',pid or config()['active_profile']))
 WAKE.set()
def source_key(source):
 u=urllib.parse.urlparse(source)
 if u.hostname in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):
  vid=u.path.strip('/').split('/')[-1] if u.hostname=='youtu.be' or u.path.startswith(('/live/','/shorts/','/embed/')) else urllib.parse.parse_qs(u.query).get('v',[''])[0]
  if vid:return 'youtube:'+vid
 return source

def used_intervals(j):
 with db() as c:
  row=c.execute('SELECT source FROM jobs WHERE id=?',(j,)).fetchone()
  if not row:raise ValueError('Gravação não encontrada')
  key=source_key(row['source']);ids=[r['id'] for r in c.execute('SELECT id,source FROM jobs') if source_key(r['source'])==key]
  return [dict(r) for r in c.execute('SELECT start,end FROM clips WHERE job IN ('+','.join('?' for _ in ids)+')',ids)]

def merge_intervals(items,duration):
 result=[]
 for a,b in sorted((max(0,float(x['start'])),min(duration,float(x['end']))) for x in items):
  if b<=a:continue
  if result and a<=result[-1]['end']:result[-1]['end']=max(b,result[-1]['end'])
  else:result.append({'start':a,'end':b})
 return result

def timeline(j):
 with db() as c:row=c.execute('SELECT * FROM jobs WHERE id=?',(j,)).fetchone()
 if not row:raise ValueError('Gravação não encontrada')
 duration=row['duration'] or 0
 if not duration:
  try:
   duration=float(probe(source_for(j))['format']['duration'])
   with db() as c:c.execute('UPDATE jobs SET duration=? WHERE id=?',(duration,j))
  except (ValueError,OSError,RuntimeError,subprocess.SubprocessError):pass
 used=merge_intervals(used_intervals(j),duration) if duration else []
 seconds=sum(x['end']-x['start'] for x in used)
 return {'duration':duration,'used':used,'seconds':seconds,'percent':round(seconds/duration*100,2) if duration else None}

def remove_source(j,delete_download=False):
 with db() as c:
  c.execute('BEGIN IMMEDIATE');r=c.execute('SELECT * FROM jobs WHERE id=?',(j,)).fetchone()
  if not r:raise ValueError('Gravação não encontrada')
  if r['status'] not in ('aguardando','revisao','erro','interrompido'):raise ValueError('Aguarde a conclusão do trabalho antes de excluir.')
  if delete_download:
   # Only the app-owned downloaded originals; never user input or rendered clips.
   for f in (DATA/str(j)).glob('origem.*'):
    if f.suffix in ('.mp4','.webm','.mkv') and not f.is_symlink():f.unlink(missing_ok=True)
  c.execute('UPDATE jobs SET archived=1 WHERE id=?',(j,))
 with PROGRESS_LOCK:PROGRESS.pop(j,None)
 return {'ok':True,'message':'Live removida da lista ativa. Cortes preservados em Excluídas / histórico.'}

def status(j,s,error=''):
 with db() as c:c.execute("UPDATE jobs SET status=?,error=?,started=CASE WHEN ? IN ('baixando','transcrevendo') THEN COALESCE(started,CURRENT_TIMESTAMP) ELSE started END WHERE id=?",(s,error[:1500],s,j))
def run(args,timeout=7200,cwd=None):
 p=subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',timeout=timeout)
 if p.returncode: raise RuntimeError(p.stderr[-1800:] or p.stdout[-1800:])
 return p.stdout

def probe(path):return json.loads(run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],60))
def local_files():
 for p in (ROOT/'entrada').iterdir():
  if p.suffix.lower() in ('.mp4','.mov','.mkv','.webm') and p.is_file():
   # Wait until a copying file has stopped changing.
   before=p.stat(); time.sleep(.3)
   if p.stat().st_size != before.st_size or time.time()-before.st_mtime<10:continue
   add(str(p.resolve()),p.stem)

def research_one(prof):
 cfg=config()
 if not cfg['monitor']:return
 url='https://www.youtube.com/feeds/videos.xml?channel_id='+urllib.parse.quote(prof['channel_id'])
 with urllib.request.urlopen(url,timeout=30) as r: tree=ET.fromstring(r.read())
 ns={'a':'http://www.w3.org/2005/Atom','yt':'http://www.youtube.com/xml/schemas/2015'}
 # Seed old entries so activation only watches new material, without importing the archive.
 seenfile=DATA/('vistos-'+prof['id']+'.json'); ids=set(json.loads(seenfile.read_text(encoding='utf-8')) if seenfile.exists() else [])
 entries=tree.findall('a:entry',ns)
 if not seenfile.exists():
  seenfile.write_text(json.dumps([e.findtext('yt:videoId',namespaces=ns) for e in entries]));log('Pesquisador','Monitor iniciado. O acervo anterior não será baixado.');return
 for e in reversed(entries):
  vid=e.findtext('yt:videoId',namespaces=ns)
  if vid not in ids:
   add('https://www.youtube.com/watch?v='+vid,e.findtext('a:title',namespaces=ns) or vid,prof['id']);ids.add(vid)
 seenfile.write_text(json.dumps(sorted(ids)))

def research():
 for prof in config()['profiles']:
  if prof.get('channel_id'):
   try:research_one(prof)
   except Exception as e:log('Pesquisador',prof['name']+': '+str(e))

def candidates(segments,count=3,used=()):
 out=[]
 for i,s in enumerate(segments):
  group=[]
  for item in segments[i:]:
   if item['end']-s['start']>45:break
   group.append(item)
   if item['end']-s['start']>=25 and item['text'].strip().endswith(('.','!','?')):break
  if not group:continue
  end=group[-1]['end'];duration=end-s['start']
  if not 18<=duration<=45:continue
  text=' '.join(x['text'].strip() for x in group)
  score=sum(text.lower().count(w) for w in ('como','por que','olha','não acredito','aconteceu','cara','nossa'))+text.count('!')*.3
  score+=min(len(text.split())/max(duration,1),3)
  item=dict(start=s['start'],end=end,text=text,energy=any(x.get('energy') for x in group),scene=any(x.get('scene') for x in group));item['score']=score+rate(item)['points']/8;out.append(item)
 chosen=[]
 for item in sorted(out,key=lambda x:x['score'],reverse=True):
  if all(item['end']<=v['start'] or item['start']>=v['end'] for v in [*chosen,*used]):chosen.append(item)
  if len(chosen)>=count:break
 return chosen

def sequence(segments,start,seconds,count):
 cuts=[];cursor=start
 for _ in range(count):
  group=[x for x in segments if x['end']>cursor and x['start']<cursor+seconds]
  if not group:break
  end=group[-1]['end']
  if end<=cursor:break
  cuts.append({'start':cursor,'end':end,'text':' '.join(x['text'] for x in group)})
  cursor=end
 return cuts

def normalize_url(url):
 import ipaddress,socket
 from yt_dlp.extractor import gen_extractor_classes
 u=urllib.parse.urlparse(url.strip())
 if u.scheme!='https' or not u.hostname or u.username or u.password or u.port:raise ValueError('Use HTTPS público, sem credenciais nem porta personalizada.')
 for result in socket.getaddrinfo(u.hostname,443,type=socket.SOCK_STREAM):
  if not ipaddress.ip_address(result[4][0]).is_global:raise ValueError('Endereços locais e redes privadas não são aceitos.')
 supported=[ie for ie in gen_extractor_classes() if ie.IE_NAME!='generic' and ie.suitable(url)]
 if not supported:raise ValueError('Não foi encontrado um extrator específico para este link. Use um arquivo local na pasta entrada.')
 # Keep an individual link; playlists are rejected again using returned metadata.
 return urllib.parse.urlunparse(u._replace(fragment=''))

def ass_time(n):
 cs=round(max(n,0)*100);return f'{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}'
def clean(s):return s.replace('\\','/').replace('{','').replace('}','').replace('\n',' ')
def captions(segments,start,end,path,credit,options=None):
 lines=['[Script Info]','ScriptType: v4.00+','PlayResX: 720','PlayResY: 1280','WrapStyle: 0','[V4+ Styles]','Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding','Style: Default,Arial,42,&H00FFFFFF,&H000000FF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,70,70,300,1','Style: Credit,Arial,30,&H40FFFFFF,&H000000FF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,1,0,8,50,50,110,1','[Events]','Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
 o=validate_render(options or {});align,x,y=mark_position(o)
 o['mark_size']=min(o['mark_size'],max(12,int((720-2*o['margin'])/max(1,len(credit)*.6))))
 alpha=round(255*(1-o['opacity']/100))
 if credit:lines.append(f'Dialogue: 0,0:00:00.00,{ass_time(end-start)},Credit,,0,0,0,,'+f'{{\\an{align}\\pos({x},{y})\\fs{o["mark_size"]}\\1a&H{alpha:02X}&}}'+clean(credit))
 if o['presentation']=='hook':
  title=hook_text(segments,start,end,o['hook'])
  lines.append('Dialogue: 1,0:00:00.00,'+ass_time(end-start)+',Default,,0,0,0,,{\\an5\\pos(360,90)\\fs32}'+r'\N'.join(clean(t) for t in hook_lines(title)))
 if o['band']=='bottom' and o['presentation']=='hook':lines[-1]=lines[-1].replace('360,90','360,1190')
 if o['style']=='box':lines[6]=lines[6].replace(',1,3,1,2,',',3,3,1,2,')
 subtitle_events(lines,segments,start,end,path,o)
 path.write_text('\n'.join(lines),encoding='utf-8')

LAYOUTS={'duo','cover','blur','split50','split30','pip','fill'}
def validate_render(o):
 import math,re
 layout=o.get('layout','blur')
 if layout not in LAYOUTS:raise ValueError('Formato inválido')
 def box(v):
  if not isinstance(v,list) or len(v)!=4:raise ValueError('Área deve ter X,Y,largura,altura')
  x,y,w,h=map(float,v)
  if not all(math.isfinite(a) for a in (x,y,w,h)) or min(x,y)<0 or min(w,h)<.03 or x+w>1.000001 or y+h>1.000001:raise ValueError('Área fora dos limites da imagem')
  return [x,y,w,h]
 mark=str(o.get('watermark','')).strip()
 if mark and not re.fullmatch(r'@?[A-Za-z0-9_.]{1,32}',mark):raise ValueError('Marca-d’água: use seu @, letras, números, ponto ou sublinhado (até 32 caracteres)')
 if mark and not mark.startswith('@'):mark='@'+mark
 position=o.get('position','top-right')
 if position not in ('top-left','top-right','bottom-left','bottom-right','center'):raise ValueError('Posição inválida')
 size=int(o.get('mark_size',30));opacity=int(o.get('opacity',65));margin=int(o.get('margin',60))
 if not 18<=size<=48 or not 15<=opacity<=100 or not 20<=margin<=180:raise ValueError('Ajustes da marca fora do limite')
 mode=o.get('presentation','complete')
 if mode not in ('complete','hook'):raise ValueError('Apresentação inválida')
 hook=' '.join(str(o.get('hook','')).split())
 if len(hook)>80:raise ValueError('Frase: máximo de 80 caracteres')
 return {**extras(o),'presentation':mode,'hook':hook,'position':position,'mark_size':size,'opacity':opacity,'margin':margin,'layout':layout,'watermark':mark,'cam':box(o.get('cam',[0,0,.3,.3])),'game':box(o.get('game',[0,0,1,1]))}

def layout_graph(o):
 def crop(box):
  x,y,w,h=box
  return f'crop=trunc(iw*{w}/2)*2:trunc(ih*{h}/2)*2:trunc(iw*{x}/2)*2:trunc(ih*{y}/2)*2'
 def fit(w,h):return f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x101722,setsar=1'
 mode=o['layout'];cam=crop(o['cam']);game=crop(o['game'])
 w,h=dimensions(o);band=round(h*.07)*2 if o['presentation']=='hook' else 0
 height=h-band
 if mode=='blur':
  g=f'[0:v]split=2[bg][fg];[bg]scale={w}:{height}:force_original_aspect_ratio=increase,crop={w}:{height},boxblur=20:2[back];[fg]scale={w}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[front];[back][front]overlay=(W-w)/2:(H-h)/2[content]'
 elif mode in ('split50','split30','duo'):
  top=int(height*(.3 if mode=='split30' else .5)/2)*2
  g=f'[0:v]split=2[c][g];[c]{cam},{fit(w,top)}[top];[g]{game},{fit(w,height-top)}[bottom];[top][bottom]vstack=inputs=2[content]'
 elif mode=='pip':
  n=int(min(w,height)*o['pipSize']/200)*2
  g=f"[0:v]split=2[c][g];[g]{game},{fit(w,height)}[back];[c]{cam},{fit(n,n)}[front];[back][front]overlay=(W-w)*{o['pipX']}/100:(H-h)*{o['pipY']}/100[content]"
 elif mode=='cover':g=f'[0:v]{game},scale={w}:{height}:force_original_aspect_ratio=increase,crop={w}:{height}[content]'
 else:g=f'[0:v]{game},{fit(w,height)}[content]'
 y=band if o['band']=='top' else 0
 return g+f';[content]pad={w}:{h}:0:{y}:color=0x101722,setsar=1,ass=legendas.ass[v]'

def hook_text(segments,start,end,custom=''):
 if custom:return custom
 text=' '.join(w['word'].strip() for s in segments for w in s.get('words',[]) if w['end']>start and w['start']<end)
 text=' '.join(text.split())
 if len(text)>80:text=text[:77].rsplit(' ',1)[0]+'…'
 return text or 'Veja este momento da live'

def hook_lines(text):
 import textwrap
 return textwrap.wrap(text,width=26,break_long_words=True,break_on_hyphens=False)[:4]

def cached_source(folder,require_audio=False):
 # A yt-dlp directory can contain audio-only .f251.webm before the merged file.
 paths=sorted((p for p in folder.glob('origem.*') if p.suffix.lower() in ('.mp4','.mkv','.webm') and p.is_file()),key=lambda p:(p.stem!='origem',{'.mp4':0,'.mkv':1,'.webm':2}.get(p.suffix.lower(),3),p.name))
 for p in paths:
  try:
   info=probe(p);streams=info.get('streams',[])
   video=any(x.get('codec_type')=='video' and not x.get('disposition',{}).get('attached_pic') for x in streams)
   audio=any(x.get('codec_type')=='audio' for x in streams)
   if video and (audio or not require_audio) and float(info.get('format',{}).get('duration',0))>0:return p
  except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):continue
 return None

def source_for(j):
 with db() as c:row=c.execute('SELECT source FROM jobs WHERE id=?',(j,)).fetchone()
 if not row:raise ValueError('Gravação não encontrada')
 if row['source'].startswith('https://'):
  path=cached_source(DATA/str(j))
  if path is None:raise ValueError('Ainda não há vídeo válido para mostrar. Clique em Baixar / preparar prévia e aguarde a conclusão; arquivos somente de áudio não servem para enquadrar a webcam.')
  return path
 p=Path(row['source']).resolve()
 if p.parent!=(ROOT/'entrada').resolve():raise ValueError('Caminho inválido')
 return p

def preview_frame(src,t):
 if not math.isfinite(t) or not 0<=t<=86400:raise ValueError('Segundo da gravação inválido.')
 info=probe(src)
 if not any(x.get('codec_type')=='video' and not x.get('disposition',{}).get('attached_pic') for x in info.get('streams',[])):raise ValueError('Este arquivo só contém áudio. Prepare novamente a gravação para carregar a imagem.')
 duration=float(info.get('format',{}).get('duration',0))
 if duration and t>=duration:raise ValueError(f'Escolha um segundo antes de {duration:.1f} s, que é o fim desta gravação.')
 try:
  result=subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-ss',str(t),'-i',str(src),'-map','0:v:0','-frames:v','1','-an','-vf','scale=960:-2','-f','image2pipe','-vcodec','mjpeg','-'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=40)
 except subprocess.TimeoutExpired:raise RuntimeError('A imagem demorou para carregar. Tente um segundo anterior ou prepare novamente a fonte.')
 if result.returncode or not result.stdout:
  log('Editor','Falha na prévia: '+result.stderr.decode('utf-8',errors='replace')[-1000:])
  raise RuntimeError('Não foi possível extrair uma imagem desse arquivo. Clique em Baixar / preparar prévia; se persistir, confira Fila e atividade.')
 return result.stdout

def make_post(cid,network,topic='',variant=0):
 if network not in ('TikTok','Instagram','YouTube'):raise ValueError('Rede inválida')
 with db() as c:
  clip=c.execute('SELECT * FROM clips WHERE id=?',(cid,)).fetchone()
  if not clip:raise ValueError('Corte não encontrado')
  job=c.execute('SELECT * FROM jobs WHERE id=?',(clip['job'],)).fetchone()
 directory=(ROOT/'saida'/clip['file']).parent;path=directory/'contexto.json'
 ctx=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'text':clip['title'],'credit':profile(job['profile_id'])['credit'],'source':job['source']}
 text=' '.join(str(ctx.get('text','')).split());topic=' '.join(str(topic).split())[:100];v=int(variant)%3
 stop=set('a o as os um uma uns umas de do da dos das em no na nos nas por para pra pro com sem e ou que eu tu ele ela eles elas isso esse essa aqui ali voce voces cara mano gente muito mais mas foi vai ta to se seu sua me meu minha como quando porque nao sim olha fez fazer tem tinha esta este esse entao agora caralho porra merda tipo velho nossa teste corte cortes'.split())
 def norm(x):return unicodedata.normalize('NFKD',x).encode('ascii','ignore').decode().lower()
 words=[w for w in re.findall(r'[^\W\d_]+',text,flags=re.UNICODE) if len(w)>3 and norm(w) not in stop]
 terms=[w for w,_ in collections.Counter(norm(w) for w in words).most_common(3)]
 sentences=[x.strip() for x in re.split(r'(?<=[.!?])\s+',text) if len(x.strip())>12] or [text or 'Momento da gravação']
 ranked=sorted(sentences,key=lambda x:sum(norm(x).count(w) for w in terms),reverse=True)
 excerpt=ranked[v%len(ranked)]
 def shorten(t,n):return t if len(t)<=n else t[:n-1].rsplit(' ',1)[0]+'…'
 hook=topic or shorten(excerpt,85)
 part=f"Parte {clip['part']} · " if clip['part'] else ''
 name=profile(job['profile_id'])['name'];source=ctx.get('source',job['source'])
 origin=source if source.startswith('https://') else 'Arquivo local — acrescente o link original.'
 attribution=f"Créditos: {ctx.get('credit',name)}\nOriginal: {origin}"
 tag=lambda x:re.sub(r'[^A-Za-z0-9_]','',unicodedata.normalize('NFKD',x).encode('ascii','ignore').decode())[:32]
 known=[]
 for key,label in [('gta','GTA'),('fortnite','Fortnite'),('minecraft','Minecraft'),('valorant','Valorant'),('futebol','Futebol'),('free fire','FreeFire')]:
  if key in norm(topic+' '+text):known.append(label)
 topic_tags=[tag(topic)] if topic else [tag(w) for w in terms[:2]]
 tags=[tag(name),*known,*topic_tags,'Shorts' if network=='YouTube' else 'Reels' if network=='Instagram' else 'Cortes']
 hashtags=' '.join('#'+t for t in list(dict.fromkeys(t for t in tags if t))[:5])
 ctas={'TikTok':['Qual foi a sua reação?','Você também viu isso na hora?','O que você faria nesse momento?'],'Instagram':['Qual detalhe chamou mais sua atenção?','Mande para quem acompanhou essa live com você.','Comente sua leitura desse momento.'],'YouTube':['O que você achou deste trecho? Conte nos comentários.','Qual momento desta gravação você quer ver depois?','Você acompanhou a live? Deixe seu comentário.']}
 cta=ctas[network][v]
 if clip['part']:cta+=' Outras partes desta sequência: confira no perfil quando publicadas.'
 title=shorten(part+hook,100)
 if network=='TikTok':description=f'{part}{hook}\n\n{cta}'
 elif network=='Instagram':description=f'{part}{hook}\n\nTrecho da gravação de {name}.\n'+('Na fala: “'+shorten(excerpt,180)+'”\n' if topic else '')+'\n'+cta
 else:description=f'{title}\n\nTrecho de {name}: '+shorten(text,260)+'\n\n'+cta
 body=f'{description}\n\n{attribution}\n\n{hashtags}'
 result={'hook':hook,'description':description,'credit':attribution,'network':network,'title':title,'caption':body,'hashtags':hashtags,'note':'Sugestão local baseada na fala deste corte; revise contexto e hashtags. Não consulta tendências em tempo real.','variant':v}
 atomic_json(directory/('sugestao-'+network.lower()+'.json'),result)
 (directory/('postagem-'+network.lower()+'.txt')).write_text(body,encoding='utf-8');return result

def render(source,segments,cut,folder,credit,options=None,on_progress=None):
 folder.mkdir(exist_ok=True,parents=True); captions(segments,cut['start'],cut['end'],folder/'legendas.ass',credit,options)
 options=validate_render(options or {})
 graph=layout_graph(options)
 out=folder/'corte.mp4'
 args=['ffmpeg','-hide_banner','-loglevel','error','-y','-ss',str(cut['start']),'-i',str(source),'-t',str(cut['end']-cut['start']),'-filter_complex',graph,'-map','[v]','-map','0:a:0','-af','loudnorm=I=-16:TP=-1.5:LRA=11','-c:v','libx264','-preset','veryfast','-crf','22','-pix_fmt','yuv420p','-r','30','-c:a','aac','-ar','48000','-movflags','+faststart',str(out)]
 args[args.index('-crf')+1]={'normal':'22','draft':'27','high':'18'}[options['quality']]
 codec=encoder() if options['device']=='auto' else 'libx264'
 def encode(command):render_run(command,folder,cut['end']-cut['start'],on_progress)
 if codec=='libx264':encode(args)
 else:
  try:encode(args[:args.index('-c:v')]+['-c:v',codec,'-b:v',{'normal':'5M','draft':'3M','high':'9M'}[options['quality']]]+args[args.index('-pix_fmt'):])
  except RuntimeError:encode(args)
 info=probe(out);v=next(s for s in info['streams'] if s['codec_type']=='video')
 if (v['width'],v['height'])!=dimensions(options) or not any(s['codec_type']=='audio' for s in info['streams']):raise RuntimeError('Verificação técnica do vídeo falhou.')
 if abs(float(info['format']['duration'])-(cut['end']-cut['start']))>1:raise RuntimeError('Duração inesperada.')
 return out

def mark_position(o):
 m=o['margin'];return {'top-left':(7,m,m),'top-right':(9,720-m,m),'bottom-left':(1,m,1280-m),'bottom-right':(3,720-m,1280-m),'center':(5,360,640)}[o['position']]

def atomic_json(path,value):
 temp=path.with_suffix(path.suffix+'.tmp');temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');temp.replace(path)

def progress(j,phase,percent=None,detail='',unit='',**extra):
 now=time.time()
 with PROGRESS_LOCK:
  old=PROGRESS.get(j,{})
  beginning=old.get('phase_started',now) if (phase,unit)==(old.get('phase'),old.get('unit')) else now
  PROGRESS[j]={**old,'phase':phase,'percent':None if percent is None else round(max(0,min(100,percent)),1),'detail':detail,'unit':unit,'started':old.get('started',now),'phase_started':beginning,'updated':now,**extra}

def progress_snapshot():
 now=time.time();out={}
 with PROGRESS_LOCK:
  for j,p in PROGRESS.items():
   p=dict(p);terminal=p['phase'] in ('concluido','erro');end=p['updated'] if terminal else now
   p['elapsed']=max(0,int(end-p['started']));elapsed=end-p['phase_started'];pc=p.get('percent')
   p['eta_stage']=round(elapsed*(100-pc)/pc) if pc and 5<=pc<100 and elapsed>3 and not terminal else None
   out[str(j)]=p
 return out

def render_run(args,cwd,duration,callback=None):
 # Progress is actual encoded media time. stderr is kept off the stdout pipe.
 with tempfile.TemporaryFile() as err:
  proc=subprocess.Popen(args[:1]+['-progress','pipe:1','-nostats']+args[1:],cwd=cwd,stdout=subprocess.PIPE,stderr=err,text=True,encoding='utf-8',errors='replace')
  timer=threading.Timer(7200,proc.kill);timer.daemon=True;timer.start()
  try:
   for line in proc.stdout:
    if line.startswith('out_time_us=') and callback:
     try:callback(min(99.9,float(line.split('=',1)[1])/1_000_000/max(duration,.01)*100))
     except ValueError:pass
   rc=proc.wait()
   if rc:
    err.seek(0);raise RuntimeError(err.read().decode('utf-8','replace')[-1800:] or 'Renderização interrompida')
   if callback:callback(100)
  finally:
   timer.cancel()
   if proc.poll() is None:proc.kill();proc.wait()
   proc.stdout.close()

def queue_request(body):
 action=body['action'];edit=edit_request(body) if action=='edit' else None
 if edit:
  body=dict(body,id=clip_path(body['clip_id'])[0]['job'],count=1,mode='edit')
 count=int(body.get('count',3));mode='chat' if action=='analyze_chat' else ('prepare' if action=='prepare' else body.get('mode','highlights'))
 start=float(body.get('start',0));seconds=int(body.get('seconds',45));speed=body.get('speed',config()['speed'])
 if not 1<=count<=10 or mode not in ('highlights','series','prepare','chat','edit') or (mode=='edit' and not edit) or not math.isfinite(start) or not 0<=start<=86400 or not 15<=seconds<=120 or speed not in ('fast','quality'):raise ValueError('Escolha 1 a 10 vídeos e duração de 15 a 120 segundos.')
 search_start=float(body.get('search_start',0))
 if not math.isfinite(search_start) or not 0<=search_start<=86400:raise ValueError('Início de busca inválido')
 options=validate_render(body.get('render',{}));sid='';part=1
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  if action=='continue':
   clip=c.execute('SELECT * FROM clips WHERE id=?',(int(body['clip_id']),)).fetchone()
   if not clip:raise ValueError('Corte não encontrado')
   j=clip['job'];start=clip['end'];mode='series';sid=clip['series_id'] or 'clip-'+str(clip['id']);part=(clip['part'] or 1)+1
   last=c.execute('SELECT id FROM clips WHERE series_id=? ORDER BY part DESC LIMIT 1',(sid,)).fetchone()
   if last and last['id']!=clip['id']:raise ValueError('Esta sequência já foi continuada. Use Gerar continuação na última parte.')
   original=json.loads(clip['render_json'] or '{}')
   if original:options=validate_render(original)
   if not clip['series_id']:c.execute('UPDATE clips SET series_id=?,part=1 WHERE id=?',(sid,clip['id']))
  else:j=int(body['id'])
  row=c.execute('SELECT status,archived FROM jobs WHERE id=?',(j,)).fetchone()
  if not row or row['archived'] or row['status'] not in ('revisao','erro','interrompido','aguardando'):raise ValueError('Aguarde a conclusão do trabalho desta gravação.')
  folder=DATA/str(j);folder.mkdir(exist_ok=True)
  atomic_json(folder/'request.json',{'edit':edit,'mode':mode,'count':count,'start':start,'seconds':seconds,'speed':speed,'render':options,'series_id':sid,'part':part,'use_chat':bool(body.get('use_chat',True)),'refresh_chat':action=='analyze_chat','allow_repeat':bool(body.get('allow_repeat',False)),'search_start':float(body.get('search_start',0))})
  c.execute("UPDATE jobs SET status='fila',error='' WHERE id=?",(j,))
 with PROGRESS_LOCK:PROGRESS.pop(j,None)
 progress(j,'fila',None,detail='Aguardando o trabalho anterior',total=count,completed=0)
 WAKE.set();return {'ok':True,'message':'Análise de chat na fila.' if mode=='chat' else ('Pedido na fila: '+str(count)+' vídeo(s).' if mode!='prepare' else 'Fonte na fila para preparar prévia.')}

def transcribe_window(source,folder,start,end,speed,j):
 global MODEL,MODEL_NAME
 name='base' if speed=='fast' else 'small'
 signature=hashlib.sha256(f'{Path(source).stat().st_size}:{Path(source).stat().st_mtime_ns}:{name}:{start:.3f}:{end:.3f}'.encode()).hexdigest()[:24]
 path=folder/('bloco-'+signature+'.json')
 if path.exists():
  cached=json.loads(path.read_text(encoding='utf-8'))
  if cached and 'scene' not in cached[0]:
   signals(source,start,end,cached);atomic_json(path,cached)
  return cached
 progress(j,'preparando',None,detail=f'Extraindo áudio: {int(start)}–{int(end)} s')
 audio=folder/'bloco.wav'
 run(['ffmpeg','-v','error','-y','-ss',str(start),'-i',str(source),'-t',str(end-start),'-vn','-ac','1','-ar','16000',str(audio)])
 if MODEL is None or MODEL_NAME!=name:
  progress(j,'modelo',None,detail=f'Carregando modelo {name}; no primeiro uso, pode haver download.')
  from faster_whisper import WhisperModel
  MODEL=WhisperModel(name,device='cpu',compute_type='int8',cpu_threads=max(1,min(4,(os.cpu_count() or 2)-1)));MODEL_NAME=name
 progress(j,'transcrevendo',0,detail=f'Áudio {int(start)}–{int(end)} s',unit=str(start))
 result,_=MODEL.transcribe(str(audio),language='pt',word_timestamps=True,vad_filter=True,beam_size=1 if speed=='fast' else 5,condition_on_previous_text=False)
 segments=[]
 for s in result:
  checkpoint(j)
  segments.append({'start':s.start+start,'end':s.end+start,'text':s.text,'words':[{'start':w.start+start,'end':w.end+start,'word':w.word} for w in (s.words or [])]})
  progress(j,'transcrevendo',s.end/max(end-start,.01)*100,detail=f'Áudio {int(start)}–{int(end)} s',unit=str(start))
 signals(source,start,end,segments)
 atomic_json(path,segments);audio.unlink(missing_ok=True)
 progress(j,'transcrevendo',100,detail='Bloco transcrito e salvo',unit=str(start));return segments

def continuous_cuts(segments,start,seconds,count,duration):
 cuts=[];cursor=start
 for _ in range(count):
  if duration-cursor<3:break
  end=min(duration,cursor+seconds)
  # Prefer a sentence boundary within the final 5 seconds of the requested part.
  boundaries=[x['end'] for x in segments if end-5<=x['end']<=end and x['end']>cursor+5 and x['text'].strip().endswith(('.','!','?'))]
  if boundaries:end=max(boundaries)
  group=[x for x in segments if x['end']>cursor and x['start']<end]
  cuts.append({'start':cursor,'end':end,'text':' '.join(x['text'].strip() for x in group) or 'Trecho sem fala detectada'})
  cursor=end
 return cuts

CHAT_SCHEMA=1
CHAT_WINDOW=15
CHAT_DOWNLOAD_TIMEOUT=120
CHAT_MAX_BYTES=100_000_000

def parse_chat_replay(path,duration):
 """Read yt-dlp NDJSON replay; retain only aggregate counts, never message text/authors."""
 import statistics
 if not math.isfinite(duration) or duration<=0:raise ValueError('Duração inválida para analisar chat.')
 bins={};seen=set();salt=secrets.token_bytes(16);total=0;ignored=0;first=None;last=None
 def renderers(node,depth=0):
  if depth>12:return
  if isinstance(node,dict):
   for k,v in node.items():
    if k in ('liveChatTextMessageRenderer','liveChatPaidMessageRenderer') and isinstance(v,dict):yield v
    elif isinstance(v,(dict,list)):yield from renderers(v,depth+1)
  elif isinstance(node,list):
   for v in node:yield from renderers(v,depth+1)
 if path.stat().st_size>CHAT_MAX_BYTES:raise ValueError('Histórico de chat acima do limite de análise.')
 with path.open('r',encoding='utf-8') as f:
  for line in f:
   if len(line)>2_000_000:ignored+=1;continue
   try:
    data=json.loads(line);replay=data.get('replayChatItemAction',{})
    timestamp=float(replay['videoOffsetTimeMsec'])/1000
    if not math.isfinite(timestamp) or not 0<=timestamp<duration:continue
   except (ValueError,KeyError,TypeError,AttributeError):ignored+=1;continue
   for item in renderers(replay.get('actions',[])):
    mid=str(item.get('id') or hashlib.sha256(json.dumps([timestamp,item],sort_keys=True).encode()).hexdigest())
    if mid in seen:continue
    if len(seen)>=500_000:raise ValueError('Chat excede 500 mil mensagens; análise interrompida sem usar amostra truncada.')
    seen.add(mid);total+=1;first=timestamp if first is None else min(first,timestamp);last=timestamp if last is None else max(last,timestamp)
    author=str(item.get('authorExternalChannelId') or 'desconhecido')
    key=hashlib.sha256(salt+author.encode()).hexdigest()[:24]
    b=bins.setdefault(int(timestamp//CHAT_WINDOW),{'raw':0,'authors':collections.Counter()});b['raw']+=1;b['authors'][key]+=1
 n=max(1,math.ceil(duration/CHAT_WINDOW));counts=[0]*n
 for i,b in bins.items():counts[i]=sum(min(v,2) for v in b['authors'].values())
 peaks=[]
 for i,b in bins.items():
  # Local median avoids favouring the busiest hours just because their audience is larger.
  neighbours=[counts[k] for k in range(max(0,i-8),min(n,i+9)) if k!=i]
  baseline=float(statistics.median(neighbours)) if neighbours else 0
  effective=counts[i];unique=len(b['authors']);ratio=effective/max(baseline,1)
  if effective<5 or unique<3 or ratio<1.8:continue
  score=(effective-baseline)/math.sqrt(baseline+1)*math.log2(unique+1)
  peaks.append({'time':round(min(duration-.1,i*CHAT_WINDOW+CHAT_WINDOW/2),1),'window_start':i*CHAT_WINDOW,'messages':b['raw'],'effective':effective,'participants':unique,'baseline':round(baseline,1),'ratio':round(ratio,1),'score':round(score,2)})
 # Suppress adjacent bins that belong to the same burst.
 selected=[]
 for p in sorted(peaks,key=lambda p:p['score'],reverse=True):
  if all(abs(p['time']-old['time'])>=45 for old in selected):selected.append(p)
  if len(selected)>=100:break
 return {'schema':CHAT_SCHEMA,'status':'pronto' if selected else 'sem_picos','message':'Picos calculados no histórico recebido.' if selected else 'Histórico recebido, mas sem picos suficientemente distintos; será usada a fala.','messages':total,'window_seconds':CHAT_WINDOW,'first_message':first,'last_message':last,'ignored_lines':ignored,'peaks':selected}

def download_chat_replay(url,directory,j):
 """Bounded subprocess: a missing/blocked replay must not block video production indefinitely."""
 args=[sys.executable,'-m','yt_dlp','--skip-download','--write-subs','--sub-langs','live_chat','--sub-format','json','--no-write-auto-subs','--no-playlist','--socket-timeout','15','--retries','1','--fragment-retries','1','--quiet','--no-warnings','-o',str(directory/'chat.%(ext)s'),url]
 with tempfile.TemporaryFile() as output:
  proc=subprocess.Popen(args,stdout=output,stderr=output);started=time.monotonic()
  try:
   while proc.poll() is None:
    checkpoint(j)
    if time.monotonic()-started>CHAT_DOWNLOAD_TIMEOUT:raise TimeoutError('Chat demorou mais de 2 minutos; análise da fala será usada.')
    size=0
    for p in directory.iterdir():
     try:
      if p.is_file():size+=p.stat().st_size
     except (FileNotFoundError,PermissionError):pass
    if size>CHAT_MAX_BYTES:raise ValueError('Histórico de chat excedeu o limite de tamanho.')
    if STOP.wait(.3):raise RuntimeError('Programa encerrado durante a busca do chat.')
   if proc.returncode:raise RuntimeError('Não foi possível obter o replay público do chat. A plataforma pode restringir este histórico.')
  finally:
   if proc.poll() is None:proc.kill()
   proc.wait()
 paths=list(directory.glob('*.live_chat.json'))
 return paths[0] if paths else None

def retry_chat_read(path,duration):
 for attempt in range(4):
  try:return parse_chat_replay(path,duration)
  except PermissionError:
   if attempt==3:raise RuntimeError('O Windows manteve o arquivo de chat bloqueado. Tente Analisar / atualizar chat novamente.')
   time.sleep(.25*(attempt+1))

def cleanup_chat_directory(directory):
 # Cleanup must never replace a successful result or hide the download error.
 for attempt in range(4):
  try:shutil.rmtree(directory);return True
  except FileNotFoundError:return True
  except OSError:
   if attempt<3:time.sleep(.25*(attempt+1))
 try:(directory/'limpeza-pendente').touch()
 except OSError:pass
 return False

def cleanup_pending_chats():
 for marker in DATA.glob('*/chat-*/limpeza-pendente'):
  directory=marker.parent
  if directory.is_symlink() or directory.parent.is_symlink():continue
  cleanup_chat_directory(directory)


def chat_summary(job,folder,duration,force=False):
 cache=folder/'chat-resumo.json'
 if cache.exists() and not force:
  try:
   cached=json.loads(cache.read_text(encoding='utf-8'))
   if not any(x in cached.get('message','') for x in ('WinError 32','WinError 33','arquivo de chat bloqueado')) and cached.get('schema')==CHAT_SCHEMA and cached.get('source')==job['source'] and cached.get('duration')==duration and (cached.get('status') in ('pronto','sem_picos') or time.time()-cached.get('checked_at',0)<3600):
    save_chat_summary(job['id'],cached);return cached
  except (ValueError,OSError):pass
 hostname=urllib.parse.urlparse(job['source']).hostname
 if hostname not in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):
  report={'status':'indisponivel','message':'Replay automático do chat disponível nesta versão apenas para links de gravações do YouTube. Será usada a fala.','peaks':[]}
 else:
  progress(job['id'],'chat',None,detail='Buscando replay público do chat (limite de 2 min).')
  directory=None
  try:
   directory=Path(tempfile.mkdtemp(prefix='chat-',dir=folder))
   path=download_chat_replay(job['source'],directory,job['id'])
   if path:
    progress(job['id'],'chat',None,detail='Comparando atividade local e filtrando repetições.')
    report=retry_chat_read(path,duration)
   else:report={'status':'indisponivel','message':'Esta gravação não disponibilizou replay do chat. Será usada a fala.','peaks':[]}
  except Interrupted:raise
  except Exception as e:report={'status':'indisponivel','message':'Chat indisponível; será usada somente a fala. Motivo: '+str(e)[:300],'peaks':[]}
  finally:
   if directory is not None and not cleanup_chat_directory(directory):log('Pesquisador','Windows manteve um temporário do chat bloqueado; limpeza adiada. O resultado da análise foi preservado.')
 report.update(schema=CHAT_SCHEMA,source=job['source'],duration=duration,checked_at=time.time())
 with db() as c:c.execute("INSERT INTO analyses(job,summary) VALUES (?,?)",(job['id'],report['message']+' · '+str(len(report.get('peaks',[])))+' picos'))
 atomic_json(cache,report)
 save_chat_summary(job['id'],report)
 log('Pesquisador','Chat: '+report['message']);return report

def save_chat_summary(j,report):
 compact={k:v for k,v in report.items() if k not in ('source','duration','peaks')};compact['peaks']=report['peaks'][:10]
 with db() as c:c.execute('UPDATE jobs SET chat_summary=? WHERE id=?',(json.dumps(compact,ensure_ascii=False),j))

def cuts_from_chat(report,used,count,duration):
 result=[]
 for peak in report.get('peaks',[]):
  start=max(0,math.floor(peak['time']-25));end=min(duration,start+45)
  if end-start<18 or not all(end<=u['start'] or start>=u['end'] for u in [*used,*result]):continue
  result.append({'start':start,'end':end,'chat':peak,'text':''})
  if len(result)>=count:break
 return result


def align_chat_cut(cut,segments,used,duration,lower=0):
 # Keep the reaction inside the clip, prefer nearby speech/sentence boundaries.
 peak=cut['chat']['time'];a=cut['start'];b=cut['end']
 starts=[x['start'] for x in segments if max(lower,a-10)<=x['start']<=min(peak,a+10)]
 ends=[x['end'] for x in segments if max(peak,b-10)<=x['end']<=min(duration,b+10) and x['text'].strip().endswith(('.','!','?'))]
 na=min(starts,key=lambda n:abs(n-a)) if starts else a
 nb=min(ends,key=lambda n:abs(n-b)) if ends else b
 if 18<=nb-na<=65 and all(nb<=x['start'] or na>=x['end'] for x in used):cut.update(start=na,end=nb)


def process(job):
 j=job['id'];cfg=config();credit=profile(job['profile_id'])['credit'];folder=DATA/str(j);folder.mkdir(exist_ok=True)
 if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):raise RuntimeError('Instale FFmpeg e reabra o programa.')
 request_path=folder/'request.json';request=json.loads(request_path.read_text(encoding='utf-8')) if request_path.exists() else {'mode':'highlights','count':3}
 count=int(request['count']);speed=request.get('speed','fast');options=validate_render(request.get('render',{}))
 progress(j,'preparando',None,detail='Abrindo gravação',total=count,completed=0)
 source=job['source'];cached=cached_source(folder,require_audio=True) if source.startswith('https://') else None
 if cached is not None:source=str(cached)
 if source.startswith('https://'):
  status(j,'baixando');log('Pesquisador','Obtendo: '+job['title'])
  from yt_dlp import YoutubeDL
  def download_progress(d):
   checkpoint(j)
   total=d.get('total_bytes') or d.get('total_bytes_estimate');pct=d.get('downloaded_bytes',0)/total*100 if total else None
   progress(j,'baixando',pct,detail='Download da faixa de vídeo/áudio; depois os arquivos serão unidos.',unit=d.get('filename',''))
  opts={'outtmpl':str(folder/'origem.%(ext)s'),'format':'bv*[height<=720]+ba/b[height<=720]','merge_output_format':'mp4','noplaylist':True,'socket_timeout':30,'retries':1,'fragment_retries':1,'max_filesize':2_000_000_000,'quiet':True,'progress_hooks':[download_progress]}
  with YoutubeDL(opts) as ydl:
   meta=ydl.extract_info(source,download=False)
   if meta.get('_type') in ('playlist','multi_video') or 'entries' in meta:raise RuntimeError('Use o link de uma gravação individual.')
   if meta.get('is_live') or not meta.get('duration') or meta['duration']>cfg['max_source_minutes']*60:raise RuntimeError('Vídeo ao vivo ou acima do limite configurado.')
   ydl.download([source])
   if meta.get('title'):
    with db() as c:c.execute('UPDATE jobs SET title=? WHERE id=?',(meta['title'][:200],j))
  ready=cached_source(folder,require_audio=True)
  if ready is None:raise RuntimeError('Download ainda não produziu um arquivo com vídeo e áudio. Tente Baixar / preparar prévia novamente.')
  source=str(ready)
 else:
  p=Path(source).resolve()
  if p.parent not in ((ROOT/'entrada').resolve(),folder.resolve()):raise RuntimeError('Arquivo fora da pasta entrada.')
  source=str(p)
 info=probe(source);duration=float(info['format']['duration'])
 with db() as c:c.execute('UPDATE jobs SET duration=? WHERE id=?',(duration,j))
 if duration>cfg['max_source_minutes']*60:raise RuntimeError('Gravação acima do limite. Ajuste em Configurações avançadas.')
 if not any(s['codec_type']=='audio' for s in info['streams']):raise RuntimeError('Vídeo sem áudio.')
 checkpoint(j)
 if request.get('mode')=='prepare':
  request_path.unlink(missing_ok=True);status(j,'aguardando');progress(j,'concluido',100,detail='Prévia pronta; escolha formato e gere os cortes.');return
 report={'peaks':[]}
 if request.get('mode')=='chat' or (request.get('mode')=='highlights' and request.get('use_chat',True)):
  report=chat_summary(job,folder,duration,request.get('refresh_chat',False))
 if request.get('mode')=='chat':
  request_path.unlink(missing_ok=True)
  with db() as c:has_clips=c.execute('SELECT 1 FROM clips WHERE job=? LIMIT 1',(j,)).fetchone()
  status(j,'revisao' if has_clips else 'aguardando');progress(j,'concluido',100,detail=report['message'],total=0,completed=0);return
 used=[] if request.get('allow_repeat') else used_intervals(j)
 series=request['mode']=='series';start=request.get('start',0) if series else request.get('search_start',0);seconds=request.get('seconds',45)
 if start>=duration:raise RuntimeError('O ponto inicial está depois do fim da gravação.')
 full=folder/'transcricao.json';segments=json.loads(full.read_text(encoding='utf-8')) if full.exists() else []
 status(j,'transcrevendo');log('Editor',f'Análise por blocos ({speed}); pedido de {count} corte(s).')
 if request.get('edit'):cuts=[request['edit']]
 elif series:
  if not full.exists():segments=transcribe_window(source,folder,start,min(duration,start+count*seconds),speed,j)
  cuts=continuous_cuts(segments,start,seconds,count,duration)
  if any(a['start']<b['end'] and a['end']>b['start'] for a in cuts for b in used):raise RuntimeError('A sequência cruza um trecho já usado. Escolha outro início na linha do tempo ou marque Permitir repetir.')
 else:
  eligible={**report,'peaks':[x for x in report.get('peaks',[]) if max(0,math.floor(x['time']-25))>=start]}
  chatcuts=cuts_from_chat(eligible,used,count,duration)
  for cut in chatcuts:
   checkpoint(j)
   window=segments if full.exists() else transcribe_window(source,folder,max(start,cut['start']-10),min(duration,cut['end']+10),speed,j)
   align_chat_cut(cut,window,[*used,*[x for x in chatcuts if x is not cut]],duration,start)
   for signal in ('energy','scene'):cut[signal]=any(x.get(signal) for x in window if x['end']>cut['start'] and x['start']<cut['end'])
   cut['_segments']=window
   cut['text']=' '.join(x['text'].strip() for x in window if x['end']>cut['start'] and x['start']<cut['end']) or 'Momento de reação do chat — sem fala detectada'
  remaining=count-len(chatcuts);segments=[x for x in segments if x['start']>=start];speechcuts=candidates(segments,remaining,[*used,*chatcuts]) if full.exists() and remaining else []
  cursor=start
  while len(speechcuts)<remaining and not full.exists() and cursor<duration:
   checkpoint(j)
   end=min(duration,cursor+180)
   covered=any(x['start']<=cursor and x['end']>=end for x in used)
   if not covered:segments.extend(transcribe_window(source,folder,cursor,end,speed,j))
   speechcuts=candidates(segments,remaining,[*used,*chatcuts]);cursor=end
  cuts=chatcuts+speechcuts
  if request.get('use_chat',True):
   report['selection_message']=f'Último lote: {len(chatcuts)} corte(s) pelo chat + fala e {len(speechcuts)} somente pela fala. Picos usados ou anteriores ao início escolhido são ignorados.'
   save_chat_summary(j,report)
 if not cuts:raise RuntimeError('Sem novos trechos elegíveis nesta gravação. Escolha outro ponto na linha do tempo ou outra gravação.')
 if len(cuts)<count:log('Editor',f'Material suficiente para {len(cuts)} de {count} cortes solicitados.')
 sid=request.get('series_id') or ('serie-'+secrets.token_hex(6) if series else '');first=request.get('part',1);batch=secrets.token_hex(5)
 status(j,'editando')
 for i,cut in enumerate(cuts):
  checkpoint(j)
  part=first+i if series else 0
  progress(j,'editando',0,detail=f'Corte {i+1}/{len(cuts)}',unit=str(i),total=len(cuts),requested=count,completed=i,clip_index=i+1)
  def on_frame(pc):checkpoint(j);progress(j,'editando',pc,detail=f'Corte {i+1}/{len(cuts)}',unit=str(i),total=len(cuts),completed=i,clip_index=i+1)
  out=render(source,cut.get('_segments',segments),cut,ROOT/'saida'/f'{j:04d}_{batch}_{i+1}',options['watermark']+(f' · Parte {part}' if series else ''),options,on_frame)
  title=(f'Parte {part} — ' if series else '')+' '.join(cut['text'].split()[:12])
  context={'text':cut['text'],'source':job['source'],'credit':credit,'series':series,'part':part,'render':options,'chat':cut.get('chat',{})}
  atomic_json(out.parent/'contexto.json',context)
  with db() as c:
   cur=c.execute('INSERT INTO clips(job,file,title,start,end,render_json,series_id,part,chat_evidence) VALUES (?,?,?,?,?,?,?,?,?)',(j,str(out.relative_to(ROOT/'saida')),title,cut['start'],cut['end'],json.dumps(options),sid,part,json.dumps(cut.get('chat',{}))));cid=cur.lastrowid
   c.execute('UPDATE clips SET interest=? WHERE id=?',(json.dumps({**rate(cut),'parent':cut.get('parent')}),cid))
  if i+1<len(cuts):
   request.update(count=len(cuts)-i-1,part=part+1,series_id=sid)
   if series:request['start']=cut['end']
   atomic_json(request_path,request)
  make_post(cid,'TikTok')
  progress(j,'editando',100,detail=f'Corte {i+1}/{len(cuts)} pronto',unit=str(i),completed=i+1)
 request_path.unlink(missing_ok=True);status(j,'revisao');progress(j,'concluido',100,detail=f'{len(cuts)} de {count} corte(s) prontos para revisão.',completed=len(cuts),total=len(cuts))
 log('Revisor',f'{len(cuts)} corte(s) concluídos. Confira contexto, enquadramento e legendas.')

def worker():
 last=0;last_update=0
 while not STOP.is_set():
  try:
   cfg=config()
   cleanup_pending_chats()
   if UPDATE_REQUEST.is_set() or time.time()-last_update>1800:
    UPDATE_REQUEST.clear()
    last_update=time.time()
    try:
     import updater
     result=updater.check(ROOT)
     if result.get('ready'):
      updater.apply(ROOT)
      log('Coordenador','Atualização aplicada entre trabalhos. Reiniciando.')
      os.execv(sys.executable,[sys.executable,str(ROOT/'app.py'),'--no-browser'])
    except Exception as e:log('Coordenador','Atualização adiada: '+str(e))
   if not cfg['paused']:
    local_files()
    if time.time()-last>cfg['poll_minutes']*60:
     last=time.time()
     try:research()
     except Exception as e:log('Pesquisador','Monitor: '+str(e))
    with db() as c:
     count=c.execute("SELECT count(*) FROM jobs WHERE date(started)=date('now') AND status NOT IN ('fila','erro','interrompido')").fetchone()[0]
     c.execute('BEGIN IMMEDIATE')
     job=c.execute("SELECT * FROM jobs WHERE status='fila' AND archived=0 ORDER BY id LIMIT 1").fetchone()
     if job:c.execute("UPDATE jobs SET status='preparando' WHERE id=?",(job['id'],))
    if job:
     try:work(job)
     except Exception as e:progress(job['id'],'erro',None,detail=str(e));status(job['id'],'erro',str(e));log('Coordenador','Falha registrada, sem repetição automática: '+str(e))
  except Exception as e:log('Coordenador',str(e))
  WAKE.wait(10);WAKE.clear()

# OAuth client secrets and access tokens never enter browser state or the database.
OAUTH={}
REDIRECT='http://127.0.0.1:8765/oauth/google'
def google_client():
 try:return json.loads((DATA/'google-desktop.json').read_text(encoding='utf-8'))['installed']
 except (OSError,KeyError,ValueError):raise ValueError('Salve o JSON OAuth de cliente para computador em dados/google-desktop.json.')
def auth_start():
 client=google_client();state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64)
 OAUTH['pending']=(state,verifier,time.monotonic()+300)
 challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
 return {'url':'https://accounts.google.com/o/oauth2/v2/auth?'+urllib.parse.urlencode(dict(client_id=client['client_id'],redirect_uri=REDIRECT,response_type='code',scope='https://www.googleapis.com/auth/youtube.upload',state=state,code_challenge=challenge,code_challenge_method='S256',prompt='select_account'))}
def auth_finish(query):
 pending=OAUTH.get('pending')
 if not pending or pending[2]<time.monotonic() or not secrets.compare_digest(query.get('state',[''])[0],pending[0]):raise ValueError()
 OAUTH.pop('pending');c=google_client()
 form=dict(client_id=c['client_id'],client_secret=c.get('client_secret',''),redirect_uri=REDIRECT,grant_type='authorization_code',code=query['code'][0],code_verifier=pending[1])
 with urllib.request.urlopen('https://oauth2.googleapis.com/token',urllib.parse.urlencode(form).encode(),timeout=20) as r:data=json.load(r)
 OAUTH['youtube']=(data['access_token'],time.monotonic()+int(data['expires_in'])-30)

def send_reviewed(body):
 clip,p=clip_path(body['id'])
 if clip['status']!='aprovado' or body.get('confirmed') is not True:raise ValueError('Aprove o corte e confirme o destino antes de enviar.')
 try:import requests
 except ImportError:raise ValueError('Execute INSTALAR.bat para completar as dependências de publicação.')
 network=body['network'];size=p.stat().st_size
 def require(key):
  v=os.getenv(key)
  if not v:raise ValueError('Configure '+key+' localmente com as credenciais do aplicativo autorizado.')
  return v
 def check(r):
  if not 200<=r.status_code<300:raise ValueError('A plataforma recusou a operação (HTTP '+str(r.status_code)+'). Confira conta e permissões antes de repetir.')
  return r
 def post(url,token,data,extra=None):
  return check(requests.post(url,json=data,headers={'Authorization':'Bearer '+token,**(extra or {})},timeout=35,allow_redirects=False))
 try:
  if network=='YouTube':
   token,expiry=OAUTH.get('youtube',('',0))
   if expiry<=time.monotonic():raise ValueError('Conecte o YouTube em Configurações antes de enviar.')
   r=post('https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status',token,{'snippet':{'title':body['title'][:100],'description':body['caption'][:4500]},'status':{'privacyStatus':'private'}},{'X-Upload-Content-Length':str(size),'X-Upload-Content-Type':'video/mp4'})
   url=r.headers['Location'];u=urllib.parse.urlparse(url)
   if u.scheme!='https' or not (u.hostname or '').endswith('.googleapis.com'):raise ValueError('Destino de envio inesperado.')
   with p.open('rb') as f:check(requests.put(url,data=f,headers={'Content-Type':'video/mp4'},timeout=180,allow_redirects=False))
   return {'message':'Vídeo enviado como privado ao YouTube. Confira no Studio.'}
  if network=='TikTok':
   token=require('CORTES_TIKTOK_TOKEN');chunk=min(size,10*1024*1024);count=size//chunk
   response=post('https://open.tiktokapis.com/v2/post/publish/inbox/video/init/',token,{'source_info':dict(source='FILE_UPLOAD',video_size=size,chunk_size=chunk,total_chunk_count=count)}).json()
   url=response['data']['upload_url']
   if not url.startswith('https://'):raise ValueError('Destino inválido')
   with p.open('rb') as f:
    for i in range(count):
     a=f.tell();buf=f.read(chunk if i<count-1 else size-a)
     check(requests.put(url,data=buf,headers={'Content-Type':'video/mp4','Content-Range':f'bytes {a}-{a+len(buf)-1}/{size}'},timeout=120,allow_redirects=False))
   return {'message':'Envio concluído. Confira a caixa de entrada do TikTok para finalizar a postagem.'}
  if network=='Instagram':
   token=require('CORTES_IG_TOKEN');uid=require('CORTES_IG_USER_ID');url=body.get('video_url','')
   if not uid.isdigit() or not url.startswith('https://'):raise ValueError('Informe a URL HTTPS pública do MP4 aprovado e o ID da conta profissional.')
   base='https://graph.instagram.com/v23.0/'+uid
   container=post(base+'/media',token,dict(media_type='REELS',video_url=url,caption=body['caption'][:2200])).json()['id']
   for _ in range(15):
    time.sleep(4)
    state=check(requests.get('https://graph.instagram.com/v23.0/'+container,params={'fields':'status_code'},headers={'Authorization':'Bearer '+token},timeout=15,allow_redirects=False)).json()['status_code']
    if state=='FINISHED':break
    if state in ('ERROR','EXPIRED'):raise ValueError('Instagram não processou o arquivo informado.')
   else:raise ValueError('Processamento ainda pendente. Nenhum pedido de publicação enviado.')
   post(base+'/media_publish',token,dict(creation_id=container)).json()['id']
   return {'message':'Publicação aceita pelo Instagram.'}
  raise ValueError('Destino inválido')
 except (requests.RequestException,KeyError):raise ValueError('Resposta incompleta da plataforma. Verifique a conta antes de tentar novamente.')

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send(self,obj,code=200):
  body=json.dumps(obj,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_HEAD(self):self.do_GET()
 def serve_video(self,p):
  size=p.stat().st_size;start=0;end=size-1;partial=False
  header=self.headers.get('Range')
  if header:
   m=re.fullmatch(r'bytes=(\d*)-(\d*)',header.strip())
   if m and (m[1] or m[2]):
    if m[1]:start=int(m[1]);end=min(size-1,int(m[2])) if m[2] else size-1
    else:start=max(0,size-int(m[2]))
    partial=True
   if not m or not (m[1] or m[2]) or start>=size or end<start:
    self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.send_header('Content-Length','0');self.end_headers();return
  self.send_response(206 if partial else 200);self.send_header('Content-Type','video/mp4');self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(max(0,end-start+1)))
  if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
  self.end_headers()
  if self.command=='HEAD':return
  try:
   with p.open('rb') as f:
    f.seek(start);remaining=end-start+1
    while remaining>0:
     chunk=f.read(min(256*1024,remaining))
     if not chunk:break
     self.wfile.write(chunk);remaining-=len(chunk)
  except (BrokenPipeError,ConnectionResetError):pass
 def do_GET(self):
  if self.headers.get('Host') not in ('127.0.0.1:8765','localhost:8765'):return self.send({'error':'Host inválido'},403)
  path=urllib.parse.urlparse(self.path).path
  if path=='/oauth/google':
   try:
    auth_finish(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query));self.send({'message':'YouTube conectado nesta sessão. Volte ao Cortes Studio.'})
   except Exception:self.send({'error':'Autorização não concluída. Inicie novamente pelo aplicativo.'},400)
   return
  if path=='/':
   body=(ROOT/'templates'/'index.html').read_text(encoding='utf-8').replace('__TOKEN__',TOKEN).encode();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body)
  elif path=='/api/state':
   with db() as c:self.send({'version':VERSION,'config':config(),'jobs':[dict(r) for r in c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 300')],'clips':[dict(r) for r in c.execute('SELECT * FROM clips ORDER BY id DESC LIMIT 2000')], 'analyses':[dict(r) for r in c.execute('SELECT * FROM analyses ORDER BY rowid DESC LIMIT 100')],'progress':progress_snapshot(),'events':[dict(r) for r in c.execute('SELECT * FROM events ORDER BY id DESC LIMIT 15')]})
  elif path.startswith('/api/timeline/'):
   try:self.send(timeline(int(path.rsplit('/',1)[-1])))
   except Exception as e:self.send({'error':str(e)},400)
  elif path.startswith('/thumb/'):
   try:
    j=int(path.split('/')[-1]);p=DATA/str(j)/'miniatura.jpg'
    if not p.exists():
     with THUMB_LOCK:
      if not p.exists():
       p.parent.mkdir(exist_ok=True);p.write_bytes(preview_frame(source_for(j),0))
    body=p.read_bytes();self.send_response(200);self.send_header('Content-Type','image/jpeg');self.end_headers();self.wfile.write(body)
   except Exception:self.send({'error':'Miniatura indisponível'},404)
  elif path.startswith('/frame/'):
   try:
    j=int(path.split('/')[-1]);t=float(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('t',['0'])[0]);src=source_for(j)
    body=preview_frame(src,t)
    self.send_response(200);self.send_header('Content-Type','image/jpeg');self.end_headers();self.wfile.write(body)
   except Exception as e:self.send({'error':str(e)},400)
  elif path.startswith(('/srt/','/bundle/')):
   try:
    ids=[int(x) for x in path.split('/')[-1].split(',')]
    if not 1<=len(ids)<=100:raise ValueError()
    with tempfile.SpooledTemporaryFile(max_size=8000000) as f:
     if path.startswith('/srt/'):
      subtitle=clip_path(ids[0])[1].parent/'legendas.srt'
      f.write(subtitle.read_bytes());name='legendas.srt'
     else:
      name='cortes.zip'
      with zipfile.ZipFile(f,'w') as z:
       for cid in ids:
        r,p=clip_path(cid);z.write(p,f'corte-{cid}.mp4')
        for item in p.parent.glob('postagem-*.txt'):z.write(item,f'{cid}/{item.name}')
        if (p.parent/'legendas.srt').exists():z.write(p.parent/'legendas.srt',f'corte-{cid}.srt')
     self.send_response(200);self.send_header('Content-Disposition','attachment; filename='+name);self.send_header('Content-Length',str(f.tell()));self.end_headers();f.seek(0);shutil.copyfileobj(f,self.wfile)
   except (ValueError,OSError):self.send({'error':'Arquivo indisponível. Gere uma nova versão do corte.'},404)
  elif path.startswith('/video/'):
   try:
    cid=int(path.split('/')[-1])
    with db() as c:r=c.execute('SELECT file FROM clips WHERE id=?',(cid,)).fetchone()
    p=(ROOT/'saida'/r['file']).resolve()
    if not p.is_relative_to((ROOT/'saida').resolve()):raise ValueError()
    self.serve_video(p)
   except (ValueError,TypeError,FileNotFoundError):self.send({'error':'Vídeo não encontrado'},404)
  else:self.send({'error':'Não encontrado'},404)
 def do_POST(self):
  if self.headers.get('Host') not in ('127.0.0.1:8765','localhost:8765') or self.headers.get('X-Token')!=TOKEN:return self.send({'error':'Acesso negado'},403)
  try:
   n=int(self.headers.get('Content-Length','0'))
   if not 0<n<200000:raise ValueError('Pedido inválido')
   body=json.loads(self.rfile.read(n));action=body['action']
   if action=='auth':return self.send(auth_start())
   if action=='logout':
    OAUTH.clear();return self.send({'message':'Sessão local encerrada.'})
   if action=='publish':return self.send(send_reviewed(body))
   if action=='detect':return self.send(framing_suggestion(int(body['id']),float(body['t']),body.get('duo')))
   if action=='control':return self.send(control(int(body['id']),body['command']))
   if action=='edit_info':return self.send(edit_info(body['clip_id']))
   if action=='install_cv':
    if sys.prefix==sys.base_prefix:raise ValueError('Use INICIAR.bat para ativar o ambiente do aplicativo.')
    run([sys.executable,'-m','pip','install','--only-binary=:all:','--no-deps','opencv-python-headless==4.11.0.86'],240)
    install_detector()
    return self.send({'message':'Detecção instalada. Tente sugerir o enquadramento.'})
   if action=='config':

    with CONFIG_LOCK:
     cfg=config()
     for k in ('monitor','paused'):
      if k in body:cfg[k]=bool(body[k])
     if 'render' in body:cfg['render']=validate_render(body['render'])
     if 'speed' in body:
      if body['speed'] not in ('fast','quality'):raise ValueError('Modo inválido')
      cfg['speed']=body['speed']
     if 'watermark' in body:cfg['watermark']=validate_render({'watermark':body['watermark']})['watermark']
     for k,lo,hi in [('max_source_minutes',1,1440),('max_sources_per_day',1,100),('clips_per_video',1,20),('poll_minutes',5,1440)]:
      if k in body:
       v=int(body[k])
       if not lo<=v<=hi:raise ValueError('Valor fora do limite: '+k)
       cfg[k]=v
     if 'active_profile' in body:
      if body['active_profile'] not in [p['id'] for p in cfg['profiles']]:raise ValueError('Perfil inválido')
      cfg['active_profile']=body['active_profile']
     if 'new_profile' in body:
      import re
      p=body['new_profile'];name=str(p['name']).strip()[:80];channel=str(p.get('channel_id','')).strip();credit=str(p.get('credit','')).strip()[:150] or name
      if not name or not credit:raise ValueError('Preencha nome e crédito')
      if channel and not re.fullmatch(r'UC[A-Za-z0-9_-]{22}',channel):raise ValueError('ID de canal inválido: use UC seguido de 22 caracteres, ou deixe vazio para arquivos locais/links.')
      pid=secrets.token_hex(8);cfg['profiles'].append({'id':pid,'name':name,'channel_id':channel,'credit':credit});cfg['active_profile']=pid
     if 'render' in body:
      cfg.setdefault('brands',{})[cfg['active_profile']]=cfg['render']
     tmp=CFG.with_suffix('.tmp');tmp.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(CFG)
   elif action=='updates':
    import updater
    result=updater.check(ROOT)
    if result.get('ready'):UPDATE_REQUEST.set();WAKE.set()
    return self.send(result)
   elif action=='add':
    url=normalize_url(body['url']);add(url,'Gravação '+url.rsplit('/',1)[-1])
   elif action=='remove_source':return self.send(remove_source(int(body['id']),bool(body.get('delete_download',False))))
   elif action=='restore_source':
    with db() as c:c.execute('UPDATE jobs SET archived=0 WHERE id=?',(int(body['id']),))
   elif action=='framing':
    o=validate_render(body['render']);value={'cam':o['cam'],'game':o['game'],'confirmed':bool(body.get('confirmed'))}
    with db() as c:c.execute('UPDATE jobs SET framing=? WHERE id=?',(json.dumps(value),int(body['id'])))
   elif action=='caption':
    return self.send(make_post(int(body['id']),body['network'],body.get('topic',''),body.get('variant',0)))
   elif action in ('edit','generate','prepare','continue','analyze_chat'):
    return self.send(queue_request(body))
   elif action=='retry':
    with db() as c:c.execute("UPDATE jobs SET status='fila',error='' WHERE id=? AND status IN ('erro','interrompido')",(int(body['id']),))
   elif action in ('approve','reject','restore'):
    with db() as c:c.execute('UPDATE clips SET status=? WHERE id=?',('aprovado' if action=='approve' else ('revisao' if action=='restore' else 'rejeitado'),int(body['id'])))
   else:raise ValueError('Ação desconhecida')
   WAKE.set();self.send({'ok':True})
  except Exception as e:self.send({'error':str(e)},400)

if __name__=='__main__':
 init();server=ThreadingHTTPServer(('127.0.0.1',8765),Handler)
 threading.Thread(target=worker,daemon=True).start()
 print('Cortes Studio: http://127.0.0.1:8765 — mantenha esta janela aberta.')
 if '--no-browser' not in sys.argv:webbrowser.open('http://127.0.0.1:8765')
 try:server.serve_forever()
 except KeyboardInterrupt:STOP.set();server.server_close()
