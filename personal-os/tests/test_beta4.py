"""Regression coverage for local Git, explainable insights and WAL upgrade."""
import json
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core.backup import restore_backup

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    monkeypatch.delenv('PERSONAL_OS_GIT_REPOS',raising=False)
    with TestClient(app,base_url='http://127.0.0.1:8000') as c: yield c


def post(c,endpoint,data):
    return c.post('/api/v1/'+endpoint,json=data,headers=H)


def test_git_missing_and_malformed_config(client,monkeypatch):
    assert client.get('/api/v1/integrations/git').json()['repositories']==[]
    monkeypatch.setenv('PERSONAL_OS_GIT_REPOS','{bad-json')
    data=client.get('/api/v1/integrations/git').json()
    assert data['error'] and not data['repositories']
    monkeypatch.setenv('PERSONAL_OS_GIT_REPOS',json.dumps({'repo':'relative/path'}))
    assert client.get('/api/v1/integrations/git').json()['error']


def test_local_git_readonly_commit_and_status(client,tmp_path,monkeypatch):
    repo=tmp_path/'repo';repo.mkdir()
    subprocess.run(['git','init','-q',str(repo)],check=True)
    subprocess.run(['git','-C',str(repo),'config','user.email','dev@example.test'],check=True)
    subprocess.run(['git','-C',str(repo),'config','user.name','Developer'],check=True)
    (repo/'README.md').write_text('Hello')
    subprocess.run(['git','-C',str(repo),'add','README.md'],check=True)
    subprocess.run(['git','-C',str(repo),'commit','-q','-m','Initial commit'],check=True)
    (repo/'README.md').write_text('Changed')
    monkeypatch.setenv('PERSONAL_OS_GIT_REPOS',json.dumps({'Demo':str(repo)}))
    data=client.get('/api/v1/integrations/git').json()
    assert data['read_only'] and data['repositories'][0]['available']
    assert data['repositories'][0]['modified_files']==1
    assert data['repositories'][0]['latest_commit']['subject']=='Initial commit'
    assert client.get('/api/v1/integrations').json()[4]['id']=='git'
    assert client.get('/api/v1/integrations').json()[4]['ready']
    assert subprocess.run(['git','-C',str(repo),'status','--porcelain'],capture_output=True,text=True).stdout.strip()=='M README.md'


def test_local_assistant_due_dates_flashcards_and_comparable_results(client):
    today=datetime.now(ZoneInfo('Asia/Almaty')).date()
    t=post(client,'tasks',{'title':'Urgent project','due_date':(today-timedelta(days=1)).isoformat()})
    assert t.status_code==201,t.text
    deck=post(client,'flashcards/decks',{'title':'English'}).json()
    card=post(client,f"flashcards/decks/{deck['id']}/cards",{'front':'Hello','back':'Привет'})
    assert card.status_code==201
    track=post(client,'education/tracks',{'title':'IELTS'}).json()
    for score,day in [(20,(today-timedelta(days=2)).isoformat()),(24,today.isoformat())]:
        r=post(client,'education/results',{'track_id':track['id'],'section':'Reading','score':score,'max_score':40,'taken_on':day})
        assert r.status_code==201,r.text
    data=client.get('/api/v1/assistant/insights').json()
    kinds={x['kind'] for x in data['insights']}
    assert {'deadline','flashcards','study'}.issubset(kinds)
    assert not data['automatic_changes'] and data['processing']=='local_rules'
    text=post(client,'assistant/ask',{'question':'Что с дедлайнами?','provider':'local'}).json()
    assert 'Просрочено задач' in text['answer'] and text['shared'] is False
    text=post(client,'assistant/ask',{'question':'Как IELTS?','provider':'local'}).json()
    assert '20.0' in text['answer'] and '24.0' in text['answer']


def test_upgrade_0006_preserves_data_and_backup(client,tmp_path):
    created=post(client,'tasks',{'title':'Persist'}).json()
    with sqlite3.connect(client.app.state.db_path) as db:
        rev=db.execute('select version_num from alembic_version').fetchone()[0]
        indexes={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert rev=='0008' and 'ix_tasks_status_due' in indexes
        assert db.execute('PRAGMA journal_mode').fetchone()[0]=='wal'
    result=post(client,'backups',{})
    assert result.status_code==200,result.text
    downloaded=client.get('/api/v1/backups/'+result.json()['name'])
    archive=tmp_path/'arch.zip';archive.write_bytes(downloaded.content)
    restored=restore_backup(archive,tmp_path/'restore.sqlite3')
    with sqlite3.connect(restored) as db:
        assert db.execute('select title from tasks where id=?',(created['id'],)).fetchone()[0]=='Persist'
        assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'


def test_html_and_js_beta4_controls(client):
    home=client.get('/').text
    js=client.get('/static/app.js').text
    assert all(f'id="{key}"' in home for key in ['insightlist','refreshinsights','gitrepositories','refreshgit'])
    assert '/api/v1/assistant/insights' in js and '/api/v1/integrations/git' in js

def test_real_upgrade_from_beta3_creates_snapshot(tmp_path,monkeypatch):
    from alembic.config import Config
    from alembic import command
    from app.core.db import ROOT
    path=tmp_path/'from_beta3.sqlite3';path.touch()
    cfg=Config(str(ROOT/'alembic.ini'))
    cfg.set_main_option('script_location',str(ROOT/'migrations'))
    cfg.attributes['db_path']=path
    command.upgrade(cfg,'0006')
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO tasks(id,title,description,status,priority,created_at,updated_at) VALUES ('legacy','Saved Beta 3','','pending',2,'2026','2026')")
        db.commit()
    monkeypatch.setenv('PERSONAL_OS_DB',str(path))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert c.get('/api/v1/tasks/legacy').json()['title']=='Saved Beta 3'
        assert c.get('/api/v1/backups/health').json()['schema']=='0008'
    archives=list((tmp_path/'backups').glob('personal-os-*.zip'))
    assert len(archives)==1
    import zipfile
    with zipfile.ZipFile(archives[0]) as z:
        assert json.loads(z.read('manifest.json'))['schema']=='0006'
    restored=restore_backup(archives[0],tmp_path/'beta3_legacy_copy.sqlite3')
    with sqlite3.connect(restored) as db:
        assert db.execute('select version_num from alembic_version').fetchone()[0]=='0006'
        assert db.execute("select title from tasks where id='legacy'").fetchone()[0]=='Saved Beta 3'

def test_git_empty_repo_is_valid(client,tmp_path,monkeypatch):
    repo=tmp_path/'empty';repo.mkdir()
    subprocess.run(['git','init','-q',str(repo)],check=True)
    monkeypatch.setenv('PERSONAL_OS_GIT_REPOS',json.dumps({'Empty':str(repo)}))
    status=client.get('/api/v1/integrations/git').json()['repositories'][0]
    assert status['available'] and status['latest_commit'] is None and status['modified_files']==0
