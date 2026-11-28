"""Regression tests for finite, safe ICS RRULE expansion."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.integrations.ics_import import parse_ics

H = {'origin': 'http://127.0.0.1:8000', 'x-personal-os': 'local-ui'}


def calendar(*events):
    return '\r\n'.join(['BEGIN:VCALENDAR', 'VERSION:2.0', *events, 'END:VCALENDAR', ''])


def item(*lines):
    return ['BEGIN:VEVENT', *lines, 'END:VEVENT']


def post(client, action, content):
    return client.post(f'/api/v1/integrations/calendar/ics/{action}', json={'content': content}, headers=H)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB', str(tmp_path / 'personal.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:8000') as c:
        yield c


def test_daily_series_with_excluded_local_date_and_repeat_import(client):
    source = calendar(*item('UID:math-2027', 'SUMMARY:Math practice',
        'DTSTART;TZID=Asia/Almaty:20270104T160000',
        'DTEND;TZID=Asia/Almaty:20270104T170000',
        'RRULE:FREQ=DAILY;COUNT=5',
        'EXDATE;TZID=Asia/Almaty:20270106T160000'))
    preview = post(client, 'preview', source)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data['total'] == 1 and data['series'] == 1 and data['valid'] == 4
    assert [x['start_at'] for x in data['events']] == [
        '2027-01-04T11:00:00+00:00', '2027-01-05T11:00:00+00:00',
        '2027-01-07T11:00:00+00:00', '2027-01-08T11:00:00+00:00']
    assert client.get('/api/v1/calendar').json() == []
    assert post(client, 'import', source).json()['imported'] == 4
    again = post(client, 'import', source).json()
    assert again['imported'] == 0 and again['duplicates'] == 4
    assert len(client.get('/api/v1/calendar').json()) == 4


def test_weekly_multi_day_count_and_interval():
    source = calendar(*item('UID:study', 'SUMMARY:Study sessions',
        'DTSTART:20261207T090000Z', 'DTEND:20261207T093000Z',
        'RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=6;BYDAY=MO,WE'))
    events, warnings, total, series = parse_ics(source, 'Asia/Almaty')
    assert not warnings and total == 1 and series == 1 and len(events) == 6
    assert [e['start_at'][:10] for e in events] == [
        '2026-12-07','2026-12-09','2026-12-21','2026-12-23','2027-01-04','2027-01-06']


def test_until_limit_and_all_day_recurrence():
    source = calendar(*item('UID:days', 'SUMMARY:Library sessions',
        'DTSTART;VALUE=DATE:20270201', 'DTEND;VALUE=DATE:20270202',
        'RRULE:FREQ=DAILY;UNTIL=20270203'))
    events, warnings, _, _ = parse_ics(source, 'Asia/Almaty')
    assert not warnings and len(events) == 3
    assert events[0]['start_at'] == '2027-01-31T19:00:00+00:00'
    assert events[-1]['start_at'] == '2027-02-02T19:00:00+00:00'


def test_unsupported_rrules_skipped_safely_no_partial_import(client):
    bad = [
        'RRULE:FREQ=MONTHLY;COUNT=3',
        'RRULE:FREQ=DAILY',
        'RRULE:FREQ=DAILY;COUNT=1000',
        'RRULE:FREQ=DAILY;UNTIL=20350101',
        'RRULE:FREQ=WEEKLY;COUNT=10;BYDAY=1MO',
        'RRULE:FREQ=DAILY;COUNT=4;BYMONTH=1',
        'RRULE:FREQ=WEEKLY;COUNT=5;COUNT=6',
    ]
    source = calendar(*(line for idx, rr in enumerate(bad) for line in item(
        f'UID:bad-{idx}', 'SUMMARY:Bad series', 'DTSTART:20261201T100000Z',
        'DTEND:20261201T110000Z', rr)))
    data = post(client, 'preview', source).json()
    assert data['total'] == len(bad) and data['valid'] == 0 and data['skipped'] == len(bad)
    assert post(client, 'import', source).json()['imported'] == 0
    assert client.get('/api/v1/calendar').json() == []


def test_import_cap_never_truncates_a_source_series_silently(client):
    source = calendar(*item('UID:too-many', 'SUMMARY:Too many dates',
        'DTSTART:20261201T100000Z', 'DTEND:20261201T110000Z',
        'RRULE:FREQ=DAILY;COUNT=367'))
    result = post(client, 'preview', source).json()
    assert result['skipped'] == 1 and result['valid'] == 0
    assert result['warnings'] and '366' in result['warnings'][0]


def test_weekly_schedule_conflict_with_existing_calendar(client):
    assert client.post('/api/v1/calendar', headers=H, json={
        'title':'Fixed event',
        'start_at':'2026-12-09T09:00:00+00:00',
        'end_at':'2026-12-09T10:00:00+00:00'}).status_code == 201
    source = calendar(*item('UID:three', 'SUMMARY:Practice',
        'DTSTART:20261207T090000Z', 'DTEND:20261207T100000Z',
        'RRULE:FREQ=DAILY;COUNT=3'))
    result = post(client, 'import', source).json()
    assert result['imported'] == 2 and result['conflicts'] == 1
    assert len(client.get('/api/v1/calendar').json()) == 3
