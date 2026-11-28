"""Regression tests for opt-in, read-only OAuth and encrypted extended portability."""
from __future__ import annotations
import base64
import os
from pathlib import Path
from urllib.parse import urlparse,parse_qs

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.modules.integrations.transfer_extended import make_package,parse_package
from app.modules.projects.models import Project,WorkItem,Milestone
from app.modules.habits.models import Habit,HabitEntry
from app.modules.integrations import oauth_readonly as oauth

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
PASS='an example sufficiently long password'

def bheaders():return {**H,'Content-Type':'application/octet-stream', 'X-Transfer-Password':base64.b64encode(PASS.encode()).decode()}


def test_extended_transfer_add_only_with_relations_and_atomic_preview(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'one'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        t=c.post('/api/v1/tasks',headers=H,json={'title':'Design the interface'}).json()
        p=c.post('/api/v1/projects',headers=H,json={'title':'Personal OS'}).json()
        w=c.post('/api/v1/projects/'+p['id']+'/items',headers=H,json={'title':'API development','task_id':t['id']}).json()
        m=c.post('/api/v1/projects/'+p['id']+'/milestones',headers=H,json={'title':'Stable release'}).json()
        h=c.post('/api/v1/habits',headers=H,json={'title':'Study English'}).json()
        c.post('/api/v1/habits/'+h['id']+'/entry',headers=H,json={'day':'2026-11-15','completed':True})
        blob=c.post('/api/v1/integrations/transfer-extended/export',headers=H,json={'password':PASS}).content
        assert blob.startswith(b'PERSONAL-OS-TRANSFER-v2\x00')
        assert b'Personal OS' not in blob and b'Study English' not in blob
        decoded=parse_package(blob,PASS)
        assert len(decoded['projects'])==1 and len(decoded['work_items'])==1
        assert len(decoded['milestones'])==1 and len(decoded['habit_entries'])==1
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'two'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        for _ in range(2):
            preview=c.post('/api/v1/integrations/transfer-extended/preview',headers=bheaders(),content=blob)
            assert preview.status_code==200,preview.text
            assert preview.json()['added']==6
        assert c.get('/api/v1/projects').json()==[]
        applied=c.post('/api/v1/integrations/transfer-extended/import',headers=bheaders(),content=blob)
        assert applied.status_code==200,applied.text
        assert applied.json()['added']==6
        assert c.get('/api/v1/projects').json()[0]['id']==p['id']
        with Session(c.app.state.engine) as db:
            assert db.get(WorkItem,w['id']).project_id==p['id']
            assert db.get(Milestone,m['id']).title=='Stable release'
            assert db.get(Habit,h['id']).title=='Study English'
            assert db.query(HabitEntry).count()==1
        again=c.post('/api/v1/integrations/transfer-extended/import',headers=bheaders(),content=blob)
        assert again.status_code==200 and again.json()['added']==0
        assert again.json()['duplicates']==6


def test_extended_transfer_conflicts_and_bad_password(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'one'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as a:
        p=a.post('/api/v1/projects',headers=H,json={'title':'Remote'}).json()
        item=a.post('/api/v1/projects/'+p['id']+'/items',headers=H,json={'title':'remote item'}).json()
        blob=a.post('/api/v1/integrations/transfer-extended/export',headers=H,json={'password':PASS}).content
        assert a.post('/api/v1/integrations/transfer-extended/preview',headers=bheaders()|{'X-Transfer-Password':base64.b64encode(b'other long password').decode()},content=blob).status_code==422
        assert a.post('/api/v1/integrations/transfer-extended/import',headers=bheaders(),content=blob+b'broken').status_code==422
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'two'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as b:
        with Session(b.app.state.engine) as db:
            db.add(Project(id=p['id'],title='Local changed',status='active',mode='simple'))
            db.commit()
        preview=b.post('/api/v1/integrations/transfer-extended/preview',headers=bheaders(),content=blob)
        assert preview.status_code==200
        assert preview.json()['conflicts']==1 and preview.json()['missing_links']==1
        result=b.post('/api/v1/integrations/transfer-extended/import',headers=bheaders(),content=blob)
        assert result.status_code==200 and result.json()['added']==0
        assert b.get('/api/v1/projects').json()[0]['title']=='Local changed'
        with Session(b.app.state.engine) as db:assert db.get(WorkItem,item['id']) is None


def test_oauth_setup_pkce_and_read_only_listing(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    monkeypatch.setenv('PERSONAL_OS_GOOGLE_CLIENT_ID','test-desktop.apps.googleusercontent.com')
    # No network: inject fixed mock providers.
    class FakeResponse:
        content=b'{}'
        def __init__(self,payload):self.payload=payload;self.content=b'{}'
        def raise_for_status(self):pass
        def json(self):return self.payload
    class FakeClient:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kwargs):
            assert url=='https://oauth2.googleapis.com/token'
            assert len(kwargs['data']['code_verifier'])>40
            return FakeResponse({'access_token':'example-token-not-a-real-credential','expires_in':3600})
        async def get(self,url,**kwargs):
            assert url=='https://www.googleapis.com/calendar/v3/calendars/primary/events'
            assert kwargs['headers']['Authorization'].startswith('Bearer ')
            return FakeResponse({'items':[{'id':'c1','summary':'Exam','start':{'date':'2026-12-08'}}]})
    monkeypatch.setattr(oauth.httpx,'AsyncClient',lambda **kw:FakeClient())
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        r=c.post('/api/v1/integrations/oauth/calendar/start',headers=H)
        assert r.status_code==200,r.text
        query=parse_qs(urlparse(r.json()['authorization_url']).query)
        assert query['code_challenge_method']==['S256']
        assert query['scope']==['https://www.googleapis.com/auth/calendar.readonly']
        assert 'client_secret' not in query
        cb=c.get('/api/v1/integrations/oauth/callback?state='+query['state'][0]+'&code=example',follow_redirects=False)
        assert cb.status_code==303
        assert 'example-token' not in cb.headers['location']
        assert c.get('/api/v1/integrations/oauth/callback?state='+query['state'][0]+'&code=example',follow_redirects=False).status_code==400
        x=c.get('/api/v1/integrations/oauth/calendar/items')
        assert x.status_code==200 and x.json()['items'][0]['title']=='Exam'
        assert c.post('/api/v1/integrations/oauth/calendar/disconnect',headers=H).status_code==200
        assert c.get('/api/v1/integrations/oauth/calendar/items').status_code==401
        assert c.post('/api/v1/integrations/oauth/github/start',headers=H).status_code==409
        assert c.post('/api/v1/integrations/oauth/calendar/start').status_code==403


def test_oauth_state_one_time_and_redirect_is_fixed(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    monkeypatch.setenv('PERSONAL_OS_GOOGLE_CLIENT_ID','example-id')
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert c.get('/api/v1/integrations/oauth/callback?state=fake&code=x').status_code==400
        a=c.post('/api/v1/integrations/oauth/drive/start',headers=H)
        assert a.status_code==200
        query=parse_qs(urlparse(a.json()['authorization_url']).query)
        assert query['scope']==['https://www.googleapis.com/auth/drive.metadata.readonly']
        assert c.get('/api/v1/integrations/oauth/callback?state='+query['state'][0]+'&error=access_denied').status_code==400
        assert c.get('/api/v1/integrations/oauth/callback?state='+query['state'][0]+'&code=still_invalid').status_code==400


def test_extended_folder_sync_two_databases_with_existing_folder(tmp_path,monkeypatch):
    from app.modules.integrations.folder_sync import initialize_folder
    from app.modules.integrations.extended_folder_sync import sync_extended_once
    folder=tmp_path/'folder';folder.mkdir()
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'a'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as a:
        p=a.post('/api/v1/projects',headers=H,json={'title':'Project from A'}).json()
        h=a.post('/api/v1/habits',headers=H,json={'title':'Habit from A'}).json()
        initialize_folder(str(folder),PASS)
        r=sync_extended_once();assert r['peers']==0
        assert len(list(folder.glob('*.poextended')))==1
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'b'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as b:
        initialize_folder(str(folder),PASS)
        r=sync_extended_once()
        assert r['added']==2,r
        assert b.get('/api/v1/projects').json()[0]['id']==p['id']
        assert b.get('/api/v1/habits').json()[0]['id']==h['id']
        assert sync_extended_once()['added']==0
        assert len(list(folder.glob('*.poextended')))==2


def test_performance_does_not_expose_record_ids(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        t=c.post('/api/v1/tasks',headers=H,json={'title':'Do not record task contents'}).json()
        c.get('/api/v1/tasks')
        c.patch('/api/v1/tasks/'+t['id'],headers=H,json={'title':'Edited text also private'})
        r=c.get('/api/v1/performance')
        assert r.status_code==200
        payload=r.json()
        assert payload['sample_count']>=2
        assert t['id'] not in str(payload)
        assert 'Do not record task contents' not in str(payload)
        assert any(row['route'].startswith('PATCH /api/v1/tasks/') for row in payload['routes'])


def test_extended_sync_unchanged_package_not_reencrypted(tmp_path,monkeypatch):
    from app.modules.integrations.folder_sync import initialize_folder
    from app.modules.integrations.extended_folder_sync import sync_extended_once
    folder=tmp_path/'share';folder.mkdir()
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'app'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        initialize_folder(str(folder),PASS)
        first=sync_extended_once()
        own=next(folder.glob('*.poextended'));binary=own.read_bytes()
        again=sync_extended_once()
        assert first['export_changed'] is True
        assert again['export_changed'] is False
        assert binary==own.read_bytes()
        c.post('/api/v1/habits',headers=H,json={'title':'Changed activity'})
        changed=sync_extended_once()
        assert changed['export_changed'] is True
        assert own.read_bytes()!=binary


def test_sync_credentials_in_storage_permission_audit(tmp_path,monkeypatch):
    from app.modules.integrations.folder_sync import initialize_folder
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'app'/'personal.sqlite3'))
    shared=tmp_path/'share';shared.mkdir()
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        initialize_folder(str(shared),PASS)
        secret=tmp_path/'app'/'folder_sync.passphrase'
        secret.chmod(0o644)
        audit=c.get('/api/v1/security/audit').json()
        assert any(i['name']=='folder_sync.passphrase' for i in audit['issues'])
        fixed=c.post('/api/v1/security/repair',headers=H)
        assert fixed.status_code==200
        assert secret.stat().st_mode & 0o077==0
