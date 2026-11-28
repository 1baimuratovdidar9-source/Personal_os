"""Cross-device encrypted *add-only* transfer, not online cloud synchronization."""
from base64 import b64encode
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.modules.goals.models import Goal
from app.modules.tasks.models import Task
from app.modules.notes.models import Note
from app.modules.integrations.transfer import decrypt_package, encrypt_package, evaluate

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
PASSWORD='this is a safe transfer passphrase'


def headers(password=PASSWORD):
    return {**H,'content-type':'application/octet-stream',
            'x-transfer-password':b64encode(password.encode('utf-8')).decode('ascii')}


@pytest.fixture
def client_a(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'a'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as client:
        yield client


def make_bundle(client):
    r=client.post('/api/v1/integrations/transfer/export',headers=H,json={'password':PASSWORD})
    assert r.status_code==200, r.text
    assert r.content.startswith(b'PERSONAL-OS-TRANSFER-v1\x00')
    return r.content


def test_encrypted_export_and_add_only_import_on_second_device(tmp_path, monkeypatch, client_a):
    goal=client_a.post('/api/v1/goals',headers=H,json={'title':'Study milestone','target_value':100}).json()
    task=client_a.post('/api/v1/tasks',headers=H,json={'title':'Private to encrypted packet','goal_id':goal['id']}).json()
    note=client_a.post('/api/v1/notes',headers=H,json={'title':'Daily reflections','body':'Secret ordinary note text'}).json()
    client_a.post('/api/v1/finance/accounts',headers=H,json={'title':'Cash','currency':'KZT'})
    bundle=make_bundle(client_a)
    assert b'Private to encrypted packet' not in bundle
    assert b'Secret ordinary note text' not in bundle
    assert b'Cash' not in bundle
    decoded=decrypt_package(bundle,PASSWORD)
    assert [x['id'] for x in decoded['goals']]==[goal['id']]
    assert [x['id'] for x in decoded['tasks']]==[task['id']]
    assert [x['id'] for x in decoded['notes']]==[note['id']]
    assert list(decoded)==['goals','tasks','notes']

    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'b'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as dest:
        preview=dest.post('/api/v1/integrations/transfer/preview',headers=headers(),content=bundle)
        assert preview.status_code==200, preview.text
        assert preview.json()['added']==3
        assert dest.get('/api/v1/tasks').json()==[]
        applied=dest.post('/api/v1/integrations/transfer/import',headers=headers(),content=bundle)
        assert applied.status_code==200, applied.text
        assert applied.json()['added']==3
        assert dest.get('/api/v1/goals?status=all').json()[0]['id']==goal['id']
        assert dest.get('/api/v1/tasks').json()[0]['goal_id']==goal['id']
        assert dest.get('/api/v1/notes').json()[0]['title']=='Daily reflections'
        assert dest.get('/api/v1/finance/accounts').json()==[]
        repeated=dest.post('/api/v1/integrations/transfer/import',headers=headers(),content=bundle)
        assert repeated.json()['added']==0 and repeated.json()['duplicates']==3


def test_conflicts_are_not_overwritten_and_missing_links_skipped(tmp_path, monkeypatch, client_a):
    goal=client_a.post('/api/v1/goals',headers=H,json={'title':'Reading'}).json()
    client_a.post('/api/v1/tasks',headers=H,json={'title':'Goal-linked','goal_id':goal['id']})
    client_a.post('/api/v1/notes',headers=H,json={'title':'X','body':'Source value'})
    bundle=make_bundle(client_a)
    decoded=decrypt_package(bundle,PASSWORD)
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'b'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as dest:
        with Session(dest.app.state.engine) as db:
            db.add(Goal(id=goal['id'],title='Local edited goal'))
            db.add(Note(id=decoded['notes'][0]['id'],title='X',body='Local edited value'))
            db.commit()
        preview=dest.post('/api/v1/integrations/transfer/preview',headers=headers(),content=bundle)
        assert preview.json()['added']==0
        assert preview.json()['conflicts']==2
        assert preview.json()['missing_links']==1
        result=dest.post('/api/v1/integrations/transfer/import',headers=headers(),content=bundle)
        assert result.json()['added']==0
        assert dest.get('/api/v1/goals').json()[0]['title']=='Local edited goal'
        assert dest.get('/api/v1/notes').json()[0]['body']=='Local edited value'
        assert dest.get('/api/v1/tasks').json()==[]


def test_wrong_password_tampered_packet_malformed_headers_and_oversize(client_a):
    bundle=make_bundle(client_a)
    assert client_a.post('/api/v1/integrations/transfer/preview',headers=headers('wrong password 12345'),content=bundle).status_code==422
    damaged=bytearray(bundle);damaged[-1]^=1
    assert client_a.post('/api/v1/integrations/transfer/import',headers=headers(),content=bytes(damaged)).status_code==422
    assert client_a.post('/api/v1/integrations/transfer/preview',headers=H,content=bundle).status_code==415
    bad_pass={**headers(),'x-transfer-password':'!!!!'}
    assert client_a.post('/api/v1/integrations/transfer/import',headers=bad_pass,content=bundle).status_code==422
    assert client_a.post('/api/v1/integrations/transfer/import',headers=headers(),content=b'a'*(16*1024*1024+200)).status_code==413
    assert client_a.post('/api/v1/integrations/transfer/export',headers=H,json={'password':'short'}).status_code==422
    assert client_a.get('/api/v1/tasks').json()==[]


def test_preview_no_mutation_then_only_new_records(tmp_path, monkeypatch, client_a):
    n=client_a.post('/api/v1/notes',headers=H,json={'title':'Read later','body':'Some text'}).json()
    bundle=make_bundle(client_a)
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'another'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as dest:
        for _ in range(3):
            assert dest.post('/api/v1/integrations/transfer/preview',headers=headers(),content=bundle).json()['added']==1
        assert dest.get('/api/v1/notes').json()==[]
        assert dest.post('/api/v1/integrations/transfer/import',headers=headers(),content=bundle).json()['added']==1
        assert dest.get('/api/v1/notes').json()[0]['id']==n['id']


def test_unauthorized_mutations_are_rejected(client_a):
    assert client_a.post('/api/v1/integrations/transfer/export',json={'password':PASSWORD}).status_code==403
    assert client_a.post('/api/v1/integrations/transfer/preview',headers={'content-type':'application/octet-stream'},content=b'junk').status_code==403
