"""Unification: migrations, CRUD, safety invariants, opt-in features."""
import io,zipfile,sqlite3
from datetime import date
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from alembic.config import Config
from alembic import command
from app.core.db import ROOT
from app.main import app
from app.core.backup import restore_backup
H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    monkeypatch.delenv('PERSONAL_OS_OPENAI_API_KEY',raising=False)
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:yield c

def add(c,path,data):return c.post('/api/v1/'+path,json=data,headers=H)
def change(c,path,data):return c.patch('/api/v1/'+path,json=data,headers=H)
def remove(c,path):return c.delete('/api/v1/'+path,headers=H)

def test_projects_kanban_milestones(client):
    p=add(client,'projects',{'title':'Personal OS','mode':'advanced'});assert p.status_code==201,p.text;pid=p.json()['id']
    task=add(client,'tasks',{'title':'API work'}).json()
    work=add(client,f'projects/{pid}/items',{'title':'API work','task_id':task['id'],'stage':'todo'});assert work.status_code==201
    item=work.json();assert change(client,f"projects/items/{item['id']}",{'stage':'done'}).json()['stage']=='done'
    assert client.get('/api/v1/projects').json()[0]['progress']==100
    assert add(client,f'projects/{pid}/items',{'title':'bad','task_id':'unknown'}).status_code==404
    milestone=add(client,f'projects/{pid}/milestones',{'title':'Beta','due_on':'2026-12-01'}).json()
    assert add(client,f'projects/milestones/{milestone["id"]}/toggle',{}).json()['completed']
    assert remove(client,'projects/'+pid).status_code==200
    assert client.get('/api/v1/projects').json()==[]
    assert client.get('/api/v1/tasks/'+task['id']).status_code==200

def test_habits_manual_week_and_reject_future(client):
    h=add(client,'habits',{'title':'Guitar','source':'manual'}).json();hid=h['id']
    day=client.get('/api/v1/habits').json()[0]['week'][-1]['day']
    assert add(client,f'habits/{hid}/entry',{'day':day,'completed':True}).status_code==200
    assert client.get('/api/v1/habits').json()[0]['today']
    assert add(client,f'habits/{hid}/entry',{'day':'2100-01-01','completed':True}).status_code==422
    assert add(client,f'habits/{hid}/entry',{'day':day,'completed':False}).status_code==200
    assert not client.get('/api/v1/habits').json()[0]['today']

def test_finance_precise_balance_separate_currencies(client):
    a=add(client,'finance/accounts',{'title':'Cash','currency':'KZT','opening_balance':'100.10'}).json()
    b=add(client,'finance/accounts',{'title':'USD','currency':'USD','opening_balance':'20'}).json()
    for kind,amt,cat in [('income','10.02','Work'),('expense','5.03','Food')]:
        r=add(client,'finance/transactions',{'account_id':a['id'],'type':kind,'amount':amt,'category':cat,'occurred_on':'2026-11-22'})
        assert r.status_code==201,r.text
    summary=client.get('/api/v1/finance/summary').json()['balances_by_currency']
    assert summary=={'KZT':'105.09','USD':'20.00'}
    assert add(client,'finance/transactions',{'account_id':a['id'],'type':'expense','amount':'1.009','occurred_on':'2026-11-22'}).status_code==422
    assert add(client,'finance/transactions',{'account_id':a['id'],'type':'expense','amount':'-3','occurred_on':'2026-11-22'}).status_code==422
    assert remove(client,'finance/accounts/'+a['id']).status_code==409
    budget=add(client,'finance/budgets',{'month':'2026-11','currency':'KZT','category':'Food','limit':'10.00'});assert budget.status_code==201
    assert client.get('/api/v1/finance/budgets').json()[0]['spent']=='5.03'
    assert add(client,'finance/savings',{'title':'Laptop','saved':'300','target':'1000'}).status_code==201
    assert client.get('/api/v1/finance/savings').json()[0]['progress']==30

