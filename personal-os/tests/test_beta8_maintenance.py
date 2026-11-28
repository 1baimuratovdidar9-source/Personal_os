from fastapi.testclient import TestClient
from app.main import app

HEADERS={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

def test_sqlite_maintenance_is_manual_and_non_destructive(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert c.post('/api/v1/tasks',json={'title':'Keep this task'},headers=HEADERS).status_code==201
        pre=c.get('/api/v1/maintenance/status')
        assert pre.status_code==200
        assert pre.json()['database_bytes']>0
        assert pre.json()['encrypted_database'] is False
        assert c.post('/api/v1/maintenance/optimize').status_code==403
        result=c.post('/api/v1/maintenance/optimize',headers=HEADERS)
        assert result.status_code==200
        assert result.json()['optimized'] is True
        assert [x['title'] for x in c.get('/api/v1/tasks?status=all').json()] == ['Keep this task']
        js=c.get('/static/app.js').text
        assert 'setTimeout(refresh,260)' in js
        assert '/api/v1/maintenance/optimize' in js
