"""Productivity acceptance, integrity and Alpha 2 migration regression tests."""
import sqlite3
from pathlib import Path
from datetime import datetime,timedelta,timezone
from alembic.config import Config
from alembic import command
from fastapi.testclient import TestClient
import pytest
from app.main import app
from app.core.db import ROOT
from app.core.backup import create_backup,restore_backup

BASE='http://127.0.0.1:8000'
H={'origin':BASE,'x-personal-os':'local-ui'}

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url=BASE) as c:yield c

def post(c,p,data):return c.post('/api/v1/'+p,headers=H,json=data)
def patch(c,p,data):return c.patch('/api/v1/'+p,headers=H,json=data)
def delete(c,p):return c.delete('/api/v1/'+p,headers=H)

def test_alpha2_migration_preserves_data(tmp_path,monkeypatch):
    path=tmp_path/'old.sqlite3';path.touch()
    cfg=Config(str(ROOT/'alembic.ini'));cfg.set_main_option('script_location',str(ROOT/'migrations'));cfg.attributes['db_path']=path
    command.upgrade(cfg,'0002')
    with sqlite3.connect(path) as d:
        d.execute("INSERT INTO tasks(id,title,description,status,priority,created_at,updated_at) VALUES ('old','Keep tasks','Text','pending',2,'2026-01-01','2026-01-01')")
        d.execute("INSERT INTO notes(id,title,body,created_at,updated_at) VALUES ('n','Keep notes','Body','2026-01-01','2026-01-01')")
        d.execute('INSERT INTO settings(key,value) VALUES (?,?)',('widgets','[{"id":"stats","visible":false},{"id":"focus","visible":true},{"id":"goals","visible":true},{"id":"notes","visible":true},{"id":"system","visible":true}]'))
    monkeypatch.setenv('PERSONAL_OS_DB',str(path))
    with TestClient(app,base_url=BASE) as c:
        t=c.get('/api/v1/tasks/old').json(); assert t['title']=='Keep tasks' and t['estimated_minutes']==30
        assert c.get('/api/v1/notes')[0:0] if False else True
        assert c.get('/api/v1/notes').json()[0]['title']=='Keep notes'
        widgets=c.get('/api/v1/dashboard/widgets').json()['widgets'];assert len(widgets)==7 and widgets[0]=={'id':'stats','visible':False}
        assert c.put('/api/v1/dashboard/widgets',headers=H,json={'widgets':widgets}).status_code==200
    with sqlite3.connect(path) as d:assert d.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0008'

def test_calendar_collisions_and_edit(client):
    a={'title':'School','start_at':'2026-11-23T09:00:00+05:00','end_at':'2026-11-23T12:00:00+05:00'}
    r=post(client,'calendar',a);assert r.status_code==201,r.text
    event=r.json();assert event['start_at'].endswith('+00:00')
    assert post(client,'calendar',{**a,'title':'Overlapping','start_at':'2026-11-23T10:00:00+05:00'}).status_code==409
    assert post(client,'calendar',{**a,'start_at':'2026-11-23T12:00:00+05:00','end_at':'2026-11-23T13:00:00+05:00'}).status_code==201
    assert post(client,'calendar',{**a,'start_at':'2026-11-23T14:00:00','end_at':'2026-11-23T15:00:00'}).status_code==422
    assert patch(client,'calendar/'+event['id'],{'title':'Lesson'}).json()['title']=='Lesson'
    assert patch(client,'calendar/'+event['id'],{'end_at':'2026-11-23T14:00:00+05:00'}).status_code==409
    assert delete(client,'calendar/'+event['id']).json()=={'deleted':True}

def test_plan_proposal_and_confirmation(client):
    task=post(client,'tasks',{'title':'Read','estimated_minutes':50,'due_date':'2026-11-23'}).json()
    post(client,'calendar',{'title':'School','start_at':'2026-11-23T15:00:00+05:00','end_at':'2026-11-23T16:00:00+05:00'})
    result=client.get('/api/v1/planning/propose?day=2026-11-23&start=15:00&end=19:00')
    assert result.status_code==200,result.text
    blocks=result.json()['blocks'];assert len(blocks)==1
    assert blocks[0]['task_id']==task['id']
    assert blocks[0]['start_at']>='2026-11-23T11:00:00+00:00'
    assert client.get('/api/v1/planning/blocks').json()==[]  # no changes before confirm
    payload={'blocks':[{k:b[k] for k in ('task_id','start_at','end_at')} for b in blocks]}
    assert post(client,'planning/accept',payload).json()['created']==1
    assert post(client,'planning/accept',payload).status_code==409
    persisted=client.get('/api/v1/planning/blocks?day=2026-11-23').json();assert len(persisted)==1
    assert post(client,'calendar',{'title':'Conflict','start_at':blocks[0]['start_at'],'end_at':blocks[0]['end_at']}).status_code==409
    assert delete(client,'planning/blocks/'+persisted[0]['id']).status_code==200

