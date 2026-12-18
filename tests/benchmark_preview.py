import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app,time,statistics,tempfile
with tempfile.TemporaryDirectory() as d:
 src=Path(d)/'teste.mp4'
 app.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=1280x720:rate=30','-t','3','-c:v','libx264',str(src)])
 for fn in [app._decode_preview,app.preview_frame]:
  results=[]
  for i in range(6):
   start=time.perf_counter();assert fn(src,1);results.append((time.perf_counter()-start)*1000)
  print(fn.__name__, "primeira chamada (ms)", results[0], "mediana das cinco repetições (ms)",statistics.median(results[1:]))
