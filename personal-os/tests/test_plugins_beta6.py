"""Beta 6: extension manifests are inert, allowlisted and user controlled."""
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.plugins.catalog import (install_manifest, read_manifest, remove_manifest,
                                 installed_manifests, parse_manifest)

H = {'origin': 'http://127.0.0.1:8000', 'x-personal-os': 'local-ui'}
EXAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'study_templates.json'


def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB', str(tmp_path/'db.sqlite3'))
    return TestClient(app, base_url='http://127.0.0.1:8000')


def test_install_list_uninstall_and_no_overwrite(tmp_path):
    directory = tmp_path/'private'/ 'extensions'
    manifest = install_manifest(EXAMPLE, directory)
    assert manifest.id == 'study_templates'
    assert len(installed_manifests(directory)[0]) == 1
    assert (directory/'study_templates.json').stat().st_mode & 0o777 == 0o600
    assert directory.stat().st_mode & 0o777 == 0o700
    with pytest.raises(FileExistsError):
        install_manifest(EXAMPLE, directory)
    assert read_manifest('study_templates', directory).name == 'Шаблоны учёбы'
    remove_manifest('study_templates', directory)
    assert installed_manifests(directory)[0] == []


def test_reject_path_traversal_and_invalid_manifests(tmp_path):
    invalid = json.loads(EXAMPLE.read_text())
    invalid['id'] = '../../outside'
    with pytest.raises(ValueError):
        parse_manifest(json.dumps(invalid).encode())
    invalid['id'] = 'safe_plugin'
    invalid['actions'][0]['kind'] = 'shell'
    with pytest.raises(ValueError):
        parse_manifest(json.dumps(invalid).encode())
    invalid['actions'][0]['kind'] = 'task'
    invalid['actions'][0]['command'] = 'rm -rf /'
    with pytest.raises(ValueError):
        parse_manifest(json.dumps(invalid).encode())
    invalid.pop('actions')
    with pytest.raises(ValueError):
        parse_manifest(json.dumps(invalid).encode())
    with pytest.raises(ValueError):
        parse_manifest(b'X' * (32*1024+1))


def test_no_symlink_or_corrupt_manifest(tmp_path):
    root = tmp_path/'extensions'; root.mkdir()
    (root/'study_templates.json').symlink_to(EXAMPLE)
    with pytest.raises(ValueError):
        read_manifest('study_templates', root)
    found, invalid = installed_manifests(root)
    assert not found and invalid == ['study_templates.json']
    with pytest.raises(ValueError):
        remove_manifest('study_templates', root)
    with pytest.raises(ValueError):
        install_manifest(root/'study_templates.json', tmp_path/'other')


def test_plugin_workflow_requires_enable_and_user_action(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch) as c:
        install_manifest(EXAMPLE)
        result = c.get('/api/v1/plugins').json()
        assert not result['executing_external_code']
        assert len(result['plugins']) == 1
        assert result['plugins'][0]['enabled'] is False
        prefix = '/api/v1/plugins/study_templates'
        assert c.post(prefix+'/actions/review_errors/apply', headers=H).status_code == 409
        assert c.put(prefix+'/state', json={'enabled': True}).status_code == 403
        assert c.put(prefix+'/state', json={'enabled': True}, headers=H).status_code == 200
        data = c.post(prefix+'/actions/review_errors/apply', headers=H)
        assert data.status_code == 201, data.text
        assert data.json()['kind'] == 'task'
        tasks = c.get('/api/v1/tasks?status=all').json()
        assert [t['title'] for t in tasks] == ['Разобрать ошибки последнего пробника']
        note = c.post(prefix+'/actions/new_reflection/apply', headers=H)
        assert note.status_code == 201 and note.json()['kind'] == 'note'
        assert c.get('/api/v1/notes').json()[0]['title'] == 'Итоги учебного дня'
        assert c.put(prefix+'/state', headers=H, json={'enabled': False}).status_code == 200
        assert c.post(prefix+'/actions/review_errors/apply', headers=H).status_code == 409
        assert c.get('/api/v1/tasks?status=all').json()[0]['id'] == data.json()['id']


def test_plugin_state_survives_restart_and_invalid_id(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch) as c:
        install_manifest(EXAMPLE)
        assert c.put('/api/v1/plugins/study_templates/state', json={'enabled':True}, headers=H).status_code == 200
    with make_client(tmp_path, monkeypatch) as c:
        assert c.get('/api/v1/plugins').json()['plugins'][0]['enabled']
        assert c.put('/api/v1/plugins/../../etc/state', json={'enabled':True}, headers=H).status_code in (404, 422)
        assert c.put('/api/v1/plugins/not-installed/state', json={'enabled':True}, headers=H).status_code == 404
        assert c.post('/api/v1/plugins/study_templates/actions/not-here/apply', headers=H).status_code == 404


def test_plugin_ui_and_auth_gate(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch) as c:
        html = c.get('/').text
        js = c.get('/static/app.js').text
        assert all('id="'+id+'"' in html for id in ['pluginlist','refreshplugins'])
        assert '/api/v1/plugins' in js and 'confirm(' in js
        from app.core.auth import write_password
        write_password(tmp_path/'auth.json', 'A sufficiently long password')
    with make_client(tmp_path, monkeypatch) as c:
        assert c.get('/api/v1/plugins').status_code == 401
        assert c.post('/api/v1/auth/login', headers=H, json={'password':'A sufficiently long password'}).status_code == 200
        assert c.get('/api/v1/plugins').status_code == 200
