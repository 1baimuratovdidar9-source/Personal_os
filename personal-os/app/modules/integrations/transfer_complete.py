"""Encrypted, opt-in additive transfer v3 for most non-secret structured data.

No raw database, credentials, private vault notes or user settings are exported.
No existing row is changed or deleted. Finance is excluded unless explicitly requested.
Each package is fully authenticated and validated before any SQL mutation.
"""
from __future__ import annotations
import base64
import binascii
import json
import math
import os
from datetime import date, datetime, timezone
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.sql.sqltypes import Boolean, Integer, BigInteger, Float, String

from .transfer import _key
from .transfer_extended import SECTIONS as OLD_SECTIONS, FIELDS as OLD_FIELDS, ORDER as OLD_ORDER, PARENTS as OLD_PARENTS, validate_row as old_validate
from app.modules.calendar.models import CalendarEvent, PlanBlock
from app.modules.education.models import StudyTrack, StudyResult
from app.modules.knowledge.models import Folder, Page
from app.modules.flashcards.models import Deck, Card, CardReview
from app.modules.finance.models import Account, Transaction

router = APIRouter(prefix='/api/v1/integrations/transfer-complete', tags=['integrations'])
MAGIC = b'PERSONAL-OS-TRANSFER-v3\x00'
AAD = b'PERSONAL-OS-TRANSFER-v3-2026'
MAX_BYTES = 24 * 1024 * 1024
MAX_SECTION = 2500
EXTRA = {
    'calendar_events': CalendarEvent,
    'study_tracks': StudyTrack,
    'study_results': StudyResult,
    'knowledge_folders': Folder,
    'knowledge_pages': Page,
    'flashcard_decks': Deck,
    'flashcards': Card,
    'flashcard_reviews': CardReview,
    'finance_accounts': Account,
    'finance_transactions': Transaction,
}
MODELS = {**OLD_SECTIONS, **EXTRA}
FINANCE = frozenset(('finance_accounts', 'finance_transactions'))
ORDER = [*OLD_ORDER, 'calendar_events', 'study_tracks', 'study_results',
         'knowledge_folders', 'knowledge_pages', 'flashcard_decks', 'flashcards',
         'flashcard_reviews', 'finance_accounts', 'finance_transactions']
PARENTS = {**OLD_PARENTS,
           'study_results': ('track_id', 'study_tracks'),
           'knowledge_pages': ('folder_id', 'knowledge_folders'),
           'flashcard_decks': ('track_id', 'study_tracks'),
           'flashcards': ('deck_id', 'flashcard_decks'),
           'flashcard_reviews': ('card_id', 'flashcards'),
           'finance_transactions': ('account_id', 'finance_accounts')}
# Calendar events and study records have UUID identities; simple one-way additions
# cannot conflict with local unique keys, except habit entries which are handled.
FIELDS = {**OLD_FIELDS, **{
    section: tuple(col.name for col in model.__table__.columns)
    for section, model in EXTRA.items()
}}

class ExportOptions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=12, max_length=1024)
    include_finance: bool = False


