"""Cortes Studio — local workers. Python 3.11+."""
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
VERSION='0.12.3'
HOMOLOGATION='--homologar' in sys.argv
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
class _ClosingConnection(sqlite3.Connection):
 def __exit__(self,*exc):
  try:return super().__exit__(*exc)
  finally:self.close()
def db():
 c=sqlite3.connect(DATA/'fila.sqlite',timeout=30,factory=_ClosingConnection); c.row_factory=sqlite3.Row; return c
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
  if 'created_at' not in columns:c.execute('ALTER TABLE clips ADD COLUMN created_at TEXT')
  c.executescript('''
   CREATE INDEX IF NOT EXISTS idx_creation ON clips(created_at);
   CREATE INDEX IF NOT EXISTS idx_job ON clips(job,start,end);
   CREATE INDEX IF NOT EXISTS idx_series ON clips(series_id,part);
   CREATE TRIGGER IF NOT EXISTS clip_clock AFTER INSERT ON clips WHEN NEW.created_at IS NULL
   BEGIN UPDATE clips SET created_at=CURRENT_TIMESTAMP WHERE id=NEW.id; END;
   CREATE TABLE IF NOT EXISTS versions(version TEXT PRIMARY KEY,installed TEXT DEFAULT CURRENT_TIMESTAMP);
  ''')
 distribution_init()
 growth_init()
 radar_init()
 campaign_init()
 with db() as c:c.execute('INSERT OR IGNORE INTO versions(version) VALUES(?)',(VERSION,))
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
  return [dict(r) for r in c.execute('SELECT start,end FROM clips WHERE job IN ('+','.join('?' for _ in ids)+') ORDER BY id',ids)]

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
def clean(s):return s.replace('\r',' ').replace('\\','/').replace('{','').replace('}','').replace('\n',' ')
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
 if o['cta']:
  y=310 if o['level']>50 else 940
  lines.append('Dialogue: 2,'+ass_time(max(0,end-start-4))+','+ass_time(end-start)+r',Default,,0,0,0,,{\an5\pos(360,'+str(y)+r')\fs34\bord4}'+clean(o['cta']))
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
 return {**extras(o),'cta':' '.join(str(o.get('cta','')).split())[:65],'presentation':mode,'hook':hook,'position':position,'mark_size':size,'opacity':opacity,'margin':margin,'layout':layout,'watermark':mark,'cam':box(o.get('cam',[0,0,.3,.3])),'game':box(o.get('game',[0,0,1,1]))}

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

# O tamanho e a data fazem parte da chave para invalidar uma gravação substituída.
import functools
_decode_preview=preview_frame
@functools.lru_cache(maxsize=8)
def _cached_preview(path,t,fingerprint):
 return _decode_preview(path,t)

def preview_frame(src,t):
 path=Path(src).resolve()
 try:
  meta=path.stat()
 except OSError:
  return _decode_preview(src,t)
 return _cached_preview(path,t,(meta.st_size,meta.st_mtime_ns,meta.st_ctime_ns,meta.st_ino))


def make_post(cid,network,topic='',variant=0,persist=True):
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
 if not persist:return result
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
      guarded_update(updater)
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
# Automation control and account-independent limits. No tokens in this configuration.
def automation_config():
 return {'mode':'manual','daily':5,'interval':30,'reserve':2,**config().get('automation',{})}

def automation_save(b):
 mode=b['mode'];daily=int(b['daily']);interval=int(b['interval']);reserve=int(b.get('reserve',2))
 if mode not in ('manual','semi','auto') or not 1<=daily<=100 or not 15<=interval<=1440 or not 1<=reserve<=200:
  raise ValueError('Confira o modo, limite diário (1–100), intervalo (15–1440 min) e reserva (1–200 GB).')
 with CONFIG_LOCK:
  cfg=config();cfg['automation']=dict(mode=mode,daily=daily,interval=interval,reserve=reserve)
  atomic_json(CFG,cfg)
 return {'message':'Preferências salvas. A publicação continua exigindo aprovação.'}

def production_today():
 with db() as c:return c.execute("SELECT COUNT(*) FROM clips WHERE created_at>=datetime('now','-3 hours','start of day','+3 hours')").fetchone()[0]

def auto_room():
 if config()['paused'] or shutil.disk_usage(ROOT).free<automation_config()['reserve']*1024**3:return 0
 with db() as c:pending=c.execute("SELECT id FROM jobs WHERE status IN ('fila','baixando','preparando','transcrevendo','editando','pausado')").fetchall()
 free=automation_config()['daily']-production_today()
 for j, in pending:
  try:free-=int(json.loads((DATA/str(j)/'request.json').read_text(encoding='utf8'))['count'])
  except (OSError,KeyError,ValueError):free-=1
 return max(0,free)

def bulk_approval(ids):
 ids=set(map(int,ids))
 if not 1<=len(ids)<=100:raise ValueError('Selecione de 1 a 100 cortes.')
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  for cid in ids:
   if c.execute("UPDATE clips SET status='aprovado' WHERE id=? AND status IN ('revisao','aprovado')",(cid,)).rowcount!=1:
    raise ValueError('Seleção indisponível. Restaure os cortes rejeitados antes de aprovar.')
 return {'message':f'{len(ids)} corte(s) aprovado(s). Escolha os destinos.'}

def pro_state():
 return dict(automation=automation_config(),today=production_today(),accounts=social_accounts(),distribution=distribution_state(),growth=growth_state(),radar=radar_state())

PRO_LOCKS=[threading.Lock() for i in range(5)]
AUTO_PRODUCTION=threading.Lock()
def background_task(i,name,tick,interval):
 while not STOP.is_set():
  try:
   with PRO_LOCKS[i]:
    if i in (0,3,4):tick()
    elif automation_config()['mode']!='manual':
     with AUTO_PRODUCTION:tick()
  except Exception as e:
   log(name,'Sincronização adiada ('+type(e).__name__+'). Confira conexões e configurações.')
  STOP.wait(interval)

def start_automation():
 for i,(label,task,period) in enumerate([('Calendário',distribution_tick,15),('Crescimento',growth_tick,60),('Radar',radar_tick,60),('Campanhas TikTok',campaign_tick,30),('Radar de nichos',campaign_radar_tick,600)]):
  threading.Thread(target=background_task,args=(i,label,task,period),daemon=True).start()

def guarded_update(updater):
 import contextlib
 with contextlib.ExitStack() as stack:
  for lock in PRO_LOCKS:stack.enter_context(lock)
  stack.enter_context(CONFIG_LOCK)
  updater.apply(ROOT)
  log('Coordenador','Atualização aplicada entre trabalhos. Reiniciando.')
  os.execv(sys.executable,[sys.executable,str(ROOT/'app.py'),'--no-browser'])


# Transport for approved clips. Never return tokens, raw response bodies or upload URLs.
import datetime as _dt
_SOC_LOCK=threading.RLock()
_YT='https://www.googleapis.com/youtube/v3/'
_TT='https://open.tiktokapis.com/v2/'
_FB='https://graph.facebook.com/v27.0/'
_IG='https://graph.instagram.com/v27.0/'
class SocialRetry(ValueError):pass
class _Denied(ValueError):pass

def _vault(data,encrypt):
 import ctypes as ct
 from ctypes import wintypes as wt
 class Blob(ct.Structure):
  _fields_=[('size',wt.DWORD),('ptr',ct.c_void_p)]
 buf=ct.create_string_buffer(data)
 source=Blob(len(data),ct.addressof(buf));out=Blob()
 fn=ct.windll.crypt32.CryptProtectData if encrypt else ct.windll.crypt32.CryptUnprotectData
 if not fn(ct.byref(source),None,None,None,None,1,ct.byref(out)):raise ValueError('Falha ao acessar a proteção de credenciais do Windows.')
 try:return ct.string_at(out.ptr,out.size)
 finally:ct.windll.kernel32.LocalFree(ct.c_void_p(out.ptr))

def _profiles():
 with _SOC_LOCK:
  if 'accounts' not in OAUTH:
   path=DATA/'social.dpapi'
   if os.name=='nt' and path.is_file():
    try:OAUTH['accounts']=json.loads(_vault(path.read_bytes(),False))
    except Exception:raise ValueError('Credenciais protegidas inacessíveis. Abra com o usuário do Windows que conectou as contas.') from None
   else:OAUTH['accounts']={}
  return OAUTH['accounts']

def _local_secrets():
 # This separate vault keeps API keys out of config.json, SQLite and browser state.
 with _SOC_LOCK:
  if 'local_secrets' not in OAUTH:
   path=DATA/'credentials.dpapi'
   if os.name=='nt' and path.is_file():
    try:OAUTH['local_secrets']=json.loads(_vault(path.read_bytes(),False))
    except Exception:raise ValueError('Cofre de credenciais inacessível. Use a conta Windows original.') from None
   else:OAUTH['local_secrets']={}
  return OAUTH['local_secrets']

def _secret(key):
 with _SOC_LOCK:return _local_secrets().get(key) or os.getenv(key,'')

def _save_secrets(values):
 with _SOC_LOCK:
  new={k:v for k,v in {**_local_secrets(),**values}.items() if v}
  if os.name=='nt':
   dst=DATA/'credentials.dpapi';stage=dst.with_suffix('.tmp')
   stage.write_bytes(_vault(json.dumps(new).encode(),True));stage.replace(dst)
  OAUTH['local_secrets']=new

def _credential_text(value):
 value=str(value or '').strip()
 if not value or len(value)>8192 or any(ch.isspace() for ch in value):
  raise ValueError('Preencha a credencial sem espaços.')
 return value

def _save_social():
 if os.name=='nt':
  dst=DATA/'social.dpapi';stage=dst.with_suffix('.tmp')
  stage.write_bytes(_vault(json.dumps(_profiles()).encode(),True));stage.replace(dst)

def social_logout():
 with _SOC_LOCK:
  for key in list(_profiles()):
   if key.startswith('youtube:'):del _profiles()[key]
  OAUTH.pop('pending',None);_save_social()

def social_accounts():
 with _SOC_LOCK:
  items=[]
  for aid,entry in _profiles().items():
   row={k:entry[k] for k in ('id','name','network','status','permissions','last_sync','can_upload','avatar') if k in entry}
   if entry.get('env'):
    token=_secret(entry['env'])
    if not token or entry.get('digest')!=hashlib.sha256(token.encode()).hexdigest():row['status']='renovar'
   elif entry.get('expires',0)<=time.time() and not entry.get('refresh'):row['status']='renovar'
   if entry['network']=='tiktok' and 'scopes' in entry:row['can_upload']='video.upload' in entry['scopes']
   items.append(row)
  return items

def _social_http(method,url,token='',safe=False,**kwargs):
 import requests
 headers=kwargs.pop('headers',{})
 if token:headers.setdefault('Authorization','Bearer '+token)
 try:r=requests.request(method,url,headers=headers,timeout=(10,180 if method=='PUT' or 'rupload.' in url else 30),allow_redirects=False,**kwargs)
 except requests.RequestException:raise (SocialRetry if safe else ValueError)('Sem resposta da rede. Confira o destino antes de repetir.') from None
 if r.status_code==401:raise _Denied('Autorização expirada. Reconecte a conta.')
 if not 200<=r.status_code<300:
  cls=SocialRetry if safe and (r.status_code==429 or r.status_code>=500) else ValueError
  raise cls('A plataforma recusou o pedido (HTTP '+str(r.status_code)+'). Verifique permissões, formatos e cotas.')
 return r

def _social_json(*args,**kwargs):
 try:result=_social_http(*args,**kwargs).json()
 except (SocialRetry,_Denied):raise
 except ValueError as e:
  if type(e) is ValueError:raise
  raise ValueError('Resposta inválida da rede social.') from None
 if not isinstance(result,dict):raise ValueError('Resposta inválida da rede social.')
 error=result.get('error')
 if error and (not isinstance(error,dict) or error.get('code')!='ok'):raise ValueError('A rede recusou a operação. Confira a autorização e a cota.')
 return result

def _connect(network,uid,name,permission,avatar='',**private):
 if not re.fullmatch('[a-zA-Z0-9_-]{1,180}',str(uid)):raise ValueError('ID de conta inválido')
 aid=network+':'+str(uid)
 with _SOC_LOCK:
  _profiles()[aid]=dict(id=aid,network=network,uid=str(uid),name=str(name)[:100],permissions=permission,status='conectada',avatar=avatar if str(avatar).startswith('https://') else '',can_upload=network!='instagram' or private.get('graph')==_FB,last_sync=int(time.time()),**private)
  _save_social()
 return aid

def auth_start():
 client=google_client();state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64)
 OAUTH['pending']=(state,verifier,time.monotonic()+300)
 challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
 scopes=' '.join('https://www.googleapis.com/auth/youtube.'+x for x in ['upload','readonly'])
 return {'url':'https://accounts.google.com/o/oauth2/v2/auth?'+urllib.parse.urlencode(dict(client_id=client['client_id'],redirect_uri=REDIRECT,response_type='code',scope=scopes,state=state,code_challenge=challenge,code_challenge_method='S256',prompt='consent select_account',access_type='offline'))}

def _google_token(**form):
 c=google_client()
 return _social_json('POST','https://oauth2.googleapis.com/token',safe=True,data=dict(client_id=c['client_id'],client_secret=c.get('client_secret',''),**form))

def auth_finish(query):
 with _SOC_LOCK:
  pending=OAUTH.get('pending')
  if not pending or pending[2]<time.monotonic() or not secrets.compare_digest(query.get('state',[''])[0],pending[0]):raise ValueError()
  OAUTH.pop('pending')
 data=_google_token(redirect_uri=REDIRECT,grant_type='authorization_code',code=query['code'][0],code_verifier=pending[1])
 token=data['access_token']
 channel=_social_json('GET',_YT+'channels',token,params=dict(mine='true',part='snippet'))['items'][0]
 sn=channel['snippet']
 return _connect('youtube',channel['id'],sn['title'],' '.join(s.split('/')[-1] for s in data.get('scope','').split()) or 'Canal identificado',sn.get('thumbnails',{}).get('default',{}).get('url',''),access=token,refresh=data.get('refresh_token'),expires=time.time()+int(data['expires_in'])-60)

TIKTOK_REDIRECT='http://127.0.0.1:8765/oauth/tiktok'
_TIKTOK_SCOPES=('user.info.basic','video.upload','video.list')

def tiktok_auth_start(body):
 key=_credential_text(body.get('client_key'));secret=_credential_text(body.get('client_secret'))
 scopes=['user.info.basic']
 if body.get('upload',True):scopes.append('video.upload')
 if body.get('metrics',True):scopes.append('video.list')
 state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64)
 with _SOC_LOCK:
  OAUTH['tiktok_pending']=dict(state=state,verifier=verifier,key=key,secret=secret,deadline=time.monotonic()+600)
 return {'url':'https://www.tiktok.com/v2/auth/authorize/?'+urllib.parse.urlencode(dict(client_key=key,response_type='code',scope=','.join(scopes),redirect_uri=TIKTOK_REDIRECT,state=state,code_challenge=hashlib.sha256(verifier.encode()).hexdigest(),code_challenge_method='S256'))}

