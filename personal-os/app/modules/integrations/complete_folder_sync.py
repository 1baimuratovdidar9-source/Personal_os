"""Opt-in, add-only v3 sync of calendar, study, knowledge and flashcards.

Uses an existing configured shared folder. No remote connections, updates,
deletions, credentials, private vault notes or finance exports. The same
per-device file-lock protects against concurrent v1/v2/v3 sync operations.
"""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
import stat
from uuid import UUID
from sqlalchemy.orm import Session
from fastapi import APIRouter,HTTPException

from app.core.db import database_path,initialize
from .folder_sync import _load, _local_file, _read_private, _atomic_private, MAX_PEERS
from .transfer_complete import pack,unpack,apply_sections,_collect,MAX_BYTES

router=APIRouter(prefix='/api/v1/integrations/folder-sync-complete',tags=['integrations'])


def _publish(engine,password,own):
    # The shared folder never includes finance, private vault notes or secrets.
    sections=_collect(engine,False)
    digest=hashlib.sha256(json.dumps(sections,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    state=_local_file('folder_sync_complete_export.sha256')
    if own.is_file() and not own.is_symlink() and state.exists():
        if _read_private(state).decode('ascii')==digest:return False
    _atomic_private(own,pack(engine,password,False))
    _atomic_private(state,digest.encode('ascii'))
    return True


def sync_complete_once():
    config,secret,folder=_load()
    lock=_local_file('folder_sync.lock')
    if lock.is_symlink():raise ValueError('Символическая ссылка на lock')
    lock.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd=os.open(lock,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        engine=initialize(database_path())
        try:
            own=folder/(config['device_id']+'.pocomplete')
            initial=_publish(engine,secret,own)
            files=sorted(folder.glob('*.pocomplete'))
            if len(files)>MAX_PEERS:raise ValueError('Слишком много пакетов')
            result={'peers':0,'added':0,'duplicates':0,'conflicts':0,'missing_links':0,'errors':[]}
            for item in files:
                if item.name==own.name:continue
                try:
                    if item.is_symlink() or str(UUID(item.stem))!=item.stem:
                        raise ValueError('Недопустимый пакет')
                    peerfd=os.open(item,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
                    try:
                        info=os.fstat(peerfd)
                        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_BYTES+128:
                            raise ValueError('Недопустимый размер')
                        with os.fdopen(peerfd,'rb') as source:
                            peerfd=-1
                            blob=source.read(MAX_BYTES+129)
                        if len(blob)>MAX_BYTES+128:raise ValueError('Слишком большой файл')
                    finally:
                        if peerfd>=0:os.close(peerfd)
                    sections=unpack(blob,secret)
                    # The automatic route never imports finance, even if an
                    # unexpectedly valid package included it.
                    if sections['finance_accounts'] or sections['finance_transactions']:
                        raise ValueError('Финансовые пакеты не допускаются в автообмене')
                    with Session(engine) as db:
                        report=apply_sections(db,sections,apply=True)
                    result['peers']+=1
                    for name in ('added','duplicates','conflicts','missing_links'):result[name]+=report[name]
                except (ValueError,OSError,TypeError) as exc:
                    result['errors'].append({'peer':item.stem[:36],'error':type(exc).__name__})
            result['export_changed']=_publish(engine,secret,own) or initial
            return result
        finally:
            engine.dispose()
    finally:
        os.close(fd)


@router.post('/run')
def run():
    try:return sync_complete_once()
    except (ValueError,OSError,BlockingIOError) as exc:
        raise HTTPException(422,'Обмен не выполнен: проверьте настройку общей папки') from exc
