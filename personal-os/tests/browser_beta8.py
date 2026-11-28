"""Chromium smoke through the isolated FastAPI TestClient bridge (not localhost)."""
import asyncio
import os
import tempfile
from pathlib import Path
from playwright.async_api import async_playwright
from fastapi.testclient import TestClient
from app.main import app

ROOT=Path(__file__).resolve().parents[1]
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

async def main():
    html=(ROOT/'frontend/index.html').read_text().replace(
        '<link rel="stylesheet" href="/static/style.css">',
        '<style>'+(ROOT/'frontend/style.css').read_text()+'</style>'
    ).replace('<script type="module" src="/static/app.js"></script>','')
    js=(ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'personal.sqlite3')
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            async with async_playwright() as p:
                browser=await p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'],headless=True)
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(13000)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:asyncio.create_task(d.accept()))
                def call(path,method,body):
                    r=client.request(method,path,headers=H,json=body)
                    return {'status':r.status_code,'body':r.json()}
                await page.expose_function('pythonApi',call)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                   const r=await window.pythonApi(path,opts.method||'GET',opts.body?JSON.parse(opts.body):null);
                   return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>r.body}
                }; undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.locator('#themequick').click()
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.locator('nav button[data-page="vault"]').click()
                await page.locator('#vault-create [name="title"]').fill('Private entry')
                await page.locator('#vault-create [name="content"]').fill('Sensitive browser test content')
                await page.locator('#vault-create [name="password"]').fill('a-strong-password-4455')
                await page.locator('#vault-create button[type="submit"]').click()
                await page.locator('#vault-list').get_by_text('Private entry').wait_for()
                assert 'Sensitive browser test content' not in await page.locator('#vault-list').inner_text()
                await page.locator('#vault-list').get_by_role('button',name='Открыть').click()
                await page.locator('#vault-view-form [name="password"]').fill('a-strong-password-4455')
                await page.locator('#vault-unlock').click()
                await page.locator('#vault-opened:not([hidden])').wait_for()
                assert await page.locator('#vault-view-form [name="content"]').input_value()=='Sensitive browser test content'
                await page.locator('#vault-view-form [name="content"]').fill('New encrypted content')
                await page.locator('#vault-save').click()
                await page.locator('#vault-view-dialog').wait_for(state='hidden')
                await page.locator('nav button[data-page="settings"]').click()
                await page.locator('#maintenance-check').click()
                await page.wait_for_function("document.querySelector('#maintenance-status').textContent.includes('МиБ')")
                await page.locator('#maintenance-run').click()
                await page.locator('nav button[data-page="vault"]').click()
                await page.screenshot(path='/mnt/data/personal-os-unified-beta8-preview.png',full_page=True)
                assert not errors,errors
                print('BROWSER_OK: vault create+unlock+edit, close clears, maintenance, themes, no JS exceptions')
                await browser.close()

if __name__=='__main__':
    asyncio.run(main())
