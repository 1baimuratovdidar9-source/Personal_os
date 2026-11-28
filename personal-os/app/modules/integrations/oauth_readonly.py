"""Opt-in, read-only OAuth connections.

Tokens are kept only in server RAM, disappear on restart/disconnect, never
written to SQLite/logs. The user must register their own OAuth applications.
Fixed provider URLs + validated parameters prevent arbitrary URL fetching.
"""
from __future__ import annotations
import base64
import hashlib
import os
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

router = APIRouter(prefix='/api/v1/integrations/oauth', tags=['integrations'])
ROOT = 'http://127.0.0.1:8000'
# A Google desktop client can use a loopback address. GitHub requires the
# registered callback to match the configured URL.
PROVIDERS = {
 'calendar': {'auth':'https://accounts.google.com/o/oauth2/v2/auth',
     'token':'https://oauth2.googleapis.com/token',
     'api':'https://www.googleapis.com/calendar/v3/calendars/primary/events',
     'scope':'https://www.googleapis.com/auth/calendar.readonly', 'prefix':'GOOGLE'},
 'drive': {'auth':'https://accounts.google.com/o/oauth2/v2/auth',
     'token':'https://oauth2.googleapis.com/token',
     'api':'https://www.googleapis.com/drive/v3/files',
     'scope':'https://www.googleapis.com/auth/drive.metadata.readonly', 'prefix':'GOOGLE'},
 'calendar_publish': {'auth':'https://accounts.google.com/o/oauth2/v2/auth',
     'token':'https://oauth2.googleapis.com/token',
     'api':'https://www.googleapis.com/calendar/v3/calendars/primary/events',
     'scope':'https://www.googleapis.com/auth/calendar.events', 'prefix':'GOOGLE'},
 'drive_backup': {'auth':'https://accounts.google.com/o/oauth2/v2/auth',
     'token':'https://oauth2.googleapis.com/token',
     'api':'https://www.googleapis.com/drive/v3/files',
     'scope':'https://www.googleapis.com/auth/drive.file', 'prefix':'GOOGLE'},
 'github': {'auth':'https://github.com/login/oauth/authorize',
     'token':'https://github.com/login/oauth/access_token',
     'api':'https://api.github.com/user/repos',
     'scope':'read:user', 'prefix':'GITHUB'},
}
MAX_PENDING = 12
STATE_LIFETIME = 300
MAX_ITEMS = 40


def _settings(name: str) -> dict:
    if name not in PROVIDERS:
        raise HTTPException(404, 'Неизвестная интеграция')
    item = PROVIDERS[name]
    prefix = item['prefix']
    client = os.environ.get(f'PERSONAL_OS_{prefix}_CLIENT_ID','').strip()
    secret = os.environ.get(f'PERSONAL_OS_{prefix}_CLIENT_SECRET','').strip()
    if not client or name == 'github' and not secret:
        raise HTTPException(409, 'Сначала настройте OAuth Client ID/Secret в переменных окружения')
    if len(client) > 250 or len(secret) > 250:
        raise HTTPException(409, 'Некорректные настройки OAuth')
    return {'client_id': client, 'client_secret': secret}


def _data(request: Request):
    if not hasattr(request.app.state,'oauth_pending'):
        request.app.state.oauth_pending={}
    if not hasattr(request.app.state,'oauth_tokens'):
        request.app.state.oauth_tokens={}
    return request.app.state.oauth_pending, request.app.state.oauth_tokens


def begin(request: Request, name: str) -> str:
    provider = PROVIDERS.get(name)
    if provider is None:
        raise HTTPException(404, 'Неизвестная интеграция')
    creds = _settings(name)
    pending, _ = _data(request)
    now = time.monotonic()
    for key,value in list(pending.items()):
        if now - value['time'] > STATE_LIFETIME:
            pending.pop(key,None)
    if len(pending) >= MAX_PENDING:
        raise HTTPException(429, 'Слишком много начатых подключений')
    state=secrets.token_urlsafe(32)
    verifier=secrets.token_urlsafe(64)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    pending[state]={'name':name,'time':now,'verifier':verifier}
    params={'client_id':creds['client_id'], 'redirect_uri':f'{ROOT}/api/v1/integrations/oauth/callback',
        'response_type':'code', 'scope':provider['scope'],'state':state,
        'code_challenge':challenge, 'code_challenge_method':'S256'}
    if name in ('calendar','drive','calendar_publish','drive_backup'):
        params['access_type']='online'  # no refresh tokens are requested or stored
    return provider['auth']+'?'+urlencode(params)


@router.get('/status')
def status(request:Request):
    _, tokens = _data(request)
    now=time.monotonic()
    return {'providers':[
        {'id':name,'configured':bool(os.environ.get('PERSONAL_OS_'+data['prefix']+'_CLIENT_ID') and (name!='github' or os.environ.get('PERSONAL_OS_GITHUB_CLIENT_SECRET'))),
         'connected':name in tokens and tokens[name]['expiry']>now}
        for name,data in PROVIDERS.items()], 'token_storage':'memory_only'}


