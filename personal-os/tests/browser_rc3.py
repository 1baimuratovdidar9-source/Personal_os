"""Chromium UI smoke for 3.1 RC1 using an isolated temporary DB + API bridge."""
import asyncio
import os
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app
from app.modules.integrations.transfer_extended import make_package
from app.core.db import initialize
from app.modules.projects.models import Project
from sqlalchemy.orm import Session
ROOT=Path(__file__).resolve().parents[1]
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
PASS='protected package for browser test'

async def main():
    html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
    js=(ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'dest'/'personal.sqlite3')
        os.environ['PERSONAL_OS_GOOGLE_CLIENT_ID']='test-client-id'
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            src=initialize(Path(td)/'src'/'personal.sqlite3')
            with Session(src) as db:
                db.add(Project(title='Imported project',mode='simple',status='active'))
                db.commit()
            bundle=make_package(src,PASS)
            src.dispose()
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(18000)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:asyncio.create_task(d.accept()))
                def bridge(path,method,headers,body,binary):
                    h={**H,**headers}
                    if binary:r=client.request(method,path,headers=h,content=bytes(body))
                    else:r=client.request(method,path,headers=h,json=body)
                    try:data=r.json()
                    except ValueError:data={'detail':'Not JSON'}
                    return {'status':r.status_code,'data':data}
                await page.expose_function('rc3Bridge',bridge)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                    let data=null,binary=false;
                    if(opts.body instanceof ArrayBuffer){data=Array.from(new Uint8Array(opts.body));binary=true;}
                    else if(opts.body instanceof Blob){data=Array.from(new Uint8Array(await opts.body.arrayBuffer()));binary=true;}
                    else if(opts.body!==undefined)data=JSON.parse(opts.body);
                    const r=await window.rc3Bridge(path,opts.method||'GET',opts.headers||{},data,binary);
                    return {status:r.status,ok:r.status>=200&&r.status<300,json:async()=>r.data};
                };undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.locator('nav button[data-page="integrations"]').click()
                await page.wait_for_function("document.querySelector('#oauth-connectors').textContent.includes('Google Calendar')")
                assert await page.locator('#oauth-connectors').get_by_text('Подключить').count()>=1
                await page.locator('#extended-file').set_input_files({'name':'extended.postransfer','mimeType':'application/octet-stream','buffer':bundle})
                await page.locator('#extended-password').fill(PASS)
                await page.locator('#extended-preview').click()
                await page.wait_for_function("document.querySelector('#extended-status').textContent.includes('новые 1')")
                await page.locator('#extended-apply').click()
                await page.wait_for_function("document.querySelector('#extended-status').textContent.includes('Добавлено 1')")
                assert any(x['title']=='Imported project' for x in client.get('/api/v1/projects').json())
                await page.locator('nav button[data-page="settings"]').click()
                await page.locator('#performance-check').click()
                await page.wait_for_function("document.querySelector('#performance-report').textContent.includes('локальных измерений')")
                await page.locator('#themequick').click()
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.screenshot(path='/mnt/data/personal-os-3.1-rc1-preview.png',full_page=True)
                assert not errors,errors
                print('BROWSER_RC3_OK: OAuth status, extended encrypted import, performance metrics, theme')
                await browser.close()

if __name__=='__main__':asyncio.run(main())
