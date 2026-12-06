"""Cortes Studio — local workers. Python 3.11+. No social publishing adapter installed."""
import hashlib, json, os, secrets, shutil, sqlite3, subprocess, sys, threading, time, webbrowser
import urllib.request, urllib.parse, xml.etree.ElementTree as ET
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ROOT=Path(__file__).resolve().parent
DATA=ROOT/'dados'; DATA.mkdir(exist_ok=True)
for name in ('entrada','saida'): (ROOT/name).mkdir(exist_ok=True)
TOKEN=secrets.token_urlsafe(32)
STOP=threading.Event(); WAKE=threading.Event(); MODEL=None
VERSION='0.5.0'
CFG=ROOT/'config.json'
DEFAULT={'channel_id':'UCnYjd7cPNluC7Hi9AZrBNMw','monitor':False,'paused':False,'poll_minutes':30,'max_sources_per_day':1,'clips_per_video':3,'model':'small','max_source_minutes':30,'source_credit':'LOUD Coringa · @LOUDCoringa','permission':'Autorização informada pelo usuário; condições não verificadas pelo aplicativo.'}
if not CFG.exists(): CFG.write_text(json.dumps(DEFAULT,ensure_ascii=False,indent=2),encoding='utf-8')
def config():
 c={**DEFAULT,**json.loads(CFG.read_text(encoding='utf-8'))}
 c.setdefault('profiles',[{'id':'default','name':'Coringa','channel_id':c['channel_id'],'credit':c['source_credit']}])
 c.setdefault('active_profile','default')
 c.setdefault('watermark','')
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
  c.execute("UPDATE jobs SET status='aguardando' WHERE status='fila'")
  c.execute("UPDATE jobs SET status='interrompido',error='Execução interrompida. Use Tentar novamente.' WHERE status IN ('baixando','transcrevendo','editando')")
def log(role,message):
 with db() as c:c.execute('INSERT INTO events(role,message) VALUES (?,?)',(role,message[:1500]))