@router.post('/{name}/start')
def start(name:str, request:Request):
    return {'authorization_url':begin(request,name)}


@router.get('/callback')
async def callback(request:Request, state:str='', code:str='', error:str=''):
    pending,tokens=_data(request)
    entry=pending.pop(state,None)
    if not entry or time.monotonic()-entry['time']>STATE_LIFETIME:
        raise HTTPException(400, 'Подключение устарело или не найдено')
    if error or not code or len(code)>2048:
        raise HTTPException(400, 'Подключение отклонено провайдером')
    name=entry['name']; provider=PROVIDERS[name]
    creds=_settings(name)
    values={'client_id':creds['client_id'], 'code':code, 'grant_type':'authorization_code',
        'redirect_uri':f'{ROOT}/api/v1/integrations/oauth/callback',
        'code_verifier':entry['verifier']}
    if creds['client_secret']:
        values['client_secret']=creds['client_secret']
    try:
        async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
            reply=await client.post(provider['token'],data=values,headers={'Accept':'application/json'})
        reply.raise_for_status()
        payload=reply.json()
        token=payload.get('access_token','')
        if not isinstance(token,str) or not 15<=len(token)<=4096:
            raise ValueError('Не получен токен доступа')
        ttl=payload.get('expires_in',3600)
        if not isinstance(ttl,(int,float)) or not 1<=ttl<=86400*30:ttl=3600
        tokens[name]={'token':token,'expiry':time.monotonic()+max(1,ttl-30)}
    except (httpx.HTTPError,ValueError,KeyError) as exc:
        raise HTTPException(502, 'Не удалось подключиться к провайдеру OAuth') from exc
    # No tokens in the redirect, URL, database or logs.
    return RedirectResponse('/#integrations',status_code=303)


@router.post('/{name}/disconnect')
def disconnect(name:str, request:Request):
    if name not in PROVIDERS:raise HTTPException(404, 'Неизвестная интеграция')
    _data(request)[1].pop(name,None)
    if name=='calendar_publish' and hasattr(request.app.state,'publish_pending'):
        request.app.state.publish_pending.clear()
    if name=='calendar' and hasattr(request.app.state,'calendar_import_pending'):
        request.app.state.calendar_import_pending.clear()
    return {'disconnected':True, 'provider':name}


@router.get('/{name}/items')
async def items(name:str,request:Request):
    if name not in PROVIDERS:raise HTTPException(404,'Неизвестная интеграция')
    token=_data(request)[1].get(name)
    if not token or token['expiry']<=time.monotonic():
        raise HTTPException(401,'Сначала подключите сервис')
    spec=PROVIDERS[name]
    params=({'maxResults':MAX_ITEMS,'singleEvents':'true','orderBy':'startTime','timeMin':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()}
            if name in ('calendar','calendar_publish') else {'page_size':MAX_ITEMS,'fields':'files(id,name,mimeType,modifiedTime),nextPageToken'} if name in ('drive','drive_backup')
            else {'per_page':MAX_ITEMS,'type':'public','sort':'updated'})
    try:
        async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
            response=await client.get(spec['api'], params=params,
                headers={'Authorization':f"Bearer {token['token']}", 'Accept':'application/json', 'User-Agent':'PersonalOS/3.2'})
        response.raise_for_status()
        if len(response.content)>512*1024:
            raise ValueError('Слишком большой ответ')
        doc=response.json()
        data = doc if name=='github' else doc.get('items' if name in ('calendar','calendar_publish') else 'files',[])
        if not isinstance(data,list):raise ValueError('Некорректный ответ API')
        data=data[:MAX_ITEMS]
        if name in ('calendar','calendar_publish'):
            return {'provider':name,'items':[{'id':str(i.get('id',''))[:150], 'title':str(i.get('summary',''))[:250],
                'start':str(i.get('start',{}).get('dateTime') or i.get('start',{}).get('date',''))[:64]} for i in data if isinstance(i,dict)]}
        if name in ('drive','drive_backup'):
            return {'provider':name,'items':[{'id':str(i.get('id',''))[:150], 'title':str(i.get('name',''))[:250],
                'type':str(i.get('mimeType',''))[:120]} for i in data if isinstance(i,dict)]}
        return {'provider':name,'items':[{'id':str(i.get('id',''))[:150],'title':str(i.get('full_name',''))[:250],
            'url':str(i.get('html_url',''))[:350] if str(i.get('html_url','')).startswith('https://github.com/') else ''}
            for i in data if isinstance(i,dict)]}
    except (httpx.HTTPError,ValueError,KeyError,TypeError) as exc:
        raise HTTPException(502,'Ошибка чтения данных провайдера') from exc