def _uuid(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError('Некорректный UUID')


def _strict_row(section: str, row: object):
    if not isinstance(row, dict) or set(row) != set(FIELDS[section]):
        raise ValueError('Некорректные поля записи')
    if section in OLD_SECTIONS:
        return old_validate(section, row)
    _uuid(row['id'])
    model = MODELS[section]
    for col in model.__table__.columns:
        val = row[col.name]
        if val is None:
            if not col.nullable and not col.primary_key:
                raise ValueError('Отсутствует обязательное поле')
            continue
        if col.name.endswith('_id') or col.name == 'id':
            _uuid(val)
        if isinstance(col.type, Boolean):
            if type(val) is not bool: raise ValueError('Некорректный логический тип')
        elif isinstance(col.type, (Integer, BigInteger)):
            if type(val) is not int or abs(val) > 9_000_000_000_000_000:
                raise ValueError('Некорректное целое число')
        elif isinstance(col.type, Float):
            if type(val) not in (float, int) or not math.isfinite(val) or abs(val) > 1e12:
                raise ValueError('Некорректное число')
        elif isinstance(col.type, String):
            max_len = min(col.type.length or 100_000, 100_000)
            if not isinstance(val, str) or len(val) > max_len:
                raise ValueError('Слишком длинная или неверная строка')
        else:
            if not isinstance(val, str) or len(val) > 100_000:
                raise ValueError('Слишком большой текст')
        if col.name in ('taken_on','due_on','local_day','occurred_on') and val is not None:
            if date.fromisoformat(val).isoformat() != val:
                raise ValueError('Неправильная дата')
        if col.name in ('start_at','end_at') and val is not None:
            parsed = datetime.fromisoformat(val)
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError('Время без часового пояса')
    if section == 'calendar_events':
        if datetime.fromisoformat(row['end_at']) <= datetime.fromisoformat(row['start_at']):
            raise ValueError('Неправильный интервал события')
    if section == 'flashcards' and (row['interval_days'] < 0 or row['repetitions'] < 0 or row['lapses'] < 0):
        raise ValueError('Неверная история повторений')
    return row


def _collect(engine, include_finance=False):
    payload = {}
    with Session(engine) as db:
        for section in ORDER:
            if section in FINANCE and not include_finance:
                payload[section] = []
                continue
            model = MODELS[section]
            rows = list(db.scalars(select(model).order_by(model.id).limit(MAX_SECTION+1)))
            if len(rows) > MAX_SECTION:
                raise ValueError(f'Превышен лимит записей: {section}')
            payload[section] = [{key: (value.isoformat() if isinstance((value:=getattr(r,key)), (date,datetime)) else value)
                                  for key in FIELDS[section]} for r in rows]
    return payload


def pack(engine, password, include_finance=False):
    if not 12 <= len(password) <= 1024:
        raise ValueError('Пароль слишком короткий')
    raw = json.dumps({'format':3, 'created_at':datetime.now(timezone.utc).isoformat(),
                      'finance_included':include_finance, 'sections':_collect(engine,include_finance)},
                     ensure_ascii=False, separators=(',',':'),allow_nan=False).encode()
    if len(raw) > MAX_BYTES: raise ValueError('Слишком большой пакет')
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(password,salt)).encrypt(nonce,raw,AAD)


def unpack(blob: bytes, password: str):
    if not isinstance(blob,bytes) or not blob.startswith(MAGIC) or len(blob)>MAX_BYTES+128:
        raise ValueError('Неизвестный формат или слишком большой файл')
    if not 12<=len(password)<=1024 or len(blob)<len(MAGIC)+44:
        raise ValueError('Неверные параметры')
    p=len(MAGIC)
    try:
        data=AESGCM(_key(password,blob[p:p+16])).decrypt(blob[p+16:p+28],blob[p+28:],AAD)
        if len(data)>MAX_BYTES: raise ValueError('Слишком большой пакет')
        doc=json.loads(data)
        if not isinstance(doc,dict) or set(doc)!= {'format','created_at','finance_included','sections'}:
            raise ValueError('Неверная структура')
        if doc['format']!=3 or type(doc['finance_included']) is not bool:
            raise ValueError('Неверная версия')
        datetime.fromisoformat(doc['created_at'])
        sections=doc['sections']
        if not isinstance(sections,dict) or set(sections)!=set(ORDER):
            raise ValueError('Недопустимые разделы')
        if not doc['finance_included'] and any(sections[s] for s in FINANCE):
            raise ValueError('Несогласованные настройки финансов')
        result={}
        for section in ORDER:
            rows=sections[section]
            if not isinstance(rows,list) or len(rows)>MAX_SECTION:
                raise ValueError('Слишком много записей')
            result[section]=[_strict_row(section,row) for row in rows]
            ids=[r['id'] for r in result[section]]
            if len(ids)!=len(set(ids)):
                raise ValueError('Повторяющиеся UUID')
        # Parent folders can be nested, so ensure deterministic topological order.
        folders=result['knowledge_folders']
        seen=set()
        remaining=folders[:]
        ordered=[]
        while remaining:
            progress=False
            for entry in remaining[:]:
                if entry['parent_id'] is None or entry['parent_id'] not in {r['id'] for r in remaining}:
                    ordered.append(entry);seen.add(entry['id']);remaining.remove(entry);progress=True
            if not progress: raise ValueError('Циклические папки')
        result['knowledge_folders']=ordered
        return result
    except Exception as exc:
        raise ValueError('Повреждённый пакет или неправильный пароль') from exc


