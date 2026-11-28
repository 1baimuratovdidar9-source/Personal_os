import sqlite3, zipfile
from pathlib import Path
from fastapi.testclient import TestClient
from alembic.config import Config
from alembic import command
from app.core.db import ROOT
from app.core.backup import restore_backup
from app.main import app
import pytest
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
BASE='http://127.0.0.1:8000'
@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url=BASE) as c:yield c

def test_goal_task_progress(client):
    g=client.post('/api/v1/goals',headers=H,json={'title':'Math','progress_mode':'tasks'}).json();url='/api/v1/goals/'+g['id'];assert g['progress'] is None
    t=client.post('/api/v1/tasks',headers=H,json={'title':'Practice','goal_id':g['id']}).json()
    assert client.get(url).json()['progress']==0
    client.patch('/api/v1/tasks/'+t['id'],headers=H,json={'status':'completed'})
    assert client.get(url).json()['progress']==100
    client.post(url+'/archive',headers=H)
    assert client.get('/api/v1/tasks/'+t['id']).json()['goal_id']==g['id']
    assert client.post('/api/v1/tasks',headers=H,json={'title':'More','goal_id':g['id']}).status_code==422
    assert client.post(url+'/restore',headers=H).json()['status']=='active'
    assert client.patch(url,headers=H,json={'progress_mode':'manual','current_value':24,'target_value':40}).json()['progress']==60
    assert client.patch(url,headers=H,json={'target_value':0}).status_code==422

def test_notes(client):
    n=client.post('/api/v1/notes',headers=H,json={'title':'Idea','body':'Text'}).json();url='/api/v1/notes/'+n['id']
    assert client.get('/api/v1/notes?q=Text').json()[0]['id']==n['id']
    assert client.patch(url,headers=H,json={'body':'New text'}).json()['body']=='New text'
    assert client.delete(url,headers=H).status_code==200
    assert client.get(url).status_code==404

def test_preferences_and_widgets(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url=BASE) as c:
        assert c.patch('/api/v1/settings',headers=H,json={'theme':'light','timezone':'UTC'}).status_code==200
        assert c.patch('/api/v1/settings',headers=H,json={'theme':'invalid'}).status_code==422
        assert c.patch('/api/v1/settings',headers=H,json={'timezone':'not-a-zone'}).status_code==422
        w=c.get('/api/v1/dashboard/widgets').json();w['widgets'].reverse();w['widgets'][0]['visible']=False
        assert c.put('/api/v1/dashboard/widgets',headers=H,json=w).status_code==200
        assert c.put('/api/v1/dashboard/widgets',headers=H,json={'widgets':[w['widgets'][0]]*5}).status_code==422
    with TestClient(app,base_url=BASE) as c:
        assert c.get('/api/v1/settings').json()=={'theme':'light','timezone':'UTC'}
        assert c.get('/api/v1/dashboard/widgets').json()==w

def test_migrate_original(tmp_path,monkeypatch):
    path=tmp_path/'old.sqlite3';path.touch();cfg=Config(str(ROOT/'alembic.ini'));cfg.set_main_option('script_location',str(ROOT/'migrations'));cfg.attributes['db_path']=path;command.upgrade(cfg,'0001')
    with sqlite3.connect(path) as db:db.execute("INSERT INTO tasks(id,title,description,status,priority,created_at,updated_at) VALUES ('old','Alpha 1 task','keep','pending',2,'2026-01-01','2026-01-01')")
    monkeypatch.setenv('PERSONAL_OS_DB',str(path))
    with TestClient(app,base_url=BASE) as c:
        t=c.get('/api/v1/tasks/old').json();assert t['title']=='Alpha 1 task' and t['description']=='keep' and t['goal_id'] is None
        assert c.get('/api/v1/goals').json()==[]

def test_backup_restore(client,tmp_path,monkeypatch):
    client.post('/api/v1/tasks',headers=H,json={'title':'Keep me'});client.post('/api/v1/notes',headers=H,json={'title':'Note'});client.patch('/api/v1/settings',headers=H,json={'theme':'light'})
    assert client.post('/api/v1/backups').status_code==403
    b=client.post('/api/v1/backups',headers=H).json();assert client.get('/api/v1/backups').json()[0]==b
    path=tmp_path/b['name'];path.write_bytes(client.get('/api/v1/backups/'+b['name']).content)
    restored=restore_backup(path,tmp_path/'restored.sqlite3')
    with sqlite3.connect(restored) as db:
        assert db.execute('SELECT title FROM tasks').fetchone()[0]=='Keep me';assert db.execute('SELECT title FROM notes').fetchone()[0]=='Note';assert 'light' in db.execute('SELECT value FROM settings').fetchone()[0]
    with pytest.raises(ValueError):restore_backup(path,restored)
    damaged=tmp_path/'bad.zip'
    with zipfile.ZipFile(path) as original,zipfile.ZipFile(damaged,'w') as bad:
        bad.writestr('manifest.json',original.read('manifest.json'));bad.writestr('personal.sqlite3',b'broken')
    with pytest.raises(ValueError):restore_backup(damaged,tmp_path/'bad.sqlite3')
    assert not (tmp_path/'bad.sqlite3').exists()
