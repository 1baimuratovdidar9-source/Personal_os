"""Explicit, one-shot remote actions. Never overwrite a remote calendar event or local backup."""
from __future__ import annotations
import hashlib
import json
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy.orm import Session

from app.core.backup import create_encrypted_backup, verify_stored_backup
from app.modules.calendar.models import CalendarEvent
from .oauth_readonly import _data
from .drive_resumable import upload_encrypted_file, UploadError, MAX_UPLOAD

router = APIRouter(prefix='/api/v1/integrations',tags=['integrations'])
CALENDAR_URL = 'https://www.googleapis.com/calendar/v3/calendars/primary/events'
DRIVE_UPLOAD_URL = 'https://www.googleapis.com/upload/drive/v3/files'
DRIVE_LIST_URL = 'https://www.googleapis.com/drive/v3/files'
TOKEN_TTL = 300
MAX_DRIVE_BACKUP = 5 * 1024 * 1024

class CalendarChoice(BaseModel):
    model_config=ConfigDict(extra='forbid')
    event_id: UUID

class Ticket(BaseModel):
    model_config=ConfigDict(extra='forbid')
    ticket: str = Field(min_length=20,max_length=120)

class BackupUpload(BaseModel):
    model_config=ConfigDict(extra='forbid')
    password: str = Field(min_length=12,max_length=1024)

class BackupDownload(BackupUpload):
    file_id: str = Field(pattern=r'^[A-Za-z0-9_-]{10,128}$')


def token_for(request, name):
    tok = _data(request)[1].get(name)
    if not tok or tok['expiry'] <= time.monotonic():
        raise HTTPException(401, f'Сначала подключите {name} с соответствующим разрешением')
    return tok['token']


def event_payload(ev):
    def fmt(value):
        dt=datetime.fromisoformat(value.replace('Z','+00:00'))
        if dt.tzinfo is None:
            raise ValueError('У события должен быть указан часовой пояс')
        return dt.astimezone(timezone.utc).isoformat().replace('+00:00','Z')
    return {'id':'pos'+ev.id.replace('-',''), 'summary':ev.title,
            'description':ev.description or '',
            'start':{'dateTime':fmt(ev.start_at)}, 'end':{'dateTime':fmt(ev.end_at)}}


def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

@router.post('/calendar-publish/preview')
def publish_preview(body:CalendarChoice, request:Request):
    token_for(request,'calendar_publish')
    with Session(request.app.state.engine) as db:
        ev=db.get(CalendarEvent,str(body.event_id))
        if not ev:raise HTTPException(404,'Событие не найдено')
        try:payload=event_payload(ev)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    now=time.monotonic();pending=getattr(request.app.state,'publish_pending',{})
    pending={k:v for k,v in pending.items() if v['expires']>now}
    if len(pending)>=10:raise HTTPException(429,'Слишком много подтверждений')
    ticket=secrets.token_urlsafe(24)
    pending[ticket]={'expires':now+TOKEN_TTL,'event_id':str(body.event_id), 'fingerprint':fingerprint(payload)}
    request.app.state.publish_pending=pending
    return {'ticket':ticket,'title':payload['summary'],'start':payload['start']['dateTime'],
            'end':payload['end']['dateTime'], 'description':payload['description'],
            'warning':'Событие будет отправлено в Google Calendar после подтверждения. Повторная публикация не создаёт копию.'}

