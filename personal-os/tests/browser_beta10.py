"""Chromium UI smoke through TestClient bridge; no real user files or accounts."""
import asyncio, os, tempfile
from pathlib import Path
from playwright.async_api import async_playwright
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from app.main import app
from app.core.db import initialize
from app.modules.tasks.models import Task
from app.modules.goals.models import Goal
from app.modules.integrations.transfer import encrypt_package

ROOT=Path(__file__).resolve().parents[1]
PASS='a reasonably long passphrase 2026'
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

async def main():
 html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
 js=(ROOT/'frontend/app.js').read_text()
 with tempfile.TemporaryDirectory() as td:
  os.environ['PERSONAL_OS_DB']=str(Path(td)/'dest'/'personal.sqlite3')
  with TestClient(app,base_url='http://127.0.0.1:8000') as client:
   src=initialize(Path(td)/'src'/'personal.sqlite3')
   with Session(src) as db:
    g=Goal(title='Imported education goal')
    db.add(g);db.flush()
    db.add(Task(title='Imported focus task',goal_id=g.id));db.commit()
   package=encrypt_package(src,PASS)
   src.dispose()
   async with async_playwright() as p:
    browser=await p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
    page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty',accept_downloads=True)
    page.set_default_timeout(15000)
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('dialog',lambda d:asyncio.create_task(d.accept()))
    def call(path,method,headers,body,bytes_mode):
     send_headers={**H,**headers}
     if bytes_mode:r=client.request(method,path,headers=send_headers,content=bytes(body))
     else:r=client.request(method,path,headers=send_headers,json=body)
     if r.headers.get('content-type','').startswith('application/octet-stream'):
      return {'status':r.status_code,'binary':list(r.content),'text':None}
     try: data=r.json()
     except ValueError: data={'detail':'Server response error'}
     return {'status':r.status_code,'binary':None,'text':data}
    await page.expose_function('pythonApi10',call)
    await page.set_content(html)
    await page.evaluate('''window.fetch=async(path,opts={})=>{
      let payload=null,binary=false;
      if(opts.body instanceof Blob){payload=Array.from(new Uint8Array(await opts.body.arrayBuffer()));binary=true;}
      else if(opts.body!==undefined){payload=JSON.parse(opts.body);}
      const x=await window.pythonApi10(path,opts.method||'GET',opts.headers||{},payload,binary);
      return {ok:x.status>=200&&x.status<300,status:x.status,
        json:async()=>x.text,blob:async()=>new Blob([new Uint8Array(x.binary||[])])};
     }; undefined''')
    await page.add_script_tag(content=js)
    await page.locator('body:not(.auth-booting)').wait_for()
    await page.locator('#themequick').click()
    assert await page.locator('html').get_attribute('data-theme')=='light'
    await page.locator('nav button[data-page="integrations"]').click()
    await page.locator('#transfer-file').set_input_files({'name':'transfer.postransfer','mimeType':'application/octet-stream','buffer':package})
    await page.locator('#transfer-password').fill(PASS)
    await page.locator('#transfer-preview').click()
    await page.wait_for_function("document.querySelector('#transfer-status').textContent.includes('новые 2')")
    assert len(client.get('/api/v1/tasks').json())==0
    await page.locator('#transfer-apply').click()
    await page.wait_for_function("document.querySelector('#transfer-status').textContent.includes('Добавлено: 2')")
    assert len(client.get('/api/v1/tasks').json())==1
    assert len(client.get('/api/v1/goals').json())==1
    await page.locator('#transfer-export-form [name="password"]').fill(PASS)
    await page.locator('#transfer-export-form [name="confirm"]').fill(PASS)
    async with page.expect_download() as dl:
     await page.locator('#transfer-export-form button[type="submit"]').click()
    download=await dl.value
    assert download.suggested_filename=='personal-os-transfer.postransfer'
    await page.screenshot(path='/mnt/data/personal-os-unified-beta10-preview.png',full_page=True)
    assert not errors,errors
    print('BROWSER_OK: transfer preview+import+export, light theme, no JS errors')
    await browser.close()

if __name__=='__main__':asyncio.run(main())
