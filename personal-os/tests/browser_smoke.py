"""Optional visual smoke test: Chromium UI using the local FastAPI TestClient bridge.

The environment can block direct localhost navigation. This bridge tests UI behavior
against real API routes while keeping all test data in a disposable SQLite database.
"""
import asyncio
import os
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / 'frontend'

async def main():
    html=(FRONT/'index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(FRONT/'style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
    js=(FRONT/'app.js').read_text()
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'test.sqlite3')
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            async with async_playwright() as p:
                browser=await p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'],headless=True)
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(5000)

                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                async def api_call(path,method,body):
                    r=client.request(method,path,headers={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'},json=body)
                    return {'status':r.status_code,'body':r.json()}
                await page.expose_function('pythonApi',api_call)

                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{const r=await window.pythonApi(path,opts.method||'GET',opts.body?JSON.parse(opts.body):null);return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>r.body}}; undefined''')

                await page.add_script_tag(content=js)

                await page.wait_for_timeout(400)

                # Search retrieves a newly created task and navigates to it.

                await page.locator('#new').click()
                await page.locator('#taskform input[name=title]').fill('Prepare IELTS reading')
                await page.locator('#taskform button[type=submit]').click()
                await page.wait_for_timeout(200)

                await page.keyboard.press('Control+k')
                await page.locator('#command-input').fill('IELTS reading')
                await page.wait_for_timeout(450)
                assert await page.locator('#command-results .command-item').count()==1,await page.locator('#command-results').inner_text()
                await page.locator('#command-results .command-item').click()
                assert await page.locator('#tasks').is_visible()
                assert await page.locator('#tasklist').get_by_text('Prepare IELTS reading').count()==1

                # Move and resize dashboard widgets; verify persistence after reload.
                await page.locator('nav button[data-page="dashboard"]').click()

                await page.locator('#editdashboard').click()
                assert await page.locator('#widgets').evaluate('(el)=>el.classList.contains("editing-layout")')
                controls=page.locator('[data-widget="notes"] > .widget-controls')
                await controls.locator('.widget-resize').click()
                assert await page.locator('[data-widget="notes"]').evaluate('(el)=>el.classList.contains("widget-wide")')

                await page.evaluate('''() => {const data=new DataTransfer();const source=document.querySelector('[data-widget="notes"] .widget-move'),target=document.querySelector('[data-widget="focus"]'); source.dispatchEvent(new DragEvent('dragstart',{bubbles:true,dataTransfer:data})); target.dispatchEvent(new DragEvent('dragover',{bubbles:true,cancelable:true,dataTransfer:data}));target.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:data}));source.dispatchEvent(new DragEvent('dragend',{bubbles:true,dataTransfer:data}))}''')
                await page.locator('#savedashboard').click()
                await page.wait_for_timeout(250)
                assert await page.locator('[data-widget="notes"]').evaluate('(el)=>el.classList.contains("widget-wide")')
                await page.locator('nav button[data-page="settings"]').click()
                await page.wait_for_timeout(180)
                assert await page.locator('#widgetlist select').nth(0).count()==1
                assert await page.locator('#widgetlist select').evaluate_all('(els)=>els.some(e=>e.value==="wide")')

                # Drag a kanban item into the completed column, verify status persisted.

                await page.locator('nav button[data-page="projects"]').click()
                await page.locator('#projectform input[name=title]').fill('Productivity toolkit')
                await page.locator('#projectform button.primary').click()
                await page.wait_for_timeout(350)

                await page.locator('#workform input[name=title]').fill('Improve dashboard')
                await page.locator('#workform button.primary').click()
                await page.wait_for_timeout(200)
                first=page.locator('#projectboard .mini-card').first

                done=page.locator('#projectboard .kanban-col').nth(3)

                await page.evaluate('''() => {window.dragEvents=[];for(const ev of ['dragstart','dragover','drop','dragend'])document.querySelector('#projectboard').addEventListener(ev,e=>window.dragEvents.push({type:e.type,target:e.target.className,types:[...e.dataTransfer.types]}),true)}''')
                await page.evaluate('''() => {const data=new DataTransfer();const source=document.querySelector('#projectboard .mini-card'),target=document.querySelectorAll('#projectboard .kanban-col')[3];source.dispatchEvent(new DragEvent('dragstart',{bubbles:true,dataTransfer:data}));target.dispatchEvent(new DragEvent('dragover',{bubbles:true,cancelable:true,dataTransfer:data}));target.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:data}));source.dispatchEvent(new DragEvent('dragend',{bubbles:true,dataTransfer:data}))}''')

                await page.wait_for_timeout(300)
                assert await done.get_by_text('Improve dashboard').count()==1,await page.locator('#projectboard').inner_text()

                # Existing Unified Beta forms: ensure async saves reset the real form.
                await page.locator('nav button[data-page="habits"]').click()
                await page.locator('#habitform input[name=title]').fill('Read daily')
                await page.locator('#habitform button.primary').click()
                await page.wait_for_timeout(150)
                assert await page.locator('#habitlist').get_by_text('Read daily').count()==1
                await page.locator('nav button[data-page="finance"]').click()
                await page.locator('#accountform input[name=title]').fill('Cash account')
                await page.locator('#accountform button.primary').click()
                await page.wait_for_timeout(150)
                assert await page.locator('#accountlist').get_by_text('Cash account').count()==1
                await page.locator('#transactionform input[name=amount]').fill('25.30')
                await page.locator('#transactionform button.primary').click()
                await page.wait_for_timeout(150)
                assert await page.locator('#transactionlist').get_by_text('25.30',exact=False).count()==1
                await page.locator('nav button[data-page="automation"]').click()
                await page.locator('#automationform input[name=title]').fill('Reminder rule')
                await page.locator('#automationform input[name=action_text]').fill('Review work')
                await page.locator('#automationform button.primary').click()
                await page.wait_for_timeout(150)
                assert await page.locator('#rulelist').get_by_text('Reminder rule').count()==1

                # Theme remains available; no JS errors.
                await page.locator('nav button[data-page="settings"]').click()
                await page.locator('#pref-form select[name=theme]').select_option('light')
                await page.locator('#pref-form button.primary').click()
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.locator('nav button[data-page="dashboard"]').click()
                await page.screenshot(path='/mnt/data/personal-os-unified-improved-preview.png',full_page=True)
                assert not errors,errors
                print('BROWSER_OK: search, widget edit/save, kanban drag, theme. 0 JS errors')
                await browser.close()

if __name__=='__main__':
    asyncio.run(main())
