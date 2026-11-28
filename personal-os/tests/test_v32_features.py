"""Personal OS 3.2 regression tests: encrypted full-domain append-only transfer
and explicit one-time OAuth calendar import. No real external accounts are used.
"""
from __future__ import annotations
import base64
import json
import time
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from app.main import app
from app.modules.integrations.transfer_complete import pack,unpack,apply_sections
from app.modules.calendar.models import CalendarEvent
from app.modules.education.models import StudyTrack, StudyResult
from app.modules.knowledge.models import Folder, Page
from app.modules.flashcards.models import Deck, Card, CardReview
from app.modules.finance.models import Account,Transaction
from app.modules.integrations import google_calendar_import as gcal
from app.modules.integrations import oauth_readonly as oauth

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}
PASSWORD='a long enough encrypted transfer password'

def uid():return str(uuid4())

def upload_headers():
    return {**H,'content-type':'application/octet-stream',
        'x-transfer-password':base64.b64encode(PASSWORD.encode()).decode()}


def populate(engine):
    with Session(engine) as db:
        study=StudyTrack(id=uid(),title='IELTS',kind='ielts')
        result=StudyResult(id=uid(),track_id=study.id,section='Reading',score=21.0,max_score=40.0,taken_on='2026-11-10')
        folder=Folder(id=uid(),title='English')
        child=Folder(id=uid(),title='Grammar',parent_id=folder.id)
        page=Page(id=uid(),title='Conditionals',body='Second Conditional',folder_id=child.id)
        deck=Deck(id=uid(),title='Words',track_id=study.id)
        card=Card(id=uid(),deck_id=deck.id,front='insight',back='понимание',due_on='2026-11-25')
        review=CardReview(id=uid(),card_id=card.id,rating='good',local_day='2026-11-20',old_interval_days=0,new_interval_days=1)
        event=CalendarEvent(id=uid(),title='Math lesson',start_at='2026-11-25T10:00:00+00:00',end_at='2026-11-25T11:00:00+00:00')
        account=Account(id=uid(),title='Pocket money',currency='KZT',opening_minor=120000)
        transaction=Transaction(id=uid(),account_id=account.id,amount_minor=-2500,category='Food',occurred_on='2026-11-20')
        db.add_all((study,folder,event,account));db.flush()
        db.add_all((result,child,deck,transaction));db.flush()
        db.add_all((page,card));db.flush()
        db.add(review);db.commit()
        return {'study':study.id,'result':result.id,'folder':folder.id,'child':child.id,'page':page.id,
                'deck':deck.id,'card':card.id,'review':review.id,'event':event.id,'account':account.id,'transaction':transaction.id}


