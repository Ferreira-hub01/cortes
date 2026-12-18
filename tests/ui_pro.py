import os,sys,tempfile,shutil,threading,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from playwright.sync_api import sync_playwright
with tempfile.TemporaryDirectory() as d:
 root=Path(d);shutil.copytree(app.ROOT/'templates',root/'templates');app.ROOT=root;app.DATA=root/'dados';app.DATA.mkdir();app.CFG=root/'config.json';app.CFG.write_text(json.dumps(app.DEFAULT));(root/'entrada').mkdir();(root/'saida'/'test').mkdir(parents=True);app.init()
 # Isolated DB and mock account. No worker, no external publication.
 app.social_accounts=lambda:[dict(id='test',name='Conta <em>teste</em>',network='youtube',status='conectada',permissions='teste')]
 app.add('https://example.com/v','Gravação teste')
 (root/'saida/test/corte.mp4').write_bytes(b'test')
 with app.db() as c:c.execute("INSERT INTO clips(job,file,title,start,end,status) VALUES (1,'test/corte.mp4','Corte de teste Minecraft',0,25,'aprovado')")
 server=app.ThreadingHTTPServer(('127.0.0.1',8765),app.Handler)
 threading.Thread(target=server.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as p:
   b=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
   page=b.new_page(timezone_id='America/Sao_Paulo')
   page.set_default_timeout(3000)
   errors=[]
   page.on('pageerror',lambda e:errors.append(str(e)))
   page.on('dialog',lambda d:d.accept())
   page.goto('http://127.0.0.1:8765')
   try:
    page.locator('#pro h2').first.wait_for()
    for width in (1440,375):
     page.set_viewport_size(dict(width=width,height=900))
     for tab in 'overview radar streamers accounts reports hours growth automation calendar distribution'.split():
      page.locator('[data-tab='+tab+']').click()
      page.locator('.p-head').wait_for()
      assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(tab,width)
      assert not page.locator('#pro em').count()
     page.locator('[data-do=pick]').click()
     page.locator('#p-acct0').check()
     page.select_option('#p-strategy','now')
     page.locator('[data-do=plan]').click()
     page.locator('[data-do=schedule]').wait_for()
    page.locator('[data-do=schedule]').click()
    page.locator('#p-grid').wait_for()
    page.locator('#p-pub0 summary').click()
    page.locator('[data-do=cancel]').click()
    page.locator('#p-pub0').get_by_text('cancelado',exact=True).wait_for()
    with app.db() as c:assert c.execute('SELECT status FROM publications').fetchone()[0]=='cancelado'
    assert not errors,errors
    print('Dashboard, 10 abas, 1440 e 375 px, aprovação prévia, planejamento, agendamento e cancelamento local com conta simulada: OK')
   except Exception:
    print(errors,page.locator('#toast').inner_text(),page.locator('#pro').inner_text()[:500]);raise
   finally:b.close()
 finally:server.shutdown();server.server_close()
