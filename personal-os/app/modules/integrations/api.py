"""Useful local exports; remote connectors require separate authorization/setup."""
import csv,io,os
from datetime import datetime,timezone
from fastapi import APIRouter,Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.calendar.models import CalendarEvent
from app.modules.finance.models import Transaction,Account
from app.modules.knowledge.models import Page
from .git_local import configured_repositories,snapshots
router=APIRouter(prefix='/api/v1/integrations',tags=['integrations'])
@router.get('')
def catalog():
    return [
        {'id':'ics','name':'Календарь ICS','ready':True,'description':'Экспорт и ручной импорт .ics, включая ограниченные DAILY/WEEKLY RRULE'},
        {'id':'finance_csv','name':'Финансы CSV','ready':True,'description':'Локальный экспорт операций'},
        {'id':'markdown_zip','name':'Заметки Markdown','ready':True,'description':'Экспорт базы знаний'},
        {'id':'x11','name':'Arch Linux / X11','ready':True,'description':'Мониторинг по отдельной команде с разрешения'},
        {'id':'git','name':'Локальный Git','ready':bool(configured_repositories()[0]),'description':'Только чтение указанных репозиториев, без подключения GitHub'},
        {'id':'tasks_csv','name':'Задачи CSV','ready':True,'description':'Экспорт и проверяемый импорт задач, защита от дубликатов'},
        {'id':'folder_sync','name':'Синхронизация через общую папку','ready':True,'description':'Шифрованный обмен при отдельном разрешении; изменения не перезаписываются автоматически'},
        {'id':'offline_transfer','name':'Перенос между устройствами','ready':True,'description':'Шифрованный ручной перенос задач, целей и обычных заметок. Только добавление, без перезаписи'},
        {'id':'oauth_readonly','name':'Google Calendar / Drive / GitHub','ready':bool(os.environ.get('PERSONAL_OS_GOOGLE_CLIENT_ID') or os.environ.get('PERSONAL_OS_GITHUB_CLIENT_ID')),'description':'OAuth только для чтения, токены лишь в RAM, настройка необходима'},
        {'id':'extended_transfer','name':'Расширенный перенос','ready':True,'description':'Зашифрованные проекты, привычки, задачи, цели, обычные заметки; добавление без перезаписи'},
        {'id':'telegram','name':'Telegram','ready':bool(os.environ.get('PERSONAL_OS_TELEGRAM_BOT_TOKEN') and os.environ.get('PERSONAL_OS_TELEGRAM_CHAT_ID')),'description':'Ручная отправка теста и сводки без личных текстов; бот и chat ID настраиваются отдельно'},
        {'id':'google','name':'Google Calendar / Drive','ready':bool(os.environ.get('PERSONAL_OS_GOOGLE_CLIENT_ID')),'description':'Отдельные OAuth-разрешения: чтение, подтверждаемая публикация событий и зашифрованные копии в Drive'}]
def escape_ics(t):return str(t).replace('\\','\\\\').replace('\n','\\n').replace(',','\\,').replace(';','\\;')
@router.get('/calendar.ics')
def calendar_export(request:Request):
    parts=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Personal OS//Local//RU','CALSCALE:GREGORIAN']
    with Session(request.app.state.engine) as db:
        for e in db.scalars(select(CalendarEvent).order_by(CalendarEvent.start_at)):
            def utc(s):return datetime.fromisoformat(s).astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            parts+=['BEGIN:VEVENT','UID:'+e.id+'@personal-os','DTSTAMP:'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'), 'DTSTART:'+utc(e.start_at),'DTEND:'+utc(e.end_at),'SUMMARY:'+escape_ics(e.title),'DESCRIPTION:'+escape_ics(e.description),'END:VEVENT']
    parts.append('END:VCALENDAR')
    return Response('\r\n'.join(parts)+'\r\n',media_type='text/calendar',headers={'Content-Disposition':'attachment; filename="personal-os.ics"'})
def csv_escape(s):
    s=str(s)
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s
@router.get('/finance.csv')
def finance_export(request:Request):
    buff=io.StringIO();writer=csv.writer(buff);writer.writerow(['date','account','currency','type','amount','category','description'])
    with Session(request.app.state.engine) as db:
        accounts={a.id:a for a in db.scalars(select(Account))}
        for t in db.scalars(select(Transaction).order_by(Transaction.occurred_on)):
            a=accounts.get(t.account_id)
            if a:writer.writerow([t.occurred_on,csv_escape(a.title),a.currency,'income' if t.amount_minor>0 else 'expense',f'{abs(t.amount_minor)/100:.2f}',csv_escape(t.category),csv_escape(t.description)])
    return Response('\ufeff'+buff.getvalue(),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="personal-os-finance.csv"'})
@router.get('/knowledge.zip')
def knowledge_export(request:Request):
    import zipfile,unicodedata,re
    from fastapi.responses import StreamingResponse
    buff=io.BytesIO()
    with zipfile.ZipFile(buff,'w',zipfile.ZIP_DEFLATED) as z:
        with Session(request.app.state.engine) as db:
            for p in db.scalars(select(Page).order_by(Page.created_at)):
                filename=re.sub(r'[^\w -]','_',p.title,flags=re.UNICODE).strip()[:60] or 'note'
                z.writestr(f'{filename}-{p.id[:8]}.md',f'# {p.title}\n\n{p.body}')
    return Response(buff.getvalue(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="personal-os-knowledge.zip"'})

@router.get('/git')
def git_readonly():
    return snapshots()
