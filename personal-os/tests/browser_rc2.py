"""UI smoke using temporary DB and isolated TestClient bridge; not a live localhost test."""
import asyncio
import os
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app

ROOT=Path(__file__).resolve().parents[1]
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

async def main():
    html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
    js=(ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as temp:
        os.environ['PERSONAL_OS_DB']=str(Path(temp)/'test.sqlite3')
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            d=client.post('/api/v1/flashcards/decks',headers=H,json={'title':'English vocabulary'}).json()
            async with async_playwright() as p:
                browser=await p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(15000)
                errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('dialog',lambda dialog:asyncio.create_task(dialog.accept()))
                def bridge(path,method,headers,body):
                    h={**H,**headers}
                    result=client.request(method,path,headers=h,json=body)
                    try: data=result.json()
                    except ValueError:data={'detail':'Unexpected response'}
                    return {'status':result.status_code,'data':data}
                await page.expose_function('testBridgeRC2',bridge)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                    const body=opts.body===undefined?null:JSON.parse(opts.body);
                    const r=await window.testBridgeRC2(path,opts.method||'GET',opts.headers||{},body);
                    return {status:r.status,ok:r.status>=200&&r.status<300,json:async()=>r.data};
                };undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.locator('nav button[data-page="flashcards"]').click()
                await page.wait_for_function("document.querySelector('#decklist').textContent.includes('English vocabulary')")
                await page.locator('.flashcard-import summary').click()
                await page.locator('#flash-import-file').set_input_files({
                    'name':'cards.csv','mimeType':'text/csv',
                    'buffer':b'front,back,note\nIndependent,Samostoyatelny,English\nAccurate,Tochny,IELTS\n'
                })
                await page.locator('#flash-import-preview').click()
                await page.wait_for_function("document.querySelector('#flash-import-state').textContent.includes('Новых: 2')")
                assert await page.locator('#flash-import-apply').is_enabled()
                await page.locator('#flash-import-apply').click()
                await page.wait_for_function("document.querySelector('#cardlist').textContent.includes('Independent')")
                assert await page.locator('#flash-forecast .forecast-row').count()==14
                await page.locator('#themequick').click()
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.screenshot(path='/mnt/data/personal-os-3.0-rc2-flashcards.png',full_page=True)
                await page.locator('#quicksearch').click()
                await page.locator('#command-input').fill('Accurate')
                await page.wait_for_function("document.querySelector('#command-results').textContent.includes('Accurate')")
                await page.locator('#command-results .command-item').filter(has_text='Accurate').click()
                await page.wait_for_function("document.querySelector('.flash-highlight')!==null")
                assert not errors,errors
                await browser.close()
                print('BROWSER_RC2_OK: CSV preview+confirm, list, forecast, theme, global search navigation')

if __name__=='__main__':asyncio.run(main())
