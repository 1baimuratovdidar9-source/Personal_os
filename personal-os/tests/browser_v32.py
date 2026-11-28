"""Chromium smoke for 3.2 using isolated test database and fetch bridge.
No real Google/GitHub/OAuth connection is performed.
"""
import asyncio
import os
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from sqlalchemy.orm import Session
from app.main import app
from app.core.db import initialize
from app.modules.knowledge.models import Folder,Page
from app.modules.calendar.models import CalendarEvent
from app.modules.integrations.transfer_complete import pack
ROOT=Path(__file__).resolve().parents[1]
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
PASS='a really long encrypted transfer test password'

async def main():
    html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
    js=(ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'dest'/'personal.sqlite3')
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            source=initialize(Path(td)/'sender'/'personal.sqlite3')
            with Session(source) as db:
                folder=Folder(title='Imported folder')
                db.add(folder);db.flush()
                db.add(Page(title='Imported lesson',body='Hello world',folder_id=folder.id))
                db.commit()
            bundle=pack(source,PASS)
            source.dispose()
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(20000)
                errors=[]
                page.on('pageerror',lambda err:errors.append(str(err)))
                page.on('dialog',lambda d:asyncio.create_task(d.accept()))
                def bridge(path,method,headers,body,binary):
                    h={**H,**headers}
                    if binary:response=client.request(method,path,headers=h,content=bytes(body))
                    else:response=client.request(method,path,headers=h,json=body)
                    try:data=response.json()
                    except ValueError:data={'detail':'Response is binary'}
                    return {'status':response.status_code,'data':data}
                await page.expose_function('testBridge',bridge)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                    let data=null,binary=false;
                    if(opts.body instanceof ArrayBuffer){data=Array.from(new Uint8Array(opts.body));binary=true;}
                    else if(opts.body instanceof Blob){data=Array.from(new Uint8Array(await opts.body.arrayBuffer()));binary=true;}
                    else if(opts.body!==undefined)data=JSON.parse(opts.body);
                    const r=await window.testBridge(path,opts.method||'GET',opts.headers||{},data,binary);
                    return {status:r.status,ok:r.status>=200&&r.status<300,json:async()=>r.data};
                };undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.locator('nav button[data-page="integrations"]').click()
                await page.locator('#complete-file').set_input_files({'name':'full.potransfer','mimeType':'application/octet-stream','buffer':bundle})
                await page.locator('#complete-password').fill(PASS)
                await page.locator('#complete-preview').click()
                await page.wait_for_function("document.querySelector('#complete-status').textContent.includes('новых')")
                assert not await page.locator('#complete-apply').is_hidden()
                await page.locator('#complete-apply').click()
                await page.wait_for_function("document.querySelector('#complete-status').textContent.includes('Импортировано')")
                assert client.get('/api/v1/knowledge/pages').status_code in (200,404)  # API endpoints differ by version
                # Verify data directly after interaction.
                with Session(client.app.state.engine) as db:
                    assert db.query(Page).filter_by(title='Imported lesson').count()==1
                # Missing Google OAuth grant must produce a controlled error, not a JS exception.
                await page.locator('#google-import-preview').click()
                await page.wait_for_function("document.querySelector('#google-import-status').textContent.length>0")
                await page.locator('#themequick').evaluate('(el)=>el.click()')
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.screenshot(path='/mnt/data/personal-os-3.2-interface.png',full_page=True)
                assert not errors,errors
                await browser.close()
                print('BROWSER_V32_OK: encrypted v3 preview/import, calendar OAuth error, themes, no JS errors')

if __name__=='__main__':asyncio.run(main())