def _tiktok_token(key,secret,**form):
 r=_social_http('POST',_TT+'oauth/token/',safe=True,data=dict(client_key=key,client_secret=secret,**form))
 try:
  data=r.json()
  if not isinstance(data,dict) or data.get('error') or not data.get('access_token') or int(data['expires_in'])<=0:raise ValueError()
  return data
 except (ValueError,KeyError,TypeError):raise _Denied('TikTok não autorizou a sessão. Confira o aplicativo, escopos e URI de retorno.') from None

def tiktok_auth_finish(query):
 with _SOC_LOCK:
  pending=OAUTH.get('tiktok_pending')
  if not pending or pending['deadline']<time.monotonic() or not secrets.compare_digest(query.get('state',[''])[0],pending['state']):raise ValueError('Sessão inválida ou expirada.')
  OAUTH.pop('tiktok_pending')
 if query.get('error') or not query.get('code'):raise ValueError('Autorização cancelada ou recusada.')
 data=_tiktok_token(pending['key'],pending['secret'],grant_type='authorization_code',redirect_uri=TIKTOK_REDIRECT,code=query['code'][0],code_verifier=pending['verifier'])
 granted=set(data.get('scope','').split(','))
 if 'user.info.basic' not in granted:raise ValueError('Permissão de identificação não autorizada.')
 user=_social_json('GET',_TT+'user/info/',data['access_token'],params={'fields':'open_id,display_name,avatar_url'})['data']['user']
 if data.get('open_id') and data['open_id']!=user['open_id']:raise _Denied('A conta retornada não corresponde à autorização.')
 scopes=sorted(granted.intersection(_TIKTOK_SCOPES))
 return _connect('tiktok',user['open_id'],user['display_name'],'Escopos: '+', '.join(scopes),user.get('avatar_url'),access=data['access_token'],refresh=data.get('refresh_token'),expires=time.time()+int(data['expires_in'])-60,client_key=pending['key'],client_secret=pending['secret'],scopes=scopes)

def _credential(aid):
 with _SOC_LOCK:
  a=_profiles().get(aid)
  if not a or a['status']!='conectada':raise ValueError('Reconecte esta conta em Contas conectadas.')
  a=dict(a)
 if a.get('env'):
  token=_secret(a['env'])
  if not token or a['digest']!=hashlib.sha256(token.encode()).hexdigest():raise ValueError('Sincronize os tokens locais para confirmar a conta de destino.')
  return a,token
 if a['expires']<=time.time():
  if not a.get('refresh'):raise _Denied('Reconecte a conta.')
  # Serialize refresh: TikTok rotates refresh tokens, so two simultaneous exchanges are unsafe.
  with _SOC_LOCK:
   if _profiles().get(aid)!=a:raise SocialRetry('A conexão mudou. Aguarde uma nova tentativa.')
   try:
    if a['network']=='tiktok':
     data=_tiktok_token(a['client_key'],a['client_secret'],grant_type='refresh_token',refresh_token=a['refresh'])
     if data.get('open_id') and data['open_id']!=a['uid']:raise _Denied('A conta retornada não corresponde à autorização.')
     if 'scope' in data:
      a['scopes']=sorted(set(data['scope'].split(',')).intersection(_TIKTOK_SCOPES))
      a['permissions']='Escopos: '+', '.join(a['scopes'])
    elif a['network']=='youtube':data=_google_token(grant_type='refresh_token',refresh_token=a['refresh'])
    else:raise _Denied('Reconecte a conta.')
   except SocialRetry:raise
   except ValueError:raise _Denied('Reconecte a conta em Contas conectadas.') from None
   a.update(access=data['access_token'],refresh=data.get('refresh_token') or a['refresh'],expires=time.time()+int(data['expires_in'])-60)
   _profiles()[aid]=a;_save_social()
 return a,a['access']

def _discover(env,token):
 private=dict(env=env,digest=hashlib.sha256(token.encode()).hexdigest())
 if env.startswith('CORTES_TIKTOK'):
  u=_social_json('GET',_TT+'user/info/',token,params={'fields':'open_id,display_name,avatar_url'})['data']['user']
  _connect('tiktok',u['open_id'],u['display_name'],'Perfil lido · requer video.upload e video.list',u.get('avatar_url'),**private)
 elif env.startswith('CORTES_IG'):
  u=_social_json('GET',_IG+'me',token,params={'fields':'user_id,username,profile_picture_url'})
  _connect('instagram',u['user_id'],u['username'],'Perfil lido · requer publicação e MP4 HTTPS',u.get('profile_picture_url'),graph=_IG,**private)
 else:
  u=_social_json('GET',_FB+'me',token,params={'fields':'id,name,category,picture'})
  if not u.get('category'):raise ValueError('Use o token de uma Página.')
  _connect('facebook',u['id'],u['name'],'Página lida · requer pages_manage_posts',u.get('picture',{}).get('data',{}).get('url',''),graph=_FB,**private)
  try:ig=_social_json('GET',_FB+'me',token,params={'fields':'instagram_business_account{id,username,profile_picture_url}'}).get('instagram_business_account')
  except ValueError:return
  if ig:_connect('instagram',ig['id'],ig['username'],'Perfil lido · requer instagram_content_publish',ig.get('profile_picture_url'),graph=_FB,**private)

def social_action(body):
 cmd=body['cmd']
 if cmd=='auth':return auth_start()
 if cmd=='tiktok_auth':return tiktok_auth_start(body)
 if cmd=='add_token':
  network=body.get('network')
  prefix={'instagram':'CORTES_IG_TOKEN','facebook':'CORTES_FB_TOKEN','tiktok':'CORTES_TIKTOK_TOKEN'}.get(network)
  if not prefix:raise ValueError('Rede inválida.')
  slot=int(body.get('slot',1))
  if not 1<=slot<=20:raise ValueError('Escolha um número de conta entre 1 e 20.')
  key=prefix+('' if slot==1 else '_'+str(slot));token=_credential_text(body.get('token'))
  # Validate the actual account before retaining the token. Do not return any private fields.
  _discover(key,token);_save_secrets({key:token})
  return {'message':'Perfil identificado. A publicação e as métricas dependem dos escopos autorizados.'}
 if cmd=='disconnect':
  with _SOC_LOCK:
   old=_profiles().pop(body['id'],None)
   if old and old.get('env') in _local_secrets() and not any(a.get('env')==old['env'] for a in _profiles().values()):_save_secrets({old['env']:None})
   _save_social()
  return {'message':'Conexão local removida. Para revogar o acesso, use a própria rede.'}
 if cmd!='sync':raise ValueError('Comando inválido.')
 count=0;errors=[]
 for key in sorted(set(os.environ)|set(_local_secrets())):
  if not re.fullmatch(r'CORTES_(?:IG|FB|TIKTOK)_TOKEN(?:_(?:[2-9]|1[0-9]|20))?',key) or not _secret(key):continue
  try:_discover(key,_secret(key));count+=1
  except Exception:
   errors.append(key)
   with _SOC_LOCK:
    for a in _profiles().values():
     if a.get('env')==key:a['status']='renovar'
    _save_social()
 return {'message':(f'{count} credencial(is) validada(s).' if count or errors else 'Configure CORTES_IG_TOKEN, CORTES_FB_TOKEN ou CORTES_TIKTOK_TOKEN no Windows e reinicie.')+(' Confira '+', '.join(errors) if errors else '')}

def _social_wrap(fn):
 @functools.wraps(fn)
 def wrapper(account_id,*args,**kwargs):
  try:
   a,token=_credential(account_id)
   result=fn(a,token,*args,**kwargs)
  except _Denied:
   with _SOC_LOCK:
    if account_id in _profiles():_profiles()[account_id]['status']='renovar';_save_social()
   raise
  except ValueError:raise
  except Exception:raise ValueError('Não foi possível confirmar a resposta da plataforma. Confira o perfil antes de repetir.') from None
  with _SOC_LOCK:
   if account_id in _profiles():_profiles()[account_id]['last_sync']=int(time.time())
  return result
 return wrapper

def _session_url(url,*domains):
 p=urllib.parse.urlsplit(url)
 if p.scheme!='https' or p.username is not None or p.port not in (443,None) or not any(p.hostname==x or (p.hostname or '').endswith('.'+x) for x in domains):raise ValueError('Host de upload inesperado.')
 return url

@_social_wrap
def social_publish(a,token,clip_id,caption,when_epoch,options):
 clip,p=clip_path(clip_id)
 if clip['status']!='aprovado':raise ValueError('Aprove o corte antes de enviar.')
 size=p.stat().st_size;net=a['network'];public=options.get('public') is True
 if not size or p.suffix.lower()!='.mp4':raise ValueError('MP4 inválido.')
 if not public and net in ('instagram','facebook'):raise ValueError('Confirme a publicação pública.')
 if when_epoch>time.time()+60 and not (net=='youtube' and public):raise ValueError('Aguarde o horário programado.')
 title=str(options.get('title') or clip['title'] or 'Corte').replace('<','').replace('>','')[:100]
 if net=='youtube':
  status={'privacyStatus':'public' if public else 'private'}
  if public and when_epoch>time.time()+60:status=dict(privacyStatus='private',publishAt=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(when_epoch)))
  r=_social_http('POST','https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status',token,safe=True,json=dict(snippet=dict(title=title,description=caption.replace('<','').replace('>','')[:4500]),status=status),headers={'X-Upload-Content-Length':str(size),'X-Upload-Content-Type':'video/mp4'})
  url=_session_url(r.headers['Location'],'googleapis.com')
  with p.open('rb') as f:data=_social_json('PUT',url,token,data=f,headers={'Content-Type':'video/mp4'})
  vid=data['id'];native=data.get('status',{}).get('publishAt')
  return dict(remote_id=vid,status='nativo' if native else ('processando' if public else 'enviado'),url='https://youtu.be/'+vid)
 if net=='tiktok':
  if 'scopes' in a and 'video.upload' not in a['scopes']:raise ValueError('Autorize video.upload antes de enviar rascunhos ao TikTok.')
  chunk=min(size,10*1024*1024);count=size//chunk
  r=_social_json('POST',_TT+'post/publish/inbox/video/init/',token,json={'source_info':dict(source='FILE_UPLOAD',video_size=size,chunk_size=chunk,total_chunk_count=count)})['data']
  url=_session_url(r['upload_url'],'tiktokapis.com','tiktok.com')
  with p.open('rb') as f:
   for i in range(count):
    start=f.tell();buf=f.read(chunk if i<count-1 else size-start)
    _social_http('PUT',url,data=buf,headers={'Content-Type':'video/mp4','Content-Range':f'bytes {start}-{start+len(buf)-1}/{size}'})
  return dict(status='enviado',remote_id=r['publish_id'])
 base=a['graph']+a['uid']
 def upload(url):
  with p.open('rb') as f:
   r=_social_json('POST',_session_url(url,'rupload.facebook.com'),headers={'Authorization':'OAuth '+token,'offset':'0','file_size':str(size),'Content-Type':'application/octet-stream'},data=f)
   if r.get('success') is not True:raise ValueError('Envio não confirmado pela Meta.')
 if net=='facebook':
  url=base+'/video_reels'
  r=_social_json('POST',url,token,data=dict(upload_phase='start'));vid=r['video_id'];upload(r['upload_url'])
  r=_social_json('POST',url,token,data=dict(upload_phase='finish',video_id=vid,video_state='PUBLISHED',description=caption[:2200],title=title))
  if not r.get('success'):raise ValueError('Publicação não confirmada pela Página.')
  return dict(status='processando',remote_id=vid)
 if net!='instagram':raise ValueError('Rede inválida.')
 info=dict(media_type='REELS',caption=caption[:2200])
 if a['can_upload']:info.update(upload_type='resumable')
 else:
  url=urllib.parse.urlsplit(options.get('video_url',''))
  if url.scheme!='https' or not url.hostname or url.username:raise ValueError('Informe o MP4 aprovado em HTTPS público.')
  info.update(video_url=url.geturl())
 container=_social_json('POST',base+'/media',token,json=info);cid=container['id']
 if a['can_upload']:upload(container.get('uri','https://rupload.facebook.com/ig-api-upload/v27.0/'+cid))
 for i in range(5):
  if i:time.sleep(60)
  state=_social_json('GET',a['graph']+cid,token,params={'fields':'status_code'})['status_code']
  if state=='FINISHED':break
  if state in ('ERROR','EXPIRED'):raise ValueError('Instagram não processou o MP4.')
 else:raise ValueError('Processamento pendente após 4 minutos. Publicação não solicitada.')
 vid=_social_json('POST',base+'/media_publish',token,json={'creation_id':cid})['id']
 return dict(status='publicado',remote_id=vid)

@_social_wrap
def social_metrics(a,token,remote_id):
 net=a['network'];vid=str(remote_id);m={}
 def get(url,**params):return _social_json('GET',url,token,safe=True,params=params)
 def optional(url,**params):
  try:return get(url,**params)
  except ValueError:return {}
 def counts(obj,**fields):
  for k,v in fields.items():
   if str(obj.get(v)).isdigit():m[k]=int(obj[v])
 def published(t):
  if t:m['published_at']=int(_dt.datetime.fromisoformat(t).timestamp())
 if net=='youtube':
  item=get(_YT+'videos',id=vid,part='snippet,status,statistics')['items'][0]
  if item['snippet']['channelId']!=a['uid']:raise ValueError('Canal divergente')
  st=item['status']
  if st['privacyStatus']!='public' or st['uploadStatus']!='processed':return dict(status='processando')
  published(item['snippet']['publishedAt']);m['status']='publicado'
  counts(item['statistics'],views='viewCount',likes='likeCount',comments='commentCount')
  comments=optional(_YT+'commentThreads',videoId=vid,part='snippet',order='time',textFormat='plainText',maxResults=100)
  if 'items' in comments:
   rows=[row['snippet']['topLevelComment']['snippet'] for row in comments['items']]
   m['comment_list']=[dict(author=row.get('authorChannelId',{}).get('value'),text=row.get('textDisplay','')) for row in rows if row.get('authorChannelId',{}).get('value')!=a['uid']]
 elif net=='tiktok':
  r=_social_json('POST',_TT+'post/publish/status/fetch/',token,json={'publish_id':vid})['data']
  ids=r.get('publicaly_available_post_id') or r.get('publicly_available_post_id') or []
  if r['status']=='FAILED':raise ValueError('TikTok recusou o arquivo.')
  if r['status']!='PUBLISH_COMPLETE' or not ids:return dict(status='enviado')
  m['status']='publicado'
  try:item=_social_json('POST',_TT+'video/query/',token,params={'fields':'id,create_time,view_count,like_count,comment_count,share_count'},json={'filters':{'video_ids':[str(ids[0])]}})['data']['videos'][0]
  except (ValueError,KeyError,IndexError):return m
  m['published_at']=int(item['create_time'])
  counts(item,views='view_count',likes='like_count',comments='comment_count',shares='share_count')
 else:
  if not vid.isdigit():raise ValueError('ID de mídia inválido.')
  base=a['graph']+vid
  if net=='instagram':
   info=get(base,fields='timestamp,like_count,comments_count')
   published(info.get('timestamp'));m['status']='publicado'
   counts(info,likes='like_count',comments='comments_count')
   for insight in optional(base+'/insights',metric='views,reach,shares,ig_reels_avg_watch_time').get('data',[]):
    v=insight.get('values',[{}])[0].get('value')
    if type(v) in (int,float):
     if insight['name']=='ig_reels_avg_watch_time':m['average_watch_seconds']=v/1000
     elif insight['name'] in ('views','reach','shares'):m[insight['name']]=v
   comments=optional(base+'/comments',fields='from,text',limit=100)
  else:
   info=get(base,fields='status,created_time')
   if info['status'].get('publishing_phase',{}).get('status')!='complete':return dict(status='processando')
   m['status']='publicado';published(info.get('created_time'))
   extra=optional(base,fields='views,likes.limit(0).summary(true),comments.limit(0).summary(true)')
   counts(extra,views='views')
   for k in ('likes','comments'):counts(extra.get(k,{}).get('summary',{}),**{k:'total_count'})
   comments=optional(base+'/comments',fields='from,message',limit=100)
  if 'data' in comments:m['comment_list']=[dict(author=row.get('from',{}).get('id'),text=row.get('text') or row.get('message','')) for row in comments['data'] if row.get('from',{}).get('id')!=a['uid']]
 return m

