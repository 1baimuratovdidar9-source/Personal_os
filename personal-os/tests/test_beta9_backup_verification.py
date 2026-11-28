"""Verification of backups without modifying the active SQLite database."""
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app
from app.core.backup import verify_stored_backup

H = {'origin':'http://127.0.0.1:8000', 'x-personal-os':'local-ui'}


def test_plain_and_encrypted_backups_are_verified_without_restore(tmp_path, monkeypatch):
    source = tmp_path / 'personal.sqlite3'
    monkeypatch.setenv('PERSONAL_OS_DB', str(source))
    with TestClient(app,base_url='http://127.0.0.1:8000') as client:
        assert client.post('/api/v1/tasks',headers=H,json={'title':'Never overwrite this task'}).status_code == 201
        plain = client.post('/api/v1/backups',headers=H).json()['name']
        encrypted = client.post('/api/v1/backups/encrypted',headers=H,
            json={'password':'long safe password for backup'}).json()['name']
        for name, secret in [(plain,None),(encrypted,'long safe password for backup')]:
            result = client.post('/api/v1/backups/verify',headers=H,json={'name':name,'password':secret})
            assert result.status_code == 200, result.text
            assert result.json()['valid'] is True and result.json()['schema'] == '0008'
        assert client.post('/api/v1/backups/verify',json={'name':plain}).status_code == 403
        assert client.post('/api/v1/backups/verify',headers=H,
            json={'name':encrypted,'password':'wrong password 12345'}).status_code == 422
        assert client.post('/api/v1/backups/verify',headers=H,
            json={'name':encrypted}).status_code == 422
        assert client.get('/api/v1/tasks').json()[0]['title'] == 'Never overwrite this task'
        assert not list(tmp_path.rglob('verified.sqlite3'))


def test_corrupted_file_symlink_and_path_traversal_rejected(tmp_path, monkeypatch):
    source = tmp_path / 'personal.sqlite3'
    monkeypatch.setenv('PERSONAL_OS_DB', str(source))
    with TestClient(app,base_url='http://127.0.0.1:8000') as client:
        name = 'personal-os-20261122-000000-abcdef01.zip'
        folder = tmp_path / 'backups';folder.mkdir(exist_ok=True)
        damaged = folder / name
        damaged.write_bytes(b'corrupted backup')
        assert client.post('/api/v1/backups/verify',headers=H,
            json={'name':name}).status_code == 422
        damaged.unlink()
        damaged.symlink_to(source)
        assert client.post('/api/v1/backups/verify',headers=H,
            json={'name':name}).status_code == 422
        assert client.post('/api/v1/backups/verify',headers=H,
            json={'name':'../../auth.json'}).status_code == 422
        assert client.get('/health').status_code == 200


def test_cli_backup_verify_api_uses_existing_restoration_code(tmp_path, monkeypatch):
    source = tmp_path / 'personal.sqlite3'
    monkeypatch.setenv('PERSONAL_OS_DB', str(source))
    with TestClient(app,base_url='http://127.0.0.1:8000') as client:
        name=client.post('/api/v1/backups',headers=H).json()['name']
        assert verify_stored_backup(tmp_path/'backups'/name)['schema']=='0008'
