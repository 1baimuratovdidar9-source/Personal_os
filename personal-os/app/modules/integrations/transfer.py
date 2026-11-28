"""Opt-in encrypted, offline, *add-only* transfer of tasks/goals/ordinary notes.

This is not bidirectional background synchronization. It deliberately does not
copy finance, vault, credentials, related timelines, or delete/overwrite records.
"""
from __future__ import annotations

import json
import os
import hashlib
import base64
import binascii
from datetime import date, datetime, timezone
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.tasks.models import Task
from app.modules.tasks.api import NewTask
from app.modules.goals.models import Goal
from app.modules.goals.api import GoalIn
from app.modules.notes.models import Note
from app.modules.notes.api import NoteIn

router = APIRouter(prefix='/api/v1/integrations/transfer', tags=['integrations'])
HEADER = b'PERSONAL-OS-TRANSFER-v1\x00'
AAD = b'PERSONAL-OS-TRANSFER-2026-v1'
MAX_ROWS = 2500
MAX_PLAIN = 16 * 1024 * 1024
MAX_ENCRYPTED = MAX_PLAIN + 128
FIELDS = {
    'goals': ('id','title','description','status','target_date','progress_mode','current_value','target_value','unit','created_at','updated_at','archived_at'),
    'tasks': ('id','title','description','status','priority','estimated_minutes','manual_priority','weakness_score','dependency_score','due_date','goal_id','created_at','updated_at','completed_at','archived_at'),
    'notes': ('id','title','body','created_at','updated_at'),
}
MODELS = {'goals': Goal,'tasks': Task,'notes': Note}

class ExportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=12, max_length=1024)


def _check_password(p: str):
    if not isinstance(p, str) or not 12 <= len(p) <= 1024 or not p.strip():
        raise ValueError('Пароль должен содержать от 12 до 1024 символов')


def _key(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode('utf-8'))


def _payload(engine) -> bytes:
    sections = {}
    with Session(engine) as db:
        for section, model in MODELS.items():
            rows = list(db.scalars(select(model).order_by(model.id).limit(MAX_ROWS + 1)))
            if len(rows) > MAX_ROWS:
                raise ValueError(f'Слишком много записей раздела {section}; предел {MAX_ROWS}')
            sections[section] = [
                {f: v.isoformat() if isinstance((v:=getattr(row, f)), date) else v for f in FIELDS[section]}
                for row in rows
            ]
    raw = json.dumps({'format': 1, 'created_at':datetime.now(timezone.utc).isoformat(), 'sections': sections},
                     ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_PLAIN:
        raise ValueError('Слишком большой пакет: максимум 16 МиБ распакованных данных')
    return raw


def encrypt_payload(raw: bytes, password: str) -> bytes:
    _check_password(password)
    if len(raw) > MAX_PLAIN: raise ValueError('Слишком большой пакет')
    salt, nonce = os.urandom(16), os.urandom(12)
    return HEADER + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, raw, AAD)


def encrypt_package(engine, password: str) -> bytes:
    return encrypt_payload(_payload(engine), password)


def _uuid(s):
    if not isinstance(s, str) or len(s) != 36 or str(UUID(s)) != s:
        raise ValueError('Недопустимый идентификатор')
    return s


def _stamp(s):
    if s is None:
        return None
    if not isinstance(s, str) or len(s) > 64:
        raise ValueError('Некорректная дата изменения')
    v = datetime.fromisoformat(s)
    if v.tzinfo is None:
        raise ValueError('Временная метка без часового пояса')
    return s


def _validate(section, item):
    if not isinstance(item, dict) or set(item) != set(FIELDS[section]):
        raise ValueError('Некорректные поля пакета')
    row = dict(item)
    _uuid(row['id'])
    _stamp(row['created_at']); _stamp(row['updated_at'])
    if section == 'goals':
        _stamp(row['archived_at'])
        if row['status'] not in ('active','archived'):
            raise ValueError('Недопустимый статус цели')
        parsed = GoalIn.model_validate({k:row[k] for k in GoalIn.model_fields})
        row.update(parsed.model_dump())
    elif section == 'tasks':
        _stamp(row['completed_at']); _stamp(row['archived_at'])
        if row['status'] not in ('pending','in_progress','completed','archived'):
            raise ValueError('Недопустимый статус задачи')
        if row['goal_id'] is not None: _uuid(row['goal_id'])
        parsed = NewTask.model_validate({k:row[k] for k in NewTask.model_fields})
        row.update(parsed.model_dump())
    else:
        parsed = NoteIn.model_validate({k:row[k] for k in NoteIn.model_fields})
        row.update(parsed.model_dump())
    return row