def add(source,title,pid=None):
 with db() as c:
  c.execute('INSERT OR IGNORE INTO jobs(source,title,status,profile_id) VALUES (?,?,?,?)',(source,title,'aguardando',pid or config()['active_profile']))
 WAKE.set()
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
 seenfile=DATA/('vistos-'+prof['id']+'.json'); ids=set(json.loads(seenfile.read_text()) if seenfile.exists() else [])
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
  out.append({'start':s['start'],'end':end,'text':text,'score':score})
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
def captions(segments,start,end,path,credit):
 lines=['[Script Info]','ScriptType: v4.00+','PlayResX: 720','PlayResY: 1280','WrapStyle: 0','[V4+ Styles]','Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding','Style: Default,Arial,42,&H00FFFFFF,&H000000FF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,70,70,300,1','Style: Credit,Arial,30,&H40FFFFFF,&H000000FF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,1,0,8,50,50,110,1','[Events]','Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
 lines.append(f'Dialogue: 0,0:00:00.00,{ass_time(end-start)},Credit,,0,0,0,,{clean(credit)}')
 for s in segments:
  words=[w for w in s.get('words',[]) if w['end']>start and w['start']<end]
  for i in range(0,len(words),5):
   chunk=words[i:i+5];a=max(0,chunk[0]['start']-start);b=min(end-start,chunk[-1]['end']-start)
   if b>a:lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Default,,0,0,0,,{clean(' '.join(w['word'].strip() for w in chunk))}")
 path.write_text('\n'.join(lines),encoding='utf-8')

LAYOUTS={'blur','split50','split30','pip','fill'}
def validate_render(o):
 import math,re
 layout=o.get('layout','blur')
 if layout not in LAYOUTS:raise ValueError('Formato inválido')
 def box(v):
  if not isinstance(v,list) or len(v)!=4:raise ValueError('Área deve ter X,Y,largura,altura')
  x,y,w,h=map(float,v)
  if not all(math.isfinite(a) for a in (x,y,w,h)) or min(x,y)<0 or min(w,h)<.03 or x+w>1.001 or y+h>1.001:raise ValueError('Área fora dos limites da imagem')
  return [x,y,w,h]
 mark=str(o.get('watermark','')).strip()
 if mark and not re.fullmatch(r'@?[A-Za-z0-9_.]{1,32}',mark):raise ValueError('Marca-d’água: use seu @, letras, números, ponto ou sublinhado (até 32 caracteres)')
 if mark and not mark.startswith('@'):mark='@'+mark
 return {'layout':layout,'watermark':mark,'cam':box(o.get('cam',[0,0,.3,.3])),'game':box(o.get('game',[0,0,1,1]))}

def layout_graph(o):
 def crop(box):
  x,y,w,h=box
  return f'crop=trunc(iw*{w}/2)*2:trunc(ih*{h}/2)*2:trunc(iw*{x}/2)*2:trunc(ih*{y}/2)*2'
 def fill(w,h):return f'scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1'
 mode=o['layout'];cam=crop(o['cam']);game=crop(o['game'])
 if mode=='blur':
  g='[0:v]split=2[bg][fg];[bg]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,boxblur=20:2[back];[fg]scale=720:1000:force_original_aspect_ratio=decrease[front];[back][front]overlay=(W-w)/2:(H-h)/2[base]'
 elif mode in ('split50','split30'):
  h=640 if mode=='split50' else 384
  g=f'[0:v]split=2[c][g];[c]{cam},{fill(720,h)}[top];[g]{game},{fill(720,1280-h)}[bottom];[top][bottom]vstack=inputs=2[base]'
 elif mode=='pip':g=f'[0:v]split=2[c][g];[g]{game},{fill(720,1280)}[back];[c]{cam},{fill(250,250)}[front];[back][front]overlay=40:150[base]'
 else:g=f'[0:v]{game},{fill(720,1280)}[base]'
 return g+';[base]setsar=1,ass=legendas.ass[v]'

def source_for(j):
 with db() as c:row=c.execute('SELECT source FROM jobs WHERE id=?',(j,)).fetchone()
 if not row:raise ValueError('Gravação não encontrada')
 if row['source'].startswith('https://'):
  paths=[p for p in (DATA/str(j)).glob('origem.*') if p.suffix in ('.mp4','.mkv','.webm')]
  if not paths:raise ValueError('Prévia disponível após baixar a fonte. Para ajustar antes, coloque o arquivo em entrada.')
  return paths[0]
 p=Path(row['source']).resolve()
 if p.parent!=(ROOT/'entrada').resolve():raise ValueError('Caminho inválido')
 return p

def make_post(cid,network,topic=''):
 import re,unicodedata
 if network not in ('TikTok','Instagram','YouTube'):raise ValueError('Rede inválida')
 with db() as c:
  clip=c.execute('SELECT * FROM clips WHERE id=?',(cid,)).fetchone()
  if not clip:raise ValueError('Corte não encontrado')
  job=c.execute('SELECT * FROM jobs WHERE id=?',(clip['job'],)).fetchone()
 directory=(ROOT/'saida'/clip['file']).parent
 path=directory/'contexto.json'
 ctx=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'text':clip['title'],'credit':profile(job['profile_id'])['credit'],'source':job['source']}
 topic=str(topic).strip()[:100];excerpt=' '.join(ctx['text'].split())[:160]
 title=topic or excerpt
 if len(title)>90:title=title[:87].rsplit(' ',1)[0]+'…'
 name=profile(job['profile_id'])['name']
 def tag(t):return re.sub(r'[^A-Za-z0-9_]','',unicodedata.normalize('NFKD',t).encode('ascii','ignore').decode())[:40]
 tags=['cortes','streamer',tag(name)]
 if topic:tags.append(tag(topic))
 tags.append('Shorts' if network=='YouTube' else ('Reels' if network=='Instagram' else 'Clipes'))
 hashtags=' '.join('#'+t for t in dict.fromkeys(tags) if t)
 part=f"Parte {ctx.get('part')}/{ctx.get('parts')} · " if ctx.get('series') else ''
 cta={'TikTok':'Qual foi a melhor parte desse momento?','Instagram':'Quem também acompanhou essa live?','YouTube':'Comente o que achou deste trecho.'}[network]
 if ctx.get('series'):cta='Confira as outras partes no perfil quando publicadas.'
 origin=ctx['source'] if ctx['source'].startswith('https://') else 'Arquivo local — acrescente o link original.'
 attribution=f"Fonte: {ctx['credit']}\nOriginal: {origin}"
 body=f'{part}{title}\n\n{cta}\n\n{attribution}\n\n{hashtags}'
 result={'network':network,'title':(part+title)[:100],'caption':body,'hashtags':hashtags,'note':'Sugestão por modelo de texto e tema informado; não consulta hashtags em alta. Revise antes de publicar.'}
 (directory/('postagem-'+network.lower()+'.txt')).write_text(body,encoding='utf-8')
 return result