def send_reviewed(body):
 clip,p=clip_path(body['id'])
 if clip['status']!='aprovado' or body.get('confirmed') is not True:raise ValueError('Aprove o corte e confirme o destino antes de enviar.')
 raise ValueError('Use a Central de distribuição para confirmar a conta e evitar envios duplicados.')


# Distribution dates are UNIX seconds. The fixed BRT offset works without
# installing tzdata on Windows. Revisit if Brazil reinstates daylight saving.
import datetime as _dt
_BRT=_dt.timezone(_dt.timedelta(hours=-3))
_DIST_SOURCE='https://buffer.com/resources/best-time-to-post-social-media/'
_DIST_SLOTS={
 'instagram':('Instagram',[18,9],'Dias úteis • referência geral do Instagram.'),
 'facebook':('Instagram',[8,9,10,11,12],'Dias úteis • referência geral do Facebook.'),
 'youtube':('YouTube',[16,17,18,19],'Shorts • sexta e sábado.'),
 'tiktok':('TikTok',[18,19,20,21,22,23],'Teste também manhãs no fim de semana. O envio cria rascunho.')}
def distribution_init():
 with db() as c:
  c.executescript("""
   CREATE TABLE IF NOT EXISTS publications(
    id INTEGER PRIMARY KEY,clip_id INTEGER NOT NULL,account_id TEXT NOT NULL,network TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'agendado',caption TEXT DEFAULT '',title TEXT DEFAULT '',
    scheduled INTEGER NOT NULL,remote_id TEXT DEFAULT '',url TEXT DEFAULT '',error TEXT DEFAULT '',
    created INTEGER,published INTEGER,options TEXT DEFAULT '{}',gap INTEGER DEFAULT 60,daily INTEGER DEFAULT 5,
    attempts INTEGER DEFAULT 0,next_try INTEGER DEFAULT 0,sent_at INTEGER);
   CREATE UNIQUE INDEX IF NOT EXISTS pub_once ON publications(account_id,clip_id) WHERE status!='cancelado';
   CREATE INDEX IF NOT EXISTS pub_due ON publications(status,scheduled);
   CREATE INDEX IF NOT EXISTS pub_slots ON publications(account_id,scheduled);
  """)
  if 'sent_at' not in {r[1] for r in c.execute('PRAGMA table_info(publications)')}:c.execute('ALTER TABLE publications ADD COLUMN sent_at INTEGER')
  c.execute("UPDATE publications SET status='conferir',error='Envio interrompido. Confira o perfil antes de qualquer outro envio.' WHERE status='enviando'")

def _dist_read_research():
 try:return json.loads((DATA/'referencia-horarios.json').read_text(encoding='utf8'))
 except (OSError,ValueError):return {}

def _dist_research():
 # Detect new editions without delegating automatic decisions to web content.
 now=int(time.time());record=_dist_read_research()
 if record.get('next',0)>now:return
 try:
  import requests
  with requests.get(_DIST_SOURCE,timeout=(3,5),stream=True,allow_redirects=False) as page:
   if page.status_code!=200:raise ValueError()
   body=page.raw.read(800000,decode_content=True).decode('utf8','ignore')
   dates=re.findall(r'"date(?:Published|Modified)"\s*:\s*"(\d{4}-\d{2}-\d{2})',body)
   dates+=re.findall(r'property="article:(?:published|modified)_time" content="(\d{4}-\d{2}-\d{2})',body)
   if not dates:raise ValueError()
   record=dict(checked=now,next=now+604800,note='Há uma edição mais recente para revisar.' if max(dates)>'2026-03-25' else 'Referência consultada.')
 except Exception:record.update(next=now+86400,note='Consulta indisponível. Usando a edição local.')
 atomic_json(DATA/'referencia-horarios.json',record)

def _dist_strategy(key,network):
 _,hours,note=_DIST_SLOTS[network]
 own=best_hours(key) if key else []
 return dict(network=network,account_id=key,hours=own or hours,source='Histórico da conta' if own else _DIST_SOURCE,
  date=_dt.datetime.now(_BRT).date().isoformat() if own else '2026-03-25',confidence='moderada' if own else 'baixa',
  note='Visualizações em idades semelhantes. Brasília.' if own else note+' Estudo global, horário de Brasília. '+_dist_read_research().get('note',''))

def distribution_state():
 with db() as c:
  rows=[dict(r) for r in c.execute("""SELECT id,clip_id,account_id,network,status,caption,title,scheduled,remote_id,url,error,
   created,published,gap,daily,attempts FROM publications ORDER BY status IN ('agendado','enviando','falhou','conferir') DESC,scheduled DESC LIMIT 1500""")]
 accounts=[_dist_strategy(str(a['id']),a['network']) for a in social_accounts() if a['network'] in _DIST_SLOTS]
 return dict(publications=rows,strategy=[_dist_strategy('',k) for k in _DIST_SLOTS]+accounts)

def _dist_limits(network,body):
 gap=int(body.get('gap',60));daily=int(body.get('daily',5))
 if not 15<=gap<=1440 or not 1<=daily<=30:raise ValueError('Use intervalos de 15 a 1440 minutos e 1 a 30 envios por dia.')
 return gap,min(daily,5) if network=='tiktok' else daily

