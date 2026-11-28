"""Encrypted extended portability for projects and habits alongside tasks/goals/notes.

Version 1 packages continue to be accepted by the old API; v2 uses its own
URL and versioned authenticated header. Nothing overwrites or deletes records.
All changes in one SQLite transaction, no remote network or background jobs.
"""
from __future__ import annotations
import base64
import binascii
import json
import os
from datetime import date, datetime, timezone
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .transfer import FIELDS as V1_FIELDS, MODELS as V1_MODELS, _validate as v1_validate, _key
from app.modules.projects.models import Project, WorkItem, Milestone
from app.modules.projects.api import ProjectIn, WorkIn, MilestoneIn
from app.modules.habits.models import Habit, HabitEntry
from app.modules.habits.api import HabitIn

router=APIRouter(prefix='/api/v1/integrations/transfer-extended', tags=['integrations'])
MAGIC=b'PERSONAL-OS-TRANSFER-v2\x00'
AAD=b'PERSONAL-OS-TRANSFER-v2-2026'
LIMIT=2500
MAX_BYTES=20*1024*1024
SECTIONS={**V1_MODELS,'projects':Project,'work_items':WorkItem,'milestones':Milestone,
          'habits':Habit,'habit_entries':HabitEntry}
FIELDS={**V1_FIELDS,
    'projects':('id','title','description','status','mode','deadline','created_at'),
    'work_items':('id','project_id','title','stage','due_on','task_id','created_at'),
    'milestones':('id','project_id','title','due_on','completed'),
    'habits':('id','title','frequency','weekly_target','source','min_minutes','created_at'),
    'habit_entries':('id','habit_id','day')}
ORDER=list(SECTIONS)
PARENTS={'work_items':('project_id','projects'),'milestones':('project_id','projects'),
         'habit_entries':('habit_id','habits')}

class PasswordInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    password:str=Field(min_length=12,max_length=1024)


def valid_uuid(value):
    if not isinstance(value,str) or len(value)!=36 or str(UUID(value))!=value:
        raise ValueError('Недопустимый UUID')
    return value


def strict_day(value):
    if value is None:return None
    if not isinstance(value,str) or len(value)!=10 or date.fromisoformat(value).isoformat()!=value:
        raise ValueError('Неправильная дата')
    return value


def validate_row(section, row):
    if not isinstance(row,dict) or set(row)!=set(FIELDS[section]):
        raise ValueError('Поля не совпадают со схемой')
    copy=dict(row)
    valid_uuid(copy['id'])
    if section in V1_MODELS:return v1_validate(section,copy)
    if section=='projects':
        parsed=ProjectIn.model_validate({k:copy[k] for k in ProjectIn.model_fields})
        strict_day(copy['deadline'])
        if not isinstance(copy['created_at'],str) or len(copy['created_at'])>64:raise ValueError('Некорректная дата создания')
    elif section=='work_items':
        valid_uuid(copy['project_id'])
        if copy['task_id'] is not None:valid_uuid(copy['task_id'])
        parsed=WorkIn.model_validate({k:copy[k] for k in WorkIn.model_fields})
        strict_day(copy['due_on'])
        if not isinstance(copy['created_at'],str) or len(copy['created_at'])>64:raise ValueError('Некорректная дата создания')
    elif section=='milestones':
        valid_uuid(copy['project_id'])
        MilestoneIn.model_validate({k:copy[k] for k in MilestoneIn.model_fields})
        strict_day(copy['due_on'])
        if type(copy['completed']) is not bool:raise ValueError('Некорректный статус')
    elif section=='habits':
        HabitIn.model_validate({k:copy[k] for k in HabitIn.model_fields})
        if not isinstance(copy['created_at'],str) or len(copy['created_at'])>64:raise ValueError('Некорректная дата создания')
    else:
        valid_uuid(copy['habit_id'])
        strict_day(copy['day'])
    return copy


def collect_sections(engine):
    data={}
    with Session(engine) as db:
        for section,model in SECTIONS.items():
            rows=list(db.scalars(select(model).order_by(model.id).limit(LIMIT+1)))
            if len(rows)>LIMIT:raise ValueError(f'Слишком много записей: {section}')
            data[section]=[{f:(v.isoformat() if isinstance((v:=getattr(r,f)),date) else v) for f in FIELDS[section]}
                           for r in rows]
    return data