def render(source,segments,cut,folder,credit,options=None):
 folder.mkdir(exist_ok=True,parents=True); captions(segments,cut['start'],cut['end'],folder/'legendas.ass',credit)
 options=validate_render(options or {})
 graph=layout_graph(options)
 out=folder/'corte.mp4'
 run(['ffmpeg','-hide_banner','-loglevel','error','-y','-ss',str(cut['start']),'-i',str(source),'-t',str(cut['end']-cut['start']),'-filter_complex',graph,'-map','[v]','-map','0:a:0','-af','loudnorm=I=-16:TP=-1.5:LRA=11','-c:v','libx264','-preset','veryfast','-crf','22','-pix_fmt','yuv420p','-r','30','-c:a','aac','-ar','48000','-movflags','+faststart',str(out)],cwd=folder)
 info=probe(out);v=next(s for s in info['streams'] if s['codec_type']=='video')
 if (v['width'],v['height'])!=(720,1280) or not any(s['codec_type']=='audio' for s in info['streams']):raise RuntimeError('Verificação técnica do vídeo falhou.')
 if abs(float(info['format']['duration'])-(cut['end']-cut['start']))>1:raise RuntimeError('Duração inesperada.')
 return out

def process(job):
 global MODEL
 j=job['id'];cfg=config();cfg['source_credit']=profile(job['profile_id'])['credit'];folder=DATA/str(j);folder.mkdir(exist_ok=True)
 if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):raise RuntimeError('Instale FFmpeg e reabra o programa. Consulte LEIA-ME.')
 source=job['source']
 cached=[p for p in folder.glob('origem.*') if p.suffix in ('.mp4','.webm','.mkv')]
 if source.startswith('https://') and cached:source=str(cached[0])
 if source.startswith('https://'):
  status(j,'baixando');log('Pesquisador','Obtendo: '+job['title'])
  from yt_dlp import YoutubeDL
  opts={'outtmpl':str(folder/'origem.%(ext)s'),'format':'bv*[height<=720]+ba/b[height<=720]','merge_output_format':'mp4','noplaylist':True,'socket_timeout':30,'retries':1,'fragment_retries':1,'max_filesize':2_000_000_000,'quiet':True}
  with YoutubeDL(opts) as ydl:
   meta=ydl.extract_info(source,download=False)
   if meta.get('_type') in ('playlist','multi_video') or 'entries' in meta:raise RuntimeError('Use o link de um vídeo individual, não um perfil ou playlist.')
   if meta.get('is_live') or not meta.get('duration') or meta['duration']>cfg['max_source_minutes']*60:raise RuntimeError('Vídeo ao vivo ou acima do limite de duração configurado.')
   ydl.download([source])
  files=[p for p in folder.glob('origem.*') if p.suffix in ('.mp4','.mkv','.webm')]
  if not files:raise RuntimeError('Download não produziu vídeo.')
  source=str(files[0])
 else:
  p=Path(source).resolve()
  if p.parent not in ((ROOT/'entrada').resolve(),folder.resolve()):raise RuntimeError('Arquivo fora da pasta entrada.')
  source=str(p)
 info=probe(source)
 if float(info['format']['duration'])>cfg['max_source_minutes']*60:raise RuntimeError('Vídeo acima do limite de duração. Ajuste max_source_minutes em config.json.')
 if not any(s['codec_type']=='audio' for s in info['streams']):raise RuntimeError('Vídeo sem áudio.')
 request_path=folder/'request.json'
 request=json.loads(request_path.read_text()) if request_path.exists() else {}
 if request.get('mode')=='prepare':
  request_path.unlink();status(j,'aguardando');log('Editor','Fonte pronta para ajustar enquadramento.');return
 status(j,'transcrevendo');log('Editor','Transcrevendo '+job['title']+'. O primeiro uso baixa o modelo de voz.')
 transcript=folder/'transcricao.json'
 if transcript.exists():segments=json.loads(transcript.read_text(encoding='utf-8'))
 else:
  from faster_whisper import WhisperModel
  if MODEL is None:MODEL=WhisperModel(cfg['model'],device='cpu',compute_type='int8')
  result,_=MODEL.transcribe(source,language='pt',word_timestamps=True,vad_filter=True)
  segments=[{'start':s.start,'end':s.end,'text':s.text,'words':[{'start':w.start,'end':w.end,'word':w.word} for w in (s.words or [])]} for s in result]
  transcript.write_text(json.dumps(segments,ensure_ascii=False),encoding='utf-8')
 request_path=folder/'request.json'
 request=json.loads(request_path.read_text()) if request_path.exists() else {'mode':'highlights','count':3}
 with db() as c:
  used=[dict(x) for x in c.execute('SELECT start,end FROM clips WHERE job=?',(j,))]
  offset=c.execute('SELECT count(*) FROM clips WHERE job=?',(j,)).fetchone()[0]
 series=request['mode']=='series'
 cuts=sequence(segments,request.get('start',0),request.get('seconds',45),request['count']) if series else candidates(segments,request['count'],used)
 batch=secrets.token_hex(4)
 options=validate_render(request.get('render',{}))
 if len(cuts)<3:raise RuntimeError('Não há material suficiente para três novos cortes. Escolha outra gravação ou outro início para a sequência.')
 if not cuts:raise RuntimeError('Sem novos trechos elegíveis. Os intervalos anteriores, inclusive rejeitados, não são repetidos.')
 status(j,'editando')
 for i,cut in enumerate(cuts):
  out=render(source,segments,cut,ROOT/'saida'/f'{j:04d}_{offset+i+1}_{batch}',options['watermark']+(f' · Parte {i+1}/{len(cuts)}' if series else ''),options)
  title=(f'Série {batch} · Parte {i+1}/{len(cuts)} — ' if series else '')+' '.join(cut['text'].split()[:12])
  (out.parent/'postagem.txt').write_text(f'{title}\n\nFonte: {cfg["source_credit"]}\nVídeo original: {job["source"] if job["source"].startswith("https://") else "Arquivo local — preencha o link de origem antes de publicar"}\n\nTranscrição do trecho:\n{cut["text"]}\n\nRevisão humana de contexto, legenda e enquadramento pendente.\n',encoding='utf-8')
  (out.parent/'contexto.json').write_text(json.dumps({'text':cut['text'],'source':job['source'],'credit':cfg['source_credit'],'series':series,'part':i+1,'parts':len(cuts)},ensure_ascii=False),encoding='utf-8')
  with db() as c:c.execute('INSERT OR IGNORE INTO clips(job,file,title,start,end) VALUES (?,?,?,?,?)',(j,str(out.relative_to(ROOT/'saida')),title,cut['start'],cut['end']))
 if request_path.exists():request_path.unlink()
 status(j,'revisao');log('Revisor','MP4 conferido: resolução, áudio e duração. Revisão editorial pendente: '+job['title'])

