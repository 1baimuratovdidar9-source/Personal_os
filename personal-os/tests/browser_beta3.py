"""Optional browser smoke via FastAPI TestClient (does not use user's files)."""
import asyncio,os,tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app

ROOT=Path(__file__).resolve().parents[1]
async def main():
    html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
    js=(ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'test.sqlite3')
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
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
                await page.wait_for_timeout(350)
                await page.locator('nav button[data-page="reports"]').click()
                await page.wait_for_timeout(250)
                assert await page.locator('#reports').is_visible()
                assert await page.locator('#reportmetrics .report-metric').count()==6
                await page.locator('#reportprev').click();await page.wait_for_timeout(200)
                assert '—' in await page.locator('#reportperiod').inner_text()
                await page.locator('#reportcurrent').click();await page.wait_for_timeout(200)
                # Create an encrypted snapshot and check health status.
                await page.locator('nav button[data-page="settings"]').click()
                await page.locator('#backup-password').fill('correct-horse-staple-123')
                await page.locator('#secure-backup-form input[name=confirm]').fill('correct-horse-staple-123')
                await page.locator('#secure-backup-form button').click()
                await page.wait_for_timeout(700)
                assert await page.locator('#backuplist .backup-row').count()==1,await page.locator('#error').inner_text()
                assert 'Зашифрована' in await page.locator('#backuplist').inner_text()
                assert await page.locator('#backup-password').input_value()==''
                await page.locator('#backuphealth').click();await page.wait_for_timeout(200)
                assert 'База целая' in await page.locator('#backuphealthresult').inner_text()
                await page.locator('#pref-form select[name=theme]').select_option('light')
                await page.locator('#pref-form button.primary').click()
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.locator('nav button[data-page="reports"]').click();await page.wait_for_timeout(220)
                screenshot=Path('/mnt/data/personal-os-unified-beta3-preview.png')
                await page.screenshot(path=str(screenshot),full_page=True)
                assert not errors,errors
                print('BROWSER_OK: reports navigation, encrypted backup, storage health, light theme, no JS errors')
                await browser.close()
if __name__=='__main__':asyncio.run(main())