def apply_sections(db:Session, sections:dict, *, apply:bool=False):
    """Add-only merge; parent conflicts block dependent records.

    Changes are committed atomically. Preview uses no changes to persisted data.
    """
    blocked={key:set() for key in ORDER}
    incoming={section:{v['id'] for v in rows} for section,rows in sections.items()}
    outcome={}
    try:
        for section in ORDER:
            model=MODELS[section]
            rows=sections[section]
            ids=[r['id'] for r in rows]
            current={r.id:r for r in db.scalars(select(model).where(model.id.in_(ids)))} if ids else {}
            counter={'new':0,'duplicates':0,'conflicts':0,'missing_links':0}
            for row in rows:
                existing=current.get(row['id'])
                if existing is not None:
                    identical=all(getattr(existing,k)==row[k] for k in FIELDS[section])
                    counter['duplicates' if identical else 'conflicts']+=1
                    if not identical:blocked[section].add(row['id'])
                    continue
                parents=[]
                if section in PARENTS:
                    parents.append((row[PARENTS[section][0]],PARENTS[section][1]))
                if section=='knowledge_folders':
                    parents.append((row['parent_id'],'knowledge_folders'))
                if section=='tasks' and row.get('goal_id'):
                    parents.append((row['goal_id'],'goals'))
                if section=='work_items' and row.get('task_id'):
                    parents.append((row['task_id'],'tasks'))
                missing=False
                for key,parent_type in parents:
                    if key is None: continue
                    if key in blocked[parent_type] or (key not in incoming[parent_type] and db.get(MODELS[parent_type],key) is None):
                        missing=True;break
                if section=='calendar_events':
                    busy = any(db.scalar(select(m.id).where(m.start_at<row['end_at'], m.end_at>row['start_at']).limit(1))
                               for m in (CalendarEvent, PlanBlock))
                    if busy:
                        counter['conflicts']+=1
                        blocked[section].add(row['id'])
                        continue
                if section=='habit_entries':
                    from app.modules.habits.models import HabitEntry
                    if db.scalar(select(HabitEntry).where(HabitEntry.habit_id==row['habit_id'], HabitEntry.day==row['day'])):
                        counter['duplicates']+=1;continue
                if missing:
                    counter['missing_links']+=1;blocked[section].add(row['id']);continue
                counter['new']+=1
                if apply:
                    db.add(model(**row));db.flush()
            outcome[section]=counter
        if apply: db.commit()
        else: db.rollback()
    except Exception:
        db.rollback()
        raise
    return {'sections':outcome, 'added':sum(x['new'] for x in outcome.values()),
            'duplicates':sum(x['duplicates'] for x in outcome.values()),
            'conflicts':sum(x['conflicts'] for x in outcome.values()),
            'missing_links':sum(x['missing_links'] for x in outcome.values())}

async def _read(request):
    if request.headers.get('content-type','').split(';')[0]!='application/octet-stream':
        raise HTTPException(415,'Нужен зашифрованный пакет')
    blob=bytearray()
    async for chunk in request.stream():
        blob.extend(chunk)
        if len(blob)>MAX_BYTES+128:raise HTTPException(413,'Файл слишком большой')
    try:
        secret=base64.b64decode(request.headers.get('x-transfer-password',''),validate=True).decode('utf8')
    except (ValueError,UnicodeError,binascii.Error) as exc:
        raise HTTPException(422,'Некорректный пароль') from exc
    try: return unpack(bytes(blob),secret)
    except ValueError as exc:
        raise HTTPException(422,'Пакет повреждён, пароль неверен или данные несовместимы') from exc

@router.post('/export')
def export(body:ExportOptions,request:Request):
    try: payload=pack(request.app.state.engine,body.password,body.include_finance)
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc
    return Response(payload,media_type='application/octet-stream',headers={
        'Content-Disposition':'attachment; filename="personal-os-complete.potransfer"'})

@router.post('/preview')
@router.post('/import')
async def imported(request:Request):
    sections=await _read(request)
    try:
        with Session(request.app.state.engine) as db:
            return apply_sections(db,sections,apply=request.url.path.endswith('/import'))
    except Exception as exc:
        raise HTTPException(422,'Невозможно безопасно применить пакет') from exc
