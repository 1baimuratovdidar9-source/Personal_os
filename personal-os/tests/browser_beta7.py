"""Real Chromium UI interactions through a TestClient bridge with an isolated DB."""
import asyncio
import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
HEADERS = {'origin':'http://127.0.0.1:8000', 'x-personal-os':'local-ui'}

async def main():
    html = (ROOT / 'frontend/index.html').read_text()
    html = html.replace('<link rel="stylesheet" href="/static/style.css">',
                        '<style>' + (ROOT/'frontend/style.css').read_text() + '</style>')
    html = html.replace('<script type="module" src="/static/app.js"></script>', '')
    js = (ROOT/'frontend/app.js').read_text()
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp)/'personal.sqlite3'
        os.environ['PERSONAL_OS_DB'] = str(db_path)
        with TestClient(app, base_url='http://127.0.0.1:8000') as client:
            async with async_playwright() as p:
                browser = await p.chromium.launch(executable_path='/usr/bin/chromium',
                                                  args=['--no-sandbox'], headless=True)
                page = await browser.new_page(viewport={'width':1366,'height':768}, timezone_id='Asia/Almaty')
                page.set_default_timeout(10000)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:asyncio.create_task(d.accept()))
                def bridge(path,method,body):
                    result=client.request(method,path,headers=HEADERS,json=body)
                    return {'status':result.status_code,'body':result.json()}
                await page.expose_function('pythonApi',bridge)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                    const r=await window.pythonApi(path,opts.method||'GET',opts.body?JSON.parse(opts.body):null);
                    return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>r.body};
                }; undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.locator('#themequick').click()
                assert await page.locator('html').get_attribute('data-theme') == 'light'
                await page.locator('nav button[data-page="integrations"]').click()
                await page.locator('#tasks-csv-file').set_input_files({
                    'name':'tasks.csv','mimeType':'text/csv',
                    'buffer':b'title,description,status,priority,estimated_minutes,due_date\nMath,"Geometry problems",pending,2,30,2026-12-01\nEnglish,Reading,completed,3,60,\n'
                })
                await page.locator('#tasks-csv-preview').click()
                await page.wait_for_function("document.querySelector('#tasks-csv-status').textContent.includes('новых: 2')")
                assert await page.locator('#tasks-csv-apply').is_visible()
                await page.locator('#tasks-csv-apply').click()
                await page.wait_for_function("document.querySelector('#tasks-csv-status').textContent.includes('Добавлено: 2')")
                assert len(client.get('/api/v1/tasks?status=all').json()) == 2
                # The application's permission audit must be opt-in and functional.
                os.chmod(db_path,0o644)
                await page.locator('nav button[data-page="settings"]').click()
                await page.locator('#security-audit').click()
                await page.wait_for_function("document.querySelector('#security-status').textContent.includes('Обнаружено проблем')")
                assert await page.locator('#security-repair').is_visible()
                await page.locator('#security-repair').click()
                await page.wait_for_function("document.querySelector('#security-status').textContent.includes('Права файлов в порядке')")
                await page.locator('nav button[data-page="integrations"]').click()
                await page.screenshot(path='/mnt/data/personal-os-unified-beta7-preview.png',full_page=True)
                assert not errors,errors
                print('BROWSER_OK: csv preview+import, permission audit+repair, light theme, no JS exceptions')
                await browser.close()

if __name__ == '__main__':
    asyncio.run(main())
