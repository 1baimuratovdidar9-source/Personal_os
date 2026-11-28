"""Regression tests for editing/removing goals and confirmed planner blocks."""
from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.main import app
from app.modules.tasks.models import Task
from app.modules.calendar.models import PlanBlock, CalendarEvent
from app.modules.goals.models import Goal

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'goalplan.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:yield c


def create_task(c,title='Задача',goal_id=None):
    response=c.post('/api/v1/tasks',headers=H,json={'title':title,'goal_id':goal_id})
    assert response.status_code==201,response.text
    return response.json()


def create_event(c,start='2026-12-03T11:00:00+00:00',end='2026-12-03T12:00:00+00:00'):
    response=c.post('/api/v1/calendar',headers=H,json={'title':'Фиксированное событие','start_at':start,'end_at':end})
    assert response.status_code==201,response.text
    return response.json()


def create_block(c,task_id,start='2026-12-03T09:00:00+00:00',end='2026-12-03T09:30:00+00:00'):
    response=c.post('/api/v1/planning/accept',headers=H,json={'blocks':[{'task_id':task_id,'start_at':start,'end_at':end}]})
    assert response.status_code==201,response.text
    return c.get('/api/v1/planning/blocks').json()[-1]


def test_goal_edit_active_and_archived_delete_preserves_tasks(client):
    c=client
    g=c.post('/api/v1/goals',headers=H,json={'title':'IELTS','progress_mode':'tasks'}).json()
    task=create_task(c,'Reading',g['id'])
    url='/api/v1/goals/'+g['id']
    update=c.patch(url,headers=H,json={'title':'IELTS 6.5','description':'Новая цель','progress_mode':'manual','current_value':5,'target_value':6.5,'unit':'band','target_date':'2026-12-31'})
    assert update.status_code==200,update.text
    assert update.json()['title']=='IELTS 6.5' and update.json()['target_value']==6.5
    assert c.post(url+'/archive',headers=H).status_code==200
    update=c.patch(url,headers=H,json={'title':'IELTS (архивный)'})
    assert update.status_code==200,update.text
    assert update.json()['status']=='archived'
    assert c.delete(url).status_code==403
    assert c.get(url).status_code==200
    res=c.delete(url,headers=H)
    assert res.status_code==200,res.text
    assert res.json()=={'deleted':True,'unlinked_tasks':1}
    assert c.get(url).status_code==404
    assert c.get('/api/v1/tasks/'+task['id']).json()['goal_id'] is None
    assert c.delete(url,headers=H).status_code==404


def test_plan_edit_times_and_task_switch_preserve_calendar(client):
    c=client
    t1=create_task(c,'Английский');t2=create_task(c,'Математика')
    original=create_block(c,t1['id'])
    event=create_event(c)
    path='/api/v1/planning/blocks/'+original['id']
    updated=c.patch(path,headers=H,json={'task_id':t2['id'],'start_at':'2026-12-03T09:30:00+00:00','end_at':'2026-12-03T10:00:00+00:00'})
    assert updated.status_code==200,updated.text
    assert updated.json()['task_title']=='Математика'
    assert updated.json()['start_at'].startswith('2026-12-03T09:30')
    overlap_event=c.patch(path,headers=H,json={'start_at':'2026-12-03T11:00:00+00:00','end_at':'2026-12-03T11:30:00+00:00'})
    assert overlap_event.status_code==409
    assert c.get('/api/v1/planning/blocks').json()[0]['start_at']==updated.json()['start_at']
    t3=create_task(c,'Физика');other=create_block(c,t3['id'],'2026-12-03T12:30:00+00:00','2026-12-03T13:00:00+00:00')
    assert c.patch(path,headers=H,json={'start_at':'2026-12-03T12:40:00+00:00','end_at':'2026-12-03T13:00:00+00:00'}).status_code==409
    assert c.patch(path,headers=H,json={'task_id':t3['id']}).status_code==409
    assert c.patch(path,headers=H,json={'end_at':'2026-12-03T07:00:00+00:00'}).status_code==422
    assert c.patch(path,headers=H,json={'start_at':None}).status_code==422
    assert c.patch(path,json={'task_id':t1['id']}).status_code==403
    assert c.get('/api/v1/calendar').json()[0]['id']==event['id']
    assert c.delete('/api/v1/planning/blocks/'+other['id'],headers=H).status_code==200
    assert c.get('/api/v1/tasks/'+t3['id']).status_code==200


def test_plan_day_week_clear_only_blocks_not_tasks_or_events(client):
    c=client
    t1=create_task(c,'Пн');t2=create_task(c,'Вт');t3=create_task(c,'Следующая неделя')
    one=create_block(c,t1['id'],'2026-12-07T09:00:00+00:00','2026-12-07T09:30:00+00:00')
    two=create_block(c,t2['id'],'2026-12-08T09:00:00+00:00','2026-12-08T09:30:00+00:00')
    three=create_block(c,t3['id'],'2026-12-14T09:00:00+00:00','2026-12-14T09:30:00+00:00')
    event=create_event(c,'2026-12-07T11:00:00+00:00','2026-12-07T12:00:00+00:00')
    assert len(c.get('/api/v1/planning/blocks?week_start=2026-12-10').json())==2
    assert c.delete('/api/v1/planning/blocks?day=2026-12-07&scope=day').status_code==403
    assert c.delete('/api/v1/planning/blocks?day=2026-12-07&scope=day',headers=H).json()['deleted']==1
    assert c.delete('/api/v1/planning/blocks?day=2026-12-10&scope=week',headers=H).json()['deleted']==1
    ids={b['id'] for b in c.get('/api/v1/planning/blocks').json()}
    assert ids=={three['id']}
    assert all(c.get('/api/v1/tasks/'+t['id']).status_code==200 for t in (t1,t2,t3))
    assert c.get('/api/v1/calendar').json()[0]['id']==event['id']
    assert c.delete('/api/v1/planning/blocks?day=2026-12-10&scope=year',headers=H).status_code==422
