"""Beta 5: optional local password, strict session checks and safe fallback."""
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.auth import AuthManager, read_password, write_password

H = {'origin': 'http://127.0.0.1:8000', 'x-personal-os': 'local-ui'}


def make_client(tmp_path, monkeypatch, protected=False):
    monkeypatch.setenv('PERSONAL_OS_DB', str(tmp_path / 'db.sqlite3'))
    if protected:
        write_password(tmp_path / 'auth.json', 'a reliable passphrase! 123')
    return TestClient(app, base_url='http://127.0.0.1:8000')


def test_unprotected_backward_compatibility(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch) as c:
        assert c.get('/api/v1/auth/status').json()['enabled'] is False
        assert c.get('/api/v1/auth/status').json()['authenticated'] is True
        assert c.get('/api/v1/finance/accounts').status_code == 200
        assert c.post('/api/v1/tasks', json={'title': 'Unprotected'}, headers=H).status_code == 201


def test_password_gate_login_logout_and_restrictions(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch, protected=True) as c:
        assert c.get('/').status_code == 200  # public shell to render the form
        assert c.get('/static/app.js').status_code == 200  # only static frontend
        assert c.get('/health').status_code == 200
        st = c.get('/api/v1/auth/status').json()
        assert st['enabled'] and not st['authenticated']
        for path in ['/api/v1/tasks', '/api/v1/finance/accounts', '/api/v1/reports/weekly',
                     '/api/v1/backups', '/openapi.json', '/docs', '/api/v1/assistant/insights']:
            assert c.get(path).status_code == 401, path
        assert c.post('/api/v1/tasks', json={'title': 'Nope'}, headers=H).status_code == 401
        assert c.post('/api/v1/auth/login', json={'password': 'a reliable passphrase! 123'}).status_code == 403
        r = c.post('/api/v1/auth/login', json={'password': 'wrong'}, headers=H)
        assert r.status_code == 401
        assert 'set-cookie' not in r.headers
        r = c.post('/api/v1/auth/login', json={'password': 'a reliable passphrase! 123'}, headers=H)
        assert r.status_code == 200, r.text
        cookie = r.headers['set-cookie']
        assert 'HttpOnly' in cookie and 'SameSite=strict' in cookie and 'Max-Age=28800' in cookie
        assert c.get('/api/v1/auth/status').json()['authenticated']
        assert c.get('/api/v1/finance/accounts').status_code == 200
        assert c.post('/api/v1/tasks', json={'title': 'Unlocked'}, headers=H).status_code == 201
        assert c.post('/api/v1/tasks', json={'title': 'Bad origin'}, headers={'x-personal-os': 'local-ui'}).status_code == 403
        assert c.post('/api/v1/auth/logout', headers=H).status_code == 200
        assert c.get('/api/v1/tasks').status_code == 401
        assert not c.get('/api/v1/auth/status').json()['authenticated']


def test_rate_limit_locks_bad_attempts(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch, protected=True) as c:
        for _ in range(5):
            assert c.post('/api/v1/auth/login', headers=H, json={'password': 'bad'}).status_code == 401
        assert c.post('/api/v1/auth/login', headers=H, json={'password': 'a reliable passphrase! 123'}).status_code == 429
        assert c.get('/api/v1/tasks').status_code == 401


def test_expiring_session_and_restart(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch, protected=True) as c:
        c.post('/api/v1/auth/login', headers=H, json={'password': 'a reliable passphrase! 123'})
        old = c.cookies.get('personal_os_session')
        assert old
        c.app.state.auth.sessions[old] = -1
        assert c.get('/api/v1/tasks').status_code == 401
        c.post('/api/v1/auth/login', headers=H, json={'password': 'a reliable passphrase! 123'})
        new = c.cookies.get('personal_os_session')
        assert c.get('/api/v1/tasks').status_code == 200
    # In-memory cookie is invalid after a restart, credentials persist.
    with TestClient(app, base_url='http://127.0.0.1:8000') as c:
        c.cookies.set('personal_os_session', new)
        assert c.get('/api/v1/tasks').status_code == 401
        assert c.get('/api/v1/auth/status').json()['enabled']


def test_password_file_permissions_and_corruption_fail_closed(tmp_path, monkeypatch):
    password_file = tmp_path / 'auth.json'
    with pytest.raises(ValueError):
        write_password(password_file, 'short')
    write_password(password_file, 'this is a longer password')
    assert oct(password_file.stat().st_mode & 0o777) == '0o600'
    assert read_password(password_file) is not None
    with pytest.raises(FileExistsError):
        write_password(password_file, 'another password here')
    os.chmod(password_file, 0o644)
    with pytest.raises(ValueError):
        AuthManager(password_file)
    os.chmod(password_file, 0o600)
    password_file.write_text('{corrupted-json', encoding='utf-8')
    with pytest.raises(json.JSONDecodeError):
        AuthManager(password_file)


def test_ui_login_elements(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch, protected=True) as c:
        html = c.get('/').text
        js = c.get('/static/app.js').text
        assert all(f'id="{key}"' in html for key in ['auth-gate', 'auth-form', 'auth-password', 'auth-settings-status', 'logout'])
        assert '/api/v1/auth/status' in js and '/api/v1/auth/logout' in js
        assert 'bootstrapAuth();' in js