@router.post('/calendar-publish/confirm')
async def publish_confirm(body:Ticket,request:Request):
    # Ticket consumed before the request; explicit confirmation is single use.
    entry=getattr(request.app.state,'publish_pending',{}).pop(body.ticket,None)
    token=token_for(request,'calendar_publish')
    if not entry or entry['expires']<time.monotonic():
        raise HTTPException(410,'Подтверждение устарело. Повторите предпросмотр.')
    with Session(request.app.state.engine) as db:
        ev=db.get(CalendarEvent,entry['event_id'])
        if ev is None:raise HTTPException(409,'Событие удалено')
        payload=event_payload(ev)
        if fingerprint(payload)!=entry['fingerprint']:
            raise HTTPException(409,'Событие изменилось после предпросмотра')
    try:
        async with httpx.AsyncClient(timeout=20,follow_redirects=False) as client:
            response=await client.post(CALENDAR_URL,params={'sendUpdates':'none'},
                headers={'Authorization':'Bearer '+token,'Accept':'application/json'}, json=payload)
        if response.status_code==409:
            return {'published':False,'already_exists':True}
        response.raise_for_status()
        if len(response.content)>64*1024:raise ValueError('Ответ слишком большой')
        returned=response.json()
        if not isinstance(returned,dict) or returned.get('id')!=payload['id']:
            raise ValueError('Неожиданный ответ календаря')
        return {'published':True,'already_exists':False,'remote_event_id':payload['id']}
    except (httpx.HTTPError,ValueError,TypeError) as exc:
        raise HTTPException(502,'Не удалось опубликовать событие в Google Calendar') from exc

