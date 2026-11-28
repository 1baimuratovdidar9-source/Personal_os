"""Education and Knowledge v0.3 acceptance / data integrity tests."""
import sqlite3
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from alembic.config import Config
from alembic import command
from app.main import app
from app.core.db import ROOT
from app.core.backup import restore_backup

BASE='http://127.0.0.1:8000'
H={'origin':BASE,'x-personal-os':'local-ui'}
@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url=BASE) as c:yield c

def post(c,p,data={}):return c.post('/api/v1/'+p,headers=H,json=data)
def patch(c,p,data):return c.patch('/api/v1/'+p,headers=H,json=data)
def delete(c,p):return c.delete('/api/v1/'+p,headers=H)

def test_presets_and_results(client):
    p=post(client,'education/tracks/preset/ielts');assert p.status_code==201,p.text
    track=p.json(); assert track['kind']=='ielts'
    assert post(client,'education/tracks/preset/ielts').status_code==409
    assert post(client,'education/tracks/preset/unknown').status_code==404
    bad=post(client,'education/results',{'track_id':track['id'],'section':'Reading','score':43,'max_score':40,'taken_on':'2026-11-01'})
    assert bad.status_code==422
    data={'track_id':track['id'],'section':'Reading','score':24,'max_score':40,'taken_on':'2026-11-21','notes':'TFNG'}
    r=post(client,'education/results',data);assert r.status_code==201,r.text
    assert r.json()['score']==24
    r2=post(client,'education/results',{**data,'score':27,'taken_on':'2026-11-22'});assert r2.status_code==201
    analytics=client.get('/api/v1/education/analytics/'+track['id']).json()
    assert analytics['count']==2 and [x['score'] for x in analytics['sections']['Reading']]==[24,27]
    assert patch(client,'education/results/'+r.json()['id'],{'score':41}).status_code==422
    assert patch(client,'education/results/'+r.json()['id'],{'score':25}).status_code==200
    assert delete(client,'education/results/'+r.json()['id']).status_code==200
    assert len(client.get('/api/v1/education/results?track_id='+track['id']).json())==1
    assert delete(client,'education/tracks/'+track['id']).status_code==200
    assert client.get('/api/v1/education/results').json()==[]

def test_custom_track_and_result_validation(client):
    track=post(client,'education/tracks',{'title':'Математика','target_score':95}).json()
    assert track['kind']=='custom'
    assert patch(client,'education/tracks/'+track['id'],{'target_score':120}).json()['target_score']==120
    assert post(client,'education/results',{'track_id':'nonexistent','score':2,'taken_on':'2026-11-22'}).status_code==404
    assert post(client,'education/results',{'track_id':track['id'],'score':-4,'taken_on':'2026-11-22'}).status_code==422
    assert post(client,'education/results',{'track_id':track['id'],'score':10,'taken_on':'invalid'}).status_code==422
    assert client.post('/api/v1/education/tracks',json={'title':'Unauthorized'}).status_code==403

def test_folder_hierarchy_pages_and_links(client):
    parent=post(client,'knowledge/folders',{'title':'English'}).json()
    child=post(client,'knowledge/folders',{'title':'Grammar','parent_id':parent['id']}).json()
    assert patch(client,'knowledge/folders/'+parent['id'],{'parent_id':child['id']}).status_code==422
    first=post(client,'knowledge/pages',{'title':'Conditionals','folder_id':child['id'],'tags':['grammar','english'],'body':'Types 0–3'});assert first.status_code==201,first.text
    first=first.json()
    second=post(client,'knowledge/pages',{'title':'Notes','body':'Review [[Conditionals]] tonight'}).json()
    assert client.get('/api/v1/knowledge/pages?tag=grammar').json()[0]['id']==first['id']
    assert client.get('/api/v1/knowledge/pages?q=Conditionals').status_code==200
    links=client.get('/api/v1/knowledge/graph').json()['links']
    assert {'from':second['id'],'to':first['id']} in links
    assert client.get('/api/v1/knowledge/pages/'+first['id']+'/backlinks').json()==[{'id':second['id'],'title':'Notes'}]
    assert delete(client,'knowledge/folders/'+parent['id']).status_code==409
    assert delete(client,'knowledge/folders/'+child['id']).status_code==409
    assert patch(client,'knowledge/pages/'+first['id'],{'body':'Revised','tags':['english']}).json()['tags']==['english']
    assert post(client,'knowledge/pages',{'title':'Invalid','tags':['Same','same']}).status_code==422
    assert delete(client,'knowledge/pages/'+first['id']).status_code==200
    assert client.get('/api/v1/knowledge/graph').json()['links']==[]
    assert delete(client,'knowledge/folders/'+child['id']).status_code==200
    assert delete(client,'knowledge/folders/'+parent['id']).status_code==200

def test_migrate_v02_preserves_data(tmp_path,monkeypatch):
    path=tmp_path/'legacy.sqlite3';path.touch()
    cfg=Config(str(ROOT/'alembic.ini'));cfg.set_main_option('script_location',str(ROOT/'migrations'));cfg.attributes['db_path']=path
    command.upgrade(cfg,'0003')
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO tasks(id,title,description,status,priority,created_at,updated_at) VALUES ('oldtask','Keep','data','pending',2,'2026-01-01','2026-01-01')")
        db.execute("INSERT INTO notes(id,title,body,created_at,updated_at) VALUES ('oldnote','Keep note','Markdown','2026-01-01','2026-01-01')")
        db.commit()
    monkeypatch.setenv('PERSONAL_OS_DB',str(path))
    with TestClient(app,base_url=BASE) as c:
        assert c.get('/api/v1/tasks/oldtask').json()['title']=='Keep'
        assert c.get('/api/v1/notes').json()[0]['title']=='Keep note'
        assert c.get('/api/v1/education/tracks').json()==[]
        assert c.get('/api/v1/knowledge/pages').json()==[]
    with sqlite3.connect(path) as db:assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'

def test_backup_contains_new_modules(client,tmp_path):
    track=post(client,'education/tracks/preset/ent').json()
    post(client,'education/results',{'track_id':track['id'],'score':94,'max_score':140,'taken_on':'2026-11-22'})
    post(client,'knowledge/pages',{'title':'Формулы','body':'a²+b²=c²'})
    res=post(client,'backups');assert res.status_code==200,res.text
    archive=tmp_path/'copy.zip';archive.write_bytes(client.get('/api/v1/backups/'+res.json()['name']).content)
    restored=restore_backup(archive,tmp_path/'restored.sqlite3')
    with sqlite3.connect(restored) as db:
        assert db.execute('select title from study_tracks').fetchone()[0]=='ЕНТ'
        assert db.execute('select score from study_results').fetchone()[0]==94
        assert db.execute('select title from knowledge_pages').fetchone()[0]=='Формулы'
        assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'
