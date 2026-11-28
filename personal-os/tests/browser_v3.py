"""Chromium smoke against a temporary FastAPI database via isolated bridge."""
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
    with tempfile.TemporaryDirectory() as td:
        os.environ['PERSONAL_OS_DB']=str(Path(td)/'personal.sqlite3')
        with TestClient(app,base_url='http://127.0.0.1:8000') as client:
            for i in range(4):
                r=client.post('/api/v1/tasks',headers=H,json={'title':f'IELTS Study task {i+1}', 'due_date':f'2026-11-{23+i:02d}','estimated_minutes':40,'priority':2});assert r.status_code==201,r.text
            ev=client.post('/api/v1/calendar',headers=H,json={'title':'School review','start_at':'2026-11-23T15:00:00+05:00','end_at':'2026-11-23T16:00:00+05:00'});assert ev.status_code==201,ev.text
            tr=client.post('/api/v1/education/tracks',headers=H,json={'title':'IELTS','kind':'ielts'}).json()
            client.post('/api/v1/education/results',headers=H,json={'track_id':tr['id'],'section':'Listening','score':22,'max_score':40,'taken_on':'2026-11-22'})
            a=client.post('/api/v1/knowledge/pages',headers=H,json={'title':'Conditionals','body':'Linked to [[Grammar]]','tags':['English']}).json()
            b=client.post('/api/v1/knowledge/pages',headers=H,json={'title':'Grammar','body':'Practice [[Conditionals]]','tags':['English']}).json()
            async with async_playwright() as p:
                browser=await p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
                page.set_default_timeout(12000)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:asyncio.create_task(d.accept()))
                def bridge(path,method,headers,body):
                    h={**H,**headers}
                    r=client.request(method,path,headers=h,json=body)
                    try:data=r.json()
                    except ValueError:data={'detail':'Unexpected response'}
                    return {'status':r.status_code,'data':data}
                await page.expose_function('testBridgeV3',bridge)
                await page.set_content(html)
                await page.evaluate('''window.fetch=async(path,opts={})=>{
                    const body=opts.body===undefined?null:JSON.parse(opts.body);
                    const r=await window.testBridgeV3(path,opts.method||'GET',opts.headers||{},body);
                    return {status:r.status,ok:r.status>=200&&r.status<300,json:async()=>r.data};
                };undefined''')
                await page.add_script_tag(content=js)
                await page.locator('body:not(.auth-booting)').wait_for()
                await page.wait_for_function("document.querySelector('#briefing-content').textContent.includes('Активные')")
                # local palettes
                await page.locator('#quicksearch').click()
                assert await page.locator('.command-item').count()>3
                await page.locator('#command-input').fill('Создать задачу')
                await page.locator('#command-input').press('Enter')
                await page.locator('#editor[open]').wait_for()
                await page.locator('#cancel').click()
                # workspaces and density
                await page.locator('#workspace-select').select_option('projects')
                await page.wait_for_function("document.querySelector('[data-widget=time]').hidden===true")
                await page.locator('#workspace-select').select_option('study')
                await page.locator('#density').select_option('compact')
                assert await page.locator('body').evaluate('(e)=>e.classList.contains("density-compact")')
                await page.locator('#notifications-button').click()
                await page.locator('#notifications-dialog[open]').wait_for()
                assert await page.locator('#notification-list button').count()>=1
                await page.locator('#notifications-dialog button.close-dialog').click()
                await page.locator('#themequick').click()
                assert await page.locator('html').get_attribute('data-theme')=='light'
                await page.screenshot(path='/mnt/data/personal-os-3.0-dashboard.png',full_page=True)
                await page.locator('nav button[data-page="settings"]').click()
                await page.locator('#accent-select').select_option('teal')
                assert await page.locator('html').get_attribute('data-accent')=='teal'
                await page.locator('nav button[data-page="dashboard"]').click()
                await page.locator('#themequick').click()
                await page.screenshot(path='/mnt/data/personal-os-3.0-dark-preview.png',full_page=True)
                # calendar month and week
                await page.locator('nav button[data-page="calendar"]').click()
                await page.locator('#calday').fill('2026-11-23')
                await page.locator('#calview').select_option('month')
                await page.wait_for_function("document.querySelectorAll('#calendar-grid button').length>=28")
                assert await page.locator('#calitems').get_by_text('School review').count()==1
                await page.screenshot(path='/mnt/data/personal-os-3.0-calendar-preview.png',full_page=True)
                # planning weekly preview
                await page.locator('nav button[data-page="planning"]').click()
                await page.locator('#planform input[name="day"]').fill('2026-11-23')
                await page.locator('details.weekly-planning summary').click()
                await page.locator('#plan-week').click()
                await page.wait_for_function("document.querySelector('#week-preview').textContent.includes('2026-11-23')")
                assert await page.locator('#accept-week').is_enabled()
                # knowledge graph
                await page.locator('nav button[data-page="knowledge"]').click()
                await page.wait_for_function("document.querySelectorAll('#kbgraph circle.graph-node').length===2")
                await page.screenshot(path='/mnt/data/personal-os-3.0-knowledge-preview.png',full_page=True)
                await page.locator('#kbgraph circle.graph-node').first.click()
                await page.locator('#kb-view[open]').wait_for()
                await page.locator('#kb-view button.close-dialog').click()
                # mobile navigation
                await page.set_viewport_size({'width':390,'height':844})
                await page.locator('#menu-toggle').click()
                assert await page.locator('body').evaluate('(e)=>e.classList.contains("menu-open")')
                await page.locator('nav button[data-page="dashboard"]').click()
                assert not await page.locator('body').evaluate('(e)=>e.classList.contains("menu-open")')
                assert not errors,errors
                await browser.close()
                print('BROWSER_V3_OK: briefing, actions, workspace profiles, density, theme, month calendar, weekly plan, knowledge graph, mobile nav')

if __name__=='__main__':asyncio.run(main())
