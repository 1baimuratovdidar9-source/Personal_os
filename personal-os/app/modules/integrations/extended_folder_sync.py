"""Opt-in encrypted folder sync for projects/habits and original v1 sections.

Uses the same configured folder/passphrase but **separate files** from v1.
No remote network is performed. New records only; conflicts/deletes require
manual action or complete backup/restore. Does not run automatically.
"""
from __future__ import annotations
import fcntl
import json
import hashlib
import os
import stat
from pathlib import Path
from uuid import UUID
from sqlalchemy.orm import Session
from fastapi import APIRouter, HTTPException

from app.core.db import initialize, database_path
from .folder_sync import _load, _local_file, _atomic_private, _read_private, MAX_PEERS
from .transfer_extended import make_package, parse_package, merge, collect_sections, MAX_BYTES

router=APIRouter(prefix='/api/v1/integrations/folder-sync-extended',tags=['integrations'])


def publish_if_changed(engine,password,own):
    sections=collect_sections(engine)
    fingerprint=hashlib.sha256(json.dumps(sections,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode('utf8')).hexdigest()
    state=_local_file('folder_sync_extended_export.sha256')
    if own.is_file() and not own.is_symlink() and state.exists():
        if _read_private(state).decode('ascii')==fingerprint:return False
    _atomic_private(own,make_package(engine,password,sections=sections))
    _atomic_private(state,fingerprint.encode('ascii'))
    return True


def sync_extended_once():
    config,password,folder=_load()
    lock=_local_file('folder_sync.lock')
    if lock.is_symlink():raise ValueError('Недопустимая блокировка')
    lock.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd=os.open(lock,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        engine=initialize(database_path())
        try:
            own=folder/(config['device_id']+'.poextended')
            first_export=publish_if_changed(engine,password,own)
            files=sorted(folder.glob('*.poextended'))
            if len(files)>MAX_PEERS:raise ValueError('Превышено число устройств')
            report={'peers':0,'added':0,'conflicts':0,'duplicates':0,'missing_links':0,'errors':[]}
            for peer in files:
                if peer.name==own.name:continue
                try:
                    if peer.is_symlink() or str(UUID(peer.stem))!=peer.stem:
                        raise ValueError('Недопустимый файл пакета')
                    peer_fd=os.open(peer,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
                    try:
                        st=os.fstat(peer_fd)
                        if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_BYTES+128:
                            raise ValueError('Превышен размер или неизвестный тип')
                        with os.fdopen(peer_fd,'rb') as inp:
                            peer_fd=-1
                            blob=inp.read(MAX_BYTES+129)
                    finally:
                        if peer_fd>=0:os.close(peer_fd)
                    sections=parse_package(blob,password)
                    with Session(engine) as db:
                        r=merge(db,sections,apply=True)
                    for key in ('added','conflicts','duplicates','missing_links'):
                        report[key]+=r[key]
                    report['peers']+=1
                except (ValueError,OSError,TypeError) as exc:
                    report['errors'].append({'peer':peer.stem[:36],'error':type(exc).__name__})
            # Publish the newly accepted records to our own package for the next peer cycle.
            report['export_changed']=publish_if_changed(engine,password,own) or first_export
            return report
        finally:engine.dispose()
    finally:os.close(fd)


@router.post('/run')
def run():
    try:return sync_extended_once()
    except (ValueError,OSError,BlockingIOError) as exc:
        raise HTTPException(422,'Расширенный обмен не выполнен') from exc