def decrypt_package(blob: bytes, password: str) -> dict:
    _check_password(password)
    if (not isinstance(blob, bytes) or len(blob) > MAX_ENCRYPTED
        or not blob.startswith(HEADER) or len(blob) < len(HEADER) + 16 + 12 + 16):
        raise ValueError('Неподдерживаемый или слишком большой файл')
    offset = len(HEADER)
    salt, nonce = blob[offset:offset+16], blob[offset+16:offset+28]
    try:
        raw = AESGCM(_key(password, salt)).decrypt(nonce, blob[offset+28:], AAD)
        if len(raw) > MAX_PLAIN:
            raise ValueError('Слишком большой пакет')
        data = json.loads(raw)
        if not isinstance(data,dict) or set(data) != {'format','created_at','sections'} or data['format'] != 1:
            raise ValueError('Неверный формат переноса')
        _stamp(data['created_at'])
        sections = data['sections']
        if not isinstance(sections,dict) or set(sections) != set(MODELS):
            raise ValueError('Некорректные разделы')
        validated = {}
        for name in MODELS:
            rows = sections[name]
            if not isinstance(rows,list) or len(rows)>MAX_ROWS:
                raise ValueError('Превышено число записей')
            validated[name] = [_validate(name, item) for item in rows]
            ids = [r['id'] for r in validated[name]]
            if len(ids) != len(set(ids)):
                raise ValueError('Повторяющиеся идентификаторы внутри пакета')
        return validated
    except Exception as exc:
        raise ValueError('Не удалось открыть пакет: неверный пароль, повреждение или ошибка формата') from exc


def _normal(v):
    return v.isoformat() if isinstance(v, date) else v


def _snapshot(section: str, row) -> dict:
    return {k: _normal(getattr(row, k)) for k in FIELDS[section]}


def _fingerprint(snapshot: dict) -> str:
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True,
                     separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _conflict_descriptor(section: str, local: dict, incoming: dict) -> dict:
    fields = [k for k in FIELDS[section] if local[k] != _normal(incoming[k])]
    name = 'body' if section == 'notes' else 'description'
    return {
        'section': section, 'id': local['id'],
        'local_title': str(local['title'])[:200],
        'incoming_title': str(incoming['title'])[:200],
        'local_excerpt': str(local.get(name) or '')[:240],
        'incoming_excerpt': str(incoming.get(name) or '')[:240],
        'changed_fields': fields,
        'expected_local_hash': _fingerprint(local),
    }


def evaluate(db: Session, sections: dict, *, apply: bool = False) -> dict:
    result = {}
    conflict_items = []
    # Goals first, then tasks, so valid foreign keys can be resolved.
    invalid_goals=set()
    source_goal_ids={row['id'] for row in sections['goals']}
    for section in ('goals','tasks','notes'):
        model = MODELS[section]
        incoming = sections[section]
        existing = {row.id:row for row in db.scalars(select(model).where(model.id.in_([r['id'] for r in incoming])))} if incoming else {}
        metrics = {'new':0,'duplicates':0,'conflicts':0,'missing_links':0}
        for raw in incoming:
            prev = existing.get(raw['id'])
            if prev:
                local = _snapshot(section, prev)
                equal = all(local[key] == _normal(raw[key]) for key in FIELDS[section])
                metrics['duplicates' if equal else 'conflicts'] += 1
                if not equal and len(conflict_items) < 100 and not apply:
                    conflict_items.append(_conflict_descriptor(section, local, raw))
                if section == 'goals' and not equal:invalid_goals.add(raw['id'])
                continue
            if section=='tasks' and raw['goal_id']:
                # Never silently attach a transferred task to a locally conflicting goal.
                if (raw['goal_id'] in invalid_goals or
                    (db.get(Goal,raw['goal_id']) is None and raw['goal_id'] not in source_goal_ids)):
                    metrics['missing_links']+=1
                    continue
            metrics['new']+=1
            if apply:
                db.add(model(**raw))
                db.flush()
        result[section] = metrics
    if apply:
        db.commit()
    return {'sections':result,'conflict_items':conflict_items,'added':sum(v['new'] for v in result.values()),
            'conflicts':sum(v['conflicts'] for v in result.values()),
            'duplicates':sum(v['duplicates'] for v in result.values()),
            'missing_links':sum(v['missing_links'] for v in result.values())}


async def _read_limited(request: Request) -> bytes:
    if request.headers.get('content-type','').split(';')[0].strip() != 'application/octet-stream':
        raise HTTPException(415, 'Нужен зашифрованный файл')
    result=bytearray()
    async for part in request.stream():
        result.extend(part)
        if len(result)>MAX_ENCRYPTED:
            raise HTTPException(413, 'Файл превышает допустимый размер')
    return bytes(result)


def _secret_from_header(request: Request) -> str:
    import base64, binascii
    value = request.headers.get('x-transfer-password','')
    if not value or len(value)>3000:
        raise HTTPException(422, 'Укажите пароль для пакета')
    try:
        return base64.b64decode(value,validate=True).decode('utf-8')
    except (ValueError, UnicodeDecodeError, binascii.Error) as exc:
        raise HTTPException(422, 'Некорректный пароль') from exc


