"""No external account/network required. All outbound HTTP is mocked."""
import os
import time
from datetime import datetime,timezone,timedelta
from urllib.parse import parse_qs,urlsplit

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.modules.integrations import remote_actions as remote, telegram as tg
from app.modules.integrations import oauth_readonly as oauth

H={'Origin':'http://127.0.0.1:8000','X-Personal-OS':'local-ui'}

def connected(client,kind):
    client.app.state.oauth_tokens[kind]={'token':'not-a-real-access-token','expiry':time.monotonic()+3600}

class Response:
    def __init__(self,status_code=200,payload=None,content=None):
        self.status_code=status_code
        self.payload=payload or {}
        self.content=content if content is not None else b'{}'
    def raise_for_status(self):
        if self.status_code>=400:
            import httpx
            raise httpx.HTTPStatusError('mock http error',request=httpx.Request('GET','https://example.org'),response=httpx.Response(self.status_code))
    def json(self):return self.payload

def test_calendar_publish_requires_scope_and_confirmation(monkeypatch,tmp_path):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    monkeypatch.setenv('PERSONAL_OS_GOOGLE_CLIENT_ID','client.example')
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        t=datetime(2026,12,5,tzinfo=timezone.utc)
        ev=c.post('/api/v1/calendar',headers=H,json={'title':'Exam','description':'Details',
             'start_at':t.isoformat(),'end_at':(t+timedelta(hours=1)).isoformat()}).json()
        endpoint='/api/v1/integrations/calendar-publish'
        assert c.post(endpoint+'/preview',headers=H,json={'event_id':ev['id']}).status_code==401
        connected(c,'calendar_publish')
        page=c.post(endpoint+'/preview',headers=H,json={'event_id':ev['id']})
        assert page.status_code==200,page.text
        ticket=page.json()['ticket']
        assert c.post(endpoint+'/confirm',headers=H,json={'ticket':'invalid-value-not-a-real-ticket'}).status_code==410
        sent=[]
        class Fake:
            async def __aenter__(self):return self
            async def __aexit__(self,*a):pass
            async def post(self,url,**kw):
                assert url==remote.CALENDAR_URL
                assert kw['json']['summary']=='Exam'
                assert kw['headers']['Authorization']=='Bearer not-a-real-access-token'
                sent.append(kw['json'])
                return Response(payload={'id':kw['json']['id']})
        monkeypatch.setattr(remote.httpx,'AsyncClient',lambda **kw:Fake())
        result=c.post(endpoint+'/confirm',headers=H,json={'ticket':ticket})
        assert result.status_code==200,result.text
        assert result.json()['published'] is True and len(sent)==1
        assert c.post(endpoint+'/confirm',headers=H,json={'ticket':ticket}).status_code==410
        # Old preview cannot override a locally changed record.
        t2=c.post(endpoint+'/preview',headers=H,json={'event_id':ev['id']}).json()['ticket']
        c.patch('/api/v1/calendar/'+ev['id'],headers=H,json={'title':'Changed'})
        assert c.post(endpoint+'/confirm',headers=H,json={'ticket':t2}).status_code==409
        assert len(sent)==1
        # Duplicate response is surfaced but does not replace the remote event.
        ticket3=c.post(endpoint+'/preview',headers=H,json={'event_id':ev['id']}).json()['ticket']
        class Conflict(Fake):
            async def post(self,*a,**kw):return Response(status_code=409)
        monkeypatch.setattr(remote.httpx,'AsyncClient',lambda **kw:Conflict())
        result=c.post(endpoint+'/confirm',headers=H,json={'ticket':ticket3})
        assert result.status_code==200 and result.json()['already_exists']