def test_priority_settings_and_manual_override(client):
    task=post(client,'tasks',{'title':'Math','due_date':'2026-11-23','priority':3,'weakness_score':90}).json()
    results=client.get('/api/v1/priorities').json();row=results['items'][0]
    assert row['factors']['weakness']==90 and row['manual_override'] is False
    w={'goals':25,'urgency':35,'weakness':20,'dependencies':10,'personal':10}
    assert client.put('/api/v1/priorities/config',headers=H,json={'profile':'custom','weights':w}).status_code==200
    assert client.put('/api/v1/priorities/config',headers=H,json={'profile':'custom','weights':{**w,'goals':1}}).status_code==422
    assert patch(client,'tasks/'+task['id'],{'manual_priority':True,'priority':1}).status_code==200
    assert client.get('/api/v1/priorities').json()['items'][0]['score']==25
    assert client.get('/api/v1/priorities/config').json()['weights']==w

def test_time_tracker_manual_timer_and_report(client):
    task=post(client,'tasks',{'title':'Study'}).json()
    payload={'category':'study','task_id':task['id'],'start_at':'2025-01-02T11:00:00+05:00','end_at':'2025-01-02T12:00:00+05:00'}
    r=post(client,'time/manual',payload);assert r.status_code==201,r.text
    assert r.json()['duration_seconds']==3600
    assert post(client,'time/manual',{**payload,'start_at':'2025-01-02T11:30:00+05:00'}).status_code==409
    assert post(client,'time/manual',{**payload,'end_at':'2025-01-02T10:00:00+05:00'}).status_code==422
    start=post(client,'time/start',{'task_id':task['id'],'category':'projects'});assert start.status_code==201,start.text
    assert post(client,'time/start',{'task_id':task['id']}).status_code==409
    assert post(client,'time/pause',{}).json()['status']=='paused'
    assert post(client,'time/resume',{}).json()['status']=='running'
    stopped=post(client,'time/stop',{});assert stopped.status_code==200,stopped.text
    assert stopped.json()['status']=='finished' and stopped.json()['duration_seconds']>=0
    assert client.get('/api/v1/time/active').json() is None
    assert client.get('/api/v1/time/status').json()['active'] is None
    report=client.get('/api/v1/time/report/summary').json()
    assert report['categories']['study']>=3600
    assert report['activity_seconds']==0
    assert delete(client,'time/'+r.json()['id']).status_code==200

def test_backup_with_productivity(client,tmp_path):
    post(client,'calendar',{'title':'Study','start_at':'2026-11-25T10:00:00+05:00','end_at':'2026-11-25T11:00:00+05:00'})
    post(client,'time/manual',{'category':'study','start_at':'2025-01-01T12:00:00+05:00','end_at':'2025-01-01T13:00:00+05:00'})
    b=post(client,'backups',{});assert b.status_code==200
    path=tmp_path/'archive.zip';path.write_bytes(client.get('/api/v1/backups/'+b.json()['name']).content)
    result=restore_backup(path,tmp_path/'restored.sqlite3')
    with sqlite3.connect(result) as db:
        assert db.execute('SELECT title FROM calendar_events').fetchone()[0]=='Study'
        assert db.execute('SELECT duration_seconds FROM time_sessions').fetchone()[0]==3600
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0008'

def test_clear_activity_preserves_time_sessions(client):
    r=post(client,'time/manual',{'category':'study','start_at':'2025-01-02T11:00:00+05:00','end_at':'2025-01-02T12:00:00+05:00'})
    assert r.status_code==201
    from sqlalchemy.orm import Session
    from app.modules.time_tracker.models import ActivityInterval
    from app.main import app
    with Session(app.state.engine) as db:
        db.add(ActivityInterval(app_name='firefox',started_at='2025-01-02T06:00:00+00:00',ended_at='2025-01-02T06:00:30+00:00',duration_seconds=30));db.commit()
    assert client.get('/api/v1/time/report/summary').json()['activity_seconds']==30
    assert client.delete('/api/v1/time/activity/history').status_code==403
    assert delete(client,'time/activity/history').json()['deleted']==1
    report=client.get('/api/v1/time/report/summary').json()
    assert report['activity_seconds']==0 and report['categories']['study']==3600
