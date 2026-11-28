"""Unified Beta 2: search, custom layouts, and pre-upgrade protection."""
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from alembic.config import Config
from alembic import command
from fastapi.testclient import TestClient

from app.core.db import ROOT
from app.main import app

HEADERS = {'origin':'http://127.0.0.1:8000', 'x-personal-os':'local-ui'}

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'live.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        yield c


def post(client, endpoint, data):
    r = client.post('/api/v1/'+endpoint,headers=HEADERS,json=data)
    assert r.status_code in (200,201),r.text
    return r.json()


def test_unified_search_finds_records_without_exposing_finances(client):
    post(client,'tasks',{'title':'Plan exam revision'})
    post(client,'notes',{'title':'Vocabulary notes', 'body':'Speaking idioms'})
    post(client,'goals',{'title':'Improve IELTS'})
    post(client,'projects',{'title':'School bot'})
    post(client,'knowledge/pages',{'title':'Physics formulas','body':'Electromagnetism','tags':[]})
    post(client,'finance/accounts',{'title':'Sensitive account'})
    for phrase,section in [('revision','tasks'),('Speaking','notes'),('IELTS','goals'),('School','projects'),('Electromagnetism','knowledge')]:
        r=client.get('/api/v1/search',params={'q':phrase})
        assert r.status_code==200,r.text
        assert any(x['section']==section for x in r.json()['results'])
    assert client.get('/api/v1/search',params={'q':'Sensitive'}).json()['results']==[]
    assert client.get('/api/v1/search',params={'q':'x'}).status_code==422
    assert client.get('/api/v1/search',params={'q':'x'*121}).status_code==422


def test_widget_sizes_persist_without_migration(client):
    old=client.get('/api/v1/dashboard/widgets').json()['widgets']
    assert len(old)==7
    changed=[{**x,'size':'wide' if x['id']=='notes' else 'normal'} for x in old]
    changed.reverse()
    r=client.put('/api/v1/dashboard/widgets',headers=HEADERS,json={'widgets':changed})
    assert r.status_code==200,r.text
    assert client.get('/api/v1/dashboard/widgets').json()['widgets']==changed
    changed[0]['size']='invalid'
    assert client.put('/api/v1/dashboard/widgets',headers=HEADERS,json={'widgets':changed}).status_code==422
    assert len(client.get('/api/v1/dashboard/widgets').json()['widgets'])==7


def test_pre_migration_snapshot_protects_old_data(tmp_path,monkeypatch):
    path=tmp_path/'legacy.sqlite3';path.touch()
    cfg=Config(str(ROOT/'alembic.ini'))
    cfg.set_main_option('script_location',str(ROOT/'migrations'))
    cfg.attributes['db_path']=path
    command.upgrade(cfg,'0005')
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO tasks(id,title,description,status,priority,created_at,updated_at) VALUES ('legacy','Keep me','','pending',2,'2026','2026')")
        db.commit()
    monkeypatch.setenv('PERSONAL_OS_DB',str(path))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert c.get('/api/v1/tasks/legacy').json()['title']=='Keep me'
    files=list((tmp_path/'backups').glob('personal-os-*.zip'))
    assert len(files)==1
    with zipfile.ZipFile(files[0]) as archive:
        manifest=json.loads(archive.read('manifest.json'))
        assert manifest['schema']=='0005'
        with sqlite3.connect(':memory:') as clone:
            pass
    with sqlite3.connect(path) as db:
        assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'
