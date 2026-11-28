"""Chromium smoke with FastAPI TestClient bridge; does not touch real user data."""
import asyncio
import os
import tempfile
from pathlib import Path
from playwright.async_api import async_playwright
from fastapi.testclient import TestClient
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
H = {'origin': 'http://127.0.0.1:8000', 'x-personal-os': 'local-ui'}

async def main():
    html = (ROOT/'frontend/index.html').read_text().replace(
        '<link rel="stylesheet" href="/static/style.css">',
        '<style>' + (ROOT/'frontend/style.css').read_text() + '</style>'
    ).replace('<script type="module" src="/static/app.js"></script>', '')
    js = (ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB'] = str(Path(td)/'personal.sqlite3')
        with TestClient(app, base_url='http://127.0.0.1:8000') as client:
            async with async_playwright() as p:
                browser = await p.chromium.launch(executable_path='/usr/bin/chromium', args=['--no-sandbox'],headless=True)
                page = await browser.new_page(viewport={'width':1366,'height':768}, timezone_id='Asia/Almaty')
                page.set_default_timeout(14000)
                errors = []
                page.on('pageerror',lambda e: errors.append(str(e)))
                page.on('dialog', lambda d: asyncio.create_task(d.accept()))
                def call(path, method, body):
                    r = client.request(method,path,headers=H,json=body)
                    try: value = r.json()
                    except Exception: value = {'detail':r.text}
                    return {'status':r.status_code,'body':value}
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
                await page.locator('nav button[data-page="integrations"]').click()
                source = ('BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:study-series\r\n'
                          'SUMMARY:English practice\r\nDTSTART:20261207T100000Z\r\n'
                          'DTEND:20261207T110000Z\r\nRRULE:FREQ=WEEKLY;COUNT=4;BYDAY=MO,WE\r\n'
                          'END:VEVENT\r\nEND:VCALENDAR\r\n').encode()
                await page.locator('#ics-file').set_input_files({'name':'school.ics','mimeType':'text/calendar','buffer':source})
                await page.locator('#ics-preview').click()
                await page.wait_for_function("document.querySelector('#ics-status').textContent.includes('4')")
                assert 'серий: 1' in await page.locator('#ics-status').inner_text()
                await page.locator('#ics-apply').click()
                await page.wait_for_function("document.querySelector('#ics-status').textContent.includes('Добавлено: 4')")
                assert len(client.get('/api/v1/calendar').json())==4
                await page.locator('nav button[data-page="settings"]').click()
                await page.locator('#backupnew').click()
                await page.locator('#backuplist .backup-row').first.wait_for()
                await page.locator('#backuplist .backup-row').first.get_by_role('button',name='Проверить').click()
                await page.wait_for_function("document.querySelector('#backup-verify-status').textContent.includes('целостность подтверждена')")
                await page.screenshot(path='/mnt/data/personal-os-unified-beta9-preview.png',full_page=True)
                assert not errors,errors
                print('BROWSER_OK: calendar recurrence import, backup verify, light theme, no JS exceptions')
                await browser.close()

if __name__ == '__main__':
    asyncio.run(main())
