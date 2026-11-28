from datetime import datetime
from zoneinfo import ZoneInfo
from app.modules.workspace.reminders import build_message,notify
from fastapi.testclient import TestClient
from app.main import app

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

def test_desktop_notifications_off_until_explicit_send(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'os.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        c.post('/api/v1/tasks',headers=H,json={'title':'Not private in notification','due_date':'2026-12-08'})
        # Use deterministic day only for composition; the CLI always uses the user's current day.
        from app.modules.workspace.api import briefing_for_day
        from datetime import date
        brief=briefing_for_day(c.app.state.engine,date(2026,12,8))
        text=build_message(brief)
        assert 'Дедлайнов сегодня: 1' in text
        assert 'Not private' not in text
        assert not (tmp_path/'reminders-state.json').exists()

def test_desktop_reminder_silent_if_nothing_due(tmp_path,monkeypatch):
    monkeypatch.setenv('PERSONAL_OS_DB',str(tmp_path/'os.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:8000') as c:
        r=notify(c.app.state.engine,send=False)
        assert r['status']=='empty'
