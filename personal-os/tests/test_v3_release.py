"""Release-candidate integration tests. No user data, network calls or real credentials."""
from datetime import date
from fastapi.testclient import TestClient
from app.main import app

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

def client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    return TestClient(app,base_url='http://127.0.0.1:8000')

def test_briefing_is_read_only_and_keeps_scales_separate(tmp_path,monkeypatch):
    with client(tmp_path,monkeypatch) as c:
        t=c.post('/api/v1/tasks',headers=H,json={'title':'Important','due_date':'2026-12-08','priority':3}).json()
        assert t['title']=='Important'
        tr=c.post('/api/v1/education/tracks',headers=H,json={'title':'English practice','kind':'custom'}).json()
        for scale,score in [(40,20),(9,6)]:
            r=c.post('/api/v1/education/results',headers=H,json={'track_id':tr['id'],'section':'Reading','score':score,'max_score':scale,'taken_on':'2026-12-07'})
            assert r.status_code==201,r.text
        data=c.get('/api/v1/workspace/briefing?day=2026-12-08').json()
        assert data['tasks']['due_today']==1
        assert len(data['study_attention'])==2
        assert {x['max_score'] for x in data['study_attention']}=={9,40}
        assert not data['automatic_changes']
        assert c.get('/api/v1/workspace/briefing?day=1999-01-01').status_code==422
        assert len(c.get('/api/v1/tasks?status=all').json())==1

def test_week_preview_no_conflicts_no_repeats_and_explicit_accept(tmp_path,monkeypatch):
    with client(tmp_path,monkeypatch) as c:
        ids=[]
        for i in range(4):
            r=c.post('/api/v1/tasks',headers=H,json={'title':'Plan '+str(i),'estimated_minutes':60}).json();ids.append(r['id'])
        ev=c.post('/api/v1/calendar',headers=H,json={'title':'Class','start_at':'2026-12-07T15:00:00+05:00','end_at':'2026-12-07T17:00:00+05:00'})
        assert ev.status_code==201,ev.text
        r=c.get('/api/v1/planning/week-preview?week_start=2026-12-08&start=15:00&end=18:00')
        assert r.status_code==200,r.text
        plan=r.json()
        assert plan['week_start']=='2026-12-07'
        assert len({x['task_id'] for x in plan['blocks']})==len(plan['blocks'])
        assert len(plan['blocks'])==4
        assert all(not(x['start_at']<'2026-12-07T12:00:00+00:00' and x['end_at']>'2026-12-07T10:00:00+00:00') for x in plan['blocks'])
        assert c.get('/api/v1/planning/blocks').json()==[]
        a=c.post('/api/v1/planning/accept',headers=H,json={'blocks':[{k:x[k] for k in ['task_id','start_at','end_at']} for x in plan['blocks']]})
        assert a.status_code==201,a.text
        assert len(c.get('/api/v1/planning/blocks?from_at=2026-12-07T00:00:00Z&to_at=2026-12-15T00:00:00Z').json())==4
        assert c.get('/api/v1/planning/week-preview?week_start=2026-12-07').json()['blocks']==[]
        assert c.get('/api/v1/planning/week-preview?week_start=2026-12-07&start=20:00&end=10:00').status_code==422

def test_workspace_profiles_persist_independently(tmp_path,monkeypatch):
    with client(tmp_path,monkeypatch) as c:
        a=c.get('/api/v1/dashboard/workspaces').json()
        assert a['active']=='study'
        project=c.post('/api/v1/dashboard/workspaces/projects/activate',headers=H,json={}).json()
        assert project['active']=='projects'
        assert not next(x for x in project['widgets'] if x['id']=='time')['visible']
        widgets=project['widgets'];next(x for x in widgets if x['id']=='focus')['visible']=False
        assert c.put('/api/v1/dashboard/widgets',headers=H,json={'widgets':widgets}).status_code==200
        c.post('/api/v1/dashboard/workspaces/study/activate',headers=H,json={})
        assert next(x for x in c.get('/api/v1/dashboard/widgets').json()['widgets'] if x['id']=='focus')['visible']
        c.post('/api/v1/dashboard/workspaces/projects/activate',headers=H,json={})
        assert not next(x for x in c.get('/api/v1/dashboard/widgets').json()['widgets'] if x['id']=='focus')['visible']
        assert c.post('/api/v1/dashboard/workspaces/unknown/activate',headers=H,json={}).status_code==404
        assert c.get('/api/v1/dashboard/workspaces').json()['active']=='projects'

def test_calendar_range_filters_existing_events(tmp_path,monkeypatch):
    with client(tmp_path,monkeypatch) as c:
        t=c.post('/api/v1/tasks',headers=H,json={'title':'Week task'}).json()
        r=c.post('/api/v1/planning/accept',headers=H,json={'blocks':[{'task_id':t['id'],'start_at':'2026-12-08T14:00:00Z','end_at':'2026-12-08T14:30:00Z'}]})
        assert r.status_code==201,r.text
        assert len(c.get('/api/v1/planning/blocks?from_at=2026-12-08T00:00:00Z&to_at=2026-12-09T00:00:00Z').json())==1
        assert c.get('/api/v1/planning/blocks?from_at=2026-12-09T00:00:00Z&to_at=2026-12-10T00:00:00Z').json()==[]
        assert c.get('/api/v1/planning/blocks?from_at=2026-12-10T00:00:00Z&to_at=2026-12-09T00:00:00Z').status_code==422

def test_study_actions_require_confirmation_and_prevent_duplicates(tmp_path,monkeypatch):
    with client(tmp_path,monkeypatch) as c:
        track=c.post('/api/v1/education/tracks',headers=H,json={'title':'IELTS','kind':'ielts'}).json()
        c.post('/api/v1/education/results',headers=H,json={'track_id':track['id'],'section':'Listening','score':22,'max_score':40,'taken_on':'2026-12-07'})
        data=c.get('/api/v1/workspace/study-suggestions').json()
        assert len(data['items'])==1 and not data['automatic_changes']
        assert c.get('/api/v1/tasks?status=all').json()==[]
        keys=[data['items'][0]['key']]
        assert c.post('/api/v1/workspace/study-suggestions/accept',headers=H,json={'keys':['bad']}).status_code==409
        assert c.post('/api/v1/workspace/study-suggestions/accept',headers=H,json={'keys':keys}).json()['created']==1
        assert c.post('/api/v1/workspace/study-suggestions/accept',headers=H,json={'keys':keys}).json()['skipped_existing']==1
        assert c.post('/api/v1/workspace/study-suggestions/accept',headers=H,json={'keys':keys*2}).status_code==422
        assert len(c.get('/api/v1/tasks?status=all').json())==1
