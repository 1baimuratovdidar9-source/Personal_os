"""Opt-in outbound Telegram notifications; never receives or polls private messages."""
from __future__ import annotations
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import httpx
from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.modules.tasks.models import Task
from app.modules.flashcards.models import Card
from app.modules.settings.api import get,SettingsPatch

router=APIRouter(prefix='/api/v1/integrations/telegram', tags=['integrations'])
TOKEN_PATTERN=re.compile(r'^\d{6,12}:[A-Za-z0-9_-]{30,100}$')
CHAT_PATTERN=re.compile(r'^-?\d{1,20}$')

def credentials():
    token=os.environ.get('PERSONAL_OS_TELEGRAM_BOT_TOKEN','')
    chat=os.environ.get('PERSONAL_OS_TELEGRAM_CHAT_ID','')
    if not TOKEN_PATTERN.fullmatch(token) or not CHAT_PATTERN.fullmatch(chat):
        raise HTTPException(409,'Нужны PERSONAL_OS_TELEGRAM_BOT_TOKEN и PERSONAL_OS_TELEGRAM_CHAT_ID')
    return token,chat

@router.get('/status')
def status():
    try:credentials();ready=True
    except HTTPException:ready=False
    return {'configured':ready,'direction':'outbound_only','sends_automatically':False}

async def send(token,chat,message):
    # No user-written freeform text or parse_mode; counts only. No secrets in errors.
    try:
        async with httpx.AsyncClient(timeout=15,follow_redirects=False) as client:
            response=await client.post('https://api.telegram.org/bot'+token+'/sendMessage',
                json={'chat_id':chat,'text':message,'protect_content':True,'disable_notification':False})
        response.raise_for_status()
        if len(response.content)>8192 or response.json().get('ok') is not True:
            raise ValueError('Unexpected Telegram response')
    except (httpx.HTTPError,ValueError,TypeError) as exc:
        raise HTTPException(502,'Не удалось отправить уведомление в Telegram') from exc

@router.post('/test')
async def test_connection():
    token,chat=credentials()
    await send(token,chat,'Personal OS: проверка подключения Telegram выполнена.')
    return {'sent':True,'contains_private_content':False}

@router.post('/digest')
async def send_digest(request:Request):
    token,chat=credentials()
    with Session(request.app.state.engine) as db:
        prefs=get(db,'preferences',SettingsPatch().model_dump())
        try:zone=ZoneInfo(prefs.get('timezone','Asia/Almaty'))
        except (ZoneInfoNotFoundError,ValueError):zone=ZoneInfo('UTC')
        today=datetime.now(zone).date().isoformat()
        # Only totals; neither titles nor descriptions are sent.
        pending=db.scalar(select(func.count()).select_from(Task).where(
            Task.status.in_(['pending','in_progress']),Task.due_date!=None,Task.due_date<=today)) or 0
        cards=db.scalar(select(func.count()).select_from(Card).where(Card.due_on<=today)) or 0
    message=f'Personal OS · {today}\nЗадачи со сроком до сегодня: {pending}\nКарточки для повторения: {cards}'
    await send(token,chat,message)
    return {'sent':True,'tasks_due':pending,'cards_due':cards,'contains_private_content':False}
