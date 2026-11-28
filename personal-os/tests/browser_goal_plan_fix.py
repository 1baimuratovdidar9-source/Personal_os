import os,tempfile, pathlib
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
import sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from app.main import app
os.environ['PERSONAL_OS_DB']=tempfile.mktemp(suffix='.sqlite3')
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
with TestClient(app,base_url='http://127.0.0.1:8000') as client, sync_playwright() as p:
  browser=p.chromium.launch(headless=True,executable_path='/usr/bin/chromium',args=['--no-sandbox'])
  page=browser.new_page(viewport={'width':1366,'height':768})
  errors=[]
  page.on('pageerror',lambda e: errors.append(str(e)))
  def mock_server(path,method,body):
    hh=H.copy()
    if body:hh['content-type']='application/json'
    resp=client.request(method,path,headers=hh,content=body.encode('utf-8') if body else None)
    return {'status':resp.status_code,'body':resp.text}
  page.expose_function('mockServer',mock_server)
  html=ROOT/'frontend/index.html'.read_text()
  import re
  html=re.sub(r'<script type="module" src="/static/app.js"></script>','',html)
  html=re.sub(r'<link rel="stylesheet" href="/static/style.css">','',html)
  page.set_content(html)
  page.add_style_tag(content=ROOT/'frontend/style.css'.read_text())
  page.evaluate('''(() => { window.fetch = async (path, options={}) => {
    const raw=await window.mockServer(path, options.method||'GET', options.body||null);
    return new Response(raw.body,{status:raw.status,headers:{'content-type':'application/json'}});
  }; return true; })()''')
  page.add_script_tag(content=ROOT/'frontend/app.js'.read_text())
  page.locator('body:not(.auth-booting)').wait_for()
  page.locator('nav button[data-page=goals]').click()
  page.wait_for_timeout(100)
  page.locator('#new').click()
  page.locator('#goalform [name=title]').fill('Проверка цели')
  page.locator('#goalform button[type=submit]').click()
  page.locator('#goallist').get_by_text('Проверка цели').wait_for()
  page.locator('#goallist button',has_text='Правка').first.click()
  page.locator('#goalform [name=title]').fill('Исправленная цель')
  page.locator('#goalform button[type=submit]').click()
  page.locator('#goallist').get_by_text('Исправленная цель').wait_for()
  page.once('dialog',lambda d:d.accept())
  page.locator('#goallist button',has_text='Удалить').first.click()
  page.wait_for_timeout(100)
  assert page.locator('#goallist').get_by_text('Исправленная цель').count()==0
  # Add task via API and confirmed plan; test UI editing and clearing
  t=client.post('/api/v1/tasks',headers=H,json={'title':'Тест для плана'}).json()
  r=client.post('/api/v1/planning/accept',headers=H,json={'blocks':[{'task_id':t['id'],'start_at':'2026-12-03T09:00:00+00:00','end_at':'2026-12-03T09:30:00+00:00'}]})
  assert r.status_code==201,r.text
  page.locator('nav button[data-page=planning]').click()
  page.locator('#planform [name=day]').fill('2026-12-03');page.locator('#planform [name=day]').dispatch_event('change')
  page.locator('#plan-saved-list').get_by_text('Тест для плана').wait_for()
  page.locator('#plan-saved-list button',has_text='Изменить').first.click()
  page.locator('#plan-block-editor').wait_for(state='visible')
  page.locator('#plan-block-form [name=end_at]').fill('2026-12-03T15:00')
  page.locator('#plan-block-form button[type=submit]').click()
  page.locator('#plan-block-editor').wait_for(state='hidden')
  page.once('dialog',lambda d:d.accept())
  page.locator('#plan-clear').click()
  page.locator('#plan-saved-list').get_by_text('В этом периоде нет подтверждённых блоков.').wait_for()
  assert client.get('/api/v1/tasks/'+t['id']).status_code==200
  assert not errors,errors
  print('PASS Browser: goals create/edit/delete and planner edit/clear, no JS errors')
  browser.close()