def test_automations_notification_after_task_completion(client):
    rule=add(client,'automation/rules',{'title':'When done','enabled':True,'event':'task.completed','action':'notification','action_text':'Plan next'});assert rule.status_code==201
    task=add(client,'tasks',{'title':'Finish this'}).json()
    assert change(client,f"tasks/{task['id']}",{'status':'completed'}).status_code==200
    messages=client.get('/api/v1/automation/notifications').json()
    assert len(messages)==1 and messages[0]['text']=='Plan next'
    assert len(client.get('/api/v1/automation/runs').json())==1
    # no duplicate on repeated PATCH
    change(client,f"tasks/{task['id']}",{'status':'completed'})
    assert len(client.get('/api/v1/automation/notifications').json())==1
    # generated automation tasks do not trigger recursively
    add(client,'automation/rules',{'title':'Loop prevention','enabled':True,'event':'task.created','action':'create_task','action_text':'Review'})
    add(client,'tasks',{'title':'Original'})
    titles=[t['title'] for t in client.get('/api/v1/tasks?status=all').json()]
    assert titles.count('Review')==1

def test_assistant_local_and_no_implicit_cloud(client):
    a=add(client,'assistant/ask',{'question':'Что делать?','provider':'local'})
    assert a.status_code==200 and a.json()['shared'] is False
    assert client.get('/api/v1/assistant/status').json()['cloud_available'] is False
    assert add(client,'assistant/ask',{'question':'Question','provider':'cloud'}).status_code==503
    assert client.post('/api/v1/assistant/ask',json={'question':'Forbidden'}).status_code==403

def test_exports_and_csv_injection(client):
    account=add(client,'finance/accounts',{'title':'=bad()','currency':'KZT'}).json()
    add(client,'finance/transactions',{'account_id':account['id'],'amount':'3.20','type':'expense','category':'=SUM(1,1)','description':'+bad','occurred_on':'2026-11-22'})
    c=client.get('/api/v1/integrations/finance.csv');assert c.status_code==200
    assert "'=SUM(1,1)" in c.text and "'=bad()" in c.text and "'+bad" in c.text
    assert client.get('/api/v1/integrations/calendar.ics').text.startswith('BEGIN:VCALENDAR')
    page=add(client,'knowledge/pages',{'title':'My note','body':'**Important**','tags':[]})
    assert page.status_code==201,page.text
    r=client.get('/api/v1/integrations/knowledge.zip');assert r.status_code==200
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert len(z.namelist())==1 and b'Important' in z.read(z.namelist()[0])

def test_backup_restores_unified_modules(client,tmp_path):
    add(client,'projects',{'title':'Projects'})
    add(client,'habits',{'title':'Learn'})
    add(client,'finance/accounts',{'title':'Cash'})
    a=add(client,'backups',{});assert a.status_code==200,a.text
    archive=tmp_path/'copy.zip';archive.write_bytes(client.get('/api/v1/backups/'+a.json()['name']).content)
    target=restore_backup(archive,tmp_path/'restored.sqlite3')
    with sqlite3.connect(target) as db:
        assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'
        for table in ['projects','habits','finance_accounts']:
            assert db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]==1

def test_migrate_from_old_schema_preserves_data(tmp_path,monkeypatch):
    p=tmp_path/'old.sqlite3';p.touch()
    config=Config(str(ROOT/'alembic.ini'));config.set_main_option('script_location',str(ROOT/'migrations'));config.attributes['db_path']=p
    command.upgrade(config,'0005')
    with sqlite3.connect(p) as db:
        db.execute("INSERT INTO tasks(id,title,description,status,priority,created_at,updated_at) VALUES ('old','Keep me','','pending',2,'2026','2026')")
        db.commit()
    monkeypatch.setenv('PERSONAL_OS_DB',str(p))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        assert c.get('/api/v1/tasks/old').json()['title']=='Keep me'
        assert c.get('/api/v1/projects').json()==[]
    with sqlite3.connect(p) as db:assert db.execute('select version_num from alembic_version').fetchone()[0]=='0008'
