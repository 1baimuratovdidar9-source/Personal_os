"""Beta 7: secure local permissions, offline CSV task interoperability."""
import csv
import io
import os
import stat

from fastapi.testclient import TestClient
from app.main import app
from app.core.security import audit_storage, repair_storage

HEADERS = {'origin': 'http://127.0.0.1:8000', 'x-personal-os': 'local-ui'}


def csv_text(items):
    b = io.StringIO()
    writer = csv.DictWriter(b, fieldnames=['title','description','status','priority','estimated_minutes','due_date'])
    writer.writeheader()
    writer.writerows(items)
    return b.getvalue()


def row(title, **kw):
    return dict(title=title, description=kw.get('description', ''), status=kw.get('status', 'pending'),
                priority=kw.get('priority', 2), estimated_minutes=kw.get('estimated_minutes',30),
                due_date=kw.get('due_date', ''))


def client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB', str(tmp_path/'user.sqlite3'))
    return TestClient(app, base_url='http://127.0.0.1:8000')


def test_csv_preview_import_dedup_and_export(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as c:
        content = csv_text([row('IELTS listening',due_date='2026-12-02'), row('Math homework',status='completed'),
                            row(' ielts   LISTENING ', due_date='2026-12-02')])
        preview = c.post('/api/v1/integrations/tasks/preview',json={'content':content},headers=HEADERS)
        assert preview.status_code == 200
        assert preview.json()['importable'] == 2
        assert preview.json()['duplicates'] == 1
        assert c.post('/api/v1/integrations/tasks/import',json={'content':content}).status_code == 403
        done = c.post('/api/v1/integrations/tasks/import',json={'content':content},headers=HEADERS)
        assert done.json()['imported'] == 2
        assert c.post('/api/v1/integrations/tasks/import',json={'content':content},headers=HEADERS).json()['imported']==0
        tasks = c.get('/api/v1/tasks?status=all').json()
        assert len(tasks) == 2
        assert any(x['status']=='completed' for x in tasks)
        exported = c.get('/api/v1/integrations/tasks.csv')
        assert exported.status_code == 200
        assert len(list(csv.DictReader(io.StringIO(exported.text.lstrip('\ufeff'))))) == 2


def test_csv_invalid_is_atomic_and_max_rows(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as c:
        invalid = csv_text([row('First'), row('Wrong', priority=9)])
        assert c.post('/api/v1/integrations/tasks/import',json={'content':invalid},headers=HEADERS).status_code == 422
        assert c.get('/api/v1/tasks?status=all').json() == []
        huge = csv_text([row('item '+str(i)) for i in range(501)])
        assert c.post('/api/v1/integrations/tasks/preview',json={'content':huge},headers=HEADERS).status_code==413
        assert c.post('/api/v1/integrations/tasks/preview',json={'content':'title,status\na,pending'},headers=HEADERS).status_code==422
        assert c.get('/api/v1/tasks?status=all').json() == []


def test_csv_formula_neutralization_and_ui(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as c:
        assert c.post('/api/v1/tasks',json={'title':'=2+2','description':'@cmd'},headers=HEADERS).status_code==201
        exported=c.get('/api/v1/integrations/tasks.csv').text
        records=list(csv.DictReader(io.StringIO(exported.lstrip('\ufeff'))))
        assert records[0]['title'] == "'=2+2"
        assert records[0]['description'] == "'@cmd"
        html=c.get('/').text
        js=c.get('/static/app.js').text
        assert all('id="'+key+'"' in html for key in ['tasks-csv-preview','tasks-csv-apply','security-audit','security-repair'])
        assert '/api/v1/integrations/tasks/preview' in js and '/api/v1/security/audit' in js


def test_audit_repair_storage_permissions_and_no_symlink_follow(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as c:
        base=tmp_path/'user.sqlite3'
        backups=tmp_path/'backups'; backups.mkdir(mode=0o700)
        a=backups/'personal-os-20261122-101010-abcdef12.zip';a.write_bytes(b'test')
        os.chmod(base,0o644); os.chmod(tmp_path,0o755); os.chmod(a,0o644)
        result=c.get('/api/v1/security/audit').json()
        assert not result['healthy']
        assert result['encrypted_database'] is False
        assert c.post('/api/v1/security/repair').status_code == 403
        fixed=c.post('/api/v1/security/repair',headers=HEADERS).json()
        assert fixed['healthy'],fixed
        assert stat.S_IMODE(base.stat().st_mode)==0o600
        assert stat.S_IMODE(tmp_path.stat().st_mode)==0o700
        assert stat.S_IMODE(a.stat().st_mode)==0o600
        outside=tmp_path.parent/'unrelated-file-for-audit-testing.txt'
        outside.write_text('outside')
        try:
            os.chmod(outside,0o644)
            unsafe=backups/'personal-os-20261122-101011-abcdef12.zip'
            unsafe.symlink_to(outside)
            audit=c.get('/api/v1/security/audit').json()
            assert any(not x['repairable'] for x in audit['issues'])
            after=c.post('/api/v1/security/repair',headers=HEADERS).json()
            assert not after['healthy']
            assert stat.S_IMODE(outside.stat().st_mode)==0o644
        finally:
            outside.unlink(missing_ok=True)


def test_symlink_database_rejected(tmp_path, monkeypatch):
    from app.core.db import initialize, database_path
    real = tmp_path/'real.sqlite3'
    real.write_bytes(b'not-a-real-db')
    pointer = tmp_path/'linked.sqlite3'
    pointer.symlink_to(real)
    monkeypatch.setenv('PERSONAL_OS_DB', str(pointer))
    assert database_path() == pointer
    import pytest
    with pytest.raises(ValueError, match='символическими ссылками'):
        initialize(database_path())
    assert real.read_bytes() == b'not-a-real-db'
