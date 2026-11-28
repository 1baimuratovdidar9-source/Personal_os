"""Beta 8 encrypted-note regression and migration tests."""
import sqlite3
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from alembic.config import Config
from alembic import command

from app.main import app
from app.core.db import ROOT
from app.core.backup import validate

HEADERS={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
PASSWORD='a-very-long-local-password-123'

def client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    return TestClient(app,base_url='http://127.0.0.1:8000')

def test_encryption_not_plaintext_and_lifecycle(tmp_path, monkeypatch):
    content='Очень конфиденциальные заметки: alpha-private-string-458'
    with client(tmp_path,monkeypatch) as c:
        created=c.post('/api/v1/vault/notes',json={'title':'Личный сейф','content':content,'password':PASSWORD},headers=HEADERS)
        assert created.status_code==201,created.text
        ident=created.json()['id']
        assert set(created.json())=={'id','title','created_at','updated_at'}
        listing=c.get('/api/v1/vault/notes').json()
        assert len(listing)==1 and 'content' not in listing[0] and 'ciphertext' not in listing[0]
        with sqlite3.connect(tmp_path/'personal.sqlite3') as raw:
            title,stored=raw.execute('SELECT title,ciphertext FROM vault_notes WHERE id=?',(ident,)).fetchone()
            assert title=='Личный сейф' and content.encode('utf-8') not in stored
        assert c.post(f'/api/v1/vault/notes/{ident}/open',json={'password':PASSWORD},headers=HEADERS).json()['content']==content
        assert c.post(f'/api/v1/vault/notes/{ident}/open',json={'password':'bad-password-123'},headers=HEADERS).status_code==403
        denied=c.put(f'/api/v1/vault/notes/{ident}',json={'title':'changed','content':'something else','password':'bad-password-123'},headers=HEADERS)
        assert denied.status_code==403
        assert c.post(f'/api/v1/vault/notes/{ident}/open',json={'password':PASSWORD},headers=HEADERS).json()['content']==content
        updated=c.put(f'/api/v1/vault/notes/{ident}',json={'title':'Новая', 'content':'new secret','password':PASSWORD},headers=HEADERS)
        assert updated.status_code==200,updated.text
        assert c.post(f'/api/v1/vault/notes/{ident}/open',json={'password':PASSWORD},headers=HEADERS).json()['content']=='new secret'
        assert c.post(f'/api/v1/vault/notes/{ident}/delete',json={'password':'bad-password-123'},headers=HEADERS).status_code==403
        assert c.post(f'/api/v1/vault/notes/{ident}/delete',json={'password':PASSWORD},headers=HEADERS).json()['deleted']
        assert c.get('/api/v1/vault/notes').json()==[]

def test_vault_rejects_invalid_and_requires_origin(tmp_path,monkeypatch):
    with client(tmp_path,monkeypatch) as c:
        payload={'title':'Protected','content':'content','password':PASSWORD}
        assert c.post('/api/v1/vault/notes',json=payload).status_code==403
        assert c.post('/api/v1/vault/notes',json={**payload,'password':'short'},headers=HEADERS).status_code==422
        assert c.post('/api/v1/vault/notes',json={**payload,'password':' '*12},headers=HEADERS).status_code==422
        assert c.post('/api/v1/vault/notes',json={**payload,'content':'x'*32001},headers=HEADERS).status_code==422
        assert c.get('/api/v1/vault/notes').json()==[]
        html=c.get('/').text
        assert 'id="vault-view-form"' in html and 'id="vault-create"' in html
        js=c.get('/static/app.js').text
        assert '/api/v1/vault/notes' in js

def test_ciphertext_tamper_fails_and_backup_contains_vault(tmp_path,monkeypatch):
    with client(tmp_path,monkeypatch) as c:
        p=c.post('/api/v1/vault/notes',json={'title':'private','content':'encrypted body','password':PASSWORD},headers=HEADERS).json()
        assert c.get('/api/v1/backups/health').json()['schema']=='0008'
        r=c.post('/api/v1/backups',headers=HEADERS)
        assert r.status_code==200,r.text
        backup=tmp_path/'backups'/r.json()['name']
        with zipfile.ZipFile(backup) as zipf:
            raw=zipf.read('personal.sqlite3')
            assert b'encrypted body' not in raw
        assert validate(tmp_path/'personal.sqlite3')=='0008'
        with sqlite3.connect(tmp_path/'personal.sqlite3') as db:
            old=db.execute('SELECT ciphertext FROM vault_notes WHERE id=?',(p['id'],)).fetchone()[0]
            db.execute('UPDATE vault_notes SET ciphertext=? WHERE id=?',(old[:-1]+bytes([old[-1]^1]),p['id']))
        assert c.post(f"/api/v1/vault/notes/{p['id']}/open",json={'password':PASSWORD},headers=HEADERS).status_code==403

def test_upgrade_from_beta7_keeps_old_notes_and_creates_snapshot(tmp_path,monkeypatch):
    path=tmp_path/'personal.sqlite3'
    cfg=Config(str(ROOT/'alembic.ini'))
    cfg.set_main_option('script_location',str(ROOT/'migrations'))
    cfg.attributes['db_path']=path
    command.upgrade(cfg,'0007')
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO notes(id,title,body,created_at,updated_at) VALUES(?,?,?,?,?)",('old-note','Старое','Existing notes survive','2026-11-22T00:00:00+00:00','2026-11-22T00:00:00+00:00'))
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0007'
    with client(tmp_path,monkeypatch) as c:
        assert c.get('/api/v1/notes').json()[0]['body']=='Existing notes survive'
        assert c.get('/api/v1/vault/notes').json()==[]
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0008'
    backups=list((tmp_path/'backups').glob('*.zip'))
    assert backups
    with zipfile.ZipFile(backups[0]) as z:
        import json
        assert json.loads(z.read('manifest.json'))['schema']=='0007'
