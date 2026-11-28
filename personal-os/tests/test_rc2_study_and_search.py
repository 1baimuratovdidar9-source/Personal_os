"""Personal OS RC2: study portability, search, privacy and non-destructive updates."""
import csv
import io
from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from app.main import app

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'data.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as client:
        yield client


def deck(c, title='English'):
    r=c.post('/api/v1/flashcards/decks',headers=H,json={'title':title})
    assert r.status_code==201,r.text
    return r.json()['id']


def send(c,did,content,action='import/preview'):
    return c.post(f'/api/v1/flashcards/decks/{did}/{action}',headers=H,json={'content':content})


def test_csv_preview_is_read_only_import_is_idempotent(c):
    did=deck(c)
    csv_data='front,back,note\r\nHello,Привет,IELTS\r\nNetwork,Сеть,Computers\r\n'
    preview=send(c,did,csv_data)
    assert preview.status_code==200,preview.text
    assert preview.json()['importable']==2
    assert c.get(f'/api/v1/flashcards/decks/{did}/cards').json()==[]
    assert send(c,did,csv_data,'import').json()['imported']==2
    again=send(c,did,csv_data,'import')
    assert again.json()['imported']==0 and again.json()['duplicates']==2
    assert len(c.get(f'/api/v1/flashcards/decks/{did}/cards').json())==2


def test_tsv_anonymous_duplicate_and_same_deck_only(c):
    did=deck(c); other=deck(c,'Other')
    content='Space\tКосмос\n SPACE  \tкосмос\tSame\nMind\tРазум\tPsychology\n'
    preview=send(c,did,content).json()
    assert preview['importable']==2 and preview['duplicates']==1
    assert send(c,did,content,'import').json()['imported']==2
    assert send(c,other,content,'import').json()['imported']==2
    assert send(c,did,'#separator:tab\n#html:false\nTree\tДерево\n','import').json()['imported']==1


def test_bad_imports_are_atomic(c):
    did=deck(c)
    bad=[
        'front,back,note\nGood,Answer,Note\nBad,,Note\n',
        'front,back,note\nGood,Answer,Note\nBad,Answer,Note,extra\n',
        'not_a_header,not_a_header_2\nHello,World\n',
        'front,back,note\n"unclosed,answer,note',
    ]
    for body in bad:
        assert send(c,did,body,'import').status_code==422
    assert c.get(f'/api/v1/flashcards/decks/{did}/cards').json()==[]
    over='front,back,note\n'+'A,B,\n'*1001
    assert send(c,did,over).status_code==413
    assert send(c,did,'x'*(512*1024+1)).status_code==422


def test_export_quoted_spreadsheet_values_and_lf(c):
    did=deck(c)
    entries=[{'front':'=1+1','back':'@formula','note':'a\nb'},
             {'front':'Plain','back':'With, comma','note':'quote "hello"'}]
    for entry in entries:
        assert c.post(f'/api/v1/flashcards/decks/{did}/cards',headers=H,json=entry).status_code==201
    r=c.get(f'/api/v1/flashcards/decks/{did}/export.csv')
    assert r.status_code==200
    assert 'attachment' in r.headers['content-disposition']
    rows=list(csv.DictReader(io.StringIO(r.content.decode('utf-8-sig'))))
    assert rows[0]['front']=="'=1+1" and rows[0]['back']=="'@formula"
    assert rows[0]['note']=='a\nb'
    assert rows[1]['back']=='With, comma' and rows[1]['note']=='quote "hello"'
    assert c.get('/api/v1/flashcards/decks/no-id/export.csv').status_code==404


def test_forecast_overdue_today_and_future(c):
    did=deck(c)
    first=c.post(f'/api/v1/flashcards/decks/{did}/cards',headers=H,json={'front':'Q','back':'A'}).json()
    f=c.get('/api/v1/flashcards/forecast?days=3').json()
    assert f['days'][0]['due']>=1
    assert f['overdue']==0
    assert len(f['days'])==3
    r=c.post(f'/api/v1/flashcards/cards/{first["id"]}/review',headers=H,json={'rating':'easy'})
    assert r.status_code==200
    f=c.get('/api/v1/flashcards/forecast?days=5').json()
    assert f['days'][0]['due']==0 and f['days'][4]['due']==1
    assert c.get('/api/v1/flashcards/forecast?days=31').status_code==422
    assert c.get('/api/v1/flashcards/forecast?days=0').status_code==422


def test_global_search_includes_calendar_deck_card_and_study_track(c):
    did=deck(c,'Algebra Topics')
    card=c.post(f'/api/v1/flashcards/decks/{did}/cards',headers=H,json={'front':'Trigonometry','back':'Sine and cosine'}).json()
    ev=c.post('/api/v1/calendar',headers=H,json={'title':'Algebra class','start_at':'2026-12-01T15:00:00+05:00','end_at':'2026-12-01T16:00:00+05:00'}).json()
    tr=c.post('/api/v1/education/tracks',headers=H,json={'title':'Advanced Algebra','kind':'custom'}).json()
    results=c.get('/api/v1/search?q=Algebra').json()['results']
    assert {'calendar','flashcards','education'}.issubset({i['section'] for i in results})
    assert any(i['id']==did and i['deck_id']==did for i in results)
    assert any(i['id']==ev['id'] and i['start_at']==ev['start_at'] for i in results)
    assert any(i['id']==tr['id'] for i in results)
    cards=c.get('/api/v1/search?q=Trigonometry').json()['results']
    assert any(x['id']==card['id'] and x['deck_id']==did for x in cards)
    cards_by_back=c.get('/api/v1/search?q=cosine').json()['results']
    assert any(x['id']==card['id'] for x in cards_by_back)


def test_sensitive_excluded_auth_and_csrf(c):
    did=deck(c)
    c.post('/api/v1/finance/accounts',headers=H,json={'name':'SensitiveSavings','currency':'KZT'})
    matches=c.get('/api/v1/search?q=SensitiveSavings').json()['results']
    assert matches==[]
    assert c.post(f'/api/v1/flashcards/decks/{did}/import',json={'content':'front,back\nA,B\n'}).status_code==403
    assert c.post(f'/api/v1/flashcards/decks/{did}/import',headers={'origin':'http://evil.com','x-personal-os':'local-ui'},json={'content':'front,back\nA,B\n'}).status_code==403


def test_deck_listing_uses_bounded_query_count(c):
    """Many decks should not trigger two COUNT queries per deck."""
    from sqlalchemy import event
    for i in range(15):
        deck(c, f'Deck {i}')
    statements=[]
    def track(_connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith('select'):
            statements.append(statement)
    event.listen(c.app.state.engine, 'before_cursor_execute', track)
    try:
        r=c.get('/api/v1/flashcards/decks')
        assert r.status_code==200 and len(r.json())==15
    finally:
        event.remove(c.app.state.engine, 'before_cursor_execute', track)
    assert len(statements)<=4, f'Too many SELECT queries: {len(statements)}'
