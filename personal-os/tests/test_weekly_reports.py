"""Weekly review: boundaries, no mixed score averaging, and durable export."""
import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from fastapi.testclient import TestClient
import pytest
from app.main import app

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:yield c


def test_report_combines_categories_and_compares_weeks(client):
    default=client.get('/api/v1/reports/weekly').json()
    week=date.fromisoformat(default['start'])
    assert week.weekday()==0
    # Preserved last completion timestamp counts only once, not every transition.
    t=client.post('/api/v1/tasks',headers=H,json={'title':'Finish IELTS'}).json()
    completed=datetime.combine(week,datetime.min.time(),tzinfo=ZoneInfo('Asia/Almaty')).replace(hour=19).isoformat()
    with sqlite3.connect(client.app.state.db_path) as db:
        db.execute("UPDATE tasks SET completed_at=?,status='completed' WHERE id=?",(completed,t['id']))
        db.commit()
    manual=client.post('/api/v1/time/manual',headers=H,json={
        'category':'study','start_at':completed,'end_at':(datetime.fromisoformat(completed)+timedelta(minutes=50)).isoformat()})
    assert manual.status_code==201,manual.text
    project=client.post('/api/v1/time/manual',headers=H,json={
        'category':'projects','start_at':(datetime.fromisoformat(completed)+timedelta(hours=2)).isoformat(),
        'end_at':(datetime.fromisoformat(completed)+timedelta(hours=3)).isoformat()})
    assert project.status_code==201,project.text
    track=client.post('/api/v1/education/tracks',headers=H,json={'title':'IELTS'}).json()
    for score,maximum in [(24,40),(6,9)]:
        r=client.post('/api/v1/education/results',headers=H,json={
            'track_id':track['id'],'section':'Reading','score':score,'max_score':maximum,'taken_on':week.isoformat()})
        assert r.status_code==201,r.text
    h=client.post('/api/v1/habits',headers=H,json={'title':'Vocabulary'}).json()
    mark=client.post(f'/api/v1/habits/{h["id"]}/entry',headers=H,json={'day':week.isoformat(),'completed':True})
    assert mark.status_code==200,mark.text
    report=client.get('/api/v1/reports/weekly',params={'week_start':week.isoformat()}).json()
    assert report['totals']['completed_tasks']==1
    assert report['totals']['tracked_seconds']==110*60
    assert report['totals']['study_seconds']==50*60
    assert report['totals']['habit_checkins']==1
    assert report['totals']['study_results']==2
    assert len(report['latest_results'])==2
    assert report['days'][0]['completed_tasks']==1
    assert report['compared_to_previous']['study_seconds']==50*60
    assert client.get('/api/v1/reports/weekly.md',params={'week_start':week.isoformat()}).status_code==200
    md=client.get('/api/v1/reports/weekly.md',params={'week_start':week.isoformat()}).text
    assert '110 мин' in md and '50 мин' in md and 'Завершено задач: 1' in md
    assert 'разных экзаменов' in md
    assert client.get('/api/v1/reports/weekly',params={'week_start':(week+timedelta(days=1)).isoformat()}).status_code==422


def test_weekly_report_rejects_very_old_and_future(client):
    assert client.get('/api/v1/reports/weekly',params={'week_start':'1900-01-01'}).status_code==422
    assert client.get('/api/v1/reports/weekly',params={'week_start':'2100-01-04'}).status_code==422
    report=client.get('/api/v1/reports/weekly').json()
    assert all(d['completed_tasks']==0 for d in report['days'])


def test_weekly_page_is_present(client):
    assert 'id="reports"' in client.get('/').text
    js=client.get('/static/app.js').text
    assert 'loadReports' in js