def test_google_drive_uses_encrypted_multipart_and_verified_download(monkeypatch,tmp_path):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        password='long and complex 2026'
        endpoint='/api/v1/integrations/drive-backup'
        assert c.post(endpoint+'/upload',headers=H,json={'password':password}).status_code==401
        connected(c,'drive_backup')
        observed=[]
        class Fake:
            async def __aenter__(self):return self
            async def __aexit__(self,*a):pass
            async def post(self,url,**kw):
                assert url==remote.DRIVE_UPLOAD_URL
                assert kw['headers']['Content-Type'].startswith('multipart/related')
                body=kw['content']
                assert b'payload.enc' not in body or len(body)>100
                assert b'personal.sqlite3' not in body
                observed.append(kw)
                return Response(payload={'id':'drivefile_1234567890'})
            async def get(self,url,**kw):
                assert url==remote.DRIVE_LIST_URL
                return Response(payload={'files':[{'id':'drivefile_1234567890','name':'personal-os-backup.posbackup','size':'123'}]})
        monkeypatch.setattr(remote.httpx,'AsyncClient',lambda **kw:Fake())
        r=c.post(endpoint+'/upload',headers=H,json={'password':password})
        assert r.status_code==200,r.text
        name=r.json()['name']
        assert name.endswith('.posbackup') and observed
        assert (tmp_path/'backups'/name).exists()
        assert c.get(endpoint+'/files').json()['items'][0]['id']=='drivefile_1234567890'
        from app.core.backup import verify_stored_backup
        assert verify_stored_backup(tmp_path/'backups'/name,password)['encrypted']
        # Download uses stream, then verifies decryption before placing in backups.
        class Stream:
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            def raise_for_status(self):pass
            async def aiter_bytes(self):
                blob=(tmp_path/'backups'/name).read_bytes()
                yield blob[:50]
                yield blob[50:]
        class FakeStream(Fake):
            def stream(self,method,url,**kw):
                assert method=='GET' and url.endswith('/drivefile_1234567890')
                return Stream()
        monkeypatch.setattr(remote.httpx,'AsyncClient',lambda **kw:FakeStream())
        r=c.post(endpoint+'/download',headers=H,json={'password':password,'file_id':'drivefile_1234567890'})
        assert r.status_code==200,r.text
        assert r.json()['verified'] and not r.json()['restored_to_active_database']
        assert (tmp_path/'backups'/r.json()['name']).exists()
        err=c.post(endpoint+'/download',headers=H,json={'password':'incorrect password','file_id':'drivefile_1234567890'})
        assert err.status_code==422
        assert c.post(endpoint+'/download',headers=H,json={'password':password,'file_id':'bad/../id'}).status_code==422

def test_telegram_explicit_only_redacted_counts(monkeypatch,tmp_path):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    bot='123456789:'+'X'*35
    monkeypatch.setenv('PERSONAL_OS_TELEGRAM_BOT_TOKEN',bot)
    monkeypatch.setenv('PERSONAL_OS_TELEGRAM_CHAT_ID','-1001234567890')
    outgoing=[]
    class Fake:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kw):
            assert url=='https://api.telegram.org/bot'+bot+'/sendMessage'
            assert kw['json']['chat_id']=='-1001234567890'
            outgoing.append(kw['json']['text'])
            return Response(payload={'ok':True})
    monkeypatch.setattr(tg.httpx,'AsyncClient',lambda **kw:Fake())
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert c.get('/api/v1/integrations/telegram/status').json()['configured']
        c.post('/api/v1/tasks',headers=H,json={'title':'Secret task text','due_date':'2026-01-01'})
        assert len(outgoing)==0
        assert c.post('/api/v1/integrations/telegram/test',headers=H).json()['sent']
        r=c.post('/api/v1/integrations/telegram/digest',headers=H)
        assert r.status_code==200,r.text
        assert r.json()['tasks_due']==1
        assert all('Secret task text' not in s for s in outgoing)
        assert len(outgoing)==2
    monkeypatch.delenv('PERSONAL_OS_TELEGRAM_BOT_TOKEN')
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert not c.get('/api/v1/integrations/telegram/status').json()['configured']
        assert c.post('/api/v1/integrations/telegram/test',headers=H).status_code==409

def test_oauth_extra_scopes_remain_separate(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    monkeypatch.setenv('PERSONAL_OS_GOOGLE_CLIENT_ID','configured-id')
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        for name,scope in [('calendar_publish','https://www.googleapis.com/auth/calendar.events'),
                           ('drive_backup','https://www.googleapis.com/auth/drive.file')]:
            response=c.post('/api/v1/integrations/oauth/'+name+'/start',headers=H)
            assert response.status_code==200,response.text
            q=parse_qs(urlsplit(response.json()['authorization_url']).query)
            assert q['scope']==[scope] and q['code_challenge_method']==['S256']
        report=c.get('/api/v1/integrations/oauth/status').json()['providers']
        assert len(report)==5
        assert not any(p['connected'] for p in report)

def test_github_public_issues_and_prs_readonly(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    class Fake:
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
        async def get(self,url,**kw):
            assert url=='https://api.github.com/repos/org/project/issues'
            assert kw['params']['state']=='open'
            return Response(payload=[{'number':4,'title':'Fix test','state':'open'},
                                     {'number':6,'title':'Add feature','pull_request':{'url':'test'}}])
    monkeypatch.setattr(remote.httpx,'AsyncClient',lambda **kw:Fake())
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        connected(c,'github')
        endpoint='/api/v1/integrations/github/repo-items?repo='
        r=c.get(endpoint+'org%2Fproject')
        assert r.status_code==200,r.text
        assert [x['kind'] for x in r.json()['items']]==['issue','pull_request']
        assert r.json()['read_only']
        assert c.get(endpoint+'org%2F..%2Fprivate').status_code==422
        assert c.get(endpoint+'http%3A%2F%2Flocalhost').status_code==422
