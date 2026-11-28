"""Offline regression tests for data safety and Drive resumable uploads."""
import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.db import database_path
from app.core.instance_lock import exclusive_instance
from app.core.release import assess, prepare
from app.main import app
from app.modules.integrations import drive_resumable as drive
from app.modules.integrations import remote_actions as remote

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}


def _response(code, *, doc=None, headers=None):
    kw={'headers':headers or {}, 'request':httpx.Request('PUT', drive.UPLOAD_URL)}
    if doc is not None:
        kw['json']=doc
    return httpx.Response(code,**kw)


def test_server_rejects_two_instances_same_db(tmp_path):
    db=tmp_path/'data'/'personal.sqlite3'
    with exclusive_instance(db):
        with pytest.raises(RuntimeError,match='уже использует'):
            with exclusive_instance(db):
                pass
    with exclusive_instance(db):
        pass
    assert (db.parent/(db.name+'.instance.lock')).stat().st_mode & 0o077 == 0


def test_server_lock_rejects_symlink(tmp_path):
    directory=tmp_path/'storage'; directory.mkdir()
    (directory/'data.sqlite3.instance.lock').symlink_to(tmp_path/'other')
    with pytest.raises(RuntimeError,match='ссылка'):
        with exclusive_instance(directory/'data.sqlite3'):
            pass


def test_safe_release_snapshot_verifies_and_does_not_overwrite_live_db(tmp_path,monkeypatch):
    location=tmp_path/'storage'/'data.sqlite3'
    monkeypatch.setenv('PERSONAL_OS_DB',str(location))
    assert assess(location)['new_install']
    with TestClient(app,base_url='http://127.0.0.1:8000') as client:
        row=client.post('/api/v1/tasks',headers=H,json={'title':'Persistent note'}).json()
        assert row['id']
    before=location.read_bytes()
    result=prepare(location,'my strong password for testing')
    assert result['ready'] and result['backup_verified']
    assert Path(result['backup']).suffix=='.posbackup'
    assert location.read_bytes()==before
    assert assess(location)['ready']


def test_reject_corrupt_db_before_preflight(tmp_path):
    db=tmp_path/'bad.sqlite3'
    db.write_bytes(b'not a database')
    assert assess(db)['ready'] is False
    with pytest.raises(ValueError):
        prepare(db,'a good strong password')


def test_resumable_chunks_308_then_confirmed_success(tmp_path,monkeypatch):
    blob=tmp_path/'encrypted.posbackup'
    blob.write_bytes(b'x'*(drive.CHUNK_SIZE+13))
    session='https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=session'
    calls=[]
    class Fake:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kwargs):
            assert url==drive.UPLOAD_URL
            assert kwargs['json']['name']=='encrypted.posbackup'
            assert kwargs['headers']['X-Upload-Content-Length']==str(blob.stat().st_size)
            return _response(200,headers={'Location':session})
        async def put(self,url,**kwargs):
            assert url==session
            calls.append(kwargs['headers']['Content-Range'])
            if len(calls)==1:return _response(308,headers={'Range':f'bytes=0-{drive.CHUNK_SIZE-1}'})
            return _response(200,doc={'id':'id_1234567890abc'})
    monkeypatch.setattr(drive.httpx,'AsyncClient',lambda **kwargs:Fake())
    result=asyncio.run(drive.upload_encrypted_file(blob,'test-token',{'name':blob.name}))
    assert result['id']=='id_1234567890abc'
    assert calls==[f'bytes 0-{drive.CHUNK_SIZE-1}/{blob.stat().st_size}',
                   f'bytes {drive.CHUNK_SIZE}-{blob.stat().st_size-1}/{blob.stat().st_size}']


def test_resumable_retries_after_transport_error_by_querying_status(tmp_path,monkeypatch):
    path=tmp_path/'backup.posbackup';path.write_bytes(b'x'*100)
    session='https://www.googleapis.com/upload/drive/v3/files?upload_id=session'
    calls=[]
    class Fake:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,*a,**kw):return _response(200,headers={'Location':session})
        async def put(self,url,**kw):
            rng=kw['headers']['Content-Range'];calls.append(rng)
            if len(calls)==1:raise httpx.ConnectError('offline')
            if len(calls)==2:return _response(308,headers={'Range':'bytes=0-49'})
            return _response(201,doc={'id':'file_1234567890123'})
    monkeypatch.setattr(drive.httpx,'AsyncClient',lambda **kw:Fake())
    result=asyncio.run(drive.upload_encrypted_file(path,'token',{'name':path.name}))
    assert result['id']=='file_1234567890123'
    assert calls==['bytes 0-99/100','bytes */100','bytes 50-99/100']


def test_resumable_rejects_redirect_to_untrusted_host(tmp_path,monkeypatch):
    path=tmp_path/'backup.posbackup';path.write_bytes(b'x'*100)
    class Fake:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,*a,**kw):return _response(200,headers={'Location':'https://malicious.example/upload?upload_id=1'})
        async def put(self,*a,**kw):raise AssertionError('Should not leak OAuth token')
    monkeypatch.setattr(drive.httpx,'AsyncClient',lambda **kw:Fake())
    with pytest.raises(drive.UploadError):
        asyncio.run(drive.upload_encrypted_file(path,'token',{'name':path.name}))


def test_drive_large_archive_uses_resumable_route(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'data'/'db.sqlite3'))
    large=tmp_path/'large.posbackup'
    large.write_bytes(b'z'*(remote.MAX_DRIVE_BACKUP+1))
    monkeypatch.setattr(remote,'create_encrypted_backup',lambda *_:large)
    checked=[]
    async def fake_upload(file,token,meta):
        checked.append((file,token,meta))
        return {'id':'abc123456789abcd','size_bytes':file.stat().st_size}
    monkeypatch.setattr(remote,'upload_encrypted_file',fake_upload)
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        import time
        c.app.state.oauth_tokens['drive_backup']={'token':'test-token', 'expiry':time.monotonic()+100}
        result=c.post('/api/v1/integrations/drive-backup/upload',headers=H,json={'password':'longpassword1234'})
        assert result.status_code==200,result.text
        assert result.json()['resumable'] is True
        assert checked[0][0]==large and checked[0][1]=='test-token'


def test_logout_revokes_external_oauth_tokens_and_pending_actions(tmp_path,monkeypatch):
    import time
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        c.app.state.oauth_tokens['github']={'token':'in-memory-only', 'expiry':time.monotonic()+600}
        c.app.state.oauth_pending['state']={'name':'github','time':time.monotonic()}
        c.app.state.publish_pending={'ticket':{'expires':time.monotonic()+300}}
        c.app.state.calendar_import_pending={'import':{'rows':[]}}
        r=c.post('/api/v1/auth/logout',headers=H)
        assert r.status_code==200
        assert not c.app.state.oauth_tokens and not c.app.state.oauth_pending
        assert not c.app.state.publish_pending and not c.app.state.calendar_import_pending