def _dist_check_slot(occupied,t,gap,daily,network):
 day=(t-10800)//86400
 if any(abs(t-old)<60*max(gap,g) for old,g in occupied):return False
 if sum((old-10800)//86400==day for old,g in occupied)>=daily:return False
 if network=='tiktok':
  times=sorted([old for old,g in occupied if abs(old-t)<86400]+[t])
  if any(b-a<86400 for a,b in zip(times,times[5:])):return False
 return True

def _dist_occupied(c,key,exclude=-1):
 return list(c.execute("SELECT scheduled,gap FROM publications WHERE account_id=? AND id!=? AND status NOT IN ('cancelado','falhou') AND scheduled>=?",(key,exclude,int(time.time())-172800)))

def _dist_account(accounts,key):
 a=accounts.get(key)
 if not a or a['status']!='conectada' or a['network'] not in _DIST_SLOTS:raise ValueError('Conecte ou renove a conta de destino.')
 if a['network']=='tiktok' and a.get('can_upload') is False:raise ValueError('Autorize video.upload para programar rascunhos TikTok.')
 return a

def _dist_clip(c,cid):
 r=c.execute("SELECT status FROM clips WHERE id=?",(cid,)).fetchone()
 if not r or r[0]!='aprovado':raise ValueError(f'Aprove o corte {cid} antes de programar.')
 if not clip_path(cid)[1].is_file():raise ValueError(f'Arquivo do corte {cid} indisponível.')

def _campaign_reserved(c,cid):
 if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='growth_publication_queue'").fetchone():return False
 return bool(c.execute("SELECT 1 FROM growth_publication_queue WHERE clip_id=? AND status!='cancelled'",(cid,)).fetchone())

def _dist_slots(body,key,network,n,occupied):
 now=int(time.time());mode=body.get('mode','smart')
 gap,daily=_dist_limits(network,body)
 if mode=='now':
  if n!=1 or not _dist_check_slot(occupied,now,gap,daily,network):raise ValueError('Envie um corte por conta agora ou escolha um período respeitando o intervalo mínimo.')
  return [now]
 if mode not in ('smart','custom','intensive'):raise ValueError('Modalidade inválida.')
 days=int(body.get('days',7))
 if not 1<=days<=365:raise ValueError('Escolha de 1 a 365 dias.')
 today=_dt.datetime.now(_BRT).date()
 start=_dt.date.fromisoformat(body.get('start') or today.isoformat())
 if not today<=start<=today+_dt.timedelta(days=365):raise ValueError('Escolha uma data de início nos próximos 365 dias.')
 custom=[]
 if mode=='custom':
  for raw in str(body.get('hours','')).split(','):
   if not re.fullmatch(r'([01]?\d|2[0-3]):[0-5]\d',raw.strip()):raise ValueError('Informe horários separados por vírgula, como 12:00, 18:30.')
   h,m=map(int,raw.strip().split(':'));custom.append(60*h+m)
  if len(custom)>40:raise ValueError('Máximo de 40 horários por dia.')
 pref=_dist_strategy(key,network)
 choices=[]
 for d in range(days):
  date=start+_dt.timedelta(days=d)
  midnight=int(_dt.datetime.combine(date,_dt.time(),tzinfo=_BRT).timestamp())
  slots=list(custom or [h*60 for h in pref['hours']])
  if not custom and network=='tiktok' and date.weekday()>=5:slots.extend([540,600])
  if mode=='intensive':
   slots+=sorted(set(x+i for x in slots for i in range(gap,60,gap)))
  if mode=='smart':
   slots+=sorted(range(480,1380,gap),key=lambda x:min(abs(x-y) for y in slots))
  penalty=0
  if mode=='smart' and pref['confidence']=='baixa':
   if network in ('instagram','facebook') and date.weekday()>4:penalty=1
   if network=='youtube' and date.weekday() not in (4,5):penalty=1
  for i,minute in enumerate(dict.fromkeys(slots)):
   t=midnight+minute*60
   if t>now+60:choices.append(((i,penalty,d) if mode=='smart' else (d,i,0),t))
 selected=[]
 for _,t in sorted(choices):
  if _dist_check_slot(occupied,t,gap,daily,network):
   selected.append(t);occupied.append((t,gap))
   if len(selected)==n:return sorted(selected)
 raise ValueError(f'Cabem {len(selected)} de {n} envios para {network}. Amplie o período ou ajuste os horários e limites.')

def _dist_plan(c,body,accounts):
 keys=list(dict.fromkeys(map(str,body.get('accounts',[]))))
 clips=list(dict.fromkeys(map(int,body.get('clips',[]))))
 if not 1<=len(keys)<=20 or not 1<=len(clips)<=100:raise ValueError('Selecione de 1 a 100 cortes e de 1 a 20 contas.')
 if not body.get('split') and len(keys)*len(clips)>120:raise ValueError('Divida em lotes de até 120 publicações.')
 for cid in clips:_dist_clip(c,cid)
 items=[];texts={}
 for idx,key in enumerate(keys):
  account=_dist_account(accounts,key);network=account['network']
  ids=clips[idx::len(keys)] if body.get('split') else clips
  if not ids:continue
  gap,daily=_dist_limits(network,body)
  times=_dist_slots(body,key,network,len(ids),_dist_occupied(c,key))
  for cid,t in zip(ids,times):
   if network=='tiktok' and _campaign_reserved(c,cid):raise ValueError('Este corte já está registrado na Central TikTok.')
   if c.execute("SELECT 1 FROM publications WHERE clip_id=? AND account_id=? AND status!='cancelado'",(cid,key)).fetchone():raise ValueError(f'Corte {cid} já registrado na conta. Confira o calendário.')
   label=_DIST_SLOTS[network][0]
   if (cid,label) not in texts:texts[cid,label]=make_post(cid,label,persist=False)
   post=texts[cid,label]
   items.append(dict(clip_id=cid,account_id=key,network=network,scheduled=t,caption=post['caption'],title=post['title'],gap=gap,daily=daily))
 return dict(items=items,message=f'{len(clips)} cortes · {len(items)} envios. Revise os dados antes de confirmar.')

def distribution_action(body):
 op=body.get('op');accounts={str(a['id']):a for a in social_accounts()}
 with db() as c:
  if op=='plan':return _dist_plan(c,body,accounts)
  c.execute('BEGIN IMMEDIATE')
  if op=='cancel':
   if not c.execute("UPDATE publications SET status='cancelado' WHERE id=? AND status IN ('agendado','falhou')",(int(body['id']),)).rowcount:raise ValueError('Envio já iniciado ou encerrado. Confira a plataforma.')
   return {'message':'Programação cancelada.'}
  if body.get('confirmed') is not True:raise ValueError('Confirme explicitamente antes de continuar.')
  if op=='approve':
   clips=set(map(int,body.get('clips',[])))
   if not 1<=len(clips)<=100:raise ValueError('Selecione até 100 cortes.')
   for cid in clips:
    if not c.execute("UPDATE clips SET status='aprovado' WHERE id=? AND status IN ('revisao','aprovado')",(cid,)).rowcount:raise ValueError('A lista mudou. Atualize a revisão.')
   return {'message':f'{len(clips)} cortes aprovados.'}
  edit=-1
  if op=='edit':
   edit=int(body['id'])
   old=c.execute("SELECT * FROM publications WHERE id=? AND status IN ('agendado','falhou')",(edit,)).fetchone()
   if not old:raise ValueError('Somente agendamentos locais pendentes podem ser alterados.')
   items=[dict(old)|{k:body[k] for k in ('scheduled','title','caption','video_url') if k in body}]
  elif op=='schedule':items=body.get('items',[])
  else:raise ValueError('Ação de distribuição inválida.')
  if not 1<=len(items)<=120:raise ValueError('Escolha até 120 envios.')
  now=int(time.time())
  for row in items:
   key=str(row['account_id']);account=_dist_account(accounts,key);network=account['network']
   if row['network']!=network:raise ValueError('Destino alterado. Gere a prévia novamente.')
   cid=int(row['clip_id']);_dist_clip(c,cid)
   if network=='tiktok' and _campaign_reserved(c,cid):raise ValueError('Este corte já está registrado na Central TikTok.')
   t=int(row['scheduled']);gap,daily=_dist_limits(network,row)
   if not now-300<=t<=now+731*86400:raise ValueError('Horário expirado ou fora do período permitido. Revise a programação.')
   t=max(t,now)
   if not _dist_check_slot(_dist_occupied(c,key,edit),t,gap,daily,network):raise ValueError('Limite diário ou intervalo mínimo atingido. Atualize a prévia.')
   caption=str(row['caption']).strip();title=str(row['title']).strip()
   if not 1<=len(caption)<=2200 or not 1<=len(title)<=100:raise ValueError('Informe um título de até 100 caracteres e uma legenda de até 2200.')
   path=clip_path(cid)[1]
   info=path.stat()
   options=dict(public=True,title=title,file_check=[info.st_size,info.st_mtime_ns])
   if network=='instagram' and not account.get('can_upload'):
    url=str(row.get('video_url') or (json.loads(old['options']).get('video_url','') if edit!=-1 else '')).strip()
    parsed=urllib.parse.urlsplit(url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or len(url)>2048:raise ValueError('Informe a URL HTTPS pública do MP4 para o Instagram, sem credenciais ou parâmetros.')
    options['video_url']=url
   vals=(t,caption,title,json.dumps(options))
   if edit!=-1:c.execute("UPDATE publications SET scheduled=?,caption=?,title=?,options=?,status='agendado',attempts=0,next_try=0,error='' WHERE id=?",(*vals,edit))
   else:
    try:c.execute("INSERT INTO publications(scheduled,caption,title,options,account_id,network,clip_id,gap,daily,created) VALUES(?,?,?,?,?,?,?,?,?,?)",(*vals,key,network,cid,gap,daily,now))
    except sqlite3.IntegrityError:raise ValueError('Este corte já foi programado para a conta.')
 return dict(message=f'{len(items)} envio(s) programado(s). Confira o calendário.')

def distribution_tick():
 now=int(time.time())
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  c.execute("""UPDATE publications SET status='falhou',error='Horário perdido. Selecione outro horário.'
   WHERE status='agendado' AND scheduled<?""",(now-900,))
  r=c.execute("""SELECT p.*,c.status AS approval FROM publications p LEFT JOIN clips c ON p.clip_id=c.id
   WHERE p.status='agendado' AND next_try<=? AND (scheduled<=? OR (network='youtube' AND scheduled>?))
   ORDER BY scheduled,id LIMIT 1""",(now,now,now+120)).fetchone()
  if r:
   if r['approval']!='aprovado':
    c.execute("UPDATE publications SET status='cancelado',error='Aprovação retirada.' WHERE id=?",(r['id'],));return
   if r['scheduled']<=now:
    # A reopened app must not fire overdue jobs back-to-back.
    earliest=c.execute("SELECT MAX(sent_at+60*MAX(gap,?)) FROM publications WHERE account_id=? AND sent_at>? AND status!='nativo'",(r['gap'],r['account_id'],now-86400)).fetchone()[0]
    if earliest and earliest>now:
     c.execute("UPDATE publications SET next_try=?,error='Aguardando intervalo após o envio anterior.' WHERE id=?",(earliest,r['id']));return
   c.execute("UPDATE publications SET status='enviando',attempts=attempts+1 WHERE id=?",(r['id'],))
 if not r:
  with db() as c:enabled=c.execute("SELECT 1 FROM publications WHERE status!='cancelado' LIMIT 1").fetchone()
  if enabled:_dist_research()
  return
 status='conferir';error='Resultado incerto. Verifique na plataforma para evitar duplicidade.'
 retry=0;remote='';url=''
 try:
  _dist_account({str(a['id']):a for a in social_accounts()},r['account_id'])
  path=clip_path(r['clip_id'])[1]
  info=path.stat()
  if not path.is_file() or json.loads(r['options']).get('file_check')!=[info.st_size,info.st_mtime_ns]:raise ValueError()
 except Exception:
  with db() as c:c.execute("UPDATE publications SET status='falhou',error='Confira arquivo e conexão da conta. Reagende o envio.' WHERE id=? AND status='enviando'",(r['id'],))
  return
 try:
  result=social_publish(r['account_id'],r['clip_id'],r['caption'],r['scheduled'],json.loads(r['options']))
  if result.get('status') in ('publicado','processando','enviado','nativo') and result.get('remote_id'):
   remote=str(result['remote_id']);url=str(result.get('url') or '');status=result['status'];error=''
 except SocialRetry:
  if r['attempts']<2:
   status='agendado';retry=now+60*(2**r['attempts']);error='Falha temporária antes do envio. Nova tentativa programada.'
  else:status='falhou';error='Tentativas esgotadas antes do envio. Verifique a conexão.'
 except Exception:pass
 with db() as c:
  c.execute("UPDATE publications SET status=?,remote_id=?,url=?,error=?,next_try=?,published=?,sent_at=? WHERE id=? AND status='enviando'",(status,remote,url,error,retry,int(time.time()) if status=='publicado' else None,now if status not in ('agendado','falhou','nativo') else None,r['id']))

# Performance of Studio publications. No raw comment or public author name stored.
import statistics as _stats
_GLOCK=threading.Lock()
_GDEFAULT={'requests':3,'score':90,'parts':1,'auto':False}
_GKEYS=('views','likes','comments','shares','reach','average_watch_seconds','retention','followers')

def growth_init():
 with db() as c:
  c.executescript("""
   CREATE TABLE IF NOT EXISTS growth_cfg(id INTEGER PRIMARY KEY,settings TEXT);
   CREATE TABLE IF NOT EXISTS growth_poll(pid INTEGER PRIMARY KEY,due INTEGER,error TEXT,salt TEXT);
   CREATE TABLE IF NOT EXISTS growth_people(pid INTEGER,hash TEXT,PRIMARY KEY(pid,hash));
   CREATE TABLE IF NOT EXISTS growth_samples(pid INTEGER,at INTEGER,views INTEGER,stats TEXT,PRIMARY KEY(pid,at));
   CREATE TABLE IF NOT EXISTS growth_auto(cid INTEGER PRIMARY KEY,at INTEGER,count INTEGER);
  """)

def _growth_settings(c):
 r=c.execute('SELECT settings FROM growth_cfg WHERE id=1').fetchone()
 return {**_GDEFAULT,**json.loads(r[0])} if r else _GDEFAULT.copy()

def _gnorm(text):
 return ' '.join(re.findall('[a-z0-9]+',unicodedata.normalize('NFKD',str(text)[:600]).encode('ascii','ignore').decode().lower()))

def growth_request(text):
 s=re.sub(r'([a-z])\1+',r'\1',_gnorm(text))
 if re.search(r'\b(nao|nem|nunca|pare|odeio|sem|dispenso|htps?|w|pix|segue|sigam|link|gratis|spam)\b',s):return False
 return bool(re.search(r'\b(?:(?:part[ei]?|pt|p[ra]t) *(?:[2-9]|[1-9]\d+|dois|tres|iv|quatro|cinco)|(?:proxima|segunda|terceira|outra) parte|(?:posta|post[a]?r|mostra|manda|quero(?: ver)?|cade|solta|tem) (?:[ao] )?(?:resto|final|fim|sequencia|continu[a-z]+|proxim[ao])|(?:o )?q(?:ue)? (?:rolou|aconteceu|acontece|veio) depois|e depois|continuacao|continua(?: ai| pfv| por favor| logo)?$)\b',s))

def _growth_record(p,m,now):
 vals={k:m.get(k) if type(m.get(k)) in (float,int) and 0<=m[k]<2**60 else None for k in _GKEYS}
 pub=p['id'];age=now-(p['published'] or p['scheduled'])
 published=p['status']=='publicado' or m.get('status')=='publicado'
 with db() as c:
  if published:
   t=m.get('published_at') or p['published'] or p['scheduled']
   if not isinstance(t,(float,int)) or not 0<t<=now:t=now
   c.execute("UPDATE publications SET status='publicado',published=? WHERE id=? AND status IN ('publicado','processando','enviado','nativo')",(int(t),pub))
   vals['requests']=None
   if isinstance(m.get('comment_list'),list):
    salt=c.execute('SELECT salt FROM growth_poll WHERE pid=?',(pub,)).fetchone()[0]
    for item in m['comment_list'][:500]:
     if not isinstance(item,dict) or not item.get('author') or not growth_request(item.get('text','')):continue
     key=hashlib.sha256((salt+str(item['author'])).encode()).hexdigest()
     c.execute('INSERT OR IGNORE INTO growth_people VALUES(?,?)',(pub,key))
    vals['requests']=c.execute('SELECT COUNT(*) FROM growth_people WHERE pid=?',(pub,)).fetchone()[0]
   c.execute('INSERT OR REPLACE INTO growth_samples VALUES(?,?,?,?)',(pub,now,vals['views'],json.dumps(vals)))
  interval=(1800 if age<172800 else 10800 if age<604800 else 86400) if published else (300 if age<7200 else 21600)
  c.execute("UPDATE growth_poll SET error='',due=? WHERE pid=?",(now+interval,pub))

def _growth_hours(c,account=None):
 # Closest recorded observation between 23 and 25 hours of age for each post.
 groups=collections.defaultdict(list)
 q="""SELECT p.account_id,p.published,s.views,ROW_NUMBER() OVER(PARTITION BY p.id ORDER BY abs(s.at-p.published-86400)) AS rn
 FROM publications p JOIN growth_samples s ON s.pid=p.id
 WHERE p.status='publicado' AND s.views IS NOT NULL AND s.at BETWEEN p.published+82800 AND p.published+90000 AND p.published>?"""
 args=[int(time.time())-90*86400]
 if account is not None:q+=' AND p.account_id=?';args.append(account)
 for a,t,v,rn in c.execute(q,args):
  if rn==1:groups[a,time.gmtime(t-10800).tm_hour].append(v)
 eligible=[dict(account_id=a,hour=h,median=_stats.median(v),n=len(v)) for (a,h),v in groups.items() if len(v)>=3]
 return sorted([x for x in eligible if sum(y['account_id']==x['account_id'] for y in eligible)>1],key=lambda x:-x['median'])

def best_hours(account_id):
 with db() as c:return [x['hour'] for x in _growth_hours(c,account_id)]

@functools.lru_cache(maxsize=1024)
def _growth_peers(path,account,clip_id,length,age,tol,period):
 with db() as c:
  return [x[0] for x in c.execute('''SELECT views FROM (
    SELECT s.views,ROW_NUMBER() OVER(PARTITION BY p.clip_id ORDER BY ABS((s.at-p.published)-?)) AS rn
    FROM publications p JOIN growth_samples s ON p.id=s.pid JOIN clips z ON z.id=p.clip_id
    WHERE p.account_id=? AND p.status='publicado' AND p.clip_id!=? AND s.views IS NOT NULL
    AND s.at BETWEEN p.published+? AND p.published+?
    AND z.end-z.start BETWEEN ? AND ?
   ) WHERE rn=1''',(age,account,clip_id,age-tol,age+tol,length*.6,length*1.5))]

def _growth_rank(c,r,settings):
 r.update({k:None for k in (*_GKEYS,'requests','vph','score','updated')},reason='Aguardando medições comparáveis.',alert='',history=[])
 samples=c.execute('SELECT at,views,stats FROM growth_samples WHERE pid=? ORDER BY at DESC LIMIT 48',(r['id'],)).fetchall()
 if not samples:return
 t,v,data=samples[0];r.update(json.loads(data),updated=t)
 r['history']=[dict(at=x[0],views=x[1]) for x in reversed(samples) if x[1] is not None]
 alerts=[]
 if (r['requests'] or 0)>=settings['requests']:alerts.append(f"{r['requests']} pessoas pediram continuação")
 if v is not None:
  prev=next((x for x in samples[1:] if x[1] is not None and x[0]<=t-900),None)
  if prev:r['vph']=round((v-prev[1])*3600/(t-prev[0]),1)
  age=t-(r['published'] or t)
  if age>=900 and r['published']:
   tol=min(86400,age//5)
   peers=_growth_peers(str(DATA),r['account_id'],r['clip_id'],r['end']-r['start'],age,tol,int(time.time())//300)
   if len(peers)>=3:
    r['score']=round(100*sum((v>x)+.5*(v==x) for x in peers)/len(peers))
    r['reason']=f"Percentil de visualizações entre {len(peers)} outros cortes da conta com idade e duração semelhantes. Mediana de {_stats.median(peers):g} visualizações."
    if r['score']>=settings['score'] and v>_stats.median(peers):alerts.append('Acima da mediana da conta')
 r['alert']=' · '.join(alerts)

def growth_state():
 profiles={p['id']:p['name'] for p in config()['profiles']}
 rows=[];now=int(time.time());reports=[]
 with db() as c:
  settings=_growth_settings(c);hours=_growth_hours(c)
  for x in c.execute("""SELECT p.id,p.clip_id,p.network,p.account_id,p.published,p.status,
    z.title,z.start,z.end,z.job,z.part,z.series_id,z.render_json,j.profile_id,j.duration,j.archived,j.title AS source_title,g.error
    FROM publications p JOIN clips z ON z.id=p.clip_id JOIN jobs j ON j.id=z.job LEFT JOIN growth_poll g ON g.pid=p.id
    WHERE p.status='publicado' OR g.error!='' ORDER BY p.published DESC LIMIT 300"""):
   r=dict(x);r['layout']=json.loads(r.pop('render_json') or '{}').get('layout','blur')
   r['streamer']=profiles.get(r['profile_id'],'Perfil indisponível')
   title=_gnorm(str(r.pop('source_title'))+' '+str(r['title']))
   r['category']=next((s for s in ['GTA','Minecraft','Valorant','Fortnite','Free Fire','Futebol','Podcast'] if _gnorm(s) in title),'Outros')
   r['remaining']=max(0,(r.pop('duration') or 0)-r['end']) if not r['archived'] else 0
   r['cta']='O que você acha que aconteceu depois?' if r['remaining']>=15 else 'O que você achou deste momento?'
   _growth_rank(c,r,settings);rows.append(r)
  recent=[x for x in rows if (x['published'] or 0)>=now-604800]
  if recent:
   reports.append(f'Últimos 7 dias · {len(recent)} publicações monitoradas. {sum(bool(x["alert"]) for x in recent)} com sinais de oportunidade.')
   for key,label in [('vph','Maior ritmo de visualizações por hora'),('requests','Mais pedidos de continuação'),('views','Mais visualizações acumuladas')]:
    best=max(recent,key=lambda x:x[key] or 0)
    if best[key]:reports.append(f"{label} · {best['streamer']} · {best['title']} ({best[key]})")
   leaders=collections.defaultdict(list)
   for row in recent:
    if row['score'] is not None:leaders[row['streamer']].append(row['score'])
   for name,values in leaders.items():
    if len(values)>=3 and _stats.median(values)>=75:reports.append(f'{name} ficou no quartil superior por mediana ({len(values)} cortes com comparação).')
   for x in hours[:4]:reports.append(f"{x['account_id']} · {x['hour']}h de Brasília · mediana de {x['median']:g} visualizações em 24 h, com {x['n']} publicações.")
 return dict(rows=rows,reports=reports,hours=hours,settings=settings)

def _growth_related(r,count):
 # Conservative continuity check. Require speech around the cut, a shared topic and no overlaps.
 start=r['end'];end=start+count*45
 if r['remaining']<count*45 or any(x['start']<end and x['end']>start for x in used_intervals(r['job'])):return False
 folder=DATA/str(r['job']);prev=_gnorm(r['title']);near=[]
 for path in [folder/'transcricao.json',*sorted(folder.glob('bloco-*.json'))[:200]]:
  if not path.is_file() or path.stat().st_size>10000000:continue
  for seg in json.loads(path.read_text(encoding='utf-8')):
   if start-15<=seg['start']<start:prev+=' '+_gnorm(seg['text'])
   if start<=seg['start']<end:near.append(seg)
 def terms(s):return {w for w in s.split() if len(w)>4 and w not in ('agora','muito','ainda','entao','gente','assim','nesse','parte','mesmo','quando','minha','porque','depois','antes')}
 for i in range(count):
  a=start+45*i;window=[s for s in near if a<=s['start']<a+45]
  text=_gnorm(' '.join(s['text'] for s in window))
  if not any(s['start']<a+10 for s in window) or not terms(prev)&terms(text):return False
  prev=text
 return True

def _growth_auto():
 if automation_config()['mode']!='auto' or config()['paused']:return
 state=growth_state();cfg=state['settings'];count=cfg['parts']
 if not cfg['auto'] or auto_room()<count:return
 for r in state['rows']:
  if not r['alert'] or r['archived'] or r['error'] or (r['updated'] or 0)<time.time()-3600:continue
  cid=r['clip_id']
  with db() as c:
   job=c.execute("""SELECT j.* FROM jobs j JOIN clips z ON j.id=z.job WHERE z.id=? AND z.status='aprovado'
    AND j.status IN ('revisao','aguardando') AND NOT EXISTS(SELECT 1 FROM growth_auto WHERE cid=z.id)""",(cid,)).fetchone()
  if not job or not radar_permitted(job['profile_id'],job['source']) or not _growth_related(r,count):continue
  with db() as c:
   if not c.execute('INSERT OR IGNORE INTO growth_auto VALUES(?,?,?)',(cid,int(time.time()),count)).rowcount:continue
  try:queue_request(dict(action='continue',clip_id=cid,count=count,seconds=45))
  except ValueError:
   log('Crescimento',f'Confira a última parte da sequência do corte {cid} antes de continuar.')
   continue
  log('Crescimento',f'Continuação do corte {cid} na fila. Confira o contexto antes de aprovar.')
  break

def growth_tick(force=False):
 if not _GLOCK.acquire(False):return
 try:
  if not force and automation_config()['mode']=='manual':return
  now=int(time.time())
  with db() as c:
   pending=c.execute("""SELECT p.* FROM publications p LEFT JOIN growth_poll g ON g.pid=p.id
    WHERE p.remote_id IS NOT NULL AND p.remote_id!='' AND p.status IN ('publicado','processando','nativo','enviado')
    AND p.scheduled<=? AND (COALESCE(g.due,0)<=? OR ?) ORDER BY COALESCE(g.due,0),p.scheduled DESC LIMIT 8""",(now,now,int(force))).fetchall()
  for p in pending:
   if STOP.is_set():break
   with db() as c:
    c.execute("INSERT OR IGNORE INTO growth_poll VALUES(?,0,'',?)",(p['id'],secrets.token_hex(24)))
   try:
    m=social_metrics(p['account_id'],p['remote_id'])
    if not m:raise ValueError()
    _growth_record(p,m,int(time.time()))
   except Exception:
    with db() as c:c.execute("UPDATE growth_poll SET error=?,due=? WHERE pid=?",('Métricas indisponíveis. Confira a conexão e as permissões da conta.',now+3600,p['id']))
  if pending and not force:_growth_auto()
 finally:_GLOCK.release()

def _growth_sync():
 with PRO_LOCKS[1]:growth_tick(True)

def growth_action(body):
 cmd=body['cmd']
 if cmd=='settings':
  settings={k:int(body[k]) for k in ('requests','score','parts')}
  if not 1<=settings['requests']<=10000 or not 50<=settings['score']<=100 or not 1<=settings['parts']<=10:raise ValueError('Escolha 1 a 10.000 pedidos, nota de 50 a 100 e 1 a 10 partes.')
  settings['auto']=body.get('auto') is True
  with db() as c:c.execute('INSERT OR REPLACE INTO growth_cfg VALUES(1,?)',(json.dumps(settings),))
  return {'message':'Alertas salvos. Geração automática só no modo avançado, para fontes autorizadas com indícios de continuidade.'}
 if cmd=='continue':
  return queue_request(dict(action='continue',clip_id=int(body['clip_id']),count=int(body.get('count',1)),seconds=45))
 if cmd=='sync':
  if not _GLOCK.locked() and not PRO_LOCKS[1].locked():threading.Thread(target=_growth_sync,daemon=True).start()
  return {'message':'Consultando até 8 publicações por vez. Aguarde a atualização dos indicadores.'}
 raise ValueError('Ação de crescimento inválida.')


# Public samples only. Never pass provider-supplied URLs to the downloader.
_RADAR_LOCK=threading.Lock()
_RADAR_RIGHTS=threading.RLock()
_RADAR_LINKS={
 'Google Trends':'https://trends.google.com/trending?geo=BR',
 'YouTube':'https://www.youtube.com/gaming',
 'YouTube ao vivo':'https://www.youtube.com/live',
 'Twitch':'https://www.twitch.tv/directory',
 'Kick':'https://kick.com/browse',
 'TikTok':'https://ads.tiktok.com/business/creativecenter/inspiration/popular/hashtag/pc/en',
 'Instagram':'https://www.instagram.com/explore/'}
_RADAR_ENV={'YouTube':['CORTES_YOUTUBE_API_KEY'],'YouTube ao vivo':['CORTES_YOUTUBE_API_KEY'],'Twitch':['CORTES_TWITCH_CLIENT_ID','CORTES_TWITCH_TOKEN'],'Kick':['CORTES_KICK_TOKEN']}

def radar_init():
 with db() as c:
  c.executescript("""
  CREATE TABLE IF NOT EXISTS radar_rights(pid TEXT PRIMARY KEY,channel TEXT UNIQUE,since INTEGER);
  CREATE TABLE IF NOT EXISTS radar_sources(label TEXT PRIMARY KEY,checked INTEGER,updated INTEGER,status TEXT);
  CREATE TABLE IF NOT EXISTS radar_points(provider TEXT,k TEXT,ts INTEGER,n INTEGER,info TEXT,PRIMARY KEY(provider,k,ts));
  CREATE INDEX IF NOT EXISTS radar_time ON radar_points(ts);
  CREATE TABLE IF NOT EXISTS radar_claims(url TEXT PRIMARY KEY,channel TEXT,ts INTEGER);
  CREATE TABLE IF NOT EXISTS radar_recordings(url TEXT PRIMARY KEY,channel TEXT,published INTEGER,title TEXT,duration INTEGER,ts INTEGER);
  """)

def radar_allowed():
 ids={p['id']:p.get('channel_id') for p in config()['profiles']}
 with db() as c:return {p:y for p,y in c.execute('SELECT pid,channel FROM radar_rights') if ids.get(p)==y}

def radar_permitted(pid,url):
 with db() as c:return bool(c.execute('SELECT 1 FROM (SELECT channel,url FROM radar_recordings UNION ALL SELECT channel,url FROM radar_claims) WHERE channel=? AND url=?',(radar_allowed().get(pid),url)).fetchone())

def _radar_get(url,params=None,headers=None,xml=False):
 import requests
 with requests.get(url,params=params,headers=headers,timeout=(4,9),stream=True,allow_redirects=False) as r:
  if r.status_code!=200:raise ValueError('HTTP '+str(r.status_code))
  data=bytearray()
  for block in r.iter_content(65536):
   if len(data)+len(block)>2_000_000:raise ValueError()
   data.extend(block)
  if xml:
   if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError()
   return ET.fromstring(data)
  return json.loads(data)

def _radar_yt(**params):
 return _radar_get('https://www.googleapis.com/youtube/v3/videos',params,{'X-Goog-Api-Key':_secret('CORTES_YOUTUBE_API_KEY')})['items']

def _radar_samples(provider):
 from collections import Counter
 def put(kind,name,url,n,metric,reason,category='',country='',language='',image=''):
  if name and n>=0:
   yield dict(kind=kind,name=str(name)[:150],platform='YouTube' if provider=='YouTube ao vivo' else provider,url=url,value=int(n),metric=metric,reason=reason,category=str(category)[:70],country=country,language=str(language)[:8],image=image)
 if provider=='Google Trends':
  tree=_radar_get('https://trends.google.com/trending/rss',{'geo':'BR'},xml=True)
  for item in tree.findall('./channel/item')[:30]:
   name=item.findtext('title','').strip()[:120]
   traffic=item.findtext('{*}approx_traffic','').strip().upper()
   m=re.fullmatch(r'([\d,.]+)\s*([KM]?)\+?',traffic)
   if not m:continue
   n=float(m[1].replace(',',''))*{'':1,'K':1000,'M':1000000}[m[2]]
   yield from put('Assuntos',name,'https://trends.google.com/trends/explore?geo=BR&q='+urllib.parse.quote(name,safe=''),n,'buscas aprox.','Volume aproximado do feed Em alta, Brasil.','Pesquisa','BR')
 elif provider=='YouTube ao vivo':
  found=_radar_get('https://www.googleapis.com/youtube/v3/search',{'part':'snippet','type':'video','eventType':'live','videoCategoryId':'20','regionCode':'BR','relevanceLanguage':'pt','maxResults':50},{'X-Goog-Api-Key':_secret('CORTES_YOUTUBE_API_KEY')}).get('items',[])
  ids=list(dict.fromkeys(x.get('id',{}).get('videoId','') for x in found))
  ids=[vid for vid in ids if re.fullmatch('[A-Za-z0-9_-]{11}',vid)]
  if ids:
   for row in _radar_yt(part='snippet,liveStreamingDetails',id=','.join(ids)):
    sn=row.get('snippet',{});live=row.get('liveStreamingDetails',{});vid=row.get('id','');uid=sn.get('channelId','')
    if vid not in ids or not re.fullmatch('UC[A-Za-z0-9_-]{22}',uid) or not str(live.get('concurrentViewers','')).isdigit() or live.get('actualEndTime'):continue
    n=int(live['concurrentViewers']);lang=sn.get('defaultAudioLanguage') or sn.get('defaultLanguage') or ''
    args=('Jogos','',lang)
    yield from put('Streamers',sn.get('channelTitle'),'https://www.youtube.com/channel/'+uid,n,'simultâneos','Maior live observada do canal na amostra de jogos relevante ao Brasil; país não confirmado.',*args)
    yield from put('Conteúdos',sn.get('title'),'https://www.youtube.com/watch?v='+vid,n,'simultâneos','Audiência pública simultânea desta live; amostra, não ranking global.',*args)
 elif provider=='YouTube':
  for row in _radar_yt(part='snippet,statistics,contentDetails',chart='mostPopular',regionCode='BR',videoCategoryId='20',maxResults=40):
   vid=row['id'];sn=row['snippet'];meta=row['statistics']
   if not re.fullmatch('[A-Za-z0-9_-]{11}',vid) or 'viewCount' not in meta:continue
   url='https://www.youtube.com/watch?v='+vid
   im=sn.get('thumbnails',{}).get('medium',{}).get('url','')
   args=('Jogos','BR',sn.get('defaultAudioLanguage',''),im if im.startswith('https://i.ytimg.com/') else '')
   yield from put('Vídeos',sn['title'],url,int(meta['viewCount']),'visualizações','Total público de vídeo da lista BR de jogos. Canal '+sn['channelTitle'][:70],*args)
   seconds=_radar_duration(row.get('contentDetails',{}).get('duration',''))
   if seconds:
    fmt='Até 1 min' if seconds<=60 else '1 a 3 min' if seconds<=180 else '3 a 15 min' if seconds<=900 else 'Acima de 15 min'
    yield from put('Formatos',fmt,url,int(meta['viewCount']),'visualizações','Vídeo mais visto da amostra por duração. Sem inferir orientação.',*args)
 else:
  twitch=provider=='Twitch'
  if twitch:
   rows=_radar_get('https://api.twitch.tv/helix/streams',dict(language='pt',first=50),{'Client-Id':_secret('CORTES_TWITCH_CLIENT_ID'),'Authorization':'Bearer '+_secret('CORTES_TWITCH_TOKEN')})['data']
  else:
   rows=_radar_get('https://api.kick.com/public/v2/livestreams',dict(language_code=['pt','pt-BR'],limit=300),{'Authorization':'Bearer '+_secret('CORTES_KICK_TOKEN')})['data']
  games=Counter()
  for row in sorted(rows,key=lambda x:int(x['viewer_count']),reverse=True)[:50]:
   slug=row.get('user_login','') if twitch else row.get('channel',{}).get('slug','')
   if not re.fullmatch('[a-zA-Z0-9_-]{1,100}',slug):continue
   url=('https://www.twitch.tv/' if twitch else 'https://kick.com/')+slug
   game=row.get('game_name') if twitch else (row.get('category') or {}).get('name')
   n=int(row['viewer_count']);args=(game or 'Ao vivo','',row.get('language') or row.get('language_code','pt'))
   yield from put('Streamers',row.get('user_name') or row.get('broadcaster_user',{}).get('username') or slug,url,n,'simultâneos','Audiência observada na live em português.',*args)
   yield from put('Conteúdos',row.get('title') or row.get('stream_title') or slug,url,n,'simultâneos','Título observado ao vivo. A programação pode mudar.',*args)
   if game:games[game]+=n
  for game,n in games.items():
   if game.lower() in ('just chatting','irl','slots & casino','music','sports','talk shows & podcasts','art'):continue
   yield from put('Jogos',game,_RADAR_LINKS[provider],n,'simultâneos','Soma da amostra por categoria da plataforma. Pode incluir outras atividades.',game,'','pt')

def _radar_duration(s):
 m=re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?',s)
 return sum(int(v or 0)*factor for v,factor in zip(m.groups(),(3600,60,1))) if m else None

def _radar_feed(channel):
 from datetime import datetime as dt
 if not re.fullmatch('UC[A-Za-z0-9_-]{22}',channel):raise ValueError()
 tree=_radar_get('https://www.youtube.com/feeds/videos.xml',dict(channel_id=channel),xml=True)
 found={}
 for item in tree.findall('{*}entry')[:15]:
  vid=item.findtext('{*}videoId','')
  if item.findtext('{*}channelId')!=channel or not re.fullmatch('[A-Za-z0-9_-]{11}',vid):continue
  pub=int(dt.fromisoformat(item.findtext('{*}published').replace('Z','+00:00')).timestamp())
  found[vid]=[pub,item.findtext('{*}title','')[:180],None]
 if found and _secret('CORTES_YOUTUBE_API_KEY'):
  for row in _radar_yt(part='contentDetails,snippet',id=','.join(found)):
   if row['id'] in found and row['snippet']['channelId']==channel:
    found[row['id']][2]=_radar_duration(row['contentDetails']['duration']) if row['snippet'].get('liveBroadcastContent')=='none' else 0
 return [('https://www.youtube.com/watch?v='+vid,channel,*info) for vid,info in found.items() if info[2]!=0]

def _radar_scan(force=False):
 if not _RADAR_LOCK.acquire(False):return
 try:
  interval=max(30,int(automation_config()['interval']))*60
  channels=set(radar_allowed().values())
  now=int(time.time())
  with db() as c:
   checks=dict(c.execute('SELECT label,checked FROM radar_sources'))
   c.execute('DELETE FROM radar_points WHERE ts<?',(now-30*86400,))
   # Compact older history into daily samples once per day.
   if checks.get('compact',0)<now-86400:
    c.execute('DELETE FROM radar_points WHERE ts<? AND rowid NOT IN (SELECT max(rowid) FROM radar_points WHERE ts<? GROUP BY provider,k,ts/86400)',(now-2*86400,now-2*86400))
    c.execute("INSERT OR REPLACE INTO radar_sources VALUES ('compact',?,?, '')",(now,now))
  for label in ['Google Trends',*_RADAR_ENV,*sorted(channels)]:
   if STOP.is_set():return
   if not all(_secret(k) for k in _RADAR_ENV.get(label,[])):continue
   if now-checks.get(label,0)<(3600 if label=='YouTube ao vivo' else 300 if force else max(interval,1800 if label in _RADAR_ENV else 0)):continue
   try:
    if label in channels:
     entries=_radar_feed(label)
     with db() as c:
      c.execute('DELETE FROM radar_recordings WHERE channel=?',(label,))
      c.executemany('INSERT OR REPLACE INTO radar_recordings VALUES (?,?,?,?,?,?)',[(*e,now) for e in entries])
     status_msg=f'{len(entries)} gravações no feed. Disponibilidade verificada ao preparar.'
    else:
     points={}
     for p in _radar_samples(label):
      k=p['kind']+'|'+(p['url'] if p['kind'] in ('Streamers','Vídeos') else p['name'])
      if k not in points or points[k]['value']<p['value']:points[k]=p
     with db() as c:
      for k,p in points.items():
       c.execute('INSERT OR REPLACE INTO radar_points VALUES (?,?,?,?,?)',(label,k,now,p['value'],json.dumps(p,ensure_ascii=False)))
     status_msg=f'{len(points)} itens observados na amostra pública parcial.' if points else 'Consulta sem resultados. Dados anteriores preservados.'
    if label=='Kick' and points:status_msg=f'{len(points)} itens: até 50 lives por audiência entre as primeiras 300 em português, por início mais antigo.'
    updated=now if label in channels or points else 0
   except Exception as e:
    code=str(e) if re.fullmatch('HTTP [0-9]{3}',str(e)) else 'Confira internet e acesso'
    detail={'HTTP 401':'token inválido ou expirado','HTTP 403':'chave, autorização ou cota recusada','HTTP 429':'limite de consultas atingido'}.get(code,'')
    status_msg=f'Consulta indisponível. {code}'+(' · '+detail if detail else '')+'. Histórico preservado.';updated=0
   with db() as c:
    c.execute('INSERT INTO radar_sources VALUES(?,?,?,?) ON CONFLICT(label) DO UPDATE SET checked=excluded.checked,status=excluded.status,updated=CASE WHEN excluded.updated>0 THEN excluded.updated ELSE radar_sources.updated END',(label,now,updated,status_msg))
 finally:_RADAR_LOCK.release()

def _radar_rank(c,now):
 groups=collections.defaultdict(list)
 # Fetch one metadata record per key and only numbers for older observations.
 for k,ts,n in c.execute('SELECT provider||k,ts,n FROM radar_points WHERE ts>=? ORDER BY ts DESC',(now-30*86400,)):
  groups[k].append((ts,n))
 latest={key:json.loads(info) for key,info,_ in c.execute('SELECT provider||k,info,max(ts) FROM radar_points GROUP BY provider,k')}
 items=[]
 for window,seconds in [('1h',3600),('24h',86400),('7d',604800),('30d',2592000)]:
  rows=collections.defaultdict(list)
  for k,history in groups.items():
   ts,n=history[0]
   if ts<now-seconds:continue
   first,base=next((r for r in reversed(history) if r[0]>=now-seconds),(ts,n))
   change=round((n-base)*3600/(ts-first),2) if ts>first else None
   p=dict(latest[k],updated=ts,window=window,change=change)
   rows[p['kind'],p['platform']].append(p)
   if change and change>0 and base>0 and p['kind'] in ('Vídeos','Streamers','Assuntos'):
    pct=round(100*(n-base)/base,1)
    rows['Oportunidades',p['platform']].append(dict(p,kind='Oportunidades',value=pct,metric='% de alta',reason=f"De {base} para {n} {p['metric']} em {(ts-first)/3600:.1f} h. Amostras pequenas oscilam."))
  for group in rows.values():items.extend(sorted(group,key=lambda x:x['value'],reverse=True)[:50])
 return items

@functools.lru_cache(maxsize=2)
def _radar_cached(database,version,minute):
 with db() as c:return _radar_rank(c,int(time.time()))

def radar_state():
 allowed=radar_allowed();profiles={p['id']:p['name'] for p in config()['profiles']}
 with db() as c:
  checks={r['label']:dict(r) for r in c.execute('SELECT * FROM radar_sources')}
  sources=[];videos=[]
  for label,url in _RADAR_LINKS.items():
   status=checks.get(label,{}).get('status','Aguardando consulta')
   keys=_RADAR_ENV.get(label,[])
   if not all(_secret(k) for k in keys):status='Configure as credenciais abaixo para consultar.'
   if label in ('TikTok','Instagram'):status='Consulta manual. Sem ranking global autorizado conectado.'
   sources.append(dict(name=label,status=status,url=url,updated=checks.get(label,{}).get('updated',0),checked=checks.get(label,{}).get('checked',0)))
  for pid,channel in allowed.items():
   check=checks.get(channel,{})
   sources.append(dict(name=profiles[pid],status=check.get('status','Aguardando consulta'),url='https://www.youtube.com/channel/'+channel,updated=check.get('updated',0)))
   for r in c.execute('SELECT r.*,j.status,j.archived FROM radar_recordings r LEFT JOIN jobs j ON j.source=r.url WHERE channel=? ORDER BY published DESC LIMIT 15',(channel,)):
    videos.append(dict(url=r['url'],title=r['title'],creator=profiles[pid],date=time.strftime('%d/%m/%Y',time.gmtime(r['published']-10800)),duration=r['duration'],platform='YouTube',status='Arquivada' if r['archived'] else r['status'] or 'Verificar ao preparar',chat='A verificar'))
  items=_radar_cached(str(DATA),tuple((k,v['checked']) for k,v in sorted(checks.items())),int(time.time()/60))
 return dict(items=items,sources=sources,allowed=list(allowed),videos=videos,busy=_RADAR_LOCK.locked(),credentials={k:bool(_secret(k)) for keys in _RADAR_ENV.values() for k in keys})

def _radar_queue(url,auto=False):
 with _RADAR_RIGHTS:
  permitted={v:k for k,v in radar_allowed().items()}
  cfg=config()
  with db() as c:
   c.execute('BEGIN IMMEDIATE')
   video=c.execute('SELECT r.*,a.since FROM radar_recordings r JOIN radar_rights a USING(channel) WHERE url=?',(url,)).fetchone()
   if not video or video['channel'] not in permitted or not re.fullmatch(r'https://www\.youtube\.com/watch\?v=[A-Za-z0-9_-]{11}',url):raise ValueError('Autorize este canal e escolha uma gravação do feed.')
   if auto and (c.execute('SELECT 1 FROM radar_claims WHERE url=?',(url,)).fetchone() or video['published']<=video['since'] or video['published']>time.time() or video['ts']<time.time()-86400):raise ValueError('Fora do período automático.')
   if video['duration'] and video['duration']>cfg['max_source_minutes']*60:raise ValueError('Duração acima do limite configurado.')
   pid=permitted[video['channel']]
   for r in c.execute('SELECT id,source,status,archived,profile_id FROM jobs'):
    if source_key(r['source'])==source_key(url):
     if r['archived'] or r['status']!='aguardando' or r['profile_id']!=pid or c.execute('SELECT 1 FROM clips WHERE job=?',(r['id'],)).fetchone():raise ValueError('Gravação já cadastrada. Confira a biblioteca.')
     j=r['id'];break
   else:j=c.execute("INSERT INTO jobs(source,title,status,profile_id) VALUES (?,?,'aguardando',?)",(url,video['title'],pid)).lastrowid
   c.execute('INSERT OR IGNORE INTO radar_claims VALUES (?,?,?)',(url,video['channel'],int(time.time())))
  opts=dict(cfg.get('brands',{}).get(pid,{}),layout='blur',hook='',presentation='complete')
  return queue_request(dict(id=j,action='generate',count=1,render=opts))

def radar_tick():
 if automation_config()['mode'] not in ('semi','auto'):return
 _radar_scan()
 if config()['paused'] or automation_config()['mode']=='manual' or auto_room()<1:return
 with db() as c:
  rows=c.execute("SELECT r.url FROM radar_recordings r JOIN radar_rights a USING(channel) LEFT JOIN jobs j ON j.source=r.url WHERE published>since AND r.url NOT IN (SELECT url FROM radar_claims) AND (j.id IS NULL OR (j.status='aguardando' AND j.archived=0 AND j.started IS NULL)) ORDER BY published DESC LIMIT 30").fetchall()
 for r in rows:
  try:_radar_queue(r['url'],True);break
  except ValueError:continue

def radar_action(body):
 cmd=body.get('cmd',str(body.get('action','')).removeprefix('radar_'))
 if cmd=='allow':
  pid=str(body.get('profile_id',''))
  with _RADAR_RIGHTS,db() as c:
   c.execute('BEGIN IMMEDIATE')
   if body.get('confirmed') is False:
    c.execute('DELETE FROM radar_rights WHERE pid=?',(pid,))
    return {'message':'Autorização removida para novos pedidos. Confira os trabalhos já na fila.'}
   channel=next((p.get('channel_id') for p in config()['profiles'] if p['id']==pid),'')
   if body.get('confirmed') is not True or not re.fullmatch('UC[A-Za-z0-9_-]{22}',channel or ''):raise ValueError('Cadastre o ID do canal YouTube e confirme os direitos de uso.')
   if c.execute('SELECT 1 FROM radar_rights WHERE channel=? AND pid<>?',(channel,pid)).fetchone():raise ValueError('Canal já associado a outro perfil.')
   c.execute('INSERT OR REPLACE INTO radar_rights VALUES (?,?,?)',(pid,channel,int(time.time())))
  return {'message':'Canal autorizado. Atualize o radar para consultar o feed.'}
 if cmd=='queue':return _radar_queue(str(body['url']))
 if cmd=='credentials':
  provider=body.get('provider')
  if provider not in ('YouTube','Twitch','Kick'):raise ValueError('Fonte inválida.')
  keys=_RADAR_ENV[provider]
  values={key:_credential_text(body.get(key)) for key in keys if body.get(key)}
  if not values or not all(values.get(k) or _secret(k) for k in keys):raise ValueError('Preencha as credenciais exigidas pela fonte.')
  _save_secrets(values)
  with db() as c:
   for label,required in _RADAR_ENV.items():
    if any(k in values for k in required):c.execute('UPDATE radar_sources SET checked=0 WHERE label=?',(label,))
  return {'message':'Credenciais guardadas localmente. Clique em Pesquisar agora para testar.'}
 if cmd=='refresh':
  if _RADAR_LOCK.locked():return {'message':'Consulta em andamento.'}
  threading.Thread(target=_radar_scan,args=(True,),daemon=True).start()
  return {'message':'Consulta solicitada. Fontes recentes usam cache (5 min; lives do YouTube, 60 min).'}
 raise ValueError('Ação de radar inválida.')

# Three independent TikTok growth campaigns. Buffer only receives explicitly
# reviewed clips, with declared source rights and a future time. No secrets in DB/UI.
import growth_profiles as campaign_profiles
import growth_queue as campaign_queue
import niche_radar
from buffer_client import BufferClient, BufferError, BufferAmbiguousError

_CAMPAIGN_KEY='CORTES_BUFFER_API_KEY'
_CAMPAIGN_CACHE_LOCK=threading.RLock()

def campaign_db():return DATA/'fila.sqlite'

def campaign_settings():
 defaults={'organization_id':'','enabled':False,'radar_enabled':False};saved=config().get('tiktok_campaign',{});return {k:saved.get(k,v) for k,v in defaults.items()}

def _campaign_settings_save(**values):
 with CONFIG_LOCK:
  cfg=config();cfg['tiktok_campaign']={**campaign_settings(),**values};atomic_json(CFG,cfg)

def campaign_init():
 campaign_profiles.init(campaign_db())
 campaign_queue.init(campaign_db())
 campaign_queue.recover_processing(campaign_db())

def _campaign_client(key=None):
 key=key or _secret(_CAMPAIGN_KEY)
 if not key:raise ValueError('Configure a chave do Buffer primeiro.')
 return BufferClient(key)

def _campaign_org(value=None):
 org=str(value or campaign_settings()['organization_id']).strip()
 if not org:raise ValueError('Selecione a organização do Buffer.')
 return org

def _campaign_channels(client,org):
 # Adapter validates service and returns only available TikTok channels.
 return client.list_channels(org,service='tiktok')

def _campaign_channel(client,org,channel_id):
 row=next((r for r in _campaign_channels(client,org) if str(r.get('id'))==str(channel_id)),None)
 if row is None or str(row.get('organizationId'))!=org:raise ValueError('Canal TikTok não encontrado na organização autorizada.')
 if row.get('isDisconnected') is not False or row.get('isLocked') is not False:raise ValueError('Canal desconectado, bloqueado ou sem status confirmado no Buffer.')
 return row

def _campaign_channel_report(row,org):
 if not row:return {'connected':False,'ready_for_test':False,'reason':'Canal não localizado nesta organização.'}
 connected=str(row.get('organizationId'))==org and row.get('isDisconnected') is False and row.get('isLocked') is False
 actions=row.get('allowedActions')
 permitted=isinstance(actions,list) and 'scheduleUpdates' in actions
 queue_open=row.get('isQueuePaused') is False
 return {'id':str(row.get('id','')), 'name':str(row.get('name') or row.get('displayName') or ''),
  'display_name':str(row.get('displayName') or ''),'connected':connected,'queue_open':queue_open,
  'schedule_permission':permitted,'ready_for_test':connected and queue_open and permitted,
  'reason':('Conexão e permissão de agendamento informadas pelo Buffer.' if connected and queue_open and permitted else
   'Confira conexão, bloqueio, fila pausada e permissões no Buffer.')}

def _campaign_check_connections():
 client=_campaign_client();org=_campaign_org()
 channels=_campaign_channels(client,org)
 by_id={str(x['id']):x for x in channels}
 profiles=[]
 for p in campaign_profiles.list_profiles(campaign_db()):
  cid=p.get('buffer_channel_id')
  report=_campaign_channel_report(by_id.get(str(cid)),org)
  profiles.append({'profile_id':p['id'],'slug':p['slug'],'profile_name':p['name'],**report})
 return {'profiles':profiles,'all_ready':len(profiles)==3 and all(x['ready_for_test'] for x in profiles),
  'message':'Consulta de leitura concluída. Nenhum arquivo enviado, rascunho ou publicação criada.'}

def _campaign_bind_all(body):
 if body.get('confirmed') is not True:raise ValueError('Confirme os três destinos.')
 mappings=body.get('mappings')
 if not isinstance(mappings,list) or len(mappings)!=3 or not all(isinstance(x,dict) for x in mappings):
  raise ValueError('Selecione exatamente três perfis.')
 current=campaign_profiles.list_profiles(campaign_db());expected={p['id'] for p in current}
 if len(expected)!=3 or any(type(x.get('profile_id')) is not int for x in mappings) or {x['profile_id'] for x in mappings}!=expected:
  raise ValueError('Mapeamento inválido.')
 ids=[str(x.get('channel_id') or '').strip() for x in mappings]
 if not all(ids) or len(set(ids))!=3:raise ValueError('Escolha três contas TikTok distintas.')
 org=_campaign_org();channels={str(x['id']):x for x in _campaign_channels(_campaign_client(),org)}
 for cid in ids:
  if not _campaign_channel_report(channels.get(cid),org)['connected']:raise ValueError('Um destino não está conectado à organização. Confira o Buffer.')
 # Disable dispatch before changing any identity. All three bindings and observations are atomic.
 _campaign_settings_save(enabled=False)
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  for m,cid in zip(mappings,ids):
   channel=channels[cid];handle=str(channel.get('name') or '')[:80]
   if not re.fullmatch(r'@?[A-Za-z0-9_.-]+',handle):handle=''
   changes={'buffer_channel_id':cid,'handle':handle,'paused':True}
   if isinstance(m.get('name'),str) and m['name'].strip():changes['name']=m['name'].strip()
   campaign_profiles.update_profile(c,m['profile_id'],**changes)
   if m.get('followers') is not None:campaign_profiles.record_followers(c,m['profile_id'],m['followers'])
 report=[{'profile_id':m['profile_id'],**_campaign_channel_report(channels[cid],org)} for m,cid in zip(mappings,ids)]
 return {'profiles':report,'all_ready':all(x['ready_for_test'] for x in report),'message':'Três destinos vinculados e pausados. Nenhum vídeo enviado.'}

def _campaign_validate_media(path):
 if not path.is_file() or path.suffix.lower()!='.mp4' or not 0<path.stat().st_size<=1024**3:
  raise ValueError('Corte MP4 inválido ou acima de 1 GB.')
 try:
  info=probe(path)
  video=next((x for x in info.get('streams',[]) if x.get('codec_type')=='video'),{})
  duration=float(info.get('format',{}).get('duration',0))
  if not math.isfinite(duration) or duration<=0 or int(video.get('width',0))<=0 or int(video.get('height',0))<=0:
   raise ValueError()
 except Exception:
  raise ValueError('Não foi possível validar a mídia com FFprobe. Gere ou confira o MP4.') from None
 return {'duration':round(duration,2),'width':int(video['width']),'height':int(video['height'])}

# A single, synthetic, clearly labelled private test. No scheduler or real clip.
_TEST_CAPTION='TESTE PRIVADO DE INTEGRACAO — NAO PUBLICAR'
def _draft_path():return DATA/'buffer-test-private.mp4'
def _draft_state():
 path=DATA/'buffer-test-private.json'
 if not path.exists():return {}
 try:
  value=json.loads(path.read_text(encoding='utf-8'))
  if not isinstance(value,dict) or value.get('status') not in ('prepared','sending','draft','needs_review'):raise ValueError()
  return value
 except (ValueError,OSError):return {'status':'needs_review','message':'Registro indisponível; confira o Buffer. Nenhum reenvio.'}
def _draft_save(state):
 from pilot_updater import replace_bytes
 replace_bytes(DATA/'buffer-test-private.json',json.dumps(state,ensure_ascii=False).encode())
def _draft_destination():
 profiles=campaign_profiles.list_profiles(campaign_db())
 if not HOMOLOGATION or campaign_settings()['enabled'] or len(profiles)!=3 or any(not p['paused'] or not p.get('buffer_channel_id') for p in profiles) or len({p['buffer_channel_id'] for p in profiles})!=3:
  raise ValueError('Homologue e mantenha pausados os três destinos primeiro.')
 return next(p for p in profiles if p['slug']=='achadinhos')
def _draft_generate(path):
 # Use a local font, not third-party media or a paid generation service.
 font=next((f for f in [Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/'arial.ttf',Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')] if f.is_file()),None)
 if font is None:raise ValueError('Fonte local para o vídeo de teste não encontrada.')
 with tempfile.TemporaryDirectory(dir=DATA) as d:
  tmp=Path(d);shutil.copyfile(font,tmp/'font.ttf')
  vf="drawtext=fontfile=font.ttf:text=TESTE PRIVADO:fontcolor=white:fontsize=64:x=(w-tw)/2:y=(h-th)/2-75,drawtext=fontfile=font.ttf:text=NAO PUBLICAR:fontcolor=white:fontsize=52:x=(w-tw)/2:y=(h-th)/2+45"
  run(['ffmpeg','-nostdin','-y','-f','lavfi','-i','color=c=0x182433:s=720x1280:r=25:d=6','-f','lavfi','-i','anullsrc=r=44100:cl=stereo','-vf',vf,'-t','6','-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-c:a','aac','-movflags','+faststart','test.mp4'],60,cwd=tmp)
  _campaign_validate_media(tmp/'test.mp4')
  (tmp/'test.mp4').replace(path)
def _draft_prepare():
 p=_draft_destination();old=_draft_state()
 if old and old.get('status')!='prepared':raise ValueError('Já houve tentativa; confira o resultado no Buffer.')
 org=_campaign_org();channel=_campaign_channel(_campaign_client(),org,p['buffer_channel_id'])
 _draft_generate(_draft_path())
 state={'status':'prepared','channel_id':str(channel['id']),'handle':str(channel.get('name') or channel.get('displayName') or ''),'organization_id':org,'sha256':hashlib.sha256(_draft_path().read_bytes()).hexdigest(),'caption':_TEST_CAPTION}
 _draft_save(state);return state
def _draft_send(body):
 p=_draft_destination();state=_draft_state();org=_campaign_org()
 if state.get('status')!='prepared' or body.get('confirmed') is not True or body.get('sha256')!=state.get('sha256') or body.get('channel_id')!=state.get('channel_id') or p['buffer_channel_id']!=state.get('channel_id') or org!=state.get('organization_id'):
  raise ValueError('Confira o vídeo de teste e o destino; não reenvie uma tentativa anterior.')
 client=_campaign_client();channel=_campaign_channel(client,org,p['buffer_channel_id'])
 if str(channel.get('name') or channel.get('displayName') or '')!=state['handle']:raise ValueError('Identidade do canal mudou; gere nova prévia antes de enviar.')
 with tempfile.TemporaryDirectory(dir=DATA) as d:
  copy=Path(d)/'test-private.mp4';shutil.copyfile(_draft_path(),copy)
  if hashlib.sha256(copy.read_bytes()).hexdigest()!=state['sha256']:raise ValueError('Vídeo alterado após a prévia.')
  _campaign_validate_media(copy)
  state['status']='sending';_draft_save(state) # Never retry, including after interruption.
  try:
   asset=client.upload_video(copy,org)
   post=client.create_post(state['channel_id'],asset['id'],_TEST_CAPTION,draft=True,organization_id=org)
   state['remote_id']=str(post['id']);_draft_save(state)
   if post.get('status')!='draft' or post.get('channelId')!=state['channel_id']:raise ValueError('Estado ou destino não confirmado.')
   verified=client.get_post(state['remote_id'])
   if verified.get('status')!='draft' or verified.get('channelId')!=state['channel_id']:raise ValueError('Estado ou destino não confirmado.')
   state.update(status='draft',message='Rascunho privado confirmado no Buffer. Não agende nem publique este vídeo.')
  except Exception as exc:
   if getattr(exc,'remote_id',None) and not state.get('remote_id'):state['remote_id']=str(exc.remote_id)
   state.update(status='needs_review',message='Resultado não confirmado. Confira o Buffer; nenhum reenvio automático.')
  _draft_save(state)
 return state

def _campaign_clip(cid):
 r,p=clip_path(cid)
 if r['status']!='aprovado' or not p.is_file():raise ValueError('Aprove um corte existente antes de agendar.')
 with db() as c:
  job=c.execute('SELECT source,title FROM jobs WHERE id=?',(r['job'],)).fetchone()
  if not job:raise ValueError('Origem do corte indisponível.')
 return r,p,job

def _campaign_cache(slug):
 path=DATA/('niche-radar-'+slug+'.json')
 try:return json.loads(path.read_text(encoding='utf-8'))
 except (OSError,ValueError):return {}

def _campaign_radar(slug,force=False):
 p=campaign_profiles.get_profile(campaign_db(),slug)
 if not p:raise ValueError('Perfil não encontrado.')
 slug=p['slug']
 if slug not in ('masculino','feminino','achadinhos'):raise ValueError('Nicho sem radar específico.')
 with _CAMPAIGN_CACHE_LOCK:
  old=_campaign_cache(slug);now=time.time()
  if old and old.get('status')!='missing_api_key' and now-old.get('checked_at',0)<1800:return old
  if not force and old.get('status')!='missing_api_key' and old.get('date')==_dt.datetime.now(_BRT).date().isoformat():return old
  result=niche_radar.search_youtube_candidates(slug,_secret('CORTES_YOUTUBE_API_KEY'),max_terms=2,max_results_per_term=5)
  result['checked_at']=now;result['date']=_dt.datetime.now(_BRT).date().isoformat()
  # A failed query does not overwrite the last useful list.
  if not result.get('candidates') and old.get('candidates'):
   result['previous_candidates']=old['candidates']
  atomic_json(DATA/('niche-radar-'+slug+'.json'),result)
  return result

def campaign_radar_tick():
 if not campaign_settings()['radar_enabled'] or not _secret('CORTES_YOUTUBE_API_KEY'):return
 if _dt.datetime.now(_BRT).hour<7:return
 for p in campaign_profiles.list_profiles(campaign_db()):
  if p['slug'] in ('masculino','feminino','achadinhos'):
   _campaign_radar(p['slug'])

def campaign_state():
 profiles=campaign_profiles.list_summaries(campaign_db())
 jobs=campaign_queue.list_items(campaign_db())
 # Never return absolute paths, source-rights evidence, reservation tokens or credentials.
 safe_keys={'id','profile_id','channel_id','clip_id','caption','scheduled_at','status','remote_id','remote_status','error','created_at','is_ai_generated','is_branded_content','rights'}
 items=[{k:v for k,v in x.items() if k in safe_keys} for x in jobs]
 return {'homologation':HOMOLOGATION,'profiles':profiles,'queue':items,'settings':campaign_settings(),'has_key':bool(_secret(_CAMPAIGN_KEY)), 'draft_test':_draft_state() if HOMOLOGATION else {},
 'has_youtube_key':bool(_secret('CORTES_YOUTUBE_API_KEY')),
 'radar':{p['slug']:_campaign_cache(p['slug']) for p in profiles if p['slug'] in ('masculino','feminino','achadinhos')}}

def campaign_action(body):
 cmd=body.get('cmd')
 if not HOMOLOGATION and cmd in ('draft_prepare','draft_send'):raise ValueError('Teste exclusivo do modo de homologação.')
 if HOMOLOGATION and cmd not in ('draft_prepare','draft_send','key','organizations','organization','channels','bind','bind_all','check_connections','followers','status'):
  raise ValueError('Modo de homologação: somente consultas, configuração e rascunho privado explícito; nenhum agendamento.')
 if cmd=='radar':return {'result':_campaign_radar(str(body['profile_id']),True)}
 # The dedicated worker holds this same lock while contacting Buffer.
 with PRO_LOCKS[3]:
  if cmd=='draft_prepare':return _draft_prepare()
  if cmd=='draft_send':return _draft_send(body)
  if cmd=='key':
   key=_credential_text(body.get('key'));client=_campaign_client(key)
   orgs=client.list_organizations()
   if not orgs:raise ValueError('Nenhuma organização acessível no Buffer.')
   current=campaign_settings()['organization_id']
   if current and not any(str(x.get('id'))==current for x in orgs):
    raise ValueError('A nova chave não tem acesso à organização já vinculada.')
   _save_secrets({_CAMPAIGN_KEY:key})
   _campaign_settings_save(enabled=False)
   return {'organizations':orgs,'message':'Chave verificada, guardada localmente. Selecionar organização.'}
  if cmd=='check_connections':return _campaign_check_connections()
  if cmd=='bind_all':return _campaign_bind_all(body)
  if cmd=='organizations':return {'organizations':_campaign_client().list_organizations()}
  if cmd=='organization':
   org=_campaign_org(body.get('organization_id'))
   client=_campaign_client()
   if not any(str(x.get('id'))==org for x in client.list_organizations()):raise ValueError('Organização não autorizada.')
   old=campaign_settings()['organization_id']
   if old and old!=org and any(p.get('buffer_channel_id') for p in campaign_profiles.list_profiles(campaign_db())):
    raise ValueError('Desvincule os canais antes de trocar a organização.')
   channels=_campaign_channels(client,org)
   _campaign_settings_save(organization_id=org,enabled=False)
   return {'channels':channels,'message':'Organização selecionada. Vincule cada perfil.'}
  if cmd=='channels':return {'channels':_campaign_channels(_campaign_client(),_campaign_org())}
  if cmd=='bind':
   p=campaign_profiles.get_profile(campaign_db(),body['profile_id'])
   cid=str(body.get('channel_id') or '').strip()
   if not p:raise ValueError('Perfil inexistente.')
   if body.get('confirmed') is not True:raise ValueError('Confirme o canal de destino.')
   if cid:
    channel=_campaign_channel(_campaign_client(),_campaign_org(),cid)
    handle=str(channel.get('name') or channel.get('username') or '')[:80]
    if not re.fullmatch(r'@?[A-Za-z0-9_.-]+',handle):handle=''
   else:handle=''
   if cid!=p.get('buffer_channel_id') and any(x.get('status') in ('queued','processing','needs_review','scheduled') and (x.get('status')!='scheduled' or x.get('scheduled_at',0)>time.time()) for x in campaign_queue.list_items(campaign_db(),p['id'])):
    raise ValueError('Confira/cancele os envios pendentes antes de alterar o canal.')
   campaign_profiles.update_profile(campaign_db(),p['id'],buffer_channel_id=cid or None,handle=handle,paused=True)
   return {'message':'Destino salvo. Perfil pausado até ser ativado.'}
  if cmd=='profile':
   paused=body.get('paused')
   if type(paused) is not bool:raise ValueError('Estado de pausa inválido.')
   p=campaign_profiles.get_profile(campaign_db(),body['profile_id'])
   if not p:raise ValueError('Perfil inexistente.')
   if not paused:
    if not p.get('buffer_channel_id'):raise ValueError('Vincule a conta antes de ativar.')
    _campaign_channel(_campaign_client(),_campaign_org(),p['buffer_channel_id'])
   campaign_profiles.update_profile(campaign_db(),p['id'],paused=paused,daily_limit=int(body['daily_limit']))
   return {'message':'Perfil atualizado. Pausar não cancela publicações já agendadas no Buffer.'}
  if cmd=='followers':
   campaign_profiles.record_followers(campaign_db(),body['profile_id'],body['followers'])
   return {'message':'Contagem informada registrada na data atual.'}
  if cmd=='enabled':
   value=body.get('enabled')
   if type(value) is not bool:raise ValueError('Estado inválido.')
   if value:
    if body.get('confirmed') is not True:raise ValueError('Confirme a automação da fila aprovada.')
    if not campaign_settings()['organization_id'] or not _secret(_CAMPAIGN_KEY):raise ValueError('Conecte o Buffer primeiro.')
    if not any(not p['paused'] and p.get('buffer_channel_id') for p in campaign_profiles.list_profiles(campaign_db())):raise ValueError('Ative pelo menos um perfil.')
   _campaign_settings_save(enabled=value)
   return {'message':'Automação '+('ativada. Apenas a fila aprovada será enviada.' if value else 'pausada. Confira agendamentos remotos no Buffer.')}
  if cmd=='radar_enabled':
   value=body.get('enabled')
   if type(value) is not bool:raise ValueError('Estado inválido.')
   if value and not _secret('CORTES_YOUTUBE_API_KEY'):raise ValueError('Configure a API YouTube no Radar antes de ativar.')
   _campaign_settings_save(radar_enabled=value)
   return {'message':'Radar diário '+('ativado (07h, Brasília, computador ligado).' if value else 'desativado.')}
  if cmd=='enqueue':
   if body.get('approved') is not True:raise ValueError('Confirme a aprovação, direitos e conta antes de agendar.')
   p=campaign_profiles.get_profile(campaign_db(),body['profile_id'])
   if not p or not p.get('buffer_channel_id'):raise ValueError('Vincule um perfil a uma conta TikTok.')
   if str(body.get('channel_id'))!=str(p['buffer_channel_id']):raise ValueError('Destino alterado. Atualize a página e confira a conta.')
   cid=int(body['clip_id']);r,path,job=_campaign_clip(cid)
   _campaign_validate_media(path)
   scheduled_at=int(body['scheduled_at'])
   if not time.time()+300<scheduled_at<=time.time()+86400*30:raise ValueError('Escolha um horário entre 5 minutos e 30 dias à frente (Brasília).')
   with db() as c:
    if c.execute("SELECT 1 FROM publications WHERE clip_id=? AND network='tiktok' AND status NOT IN ('cancelado','falhou')",(cid,)).fetchone():raise ValueError('Este corte já está registrado na distribuição TikTok anterior.')
   row=campaign_queue.enqueue(campaign_db(),profile_id=p['id'],channel_id=p['buffer_channel_id'],clip_id=cid,
    video_path=path,source_id=str(job['source']),rights=body['rights'],rights_evidence=body.get('rights_evidence',''),
    caption=body.get('caption',''),scheduled_at=scheduled_at,approved=True,is_ai_generated=body.get('is_ai_generated') is True,
    is_branded_content=body.get('is_branded_content') is True)
   return {'id':row['id'],'message':'Corte em fila aprovada. O Buffer só receberá quando ativar a automação.'}
  if cmd=='cancel':
   campaign_queue.cancel(campaign_db(),int(body['id']))
   return {'message':'Item local cancelado. Agendamentos remotos precisam ser conferidos no Buffer.'}
  if cmd=='status':
   item=next((r for r in campaign_queue.list_items(campaign_db()) if r['id']==int(body['id'])),None)
   if not item or not item.get('remote_id'):raise ValueError('Sem ID de publicação remota. Confira diretamente no Buffer.')
   result=_campaign_client().get_post(item['remote_id'])
   status=str(result.get('status','desconhecido'))
   if str(result.get('channelId'))!=item['channel_id']:raise ValueError('O post remoto não corresponde à conta vinculada. Confira diretamente no Buffer.')
   if item['status'] in ('scheduled','needs_review'):campaign_queue.update_remote_status(campaign_db(),item['id'],status)
   return {'remote_status':status,'message':'Status informado pelo Buffer: '+status}
  raise ValueError('Ação de campanha inválida.')

def campaign_tick():
 cfg=campaign_settings()
 if HOMOLOGATION or not cfg['enabled'] or config()['paused'] or not _secret(_CAMPAIGN_KEY):return
 item=campaign_queue.reserve_next(campaign_db())
 if not item:return
 token=item['reservation_token'];iid=item['id']
 remote='';state='failed';error='Envio não iniciado. Confira o corte e a conexão.'
 # After create_post starts, even an unclassified exception is treated as ambiguous.
 started=False
 try:
  p=campaign_profiles.get_profile(campaign_db(),item['profile_id'])
  if not p or p['paused'] or p.get('buffer_channel_id')!=item['channel_id']:raise ValueError('Perfil pausado ou destino alterado.')
  _,path,job=_campaign_clip(item['clip_id'])
  if path.resolve()!=Path(item['video_path']).resolve() or str(job['source'])!=item['source_id']:raise ValueError('Corte ou origem alterados.')
  with db() as c:
   if c.execute("SELECT 1 FROM publications WHERE clip_id=? AND network='tiktok' AND status NOT IN ('cancelado','falhou')",(item['clip_id'],)).fetchone():raise ValueError('Envio TikTok já registrado na distribuição anterior.')
  client=_campaign_client();org=_campaign_org()
  _campaign_channel(client,org,item['channel_id'])
  if item['scheduled_at']<=time.time()+120:raise ValueError('Horário próximo demais. Reagende manualmente.')
  try:campaign_queue.validate_reservation(campaign_db(),iid,token)
  except ValueError:
   log('Campanhas TikTok',f'Item {iid}: reserva não liberada. Revise a fila.');return
  if path.stat().st_size>1024**3:raise ValueError('Arquivo excede o limite de 1 GB.')
  # Freeze the exact reviewed bytes so another editor cannot change the upload.
  with tempfile.TemporaryDirectory(prefix='buffer-media-',dir=DATA) as temp:
   staged=Path(temp)/'approved.mp4';shutil.copyfile(path,staged)
   with staged.open('rb') as f:verified=hashlib.file_digest(f,'sha256').hexdigest()
   if verified!=item['video_hash']:raise ValueError('Arquivo mudou desde a aprovação.')
   _campaign_validate_media(staged)
   asset=client.upload_video(staged,org)
  if config()['paused'] or not campaign_settings()['enabled']:raise ValueError('Operação pausada durante o upload.')
  _campaign_clip(item['clip_id'])
  if item['scheduled_at']<=time.time()+120:raise ValueError('Horário perdido durante o upload. Reagende manualmente.')
  # Explicit future time and always automatic publishing; manual-only features
  # require using Buffer/TikTok directly, never falling back to an immediate send.
  due=_dt.datetime.fromtimestamp(item['scheduled_at'],_dt.timezone.utc).isoformat().replace('+00:00','Z')
  started=True
  result=client.create_post(item['channel_id'],asset['id'],item['caption'],draft=False,due_at=due,
   is_ai_generated=bool(item['is_ai_generated']),is_branded_content=bool(item['is_branded_content']),organization_id=org)
  remote=str(result.get('id') or '')
  if not remote:raise BufferAmbiguousError('Buffer sem identificador.')
  state='scheduled';error=''
 except BufferAmbiguousError as exc:
  remote=str(exc.remote_id or '') if started else ''
  state='needs_review';error='Resultado inconclusivo. Confira o Buffer antes de qualquer nova tentativa.'
 except BufferError as exc:
  state='needs_review' if getattr(exc,'ambiguous',False) else 'failed'
  error='Confira a conta e o Buffer; nenhum reenvio automático.'
 except Exception:
  state='needs_review' if started else 'failed'
  error='Confira o Buffer antes de repetir.' if started else 'Falha antes do agendamento. Confira corte, prazo e conta.'
 campaign_queue.record_result(campaign_db(),iid,token,status=state,remote_id=remote,error=error)
 log('Campanhas TikTok',f'Item {iid}: '+state)


class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def end_headers(self):
  nonce=getattr(self,'nonce','')
  for k,v in [('X-Frame-Options','DENY'),('Cross-Origin-Resource-Policy','same-origin'),('Cache-Control','no-store'),('Referrer-Policy','no-referrer'),('X-Content-Type-Options','nosniff'),('Content-Security-Policy',"frame-ancestors 'none'; object-src 'none'; base-uri 'none'; connect-src 'self'; script-src 'nonce-"+nonce+"'; form-action 'self'")]:self.send_header(k,v)
  super().end_headers()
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
  if path=='/oauth/tiktok':
   try:
    tiktok_auth_finish(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query));self.send({'message':'TikTok conectado. Volte ao Cortes Studio e clique em Atualizar.'})
   except Exception:self.send({'error':'Autorização TikTok não concluída. Confira a URI de retorno, o Sandbox e os escopos; inicie novamente.'},400)
   return
  if path=='/oauth/google':
   try:
    auth_finish(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query));self.send({'message':'YouTube conectado. Volte ao Cortes Studio.'})
   except Exception:self.send({'error':'Autorização não concluída. Inicie novamente pelo aplicativo.'},400)
   return
  if path=='/':
   self.nonce=secrets.token_urlsafe(24)
   body=(ROOT/'templates'/'index.html').read_text(encoding='utf-8').replace('__TOKEN__',TOKEN).replace('<script>',f'<script nonce="{self.nonce}">').encode();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body)
  elif path=='/video/buffer-private-test':
   try:
    if not HOMOLOGATION or not _draft_path().is_file():raise ValueError()
    self.serve_video(_draft_path())
   except (ValueError,OSError):self.send({'error':'Vídeo de teste indisponível'},404)
  elif path=='/api/campaign':
   if self.headers.get('X-Token')!=TOKEN:return self.send({'error':'Acesso negado'},403)
   try:self.send(campaign_state())
   except Exception as e:
    log('Campanhas TikTok',type(e).__name__);self.send({'error':'Campanhas indisponíveis. Reabra o aplicativo.'},500)
  elif path=='/api/pro':
   if self.headers.get('X-Token')!=TOKEN:return self.send({'error':'Acesso negado'},403)
   try:self.send(pro_state())
   except Exception as e:
    log('Painel',type(e).__name__)
    self.send({'error':'Não foi possível consultar os módulos. Reabra o programa.'},500)
  elif path=='/api/state':
   with db() as c:self.send({'version':VERSION,'homologation':HOMOLOGATION,'config':config(),'jobs':[dict(r) for r in c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 300')],'clips':[dict(r) for r in c.execute('SELECT * FROM clips ORDER BY id DESC LIMIT 2000')], 'analyses':[dict(r) for r in c.execute('SELECT * FROM analyses ORDER BY rowid DESC LIMIT 100')],'progress':progress_snapshot(),'events':[dict(r) for r in c.execute('SELECT * FROM events ORDER BY id DESC LIMIT 15')]})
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
   if not 0<n<1800000:raise ValueError('Pedido inválido')
   body=json.loads(self.rfile.read(n));action=body['action']
   if HOMOLOGATION and action!='campaign':raise ValueError('Modo de homologação: use exclusivamente a Central TikTok.')
   if action in ('social','growth','radar','distribution','automation','approve_many','campaign'):
    try:
     if action=='approve_many':result=bulk_approval(body['ids'])
     else:result={'social':social_action,'growth':growth_action,'radar':radar_action,'distribution':distribution_action,'automation':automation_save,'campaign':campaign_action}[action](body)
     return self.send(result or {'ok':True})
    except (ValueError,BufferError) as err:
     msg=str(err)
     if re.search(r'(?i)(bearer |access_token=|client_secret=|[?&]key=)',msg):msg='Verifique as credenciais e permissões da rede.'
     return self.send({'error':msg[:400]},400)
    except Exception as err:
     log('Painel','Falha em '+action+' ('+type(err).__name__+')')
     return self.send({'error':'Operação indisponível. Confira as configurações e tente novamente.'},400)
   if action=='auth':return self.send(auth_start())
   if action=='logout':
    social_logout();return self.send({'message':'Sessão local encerrada.'})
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
    with db() as c:
     c.execute('BEGIN IMMEDIATE')
     if action!='approve':
      if _campaign_reserved(c,int(body['id'])):raise ValueError('Confira/cancele este corte na Central TikTok antes de retirar a aprovação.')
      if c.execute("SELECT 1 FROM publications WHERE clip_id=? AND status IN ('enviando','nativo')",(int(body['id']),)).fetchone():raise ValueError('Envio em curso ou programado na plataforma. Confira a conta de destino.')
      c.execute("UPDATE publications SET status='cancelado',error='Aprovação retirada.' WHERE clip_id=? AND status IN ('agendado','falhou')",(int(body['id']),))
     c.execute('UPDATE clips SET status=? WHERE id=?',('aprovado' if action=='approve' else ('revisao' if action=='restore' else 'rejeitado'),int(body['id'])))
   else:raise ValueError('Ação desconhecida')
   WAKE.set();self.send({'ok':True})
  except Exception as e:self.send({'error':str(e)},400)

if __name__=='__main__':
 server=ThreadingHTTPServer(('127.0.0.1',8765),Handler);init()
 if not HOMOLOGATION:
  start_automation()
  threading.Thread(target=worker,daemon=True).start()
 else:
  _campaign_settings_save(enabled=False)
  print('HOMOLOGACAO: nenhum worker de producao ou envio ativo.')
 print('Cortes Studio: http://127.0.0.1:8765 — mantenha esta janela aberta.')
 if '--no-browser' not in sys.argv:webbrowser.open('http://127.0.0.1:8765')
 try:server.serve_forever()
 except KeyboardInterrupt:STOP.set();server.server_close()
