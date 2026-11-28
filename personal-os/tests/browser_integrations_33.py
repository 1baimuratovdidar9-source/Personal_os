"""Chromium smoke using a TestClient bridge. No real external requests."""
import asyncio
import os
import tempfile
import time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright
from app.main import app
from app.modules.integrations import remote_actions as remote
from app.modules.integrations import telegram as tg

ROOT=Path(__file__).resolve().parents[1]
H={'Origin':'http://127.0.0.1:8000','X-Personal-OS':'local-ui'}
class Response:
 def __init__(self,data):self.status_code=200;self.content=b'{}';self._data=data
 def raise_for_status(self):pass
 def json(self):return self._data

async def main():
 html=(ROOT/'frontend/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'frontend/style.css').read_text()+'</style>').replace('<script type="module" src="/static/app.js"></script>','')
 js=(ROOT/'frontend/app.js').read_text()
 with tempfile.TemporaryDirectory() as td:
  os.environ['PERSONAL_OS_DB']=str(Path(td)/'personal.sqlite3')
  os.environ['PERSONAL_OS_TELEGRAM_BOT_TOKEN']='123456789:'+'X'*35
  os.environ['PERSONAL_OS_TELEGRAM_CHAT_ID']='1234567890'
  with TestClient(app,base_url='http://127.0.0.1:8000') as c:
   t=datetime(2026,12,9,tzinfo=timezone.utc)
   ev=c.post('/api/v1/calendar',headers=H,json={'title':'Presentation','start_at':t.isoformat(),'end_at':(t+timedelta(hours=1)).isoformat()}).json()
   c.app.state.oauth_tokens['calendar_publish']={'token':'demo-access-token','expiry':time.monotonic()+3600}
   c.app.state.oauth_tokens['drive_backup']={'token':'demo-access-token','expiry':time.monotonic()+3600}
   published=[];telegram=[]
   class Fake:
    async def __aenter__(self):return self
    async def __aexit__(self,*a):pass
    async def post(self,url,**kw):
     if url==remote.CALENDAR_URL:
      published.append(kw['json']);return Response({'id':kw['json']['id']})
     if url==remote.DRIVE_UPLOAD_URL:
      return Response({'id':'drivefile_1234567890'})
     if url.startswith('https://api.telegram.org/bot'):
      telegram.append(kw['json']['text']);return Response({'ok':True})
     raise AssertionError('unknown URL '+url)
    async def get(self,url,**kw):
     if url==remote.DRIVE_LIST_URL:return Response({'files':[]})
     raise AssertionError('unknown GET '+url)
   remote.httpx.AsyncClient=lambda **kw:Fake()
   tg.httpx.AsyncClient=lambda **kw:Fake()
   async with async_playwright() as playwright:
    browser=await playwright.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
    page=await browser.new_page(viewport={'width':1366,'height':768},timezone_id='Asia/Almaty')
    page.set_default_timeout(15000)
    errors=[]
    page.on('pageerror',lambda err:errors.append(str(err)))
    page.on('dialog',lambda d:asyncio.create_task(d.accept()))
    def bridge(path,method,headers,body):
     response=c.request(method,path,headers={**H,**headers},json=body)
     try:data=response.json()
     except ValueError:data={'detail':'binary'}
     return {'status':response.status_code,'data':data}
    await page.expose_function('testBridge',bridge)
    await page.set_content(html)
    await page.evaluate('''window.fetch=async(path,opts={})=>{
      const body=opts.body===undefined?null:JSON.parse(opts.body);
      const r=await window.testBridge(path,opts.method||'GET',opts.headers||{},body);
      return {status:r.status,ok:r.status>=200&&r.status<300,json:async()=>r.data};
    };undefined''')
    await page.add_script_tag(content=js)
    await page.locator('body:not(.auth-booting)').wait_for()
    await page.locator('nav button[data-page="integrations"]').click()
    await page.locator('#google-publish-event').select_option(ev['id'])
    await page.locator('#google-publish-preview').click()
    await page.locator('#google-publish-confirm:not([hidden])').wait_for()
    await page.locator('#google-publish-confirm').click()
    await page.wait_for_function("document.querySelector('#google-publish-status').textContent.includes('отправлено')")
    await page.locator('#drive-backup-form input[name="password"]').fill('strong password for tests')
    await page.locator('#drive-backup-form button[type="submit"]').click()
    await page.wait_for_function("document.querySelector('#drive-backup-status').textContent.includes('отправлена')")
    await page.locator('#telegram-test').click()
    await page.wait_for_function("document.querySelector('#telegram-status').textContent.includes('отправлено')")
    await page.locator('#telegram-digest').click()
    await page.wait_for_function("document.querySelector('#telegram-status').textContent.includes('Отправлено')")
    await page.locator('#themequick').click()
    assert await page.locator('html').get_attribute('data-theme')=='light'
    await page.screenshot(path='/mnt/data/personal-os-3.3-integrations-preview.png',full_page=True)
    assert not errors,errors
    assert len(published)==1 and len(telegram)==2
    await browser.close()
    print('BROWSER_3_3_OK: Google Calendar publish, Drive encrypted upload, Telegram send, themes')

if __name__=='__main__':asyncio.run(main())
