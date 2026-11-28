from fastapi.testclient import TestClient
from app.main import app
import pytest
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c: yield c

def test_crud(client):
    assert client.get('/health').status_code==200
    assert client.get('/').status_code==200
    r=client.post('/api/v1/tasks',headers=H,json={'title':'IELTS','priority':3}); assert r.status_code==201
    id=r.json()['id']; path='/api/v1/tasks/'+id
    assert client.get(path).json()['title']=='IELTS'
    assert client.patch(path,headers=H,json={'status':'completed'}).status_code==200
    assert client.get('/api/v1/dashboard').json()['counts']['completed']==1
    assert client.post(path+'/archive',headers=H).status_code==200
    assert not client.get('/api/v1/tasks').json()
    assert client.post(path+'/restore',headers=H).json()['status']=='completed'
    assert client.get('/api/v1/tasks?q=IELTS').json()[0]['id']==id

def test_validation_security(client):
    assert client.post('/api/v1/tasks',json={'title':'x'}).status_code==403
    assert client.post('/api/v1/tasks',headers=H,json={'title':'   '}).status_code==422
    assert client.post('/api/v1/tasks',headers=H,json={'title':'X','priority':4}).status_code==422
    assert client.get('/health',headers={'host':'example.com'}).status_code==400
    assert client.get('/api/v1/tasks/nope').status_code==404

def test_persistence(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        id=c.post('/api/v1/tasks',headers=H,json={'title':'Persistent'}).json()['id']
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert c.get('/api/v1/tasks/'+id).json()['title']=='Persistent'
