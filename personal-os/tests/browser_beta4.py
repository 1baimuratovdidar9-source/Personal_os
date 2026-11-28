"""UI smoke using Chromium and isolated FastAPI TestClient: never touches user data."""
import asyncio,os,tempfile
from pathlib import Path
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app

ROOT=Path(__file__).resolve().parents[1]
async def main():
    html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
    js=(ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'browser.sqlite3')
        os.environ.pop('PERSONAL_OS_GIT_REPOS',None)
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            tomorrow=(datetime.now(ZoneInfo('Asia/Almaty')).date()+timedelta(days=1)).isoformat()
            post=client.post('/api/v1/tasks',json={'title':'Практика английского','due_date':tomorrow},headers={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'})
            assert post.status_code==201,post.text
            async with async_playwright() as p:
                browser=await p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'],headless=True)
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(10000)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                def api_call(path,method,body):
                    r=client.request(method,path,headers={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'},json=body)
                    return {'status':r.status_code,'body':r.json()}
                await page.expose_function('pythonApi',api_call)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{const r=await window.pythonApi(path,opts.method||'GET',opts.body?JSON.parse(opts.body):null);return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>r.body}}; undefined''')
                await page.add_script_tag(content=js)
                await page.wait_for_timeout(300)
                await page.locator('nav button[data-page="assistant"]').click()
                await page.wait_for_timeout(300)
                assert await page.locator('#insightlist .unified-row').count()>=1
                assert 'Практика английского' in await page.locator('#insightlist').inner_text()
                await page.locator('#askform textarea').fill('Какие задачи требуют внимания?')
                await page.locator('#askform button.primary').click()
                await page.wait_for_timeout(350)
                assert 'Задачи на ближайшие 3 дня' in await page.locator('#assistantanswer').inner_text()
                # Real theme switch, still local.
                await page.locator('#themequick').click()
                await page.wait_for_timeout(120)
                assert await page.locator('html').get_attribute('data-theme')=='light'
                screenshot=Path('/mnt/data/personal-os-unified-beta4-preview.png')
                await page.screenshot(path=str(screenshot),full_page=True)
                await page.locator('nav button[data-page="integrations"]').click()
                await page.wait_for_timeout(220)
                assert 'не настроено' in (await page.locator('#gitrepositories').inner_text()).lower()
                await page.locator('#refreshgit').click()
                await page.wait_for_timeout(150)
                assert not errors,errors
                print('BROWSER_OK: local insights, assistant answer, light theme, Git panel, no JS errors')
                await browser.close()
if __name__=='__main__':asyncio.run(main())