def worker():
 last=0;last_update=0
 while not STOP.is_set():
  try:
   cfg=config()
   if time.time()-last_update>1800:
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
     job=c.execute("SELECT * FROM jobs WHERE status='fila' ORDER BY id LIMIT 1").fetchone()
    if job:
     try:process(job)
     except Exception as e:status(job['id'],'erro',str(e));log('Coordenador','Falha registrada, sem repetição automática: '+str(e))
  except Exception as e:log('Coordenador',str(e))
  WAKE.wait(10);WAKE.clear()

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send(self,obj,code=200):
  body=json.dumps(obj,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_GET(self):
  if self.headers.get('Host') not in ('127.0.0.1:8765','localhost:8765'):return self.send({'error':'Host inválido'},403)
  path=urllib.parse.urlparse(self.path).path
  if path=='/':
   body=(ROOT/'templates'/'index.html').read_text(encoding='utf-8').replace('__TOKEN__',TOKEN).encode();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body)
  elif path=='/api/state':
   with db() as c:self.send({'version':VERSION,'config':config(),'jobs':[dict(r) for r in c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 300')],'clips':[dict(r) for r in c.execute('SELECT * FROM clips ORDER BY id DESC LIMIT 100')],'events':[dict(r) for r in c.execute('SELECT * FROM events ORDER BY id DESC LIMIT 15')]})
  elif path.startswith('/frame/'):
   try:
    j=int(path.split('/')[-1]);t=float(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('t',['0'])[0]);src=source_for(j)
    if not 0<=t<=86400:raise ValueError('Tempo inválido')
    body=subprocess.check_output(['ffmpeg','-v','error','-ss',str(t),'-i',str(src),'-frames:v','1','-vf','scale=960:-2','-f','image2pipe','-vcodec','mjpeg','-'],timeout=40)
    self.send_response(200);self.send_header('Content-Type','image/jpeg');self.end_headers();self.wfile.write(body)
   except Exception as e:self.send({'error':str(e)},400)
  elif path.startswith('/video/'):
   try:
    cid=int(path.split('/')[-1])
    with db() as c:r=c.execute('SELECT file FROM clips WHERE id=?',(cid,)).fetchone()
    p=(ROOT/'saida'/r['file']).resolve()
    if not p.is_relative_to((ROOT/'saida').resolve()):raise ValueError()
    size=p.stat().st_size;self.send_response(200);self.send_header('Content-Type','video/mp4');self.send_header('Content-Length',str(size));self.end_headers()
    with p.open('rb') as f:shutil.copyfileobj(f,self.wfile)
   except (ValueError,TypeError,FileNotFoundError):self.send({'error':'Vídeo não encontrado'},404)
  else:self.send({'error':'Não encontrado'},404)
 def do_POST(self):
  if self.headers.get('Host') not in ('127.0.0.1:8765','localhost:8765') or self.headers.get('X-Token')!=TOKEN:return self.send({'error':'Acesso negado'},403)
  try:
   n=int(self.headers.get('Content-Length','0'))
   if not 0<n<10000:raise ValueError('Pedido inválido')
   body=json.loads(self.rfile.read(n));action=body['action']
   if action=='config':
    cfg=config()
    for k in ('monitor','paused'):
     if k in body:cfg[k]=bool(body[k])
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
     p=body['new_profile'];name=str(p['name']).strip()[:80];channel=str(p.get('channel_id','')).strip();credit=str(p['credit']).strip()[:150]
     if not name or not credit:raise ValueError('Preencha nome e crédito')
     if channel and not re.fullmatch(r'UC[A-Za-z0-9_-]{22}',channel):raise ValueError('ID de canal inválido: use UC seguido de 22 caracteres, ou deixe vazio para arquivos locais/links.')
     cfg['profiles'].append({'id':secrets.token_hex(8),'name':name,'channel_id':channel,'credit':credit})
    tmp=CFG.with_suffix('.tmp');tmp.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(CFG)
   elif action=='updates':
    import updater
    return self.send(updater.check(ROOT))
   elif action=='add':
    url=normalize_url(body['url']);add(url,'Gravação '+url.rsplit('/',1)[-1])
   elif action=='caption':
    return self.send(make_post(int(body['id']),body['network'],body.get('topic','')))
   elif action in ('generate','prepare'):
    j=int(body['id']);count=3;mode='prepare' if action=='prepare' else body.get('mode','highlights');start=float(body.get('start',0));seconds=int(body.get('seconds',45))
    if mode not in ('highlights','series','prepare') or not 1<=count<=20 or not 0<=start<=86400 or not 15<=seconds<=120:raise ValueError('Parâmetros inválidos')
    with db() as c:
     c.execute('BEGIN IMMEDIATE')
     row=c.execute('SELECT status FROM jobs WHERE id=?',(j,)).fetchone()
     if not row or row['status'] not in ('revisao','erro','interrompido','aguardando'):raise ValueError('Aguarde a conclusão do trabalho atual')
     folder=DATA/str(j);folder.mkdir(exist_ok=True)
     (folder/'request.json').write_text(json.dumps({'mode':mode,'count':count,'start':start,'seconds':seconds,'render':validate_render(body.get('render',{}))}))
     c.execute("UPDATE jobs SET status='fila',error='' WHERE id=?",(j,))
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