@router.post('/drive-backup/upload')
async def drive_upload(body:BackupUpload,request:Request):
    token=token_for(request,'drive_backup')
    try:
        archive=create_encrypted_backup(request.app.state.db_path,request.app.state.db_path.parent/'backups',body.password)
    except (ValueError,OSError) as exc:
        raise HTTPException(422,'Не удалось создать защищённую резервную копию') from exc
    if archive.stat().st_size>MAX_UPLOAD:
        raise HTTPException(413,'Копия больше 128 МиБ; она сохранена локально')
    metadata={'name':archive.name,'mimeType':'application/octet-stream',
              'appProperties':{'personal_os_backup':'encrypted-v1'}}
    try:
        if archive.stat().st_size > MAX_DRIVE_BACKUP:
            result = await upload_encrypted_file(archive, token, metadata)
            return {'uploaded': True, 'remote_file_id': result['id'], 'name': archive.name,
                    'size_bytes': result['size_bytes'], 'encrypted': True, 'resumable': True}
        # Google Drive multipart upload expects multipart/related, not form-data.
        boundary='pos'+secrets.token_hex(16)
        data=(('--'+boundary+'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n').encode()
              +json.dumps(metadata).encode('utf-8')
              +('\r\n--'+boundary+'\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
              +archive.read_bytes()
              +('\r\n--'+boundary+'--\r\n').encode())
        async with httpx.AsyncClient(timeout=90,follow_redirects=False) as client:
            reply=await client.post(DRIVE_UPLOAD_URL,
                params={'uploadType':'multipart','fields':'id,name,mimeType,size'},
                headers={'Authorization':'Bearer '+token,
                         'Content-Type':'multipart/related; boundary='+boundary},
                content=data)
        reply.raise_for_status()
        if len(reply.content)>64*1024:raise ValueError('Большой ответ')
        data=reply.json()
        if not isinstance(data,dict) or not re.fullmatch(r'[A-Za-z0-9_-]{10,128}',str(data.get('id',''))):
            raise ValueError('Неверный идентификатор копии')
        return {'uploaded':True,'remote_file_id':data['id'],'name':archive.name,
                'size_bytes':archive.stat().st_size,'encrypted':True}
    except (httpx.HTTPError,ValueError,TypeError,UploadError) as exc:
        raise HTTPException(502,'Google Drive не подтвердил загрузку; локальная копия сохранена') from exc

@router.get('/drive-backup/files')
async def drive_files(request:Request):
    token=token_for(request,'drive_backup')
    try:
        async with httpx.AsyncClient(timeout=20,follow_redirects=False) as client:
            reply=await client.get(DRIVE_LIST_URL,params={'page_size':50,
                'q':"trashed = false and appProperties has { key='personal_os_backup' and value='encrypted-v1' }",
                'fields':'files(id,name,size,createdTime),nextPageToken'},
                headers={'Authorization':'Bearer '+token})
        reply.raise_for_status()
        if len(reply.content)>128*1024:raise ValueError('Большой ответ')
        entries=reply.json().get('files',[])
        if not isinstance(entries,list):raise ValueError('Неверный список файлов')
        return {'items':[{'id':x['id'],'name':str(x.get('name',''))[:120],
                  'size':str(x.get('size',''))[:32]} for x in entries[:50]
                  if isinstance(x,dict) and re.fullmatch(r'[A-Za-z0-9_-]{10,128}',str(x.get('id','')))]}
    except (httpx.HTTPError,ValueError,TypeError,KeyError) as exc:
        raise HTTPException(502,'Не удалось получить список резервных копий') from exc

@router.post('/drive-backup/download')
async def drive_download(body:BackupDownload,request:Request):
    """Download, authenticate and store a NEW .posbackup; do not alter the live DB."""
    token=token_for(request,'drive_backup')
    import tempfile
    from datetime import datetime
    directory=request.app.state.db_path.parent/'backups'
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.drive-verify-',dir=directory) as tmp:
        temp=Path(tmp)/'candidate.posbackup'
        try:
            async with httpx.AsyncClient(timeout=60,follow_redirects=False) as client:
                async with client.stream('GET',f'{DRIVE_LIST_URL}/{body.file_id}',
                    params={'alt':'media'},headers={'Authorization':'Bearer '+token}) as response:
                    response.raise_for_status()
                    size=0
                    with temp.open('wb') as out:
                        async for chunk in response.aiter_bytes():
                            size+=len(chunk)
                            if size>MAX_UPLOAD:raise ValueError('Файл слишком большой')
                            out.write(chunk)
            temp.chmod(0o600)
            result=verify_stored_backup(temp,body.password)
            if not result['encrypted']:raise ValueError('Только зашифрованные копии')
        except (httpx.HTTPError,ValueError,OSError,KeyError,TypeError, __import__('zipfile').BadZipFile) as exc:
            raise HTTPException(422,'Файл недоступен, повреждён или пароль неверен') from exc
        name='personal-os-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8]+'.posbackup'
        # Atomic, exclusive creation: never overwrite a previous backup.
        with (directory/name).open('xb') as out:
            out.write(temp.read_bytes())
        (directory/name).chmod(0o600)
    return {'downloaded':True,'name':name,'verified':True,'schema':result['schema'],
            'restored_to_active_database':False}


@router.get('/github/repo-items')
async def github_repo_items(request:Request, repo:str):
    """Read a repository's public issues/PR titles with the separately granted GitHub token."""
    token=token_for(request,'github')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}',repo) or '..' in repo:
        raise HTTPException(422,'Ожидается owner/repository')
    try:
        async with httpx.AsyncClient(timeout=15,follow_redirects=False) as client:
            reply=await client.get('https://api.github.com/repos/'+repo+'/issues',
                params={'per_page':30,'state':'open'},
                headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json',
                         'X-GitHub-Api-Version':'2022-11-28','User-Agent':'PersonalOS/3.3'})
        reply.raise_for_status()
        if len(reply.content)>256*1024:raise ValueError('Ответ слишком большой')
        payload=reply.json()
        if not isinstance(payload,list):raise ValueError('Неверный формат GitHub')
        rows=[]
        for item in payload[:30]:
            if not isinstance(item,dict):continue
            number=item.get('number')
            if not isinstance(number,int) or number<1:continue
            kind='pull_request' if item.get('pull_request') else 'issue'
            rows.append({'number':number,'title':str(item.get('title',''))[:250],
                         'kind':kind,'url':'https://github.com/'+repo+'/issues/'+str(number)})
        return {'repository':repo,'items':rows,'read_only':True}
    except (httpx.HTTPError,ValueError,TypeError) as exc:
        raise HTTPException(502,'Не удалось получить задачи GitHub') from exc
