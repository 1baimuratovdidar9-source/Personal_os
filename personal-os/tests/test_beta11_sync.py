"""Beta 11: opt-in folder exchange and guarded, explicit conflict decisions."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.modules.integrations.folder_sync import initialize_folder, sync_once, _load
from app.modules.integrations.transfer import encrypt_package
from app.modules.notes.models import Note

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
PASS='long passphrase for beta 11 sync'


def resolve_headers(selections):
    return {**H, 'content-type':'application/octet-stream',
            'x-transfer-password':base64.b64encode(PASS.encode()).decode(),
            'x-transfer-resolutions':base64.b64encode(json.dumps(selections).encode()).decode()}


def test_folder_sync_two_devices_add_only_preserves_existing(tmp_path, monkeypatch):
    share=tmp_path/'shared';share.mkdir()
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'a'/'personal.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as a:
        n=a.post('/api/v1/notes',headers=H,json={'title':'From A','body':'A content'}).json()
        initialize_folder(str(share), PASS)
        r=sync_once();assert r['peers']==0 and r['export_changed'] is True
        peer=next(share.glob('*.postransfer'))
        unchanged=peer.read_bytes()
        assert sync_once()['export_changed'] is False
        assert peer.read_bytes()==unchanged
        assert len(list(share.glob('*.postransfer')))==1
        assert b'A content' not in next(share.glob('*.postransfer')).read_bytes()
        assert a.get('/api/v1/integrations/folder-sync/status').json()['configured']
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'b'/'personal.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as b:
        other=b.post('/api/v1/tasks',headers=H,json={'title':'From B'}).json()
        initialize_folder(str(share), PASS)
        r=sync_once();assert r['added']==1
        assert any(x['id']==n['id'] for x in b.get('/api/v1/notes').json())
        r=sync_once();assert r['added']==0
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'a'/'personal.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as a:
        r=sync_once();assert r['added']==1
        assert any(x['id']==other['id'] for x in a.get('/api/v1/tasks').json())
        # Fresh local edits remain local; conflict isn't overridden by sync.
        a.patch(f"/api/v1/notes/{n['id']}",headers=H,json={'body':'A newer version'})
        sync_once()
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'b'/'personal.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as b:
        r=sync_once()
        assert r['conflicts']>=1
        assert b.get('/api/v1/notes').json()[0]['body']=='A content'


def test_invalid_peer_does_not_stop_other_peers(tmp_path,monkeypatch):
    folder=tmp_path/'sync';folder.mkdir()
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'app'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        initialize_folder(str(folder),PASS)
        (folder/'invalid.postransfer').write_bytes(b'invalid')
        report=sync_once()
        assert report['errors'] and report['peers']==0
        assert c.get('/api/v1/notes').json()==[]


def test_unsafe_config_and_secret_permissions_rejected(tmp_path,monkeypatch):
    folder=tmp_path/'sync';folder.mkdir()
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'app'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000'):
        initialize_folder(str(folder),PASS)
        secret=tmp_path/'app'/'folder_sync.passphrase'
        secret.chmod(0o644)
        with pytest.raises(ValueError,match='chmod 600'):
            _load()
        secret.chmod(0o600)
        assert _load()[1]==PASS
        with pytest.raises(ValueError,match='уже существует'):
            initialize_folder(str(folder),PASS)


def test_conflict_preview_and_explicit_resolution_with_stale_guard(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'a'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as src:
        note=src.post('/api/v1/notes',headers=H,json={'title':'Journal','body':'Remote content'}).json()
        pkg=src.post('/api/v1/integrations/transfer/export',headers=H,json={'password':PASS}).content
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'b'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as dst:
        with Session(dst.app.state.engine) as db:
            db.add(Note(id=note['id'],title='Journal',body='Local content',created_at=note['created_at'],updated_at=note['updated_at']))
            db.commit()
        blank={**H,'content-type':'application/octet-stream','x-transfer-password':base64.b64encode(PASS.encode()).decode()}
        preview=dst.post('/api/v1/integrations/transfer/preview',headers=blank,content=pkg)
        assert preview.status_code==200
        c=preview.json()['conflict_items'][0]
        assert c['section']=='notes' and c['id']==note['id']
        assert 'body' in c['changed_fields']
        chosen={'section':'notes','id':note['id'],'choice':'incoming','expected_local_hash':c['expected_local_hash']}
        # Edit after preview invalidates optimistic concurrency guard.
        with Session(dst.app.state.engine) as db:
            row=db.get(Note,note['id']);row.body='Edited again';db.commit()
        stale=dst.post('/api/v1/integrations/transfer/resolve',headers=resolve_headers([chosen]),content=pkg)
        assert stale.status_code==409
        assert dst.get('/api/v1/notes').json()[0]['body']=='Edited again'
        fresh=dst.post('/api/v1/integrations/transfer/preview',headers=blank,content=pkg).json()['conflict_items'][0]
        chosen['expected_local_hash']=fresh['expected_local_hash']
        keep=dst.post('/api/v1/integrations/transfer/resolve',headers=resolve_headers([{**chosen,'choice':'local'}]),content=pkg)
        assert keep.status_code==200 and keep.json()['updated']==0
        assert dst.get('/api/v1/notes').json()[0]['body']=='Edited again'
        incoming=dst.post('/api/v1/integrations/transfer/resolve',headers=resolve_headers([chosen]),content=pkg)
        assert incoming.status_code==200 and incoming.json()['updated']==1
        assert dst.get('/api/v1/notes').json()[0]['body']=='Remote content'
        repeated=dst.post('/api/v1/integrations/transfer/resolve',headers=resolve_headers([chosen]),content=pkg)
        assert repeated.status_code==409


def test_resolution_rejects_unlisted_record_and_requires_origin(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'x'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as client:
        pkg=client.post('/api/v1/integrations/transfer/export',headers=H,json={'password':PASS}).content
        h=resolve_headers([{'section':'notes','id':'00000000-0000-0000-0000-000000000001','choice':'incoming','expected_local_hash':'a'*64}])
        assert client.post('/api/v1/integrations/transfer/resolve',headers=h,content=pkg).status_code==409
        assert client.post('/api/v1/integrations/transfer/resolve',headers={k:v for k,v in h.items() if k!='origin'},content=pkg).status_code==403
