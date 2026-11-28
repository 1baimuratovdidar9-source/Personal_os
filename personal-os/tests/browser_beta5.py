"""Smoke in Chromium via isolated TestClient proxy; no real user database/network."""
import asyncio
import os
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app
from app.core.auth import write_password

ROOT = Path(__file__).resolve().parents[1]
H = {'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

async def main():
    html = (ROOT/'frontend/index.html').read_text()
    html = html.replace('<link rel="stylesheet" href="/static/style.css">',
                        '<style>'+(ROOT/'frontend/style.css').read_text()+'</style>')
    html = html.replace('<script type="module" src="/static/app.js"></script>', '')
    js = (ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB'] = str(Path(td)/'browser.sqlite3')
        write_password(Path(td)/'auth.json','the browser test password!')
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            async with async_playwright() as p:
                browser = await p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'],headless=True)
                page = await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(7000)
                errors=[]
                page.on('pageerror',lambda e: errors.append(str(e)))
                page.on('dialog',lambda d: asyncio.create_task(d.accept()))
                def api_call(path,method,body):
                    r=client.request(method,path,headers=H,json=body)
                    return {'status':r.status_code,'body':r.json()}
                await page.expose_function('pythonApi',api_call)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                  const r=await window.pythonApi(path,opts.method||'GET',opts.body?JSON.parse(opts.body):null);
                  return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>r.body};
                }; undefined''')
                await page.add_script_tag(content=js)
                await page.locator('#auth-gate').wait_for(state='visible')
                assert await page.locator('body').evaluate("e=>e.classList.contains('auth-locked')")
                await page.screenshot(path='/mnt/data/personal-os-unified-beta5-login-preview.png',full_page=True)
                await page.locator('#auth-password').fill('the browser test password!')
                await page.locator('#auth-form button').click()
                await page.locator('#auth-gate').wait_for(state='hidden')
                assert await page.locator('#logout').is_visible()
                await page.locator('#themequick').click()
                await page.wait_for_timeout(150)
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.locator('nav button[data-page="integrations"]').click()
                await page.locator('#ics-file').set_input_files({
                    'name':'classes.ics','mimeType':'text/calendar',
                    'buffer':b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:school-timer\r\nSUMMARY:Test from import\r\nDTSTART:20261205T100000Z\r\nDTEND:20261205T110000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n'
                })
                await page.locator('#ics-preview').click()
                await page.wait_for_timeout(250)
                assert 'распознано: 1' in (await page.locator('#ics-status').inner_text())
                assert await page.locator('#ics-apply').is_visible()
                await page.locator('#ics-apply').click()
                await page.wait_for_timeout(250)
                assert 'Добавлено: 1' in (await page.locator('#ics-status').inner_text())
                assert len(client.get('/api/v1/calendar').json())==1
                await page.screenshot(path='/mnt/data/personal-os-unified-beta5-calendar-preview.png',full_page=True)
                await page.locator('#logout').click()
                await page.locator('#auth-gate').wait_for(state='visible')
                assert client.get('/api/v1/tasks').status_code==401
                assert not errors,errors
                print('BROWSER_OK: password gate, login, theme, ICS preview/import, logout, no JS errors')
                await browser.close()

if __name__=='__main__':
    asyncio.run(main())
