"""Alpha 2 learning API, scheduling, analytics and backwards-compatibility tests."""
import sqlite3
from datetime import date, timedelta
from pathlib import Path
import pytest
from alembic.config import Config
from alembic import command
from fastapi.testclient import TestClient
from app.main import app
from app.core.db import ROOT
from app.core.backup import restore_backup
from app.modules.flashcards.api import next_interval

BASE='http://127.0.0.1:8000'
H={'origin':BASE,'x-personal-os':'local-ui'}
@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url=BASE) as c:
        yield c

def post(c,path,data={}):return c.post('/api/v1/'+path,headers=H,json=data)
def patch(c,path,data):return c.patch('/api/v1/'+path,headers=H,json=data)
def delete(c,path):return c.delete('/api/v1/'+path,headers=H)

def test_new_decks_cards_reviews(client):
    t=post(client,'education/tracks/preset/ielts').json()
    deck=post(client,'flashcards/decks',{'title':'IELTS Vocabulary','track_id':t['id']})
    assert deck.status_code==201, deck.text
    did=deck.json()['id']
    assert post(client,'flashcards/decks',{'title':'Bad','track_id':'does-not-exist'}).status_code==404
    assert post(client,f'flashcards/decks/{did}/cards',{'front':' ', 'back':'Answer'}).status_code==422
    card=post(client,f'flashcards/decks/{did}/cards',{'front':'Approach?','back':'Метод','note':'Learning'}).json()
    assert card['interval_days']==0 and card['repetitions']==0
    assert client.get(f'/api/v1/flashcards/decks/{did}/cards?due_only=true').json()[0]['id']==card['id']
    old=client.get('/api/v1/flashcards/summary').json()
    assert old['cards']==1 and old['due']==1
    r=post(client,f"flashcards/cards/{card['id']}/review",{'rating':'good'})
    assert r.status_code==200,r.text
    assert r.json()['card']['interval_days']==1
    assert r.json()['next_due'] == (date.fromisoformat(old['today'])+timedelta(days=1)).isoformat()
    assert post(client,f"flashcards/cards/{card['id']}/review",{'rating':'easy'}).status_code==409
    assert client.get('/api/v1/flashcards/summary').json()['reviewed_today']==1
    assert client.get(f'/api/v1/flashcards/decks/{did}/cards?due_only=true').json()==[]
    assert patch(client,f"flashcards/cards/{card['id']}",{'back':'New answer'}).json()['back']=='New answer'
    assert patch(client,f"flashcards/cards/{card['id']}",{'front':None}).status_code==422
    assert delete(client,f'flashcards/decks/{did}').status_code==200
    assert client.get('/api/v1/flashcards/summary').json()['cards']==0
    with sqlite3.connect(client.app.state.db_path) as db:
        assert db.execute('select count(*) from flashcard_reviews').fetchone()[0]==0

def test_review_intervals():
    assert next_interval('again',8,3,2.5)==(1,0,2.3,True)
    assert next_interval('hard',5,2,2.5)==(6,3,2.35,False)
    assert next_interval('good',0,0,2.5)==(1,1,2.5,False)
    assert next_interval('good',1,1,2.5)==(3,2,2.5,False)
    assert next_interval('easy',0,0,2.5)==(4,1,2.65,False)
    assert next_interval('again',3,4,1.3)[2]==1.3

def test_insights_no_cross_scale(client):
    t=post(client,'education/tracks',{'title':'Test'}).json()
    for day,score,max_score in [('2026-11-10',24,40),('2026-11-11',30,40),('2026-11-12',5.5,9),('2026-11-13',6,9)]:
        assert post(client,'education/results',{'track_id':t['id'],'section':'Reading','score':score,'max_score':max_score,'taken_on':day}).status_code==201
    insight=client.get(f"/api/v1/education/insights/{t['id']}?days=0").json()
    assert insight['count']==4 and len(insight['groups'])==2
    groups={g['max_score']:g for g in insight['groups']}
    assert groups[40]['average']==27 and groups[40]['change_from_previous']==6
    assert groups[9]['average']==5.75 and groups[9]['change_from_previous']==.5
    assert client.get(f"/api/v1/education/insights/{t['id']}?days=5").status_code==422
    assert client.get('/api/v1/education/insights/unknown').status_code==404

def test_migrate_v03_preserves_knowledge_and_results(tmp_path,monkeypatch):
    db_path=tmp_path/'legacy.sqlite3';db_path.touch()
    cfg=Config(str(ROOT/'alembic.ini'));cfg.set_main_option('script_location',str(ROOT/'migrations'));cfg.attributes['db_path']=db_path
    command.upgrade(cfg,'0004')
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO knowledge_pages (id,title,body,tags_json,created_at,updated_at) VALUES ('page','Keep','**Markdown**','[]','2026-01-01','2026-01-01')")
        db.execute("INSERT INTO study_tracks (id,title,kind,description,created_at) VALUES ('track','Keep school','custom','','2026-01-01')")
        db.execute("INSERT INTO study_results (id,track_id,section,score,taken_on,notes,created_at) VALUES ('result','track','Math',95,'2026-01-01','','2026-01-01')")
        db.commit()
    monkeypatch.setenv('PERSONAL_OS_DB',str(db_path))
    with TestClient(app,base_url=BASE) as c:
        assert c.get('/api/v1/knowledge/pages/page').json()['body']=='**Markdown**'
        assert c.get('/api/v1/education/results').json()[0]['score']==95
        deck=post(c,'flashcards/decks',{'title':'Math','track_id':'track'}).json()
        assert deck['track_id']=='track'
    with sqlite3.connect(db_path) as db:
        assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'

def test_backups_include_flashcards(client,tmp_path):
    d=post(client,'flashcards/decks',{'title':'Repetition'}).json()
    card=post(client,f"flashcards/decks/{d['id']}/cards",{'front':'Question','back':'Answer'}).json()
    post(client,f"flashcards/cards/{card['id']}/review",{'rating':'easy'})
    result=post(client,'backups')
    assert result.status_code==200,result.text
    blob=client.get('/api/v1/backups/'+result.json()['name']).content
    archive=tmp_path/'restore.zip';archive.write_bytes(blob)
    path=restore_backup(archive,tmp_path/'restored.sqlite3')
    with sqlite3.connect(path) as db:
        assert db.execute('select count(*) from flashcards').fetchone()[0]==1
        assert db.execute('select rating from flashcard_reviews').fetchone()[0]=='easy'
        assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'

def test_sensitive_mutations_blocked(client):
    assert client.post('/api/v1/flashcards/decks',json={'title':'Unauthorized'}).status_code==403
    assert client.post('/api/v1/flashcards/decks',headers={'origin':'https://other.site','x-personal-os':'local-ui'},json={'title':'Other'}).status_code==403
