"""Regression tests for editing and removing tasks in the 4.0 patch."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.main import app
from app.modules.calendar.models import PlanBlock
from app.modules.projects.models import WorkItem
from app.modules.time_tracker.models import TimeSession

H = {'origin': 'http://127.0.0.1:8000', 'x-personal-os': 'local-ui'}

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB', str(tmp_path/'patch.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as c:
        yield c


def test_edit_task_all_fields_and_archived_task(client):
    goal = client.post('/api/v1/goals', headers=H, json={'title':'Учёба', 'progress_mode':'tasks'}).json()
    created = client.post('/api/v1/tasks', headers=H, json={'title':'Задача для правки'}).json()
    url = '/api/v1/tasks/'+created['id']
    changed = client.patch(url, headers=H, json={
        'title':'Исправленная задача','description':'Сохранено', 'priority':3,
        'due_date':'2026-12-05', 'estimated_minutes':45, 'goal_id':goal['id'],
        'manual_priority': True, 'weakness_score':75, 'dependency_score':15,
        'status':'in_progress'
    })
    assert changed.status_code == 200,changed.text
    obj = client.get(url).json()
    assert obj['title']=='Исправленная задача' and obj['description']=='Сохранено'
    assert obj['priority']==3 and obj['status']=='in_progress'
    assert obj['due_date']=='2026-12-05' and obj['goal_id']==goal['id']
    assert obj['estimated_minutes']==45 and obj['manual_priority'] is True
    assert obj['weakness_score']==75 and obj['dependency_score']==15
    assert client.post(url+'/archive', headers=H).status_code==200
    assert client.patch(url, headers=H, json={'title':'Можно редактировать в архиве'}).status_code==200
    assert client.get(url).json()['status']=='archived'
    assert client.patch(url, headers=H, json={'status':'completed'}).status_code==409


def test_delete_task_removes_plan_and_preserves_linked_data(client):
    task = client.post('/api/v1/tasks', headers=H, json={'title':'Задача на удаление'}).json()
    tid = task['id']
    project = client.post('/api/v1/projects', headers=H, json={'title':'Проект'}).json()
    project_item = client.post('/api/v1/projects/'+project['id']+'/items', headers=H,
        json={'title':'Связанная карточка','task_id':tid}).json()
    with Session(app.state.engine) as db:
        db.add(PlanBlock(task_id=tid,start_at='2026-12-01T12:00:00+00:00',end_at='2026-12-01T12:30:00+00:00'))
        db.add(TimeSession(task_id=tid,category='study',source='manual',status='finished',
                           started_at='2026-12-01T12:00:00+00:00',ended_at='2026-12-01T12:30:00+00:00',duration_seconds=1800))
        db.commit()
    deleted=client.delete('/api/v1/tasks/'+tid,headers=H)
    assert deleted.status_code==200,deleted.text
    assert deleted.json()=={'deleted':True}
    assert client.get('/api/v1/tasks/'+tid).status_code==404
    with Session(app.state.engine) as db:
        assert db.scalar(select(PlanBlock).where(PlanBlock.task_id==tid)) is None
        assert db.scalar(select(WorkItem).where(WorkItem.id==project_item['id'])).task_id is None
        assert db.scalar(select(TimeSession)).task_id is None
    assert client.delete('/api/v1/tasks/'+tid,headers=H).status_code==404


def test_delete_is_protected_and_project_task_edit_supported(client):
    task=client.post('/api/v1/tasks',headers=H,json={'title':'Остаётся'}).json()
    path='/api/v1/tasks/'+task['id']
    assert client.delete(path).status_code==403
    assert client.get(path).status_code==200
    project=client.post('/api/v1/projects',headers=H,json={'title':'Проект'}).json()
    item=client.post('/api/v1/projects/'+project['id']+'/items',headers=H,json={'title':'Было'}).json()
    changed=client.patch('/api/v1/projects/items/'+item['id'],headers=H,
        json={'title':'Стало','stage':'doing','due_on':'2026-12-08'})
    assert changed.status_code==200,changed.text
    assert changed.json()['title']=='Стало' and changed.json()['due_on']=='2026-12-08'
