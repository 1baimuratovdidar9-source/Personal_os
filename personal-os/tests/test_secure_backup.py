"""Data Safety Center — encrypted snapshots, rollback safety and UI contracts."""
import io
import os
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core.backup import restore_encrypted_backup, restore_backup, create_encrypted_backup

H = {'origin': 'http://127.0.0.1:8000', 'x-personal-os': 'local-ui'}

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB', str(tmp_path/'personal.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as c:
        yield c


def test_encrypted_backup_round_trip(client, tmp_path):
    name = 'Test with secret finance'
    assert client.post('/api/v1/finance/accounts', headers=H, json={'title':name}).status_code == 201
    assert client.post('/api/v1/notes',headers=H,json={'title':'Keep learning','body':'Private notes here'}).status_code == 201
    password='a-long-passphrase-123'
    r=client.post('/api/v1/backups/encrypted',headers=H,json={'password':password})
    assert r.status_code==200, r.text
    backup=r.json();assert backup['encrypted'] and backup['name'].endswith('.posbackup')
    entries=client.get('/api/v1/backups').json()
    assert entries[0]==backup
    raw=client.get('/api/v1/backups/'+backup['name']).content
    assert name.encode() not in raw and b'Private notes' not in raw
    file=tmp_path/backup['name'];file.write_bytes(raw)
    target=restore_encrypted_backup(file,tmp_path/'restored.sqlite3',password)
    with sqlite3.connect(target) as db:
        assert db.execute('select title from finance_accounts').fetchone()[0]==name
        assert db.execute('select body from notes').fetchone()[0]=='Private notes here'
    with pytest.raises(ValueError,match='существует'):
        restore_encrypted_backup(file,target,password)
    assert not (tmp_path/'backups'/'unintended.zip').exists()


def test_invalid_password_and_tamper_fail_without_creating_target(client,tmp_path):
    assert client.post('/api/v1/backups/encrypted',headers=H,json={'password':'short'}).status_code==422
    assert client.post('/api/v1/backups/encrypted',json={'password':'longer-than-twelve'}).status_code==403
    r=client.post('/api/v1/backups/encrypted',headers=H,json={'password':'correct-horse-123'})
    assert r.status_code==200,r.text
    original=tmp_path/r.json()['name'];original.write_bytes(client.get('/api/v1/backups/'+r.json()['name']).content)
    with pytest.raises(ValueError,match='пароль'):
        restore_encrypted_backup(original,tmp_path/'wrong.sqlite3','wrong-passphrase-111')
    assert not (tmp_path/'wrong.sqlite3').exists()
    corrupted=tmp_path/'corrupted.posbackup'
    with zipfile.ZipFile(original) as src,zipfile.ZipFile(corrupted,'w') as dst:
        for info in src.infolist():
            raw=src.read(info.filename)
            if info.filename=='payload.enc':raw=raw[:-1]+bytes([raw[-1]^1])
            dst.writestr(info.filename,raw)
    with pytest.raises(ValueError,match='пароль'):
        restore_encrypted_backup(corrupted,tmp_path/'corrupted.sqlite3','correct-horse-123')
    assert not (tmp_path/'corrupted.sqlite3').exists()


def test_backup_health_check_and_plain_compatibility(client,tmp_path):
    health=client.get('/api/v1/backups/health')
    assert health.status_code==200 and health.json()['healthy'] is True
    assert health.json()['schema']=='0008' and health.json()['encrypted_database'] is False
    r=client.post('/api/v1/backups',headers=H)
    assert r.status_code==200,r.text
    assert client.get('/api/v1/backups').json()[0]==r.json()
    archive=tmp_path/'normal.zip';archive.write_bytes(client.get('/api/v1/backups/'+r.json()['name']).content)
    assert restore_backup(archive,tmp_path/'old-restored.sqlite3').exists()
    assert client.get('/api/v1/backups/health',headers={'host':'invalid.example'}).status_code==400
    assert client.get('/api/v1/backups/%2e%2e%2fsecret').status_code in (404,405)


def test_encrypted_backup_uses_private_permissions(client):
    result=client.post('/api/v1/backups/encrypted',headers=H,json={'password':'a-very-secure-passphrase'})
    assert result.status_code==200
    path=client.app.state.db_path.parent/'backups'/result.json()['name']
    assert (path.stat().st_mode & 0o777)==0o600


def test_backup_ui_markup(client):
    html=client.get('/').text
    assert 'secure-backup-form' in html
    assert 'backuphealthresult' in html
    js=client.get('/static/app.js').text
    assert "'/api/v1/backups/encrypted'" in js