def test_complete_transfer_all_sections_opt_in_finance_and_repeat(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'sender'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as sender:
        ids=populate(sender.app.state.engine)
        res=sender.post('/api/v1/integrations/transfer-complete/export',headers=H,json={'password':PASSWORD})
        assert res.status_code==200,res.text
        plain=unpack(res.content,PASSWORD)
        assert not plain['finance_accounts'] and not plain['finance_transactions']
        assert len(plain['knowledge_folders'])==2
        assert len(plain['flashcard_reviews'])==1
        assert b'Conditionals' not in res.content
        complete=sender.post('/api/v1/integrations/transfer-complete/export',headers=H,
                             json={'password':PASSWORD,'include_finance':True})
        assert complete.status_code==200,complete.text
        assert len(unpack(complete.content,PASSWORD)['finance_accounts'])==1
        assert len(unpack(complete.content,PASSWORD)['finance_transactions'])==1
        blob=complete.content
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'receiver'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as receiver:
        a=receiver.post('/api/v1/integrations/transfer-complete/preview',headers=upload_headers(),content=blob)
        assert a.status_code==200,a.text
        assert a.json()['added']>=11
        with Session(receiver.app.state.engine) as db:assert db.get(Page,ids['page']) is None
        b=receiver.post('/api/v1/integrations/transfer-complete/import',headers=upload_headers(),content=blob)
        assert b.status_code==200,b.text
        assert b.json()['added']==a.json()['added']
        with Session(receiver.app.state.engine) as db:
            assert db.get(Folder,ids['child']).parent_id==ids['folder']
            assert db.get(StudyResult,ids['result']).track_id==ids['study']
            assert db.get(CardReview,ids['review']).card_id==ids['card']
            assert db.get(Transaction,ids['transaction']).account_id==ids['account']
        c=receiver.post('/api/v1/integrations/transfer-complete/import',headers=upload_headers(),content=blob)
        assert c.status_code==200 and c.json()['added']==0
        assert c.json()['duplicates']==b.json()['added']


def test_complete_transfer_rejects_tampering_and_parent_conflict(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'sender.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as sender:
        ids=populate(sender.app.state.engine)
        blob=sender.post('/api/v1/integrations/transfer-complete/export',headers=H,json={'password':PASSWORD}).content
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'receiver.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as receiver:
        with Session(receiver.app.state.engine) as db:
            db.add(StudyTrack(id=ids['study'],title='Local protected record',kind='custom'));db.commit()
        invalid=receiver.post('/api/v1/integrations/transfer-complete/import',headers=upload_headers(),content=blob+b'bad')
        assert invalid.status_code==422
        result=receiver.post('/api/v1/integrations/transfer-complete/import',headers=upload_headers(),content=blob)
        assert result.status_code==200,result.text
        assert result.json()['conflicts']>=1 and result.json()['missing_links']>=1
        with Session(receiver.app.state.engine) as db:
            assert db.get(StudyResult,ids['result']) is None
            assert db.get(StudyTrack,ids['study']).title=='Local protected record'


def test_google_calendar_import_preview_confirm_deduplicate_and_conflict(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    class Response:
        status_code=200
        content=b'{}'
        def raise_for_status(self):pass
        def json(self):return {'timeZone':'Asia/Almaty','items':[
            {'id':'external-one','summary':'Math class','start':{'dateTime':'2026-12-08T12:00:00+05:00'},'end':{'dateTime':'2026-12-08T13:00:00+05:00'}},
            {'id':'external-two','summary':'English class','start':{'date':'2026-12-09'},'end':{'date':'2026-12-10'}},
        ]}
    class Client:
        def __init__(self,*a,**k):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
        async def get(self,url,**kwargs):
            assert url==oauth.PROVIDERS['calendar']['api']
            return Response()
    monkeypatch.setattr(gcal.httpx,'AsyncClient',Client)
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        c.app.state.oauth_tokens['calendar']={'token':'test-token','expiry':time.monotonic()+1000}
        preview=c.post('/api/v1/integrations/google-calendar/preview',headers=H,json={})
        assert preview.status_code==200,preview.text
        data=preview.json();assert data['summary']['new']==2
        assert data['items'][0]['start_at']=='2026-12-08T07:00:00+00:00'
        ticket=data['ticket']
        assert c.get('/api/v1/calendar').json()==[]
        r=c.post('/api/v1/integrations/google-calendar/import',headers=H,json={'ticket':ticket})
        assert r.status_code==200,r.text
        assert r.json()['added']==2
        assert c.post('/api/v1/integrations/google-calendar/import',headers=H,json={'ticket':ticket}).status_code==410
        new=c.post('/api/v1/integrations/google-calendar/preview',headers=H,json={})
        assert new.json()['summary']['duplicate']==2
        assert new.json()['summary']['new']==0


def test_google_calendar_import_skips_existing_busy_times(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'test.sqlite3'))
    class Response:
        status_code=200
        content=b'{}'
        def raise_for_status(self):pass
        def json(self):return {'timeZone':'UTC','items':[
            {'id':'new-event','summary':'Remote','start':{'dateTime':'2026-12-12T10:00:00+00:00'},'end':{'dateTime':'2026-12-12T11:00:00+00:00'}}
        ]}
    class Client:
        def __init__(self,*a,**k):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
        async def get(self,*a,**k):return Response()
    monkeypatch.setattr(gcal.httpx,'AsyncClient',Client)
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        c.app.state.oauth_tokens['calendar']={'token':'token','expiry':time.monotonic()+1000}
        booked=c.post('/api/v1/calendar',headers=H,json={'title':'Local priority','start_at':'2026-12-12T10:30:00+00:00','end_at':'2026-12-12T11:30:00+00:00'})
        assert booked.status_code==201
        p=c.post('/api/v1/integrations/google-calendar/preview',headers=H,json={})
        assert p.status_code==200 and p.json()['summary']['occupied']==1
        result=c.post('/api/v1/integrations/google-calendar/import',headers=H,json={'ticket':p.json()['ticket']})
        assert result.json()['added']==0 and result.json()['occupied']==1
        assert len(c.get('/api/v1/calendar').json())==1


def test_complete_folder_sync_between_two_devices(tmp_path,monkeypatch):
    from app.modules.integrations.folder_sync import initialize_folder
    from app.modules.integrations.complete_folder_sync import sync_complete_once
    folder=tmp_path/'shared';folder.mkdir()
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'a'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as sender:
        ids=populate(sender.app.state.engine)
        initialize_folder(str(folder),PASSWORD)
        a=sync_complete_once()
        assert a['peers']==0
        assert a['export_changed']
        assert len(list(folder.glob('*.pocomplete')))==1
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'b'/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as receiver:
        initialize_folder(str(folder),PASSWORD)
        b=sync_complete_once()
        assert b['added']>=9,b
        assert b['peers']==1
        assert b['errors']==[]
        with Session(receiver.app.state.engine) as db:
            assert db.get(Page,ids['page']) is not None
            assert db.get(Account,ids['account']) is None  # finance excluded
        again=sync_complete_once()
        assert again['added']==0
        assert len(list(folder.glob('*.pocomplete')))==2


def test_local_doctor_does_not_mutate_db(tmp_path,monkeypatch):
    import hashlib
    from app.core.doctor import run_diagnostics
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'personal.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        path=c.app.state.db_path
        before=path.stat().st_mtime_ns
        diagnosis=run_diagnostics(path)
        assert diagnosis['database']['integrity'] is True
        assert diagnosis['database']['foreign_keys_ok'] is True
        assert diagnosis['database']['schema']=='0008'
        assert diagnosis['ready'] is True
        assert path.stat().st_mtime_ns==before


def test_disconnect_revokes_pending_google_import(tmp_path,monkeypatch):
    import time as t
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        c.app.state.oauth_tokens['calendar']={'token':'temporary','expiry':t.monotonic()+500}
        c.app.state.calendar_import_pending={'one-time-ticket-is-long-enough':{'expires':t.monotonic()+300,'rows':[]}}
        d=c.post('/api/v1/integrations/oauth/calendar/disconnect',headers=H)
        assert d.status_code==200
        assert not c.app.state.calendar_import_pending
        attempt=c.post('/api/v1/integrations/google-calendar/import',headers=H,json={'ticket':'one-time-ticket-is-long-enough'})
        assert attempt.status_code==401
