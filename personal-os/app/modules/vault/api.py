"""Encrypted private notes: each record uses unique salt/nonce and user password.

The server doesn't retain passwords or derived keys between requests.
Plain titles/timestamps are visible in SQLite, but body is authenticated ciphertext.
"""
import os
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.tasks.api import Title
from .models import VaultNote

router = APIRouter(prefix='/api/v1/vault/notes', tags=['private-notes'])
AAD_PREFIX = b'PERSONAL-OS-PRIVATE-NOTE-v1\x00'
MAX_VAULT_NOTES = 500

class NewPrivateNote(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Title
    content: str = Field(min_length=1, max_length=32000)
    password: str = Field(min_length=12, max_length=1024)

    @field_validator('password')
    @classmethod
    def not_blank(cls, password: str) -> str:
        if not password.strip():
            raise ValueError('Пароль не может состоять только из пробелов')
        return password

class PasswordOnly(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=12, max_length=1024)

    @field_validator('password')
    @classmethod
    def not_blank(cls, password: str) -> str:
        if not password.strip():
            raise ValueError('Пароль не может состоять только из пробелов')
        return password

class ReplacePrivateNote(NewPrivateNote):
    pass

class PrivateNoteMeta(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    created_at: str
    updated_at: str

def key(password: str, salt: bytes):
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode('utf-8'))

def encrypt(note_id: str, content: str, password: str):
    salt, nonce = os.urandom(16), os.urandom(12)
    data = AESGCM(key(password, salt)).encrypt(nonce, content.encode('utf-8'), AAD_PREFIX + note_id.encode('ascii'))
    return salt, nonce, data

def decrypt(note: VaultNote, password: str):
    try:
        return AESGCM(key(password, note.salt)).decrypt(note.nonce, note.ciphertext, AAD_PREFIX + note.id.encode('ascii')).decode('utf-8')
    except (InvalidTag, UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(403, 'Неверный пароль или повреждённая заметка') from exc

def lookup(db: Session, note_id: str):
    note = db.get(VaultNote, note_id)
    if note is None:
        raise HTTPException(404, 'Заметка не найдена')
    return note

@router.get('', response_model=list[PrivateNoteMeta])
def list_private_notes(request: Request):
    with Session(request.app.state.engine) as db:
        # No contents or encrypted data are returned by the listing endpoint.
        return list(db.scalars(select(VaultNote).order_by(VaultNote.updated_at.desc()).limit(MAX_VAULT_NOTES)))

@router.post('', status_code=201, response_model=PrivateNoteMeta)
def create_private_note(body: NewPrivateNote, request: Request):
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        from sqlalchemy import func
        if db.scalar(select(func.count()).select_from(VaultNote)) >= MAX_VAULT_NOTES:
            raise HTTPException(409, 'Достигнут лимит приватных заметок')
        note_id = str(uuid4())
        salt, nonce, ciphertext = encrypt(note_id, body.content, body.password)
        note = VaultNote(id=note_id, title=body.title, salt=salt, nonce=nonce, ciphertext=ciphertext)
        db.add(note)
        db.commit()
        return note

@router.post('/{note_id}/open')
def open_private_note(note_id: str, body: PasswordOnly, request: Request):
    with Session(request.app.state.engine) as db:
        note = lookup(db, note_id)
        content = decrypt(note, body.password)
        return {'id': note.id, 'title': note.title, 'content': content}

@router.put('/{note_id}', response_model=PrivateNoteMeta)
def update_private_note(note_id: str, body: ReplacePrivateNote, request: Request):
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        note = lookup(db, note_id)
        decrypt(note, body.password)  # A wrong password must never overwrite a private note.
        note.title = body.title
        note.salt, note.nonce, note.ciphertext = encrypt(note.id, body.content, body.password)
        db.commit()
        return note

@router.post('/{note_id}/delete')
def delete_private_note(note_id: str, body: PasswordOnly, request: Request):
    with Session(request.app.state.engine) as db:
        note = lookup(db, note_id)
        decrypt(note, body.password)
        db.delete(note)
        db.commit()
        return {'deleted': True}
