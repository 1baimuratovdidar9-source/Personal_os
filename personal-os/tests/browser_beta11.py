"""Chromium smoke through isolated TestClient bridge, no user accounts/files."""
import asyncio
import os
import tempfile
from pathlib import Path
from playwright.async_api import async_playwright
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from app.main import app
from app.core.db import initialize
from app.modules.notes.models import Note
from app.modules.integrations.transfer import encrypt_package
from app.modules.integrations.folder_sync import initialize_folder

ROOT=Path(__file__).resolve().parents[1]
PASS='browser smoke encrypted transfer password'
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

async def main():
    html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
    js=(ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'dest'/'personal.sqlite3')
        share=Path(td)/'shared';share.mkdir()
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            source=initialize(Path(td)/'src'/'personal.sqlite3')
            with Session(source) as db:
                n=Note(title='Conflicted note',body='Remote content for review')
                db.add(n);db.commit()
                ident=n.id;created=n.created_at;updated=n.updated_at
            package=encrypt_package(source,PASS)
            source.dispose()
            with Session(client.app.state.engine) as db:
                db.add(Note(id=ident,title='Conflicted note',body='Local text for review',created_at=created,updated_at=updated))
                db.commit()
            initialize_folder(str(share),PASS)
            async with async_playwright() as p:
                browser=await p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(15000)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:asyncio.create_task(d.accept()))
                def call(path,method,headers,body,bytes_mode):
                    send_headers={**H,**headers}
                    if bytes_mode:r=client.request(method,path,headers=send_headers,content=bytes(body))
                    else:r=client.request(method,path,headers=send_headers,json=body)
                    try: data=r.json()
                    except ValueError: data={'detail':'Server error'}
                    return {'status':r.status_code,'text':data}
                await page.expose_function('pythonApi11',call)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                  let payload=null,binary=false;
                  if(opts.body instanceof Blob){payload=Array.from(new Uint8Array(await opts.body.arrayBuffer()));binary=true;}
                  else if(opts.body!==undefined){payload=JSON.parse(opts.body);}
                  const x=await window.pythonApi11(path,opts.method||'GET',opts.headers||{},payload,binary);
                  return {ok:x.status>=200&&x.status<300,status:x.status,json:async()=>x.text,blob:async()=>new Blob([])};
                };undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.locator('#themequick').click()
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.locator('nav button[data-page="integrations"]').click()
                await page.locator('#folder-sync-status').wait_for()
                await page.locator('#folder-sync-check').click()
                await page.wait_for_function("document.querySelector('#folder-sync-status').textContent.includes('Настроено')")
                await page.locator('#folder-sync-run').click()
                await page.wait_for_function("document.querySelector('#folder-sync-result').textContent.includes('Устройств: 0')")
                await page.locator('#transfer-file').set_input_files({'name':'device.postransfer','mimeType':'application/octet-stream','buffer':package})
                await page.locator('#transfer-password').fill(PASS)
                await page.locator('#transfer-preview').click()
                await page.wait_for_function("document.querySelector('#transfer-status').textContent.includes('конфликты 1')")
                assert await page.locator('#transfer-conflicts select').count()==1
                await page.locator('#transfer-conflicts select').select_option('incoming')
                await page.locator('#transfer-resolve').click()
                await page.wait_for_function("document.querySelector('#transfer-status').textContent.includes('заменено локальных записей: 1')")
                assert client.get('/api/v1/notes').json()[0]['body']=='Remote content for review'
                assert not errors,errors
                await page.screenshot(path='/mnt/data/personal-os-unified-beta11-preview.png',full_page=True)
                print('BROWSER_OK: folder sync status/run, explicit conflict resolution, light theme, no JavaScript errors')
                await browser.close()

if __name__=='__main__': asyncio.run(main())