def make_package(engine,password,sections=None):
    if not 12<=len(password)<=1024:raise ValueError('Пароль: минимум 12 символов')
    data=sections if sections is not None else collect_sections(engine)
    raw=json.dumps({'format':2,'created_at':datetime.now(timezone.utc).isoformat(),
                    'sections':data},ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
    if len(raw)>MAX_BYTES:raise ValueError('Слишком большой пакет')
    salt,nonce=os.urandom(16),os.urandom(12)
    return MAGIC+salt+nonce+AESGCM(_key(password,salt)).encrypt(nonce,raw,AAD)


def parse_package(binary,password):
    if not isinstance(binary,bytes) or len(binary)>MAX_BYTES+128 or not binary.startswith(MAGIC):
        raise ValueError('Формат файла не поддерживается')
    if len(binary)<len(MAGIC)+44 or not 12<=len(password)<=1024:
        raise ValueError('Неправильный пакет')
    p=len(MAGIC)
    try:
        raw=AESGCM(_key(password,binary[p:p+16])).decrypt(binary[p+16:p+28],binary[p+28:],AAD)
        if len(raw)>MAX_BYTES:raise ValueError('Слишком большой пакет')
        doc=json.loads(raw)
        if not isinstance(doc,dict) or set(doc)!={'format','created_at','sections'} or doc['format']!=2:
            raise ValueError('Некорректный формат')
        datetime.fromisoformat(doc['created_at'])
        sections=doc['sections']
        if not isinstance(sections,dict) or set(sections)!=set(SECTIONS):
            raise ValueError('Некорректные разделы')
        validated={}
        for section in ORDER:
            rows=sections[section]
            if not isinstance(rows,list) or len(rows)>LIMIT:raise ValueError('Чрезмерное число записей')
            validated[section]=[validate_row(section,x) for x in rows]
            ids=[v['id'] for v in validated[section]]
            if len(ids)!=len(set(ids)):raise ValueError('Повторяются UUID')
        return validated
    except (Exception,) as exc:
        raise ValueError('Не удалось открыть пакет: неверный пароль или ошибка данных') from exc


def merge(db:Session, sections:dict, *, apply=False):
    """Preview or add-only atomic import. Parent FK conflicts cause children to skip."""
    result={};blocked={section:set() for section in ORDER}
    known={section:{r['id'] for r in sections[section]} for section in ORDER}
    # Requires transaction, no commit until every row has been validated and added.
    for section in ORDER:
        model=SECTIONS[section]
        ids=[row['id'] for row in sections[section]]
        olds={r.id:r for r in db.scalars(select(model).where(model.id.in_(ids)))} if ids else {}
        counts={'new':0,'duplicates':0,'conflicts':0,'missing_links':0}
        seen_habit_days=set()
        for row in sections[section]:
            if section=='habit_entries':
                pair=(row['habit_id'],row['day'])
                if pair in seen_habit_days or db.scalar(select(HabitEntry).where(HabitEntry.habit_id==pair[0],HabitEntry.day==pair[1])) is not None:
                    counts['duplicates']+=1
                    continue
                seen_habit_days.add(pair)
            old=olds.get(row['id'])
            if old:
                fields=FIELDS[section]
                equal=all((getattr(old,k).isoformat() if isinstance(getattr(old,k),date) else getattr(old,k))==row[k] for k in fields)
                counts['duplicates' if equal else 'conflicts']+=1
                if not equal:blocked[section].add(row['id'])
                continue
            parent=PARENTS.get(section)
            missing=False
            if parent:
                fk, sec=parent
                if row[fk] in blocked[sec] or (row[fk] not in known[sec] and db.get(SECTIONS[sec],row[fk]) is None):
                    missing=True
            if section=='tasks' and row.get('goal_id'):
                goal=row['goal_id']
                if goal in blocked['goals'] or (goal not in known['goals'] and db.get(SECTIONS['goals'],goal) is None):missing=True
            if section=='work_items' and row.get('task_id'):
                task=row['task_id']
                if task in blocked['tasks'] or (task not in known['tasks'] and db.get(SECTIONS['tasks'],task) is None):missing=True
            if missing:
                counts['missing_links']+=1;blocked[section].add(row['id']);continue
            counts['new']+=1
            if apply:
                db.add(model(**row));db.flush()
        result[section]=counts
    if apply:db.commit()
    return {'sections':result,'added':sum(s['new'] for s in result.values()),
        'duplicates':sum(s['duplicates'] for s in result.values()),
        'conflicts':sum(s['conflicts'] for s in result.values()),
        'missing_links':sum(s['missing_links'] for s in result.values())}


async def read_file(request):
    if request.headers.get('content-type','').split(';')[0] != 'application/octet-stream':
        raise HTTPException(415,'Требуется зашифрованный файл')
    buf=bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf)>MAX_BYTES+128:raise HTTPException(413,'Файл слишком большой')
    return bytes(buf)


def read_secret(request):
    raw=request.headers.get('x-transfer-password','')
    if len(raw)>3000:raise HTTPException(422,'Некорректный пароль')
    try:return base64.b64decode(raw,validate=True).decode('utf8')
    except (ValueError, UnicodeDecodeError,binascii.Error) as exc:
        raise HTTPException(422,'Некорректный пароль') from exc


@router.post('/export')
def export(body:PasswordInput,request:Request):
    try:blob=make_package(request.app.state.engine,body.password)
    except (ValueError,TypeError) as exc:raise HTTPException(422,str(exc)) from exc
    return Response(blob,media_type='application/octet-stream',headers={
        'Content-Disposition':'attachment; filename="personal-os-extended.postransfer"'})


@router.post('/preview')
@router.post('/import')
async def run(request:Request):
    blob=await read_file(request)
    try:
        data=parse_package(blob,read_secret(request))
        with Session(request.app.state.engine) as db:
            return merge(db,data,apply=request.url.path.endswith('/import'))
    except (ValueError,ValidationError,OverflowError,TypeError) as exc:
        raise HTTPException(422,'Пакет повреждён, пароль неверен или данные несовместимы') from exc
