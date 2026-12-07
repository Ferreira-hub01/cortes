import os,sys,tempfile,shutil,threading,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from playwright.sync_api import sync_playwright
with tempfile.TemporaryDirectory() as d:
 root=Path(d);shutil.copytree(app.ROOT/'templates',root/'templates');app.ROOT=root;app.DATA=root/'dados';app.DATA.mkdir();app.CFG=root/'config.json';app.CFG.write_text(json.dumps(app.DEFAULT));(root/'entrada').mkdir();(root/'saida'/'test').mkdir(parents=True);app.init()
 src=root/'entrada'/'teste.mp4';app.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=10','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','2','-c:v','libx264','-c:a','aac',str(src)])
 app.add(str(src),'Gravação teste');app.add('https://example.com/2','Outra gravação');app.progress(2,'transcrevendo',42,detail='Bloco 0–180 s',total=5,completed=0)
 app.render(src,[],{'start':0,'end':1},root/'saida'/'test','@meuperfil')
 with app.db() as c:c.execute("INSERT INTO clips(job,file,title,start,end) VALUES (1,'test/corte.mp4','Corte de teste Minecraft',0,25)")
 server=app.ThreadingHTTPServer(('127.0.0.1',8765),app.Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as p:
   b=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);page=b.new_page(viewport={'width':1280,'height':1000},timezone_id='America/Sao_Paulo');errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.goto('http://127.0.0.1:8765');page.locator('#source').select_option('1');page.get_by_role('button',name='Rejeitar',exact=True).click();page.get_by_text('Nenhum corte nesta seleção.').wait_for();page.locator('#filter').select_option('rejeitado');page.get_by_role('button',name='Restaurar',exact=True).click();page.locator('#filter').select_option('revisao');page.get_by_text('Legenda de postagem + #',exact=True).click();page.get_by_role('button',name='Gerar legenda + #',exact=True).click();page.wait_for_function("document.querySelector('textarea').value.includes('Créditos:')");caption=page.get_by_label('Legenda para postagem',exact=True).input_value();page.get_by_role('button',name='Gerar outra sugestão',exact=True).click();page.wait_for_function('(before)=>document.querySelector("textarea").value!==before',arg=caption)
   page.get_by_label('Legenda para postagem',exact=True).fill('Texto editado preservado');
   with app.db() as c:c.execute("INSERT INTO clips(job,file,title,start,end) VALUES (1,'test2/corte.mp4','Outro corte',30,50)")
   page.get_by_text('Outro corte',exact=True).wait_for();assert page.get_by_label('Legenda para postagem',exact=True).last.input_value()=='Texto editado preservado'
   with app.db() as c:c.execute('DELETE FROM clips WHERE id=2')
   page.get_by_text('Outro corte',exact=True).wait_for(state='detached');page.get_by_role('button',name='Webcam 50 / jogo 50',exact=True).click();page.locator('#watermark').fill('@meucanal');page.locator('#position').select_option('bottom-left');page.locator('#framing summary').click();page.locator('#frameTime').fill('0');page.locator('#frameLoad').click();page.locator('#canvas').wait_for(state='visible')
   page.locator('#presentation').select_option('hook');page.locator('#hook').fill('Veja esta jogada');page.locator('#generate').click();assert 'selecione somente a webcam' in page.locator('#toast').inner_text();page.locator('#canvas').scroll_into_view_if_needed();box=page.locator('#canvas').bounding_box();page.mouse.move(box['x']+10,box['y']+150);page.mouse.down();page.mouse.move(box['x']+120,box['y']+250);page.mouse.up();assert page.evaluate('camSelected')
   page.locator('#saveMark').click();page.wait_for_function("document.querySelector('#toast').textContent==='Salvo'");page.wait_for_timeout(100);assert json.loads(app.CFG.read_text())['render']['position']=='bottom-left'
   page.get_by_text('Adicionar streamer',exact=True).click();page.locator('#name').fill('Streamer teste');page.locator('#newProfile').click();page.wait_for_function("document.querySelector('#profile').selectedOptions[0].textContent==='Streamer teste'");assert json.loads(app.CFG.read_text())['profiles'][-1]['name']=='Streamer teste'
   assert page.evaluate("localDate('2026-12-06 22:45:01')").endswith('19:45:01')
   report={'status':'pronto','message':'Picos calculados no histórico recebido.','messages':100,'first_message':0,'last_message':600,'peaks':[{'time':307.5,'messages':20,'participants':10,'ratio':4}]}
   with app.db() as c:c.execute('UPDATE jobs SET chat_summary=? WHERE id=1',(json.dumps(report),))
   page.get_by_text('Momentos de interesse do chat',exact=True).click();page.get_by_text('00:05:07 · 20 mensagens / 15 s',exact=True).wait_for();page.get_by_role('button',name='Usar este momento em sequência',exact=True).click();assert page.locator('#start').input_value()=='282';assert page.locator('#mode').input_value()=='series';assert page.locator('#criterion').is_disabled();page.locator('#mode').select_option('highlights');page.locator('#criterion').select_option('speech')

   page.locator('#count').select_option('7');assert page.locator('#generate').inner_text()=='Gerar 7 corte(s)'
   page.screenshot(path=str(root/'desktop.png'),full_page=True)
   page.get_by_text('Continuar este corte',exact=True).click();page.get_by_label('Quantidade de partes adicionais',exact=True).select_option('4');page.get_by_role('button',name='Gerar continuação',exact=True).click();page.wait_for_function("document.querySelector('#sourceState').textContent.includes('fila')");req=json.loads((app.DATA/'1'/'request.json').read_text());assert req['count']==4 and req['part']==2 and req['start']==25
   app.status(1,'revisao');page.wait_for_function("!document.querySelector('#generate').disabled");page.locator('#generate').click();page.wait_for_function("document.querySelector('#sourceState').textContent.includes('fila')");req=json.loads((app.DATA/'1'/'request.json').read_text());assert req['count']==7 and req['render']['position']=='bottom-left'
   page.set_viewport_size({'width':390,'height':844});page.screenshot(path=str(root/'mobile.png'),full_page=True);assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),page.evaluate('document.documentElement.scrollWidth');assert not errors,errors;b.close();print('UI desktop/mobile: seleção, rejeição/restauração, sugestões, prévia, quantidade, continuação, horário local e ausência de overflow: OK.')
 finally:server.shutdown();server.server_close()
