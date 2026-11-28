"""Explicit, confirmation-bound import from a read-only Google Calendar OAuth grant.

No write scopes, no auto-sync, and no silent overwrites. Previewed rows remain
in server memory for five minutes and are discarded after a single import.
"""
from __future__ import annotations
import secrets
import time
from datetime import date, datetime, time as dtime, timezone
from uuid import uuid5, NAMESPACE_URL
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.calendar.models import CalendarEvent, PlanBlock
from app.modules.integrations.oauth_readonly import _data, PROVIDERS
from app.core.datetime_utils import stamp

router=APIRouter(prefix='/api/v1/integrations/google-calendar',tags=['integrations'])
TTL=300
MAX_ROWS=40

class Approval(BaseModel):
    model_config=ConfigDict(extra='forbid')
    ticket:str=Field(min_length=20,max_length=120)


def _when(item, default_zone):
    if not isinstance(item,dict):raise ValueError('Неверный формат даты')
    value=item.get('dateTime')
    if value:
        value=datetime.fromisoformat(value.replace('Z','+00:00'))
        if value.utcoffset() is None:
            raise ValueError('Нет часового пояса')
        return value
    day=item.get('date')
    if not day:raise ValueError('Пустая дата')
    name=item.get('timeZone') or default_zone
    try:zone=ZoneInfo(name)
    except (ZoneInfoNotFoundError,TypeError):raise ValueError('Неизвестный часовой пояс')
    return datetime.combine(date.fromisoformat(day),dtime.min,zone)


def _parse(doc):
    if not isinstance(doc,dict) or not isinstance(doc.get('items'),list):
        raise ValueError('Неверный ответ календаря')
    result=[];skipped=0;seen=set()
    default_zone=doc.get('timeZone') or 'UTC'
    for entry in doc['items'][:MAX_ROWS]:
        try:
            if not isinstance(entry,dict) or entry.get('status')=='cancelled':
                raise ValueError('Отменено')
            source_id=entry['id']
            if not isinstance(source_id,str) or not 1<=len(source_id)<=300:
                raise ValueError('Некорректный id')
            a,b=_when(entry.get('start'),default_zone),_when(entry.get('end'),default_zone)
            if not a<b or (b-a).total_seconds()>24*3600:
                raise ValueError('Слишком большой интервал')
            title=str(entry.get('summary') or 'Событие Google Calendar')[:200]
            description=str(entry.get('description') or '')[:5000]
            if source_id in seen: raise ValueError('Повторяющийся ID')
            seen.add(source_id)
            result.append({'id':str(uuid5(NAMESPACE_URL,'personal-os-google:'+source_id)),
                'title':title,'description':description,'start_at':stamp(a),'end_at':stamp(b)})
        except (ValueError,KeyError,TypeError,OverflowError):
            skipped+=1
    return result,skipped


def _collision(db,row):
    prior=db.get(CalendarEvent,row['id'])
    if prior:
        return 'duplicate' if all(getattr(prior,k)==row[k] for k in ('title','description','start_at','end_at')) else 'changed'
    for model in (CalendarEvent,PlanBlock):
        if db.scalar(select(model.id).where(model.start_at<row['end_at'], model.end_at>row['start_at']).limit(1)):
            return 'occupied'
    return 'new'


def _preview_status(db,rows):
    totals={'new':0,'duplicate':0,'changed':0,'occupied':0}
    listings=[];kept=[]
    for item in rows:
        status=_collision(db,item)
        if status=='new' and any(x['start_at']<item['end_at'] and x['end_at']>item['start_at'] for x in kept):
            status='occupied'
        if status=='new': kept.append(item)
        totals[status]+=1
        listings.append({**item,'status':status})
    return {'items':listings,'summary':totals}


@router.post('/preview')
async def preview(request:Request):
    pending,tokens=_data(request)
    tok=tokens.get('calendar')
    if not tok or tok['expiry']<=time.monotonic():
        raise HTTPException(401,'Сначала подключите Google Calendar')
    params={'maxResults':MAX_ROWS,'singleEvents':'true','orderBy':'startTime',
            'timeMin':datetime.now(timezone.utc).isoformat()}
    try:
        async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
            response=await client.get(PROVIDERS['calendar']['api'],params=params,
                    headers={'Authorization':'Bearer '+tok['token'],'Accept':'application/json'})
        response.raise_for_status()
        if len(response.content)>512*1024:
            raise ValueError('Ответ слишком большой')
        rows,skipped=_parse(response.json())
    except (httpx.HTTPError,ValueError,TypeError) as exc:
        raise HTTPException(502,'Не удалось получить события') from exc
    # Cap previews globally to prevent memory exhaustion.
    current=time.monotonic()
    existing=getattr(request.app.state,'calendar_import_pending',{})
    request.app.state.calendar_import_pending={k:v for k,v in existing.items() if v['expires']>current}
    if len(request.app.state.calendar_import_pending)>=8:
        raise HTTPException(429,'Слишком много предпросмотров')
    ticket=secrets.token_urlsafe(24)
    request.app.state.calendar_import_pending[ticket]={'expires':current+TTL,'rows':rows}
    with Session(request.app.state.engine) as db:
        report=_preview_status(db,rows)
    return {'ticket':ticket,'skipped':skipped,**report}


@router.post('/import')
def import_calendar(body:Approval, request:Request):
    pending=getattr(request.app.state,'calendar_import_pending',{})
    entry=pending.pop(body.ticket,None)
    _,tokens=_data(request)
    token=tokens.get('calendar')
    if not token or token['expiry']<=time.monotonic():
        raise HTTPException(401,'Google Calendar отключён')
    if not entry or entry['expires']<time.monotonic():
        raise HTTPException(410,'Предпросмотр устарел. Проверьте данные повторно.')
    result={'added':0,'duplicate':0,'changed':0,'occupied':0}
    with Session(request.app.state.engine) as db:
        try:
            report=_preview_status(db,entry['rows'])
            for row in report['items']:
                status=row.pop('status')
                if status=='new':
                    db.add(CalendarEvent(**row));db.flush()
                    result['added']+=1
                else: result[status]+=1
            db.commit()
        except Exception:
            db.rollback()
            raise HTTPException(409,'Календарь изменился. Повторите предпросмотр.')
    return result
