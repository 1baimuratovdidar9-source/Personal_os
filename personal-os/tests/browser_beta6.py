"""Browser smoke test with an isolated in-process API, never the user's database."""
import asyncio
import os
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app
from app.plugins.catalog import install_manifest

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
        with TestClient(app, base_url='http://127.0.0.1:8000') as client:
            install_manifest(ROOT/'examples/study_templates.json')
            async with async_playwright() as p:
                browser = await p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'],headless=True)
                page = await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(10000)
                errors = []
                page.on('pageerror',lambda e: errors.append(str(e)))
                page.on('dialog',lambda d: asyncio.create_task(d.accept()))
                def api_call(path, method, body):
                    response=client.request(method,path,headers=H,json=body)
                    return {'status':response.status_code, 'body':response.json()}
                await page.expose_function('pythonApi',api_call)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                    const r=await window.pythonApi(path,opts.method||'GET',opts.body?JSON.parse(opts.body):null);
                    return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>r.body};
                }; undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.locator('nav button[data-page="integrations"]').click()
                await page.locator('#pluginlist .plugin-card').wait_for()
                assert 'Шаблоны учёбы' in await page.locator('#pluginlist').inner_text()
                assert 'Выключено' in await page.locator('#pluginlist').inner_text()
                await page.get_by_role('button',name='Включить',exact=True).click()
                await page.get_by_role('button',name='Разбор ошибок пробника · задача').click()
                await page.get_by_role('button',name='Заметка о прогрессе · заметка').click()
                assert len(client.get('/api/v1/tasks?status=all').json()) == 1
                assert len(client.get('/api/v1/notes').json()) == 1
                await page.locator('#themequick').click()
                assert await page.locator('html').get_attribute('data-theme') == 'light'
                await page.screenshot(path='/mnt/data/personal-os-unified-beta6-preview.png',full_page=True)
                await page.get_by_role('button',name='Отключить',exact=True).click()
                await page.wait_for_function("document.querySelector('#pluginlist').textContent.includes('Выключено')")
                assert not errors, errors
                print('BROWSER_OK: navigation, plugin enable, task template, note template, light theme, disable')
                await browser.close()

if __name__=='__main__':
    asyncio.run(main())
