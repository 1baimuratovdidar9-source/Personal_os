from datetime import datetime
from fastapi.testclient import TestClient
import pytest
from app.main import app

H = {'origin':'http://127.0.0.1:8000', 'x-personal-os':'local-ui'}

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'db.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as c:
        yield c


def ics(*blocks):
    return '\r\n'.join(['BEGIN:VCALENDAR','VERSION:2.0',*blocks,'END:VCALENDAR',''])


def event(uid,start='20261201T100000Z',end='20261201T110000Z',title='Exam'):
    return ['BEGIN:VEVENT','UID:'+uid,'DTSTART:'+start,'DTEND:'+end,'SUMMARY:'+title,'END:VEVENT']


def post(c,endpoint,content):
    return c.post('/api/v1/integrations/calendar/ics/'+endpoint,headers=H,json={'content':content})


def test_ics_preview_import_duplicate_and_roundtrip(client):
    content = ics(*event('first@example.org'),*event('second@example.org','20261202T100000Z','20261202T110000Z','Meeting'))
    preview = post(client,'preview',content)
    assert preview.status_code==200, preview.text
    assert preview.json()['valid']==2
    assert client.get('/api/v1/calendar').json()==[]  # preview must not mutate DB
    result = post(client,'import',content)
    assert result.status_code==200, result.text
    assert result.json()['imported']==2
    assert len(client.get('/api/v1/calendar').json())==2
    again=post(client,'import',content).json()
    assert again['imported']==0 and again['duplicates']==2
    exported=client.get('/api/v1/integrations/calendar.ics').text
    assert 'BEGIN:VEVENT' in exported
    assert post(client,'preview',exported).json()['valid']==2


def test_ics_conflicts_existing_events_and_between_new_events(client):
    original=client.post('/api/v1/calendar',headers=H,json={'title':'Existing','start_at':'2026-12-01T10:30:00+00:00','end_at':'2026-12-01T12:00:00+00:00'})
    assert original.status_code==201
    content=ics(*event('a'),*event('b','20261202T100000Z','20261202T110000Z'),*event('c','20261202T103000Z','20261202T113000Z'))
    data=post(client,'import',content).json()
    assert data['imported']==1 and data['conflicts']==2
    assert len(client.get('/api/v1/calendar').json())==2


def test_recurring_expanded_and_invalid_durations_skipped(client):
    content=ics('BEGIN:VEVENT','UID:recurring','SUMMARY:Daily','DTSTART:20261201T100000Z',
                'DTEND:20261201T110000Z','RRULE:FREQ=DAILY;COUNT=5','END:VEVENT',
                *event('bad','20261201T100000Z','20261203T100000Z'),
                *event('valid','20261202T100000Z','20261202T110000Z','One-off'))
    preview=post(client,'preview',content).json()
    assert preview['total']==3 and preview['valid']==6 and preview['skipped']==1 and preview['series']==1
    data=post(client,'import',content).json()
    assert data['imported']==5 and data['conflicts']==1 and data['unsupported']==1


def test_ics_folding_timezone_and_all_day(client):
    content=ics('BEGIN:VEVENT','UID:zone-one','SUMMARY:Complex fold', ' ed name',
                'DTSTART;TZID=Asia/Almaty:20261201T100000','DTEND;TZID=Asia/Almaty:20261201T110000','END:VEVENT',
                'BEGIN:VEVENT','UID:allday','SUMMARY:Holiday',
                'DTSTART;VALUE=DATE:20261203','DTEND;VALUE=DATE:20261204','END:VEVENT')
    data=post(client,'preview',content).json()
    assert data['valid']==2, data
    assert data['events'][0]['title']=='Complex folded name'
    # In 2026, Kazakhstan uses UTC+05:00.
    assert data['events'][0]['start_at']=='2026-12-01T05:00:00+00:00'


def test_ics_bad_input_rejected_without_modifications(client):
    for content in ['not a calendar','BEGIN:VCALENDAR\nBEGIN:VEVENT\nEND:VCALENDAR',ics(*event('invalid','20261301T100000Z'))]:
        result=post(client,'preview',content)
        if content.startswith('BEGIN:VCALENDAR') and '202613' in content:
            assert result.status_code==200 and result.json()['skipped']==1
        else:
            assert result.status_code==422
    assert client.get('/api/v1/calendar').json()==[]
    content=ics(*event('first'))
    assert client.post('/api/v1/integrations/calendar/ics/import',json={'content':content}).status_code==403