@router.post('/export')
def export(body: ExportRequest, request: Request):
    try:
        data = encrypt_package(request.app.state.engine,body.password)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    return Response(data,media_type='application/octet-stream',headers={
        'Content-Disposition':'attachment; filename="personal-os-transfer.postransfer"',
        'X-Content-Type-Options':'nosniff'})


@router.post('/preview')
@router.post('/import')
async def import_or_preview(request: Request):
    action = request.url.path.rsplit('/',1)[-1]
    blob = await _read_limited(request)
    try:
        sections = decrypt_package(blob,_secret_from_header(request))
        with Session(request.app.state.engine) as db:
            return evaluate(db, sections, apply=action=='import')
    except (ValueError,TypeError,OverflowError) as exc:
        raise HTTPException(422, 'Неверный пароль или некорректный пакет переноса') from exc


class ResolutionItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    section: str
    id: str
    choice: str
    expected_local_hash: str


def resolve_conflicts(db: Session, sections: dict, selections: list[ResolutionItem]) -> dict:
    """Resolve only selected conflicts, with optimistic concurrency protection.

    Selecting 'local' is a no-op. Selecting 'incoming' overwrites fields for
    that record only. No implicit creation/deletion, no change of IDs.
    """
    if not selections or len(selections) > 100:
        raise ValueError('Выберите от 1 до 100 конфликтов')
    source = {name:{row['id']:row for row in sections[name]} for name in MODELS}
    keys = set()
    for item in selections:
        if item.section not in MODELS or item.choice not in ('local', 'incoming'):
            raise ValueError('Недопустимое действие')
        _uuid(item.id)
        if len(item.expected_local_hash) != 64 or any(c not in '0123456789abcdef' for c in item.expected_local_hash):
            raise ValueError('Некорректная контрольная сумма')
        key = (item.section,item.id)
        if key in keys or item.id not in source[item.section]:
            raise ValueError('Дублирующийся или отсутствующий конфликт')
        keys.add(key)
    # SQLite write lock before compare & update eliminates preview-to-commit race.
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    changes = []
    ordered = sorted(selections, key=lambda x: ('goals','tasks','notes').index(x.section))
    decisions = {(s.section,s.id):s.choice for s in selections}
    for item in ordered:
        model = MODELS[item.section]
        old = db.get(model,item.id)
        if old is None:
            raise ValueError('Запись была удалена после предпросмотра')
        local = _snapshot(item.section, old)
        incoming = source[item.section][item.id]
        if _fingerprint(local) != item.expected_local_hash:
            raise ValueError('Локальная запись изменилась после предпросмотра: повторите проверку')
        if all(local[k] == _normal(incoming[k]) for k in FIELDS[item.section]):
            raise ValueError('Конфликта больше нет')
        if item.choice == 'incoming':
            if item.section == 'tasks' and incoming['goal_id']:
                target_goal = incoming['goal_id']
                linked = db.get(Goal,target_goal)
                if linked is None:
                    raise ValueError('Нельзя установить отсутствующую цель')
                remote_goal = source['goals'].get(target_goal)
                if remote_goal and any(_snapshot('goals',linked)[k] != _normal(remote_goal[k]) for k in FIELDS['goals']):
                    if decisions.get(('goals',target_goal)) != 'incoming':
                        raise ValueError('Связанная цель конфликтует — сначала разрешите конфликт цели')
            for field in FIELDS[item.section]:
                if field != 'id':
                    setattr(old,field,incoming[field])
        changes.append({'section':item.section,'id':item.id,'decision':item.choice})
    db.commit()
    return {'resolved':len(changes),'updated':sum(x['decision']=='incoming' for x in changes), 'decisions':changes}


@router.post('/resolve')
async def resolve_route(request: Request):
    # Binary package, as with import; resolution selections are encoded in a
    # small header, never interpreted as free-form SQL or Python expressions.
    blob = await _read_limited(request)
    encoded = request.headers.get('x-transfer-resolutions','')
    if not encoded or len(encoded) > 24000:
        raise HTTPException(422,'Требуются выбранные решения')
    try:
        raw = base64.b64decode(encoded, validate=True)
        values = json.loads(raw)
        if not isinstance(values, list):
            raise ValueError('Ожидался список')
        selections = [ResolutionItem.model_validate(x) for x in values]
        sections = decrypt_package(blob, _secret_from_header(request))
        with Session(request.app.state.engine) as db:
            return resolve_conflicts(db, sections, selections)
    except (ValueError,TypeError,OverflowError,binascii.Error) as exc:
        raise HTTPException(409, 'Не удалось применить решение: повторите предпросмотр или проверьте пароль') from exc
