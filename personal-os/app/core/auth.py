"""Optional password gate for a single-user, loopback-only Personal OS.

This is not database encryption and it does not protect against a malicious
process running under the same operating-system account.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import secrets
import stat
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.db import database_path

COOKIE_NAME = 'personal_os_session'
SESSION_LIFETIME = 8 * 60 * 60
KDF_N = 2**14


def config_path() -> Path:
    return database_path().parent / 'auth.json'


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode('utf-8'), salt=salt, n=KDF_N, r=8, p=1, dklen=32)


def _valid_password(password: str):
    if not 12 <= len(password) <= 1024:
        raise ValueError('Пароль должен содержать от 12 до 1024 символов')


def write_password(path: Path, password: str):
    _valid_password(password)
    if path.exists() or path.is_symlink():
        raise FileExistsError('Защита уже включена. Для изменения пароля сначала отключите её с текущим паролем.')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    salt = os.urandom(16)
    payload = {'format': 1, 'kdf': 'scrypt-16384-8-1', 'salt': salt.hex(), 'digest': _hash(password, salt).hex()}
    # Open with O_EXCL to avoid overwriting a concurrent or symlinked target.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(payload, stream)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise


def read_password(path: Path):
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError('Недопустимый файл настроек авторизации')
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError('Файл авторизации доступен другим пользователям; ограничьте права до 600')
    payload = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(payload, dict) or set(payload) != {'format', 'kdf', 'salt', 'digest'}:
        raise ValueError('Повреждён файл авторизации')
    if (payload['format'], payload['kdf']) != (1, 'scrypt-16384-8-1'):
        raise ValueError('Неподдерживаемый формат авторизации')
    try:
        salt, digest = bytes.fromhex(payload['salt']), bytes.fromhex(payload['digest'])
    except (TypeError, ValueError) as exc:
        raise ValueError('Повреждён парольный хеш') from exc
    if len(salt) != 16 or len(digest) != 32:
        raise ValueError('Неверные размеры данных авторизации')
    return salt, digest


class AuthManager:
    def __init__(self, path: Path):
        self.credentials = read_password(path)
        self.sessions: dict[str, float] = {}
        self.failed: dict[str, tuple[int, float]] = {}

    @property
    def enabled(self):
        return self.credentials is not None

    def verify(self, password: str) -> bool:
        if self.credentials is None:
            return False
        salt, digest = self.credentials
        return hmac.compare_digest(_hash(password, salt), digest)

    def authenticated(self, token: str | None) -> bool:
        if not self.enabled:
            return True
        if not token or len(token) > 200:
            return False
        expiry = self.sessions.get(token)
        if expiry is None:
            return False
        if expiry <= time.monotonic():
            self.sessions.pop(token, None)
            return False
        return True

    def issue(self) -> str:
        token = secrets.token_urlsafe(32)
        self.sessions[token] = time.monotonic() + SESSION_LIFETIME
        # No background task: clear expired sessions on issuance.
        if len(self.sessions) > 100:
            now = time.monotonic()
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
        return token

    def revoke(self, token: str | None):
        if token:
            self.sessions.pop(token, None)

    def is_limited(self, ip: str) -> bool:
        count, since = self.failed.get(ip, (0, time.monotonic()))
        if time.monotonic() - since > 60:
            self.failed.pop(ip, None)
            return False
        return count >= 5

    def failure(self, ip: str):
        now = time.monotonic()
        count, since = self.failed.get(ip, (0, now))
        self.failed[ip] = (count + 1, since) if now - since <= 60 else (1, now)

    def success(self, ip: str):
        self.failed.pop(ip, None)


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


router = APIRouter(prefix='/api/v1/auth', tags=['auth'])


@router.get('/status')
def status(request: Request):
    auth = request.app.state.auth
    return {'enabled': auth.enabled, 'authenticated': auth.authenticated(request.cookies.get(COOKIE_NAME)),
            'session_ttl_seconds': SESSION_LIFETIME}


@router.post('/login')
def login(body: LoginRequest, request: Request, response: Response):
    auth = request.app.state.auth
    if not auth.enabled:
        return {'authenticated': True}
    ip = request.client.host if request.client else 'unknown'
    if auth.is_limited(ip):
        raise HTTPException(429, 'Слишком много попыток. Повтори через минуту.')
    if not auth.verify(body.password):
        auth.failure(ip)
        raise HTTPException(401, 'Неверный пароль')
    auth.success(ip)
    token = auth.issue()
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_LIFETIME, httponly=True, samesite='strict',
                        secure=request.url.scheme == 'https', path='/')
    return {'authenticated': True}


@router.post('/logout')
def logout(request: Request, response: Response):
    request.app.state.auth.revoke(request.cookies.get(COOKIE_NAME))
    # Remote grants are scoped to this single-user server, not persistent
    # accounts. Revoke their in-memory use whenever the local user logs out.
    for field in ('oauth_tokens', 'oauth_pending', 'publish_pending',
                  'calendar_import_pending'):
        value = getattr(request.app.state, field, None)
        if isinstance(value, dict):
            value.clear()
    response.delete_cookie(COOKIE_NAME, path='/', samesite='strict')
    return {'authenticated': False}


def main():
    parser = argparse.ArgumentParser(description='Локальный пароль Personal OS (не шифрует данные на диске)')
    parser.add_argument('action', choices=['enable', 'disable', 'status'])
    args = parser.parse_args()
    path = config_path()
    try:
        existing = read_password(path)
        if args.action == 'status':
            print('Вход с паролем включён' if existing else 'Вход с паролем отключён')
        elif args.action == 'enable':
            if existing:
                parser.error('Пароль уже включён')
            password = getpass.getpass('Новый пароль (12–1024 символов): ')
            if password != getpass.getpass('Подтверди пароль: '):
                raise ValueError('Пароли не совпадают')
            write_password(path, password)
            print('Вход с паролем включён. Перезапусти приложение.')
        else:
            if not existing:
                parser.error('Пароль уже отключён')
            password = getpass.getpass('Текущий пароль: ')
            if not hmac.compare_digest(_hash(password, existing[0]), existing[1]):
                raise ValueError('Неверный пароль')
            path.unlink()
            print('Вход с паролем отключён. Перезапусти приложение.')
    except (ValueError, OSError, FileExistsError) as exc:
        parser.exit(1, f'Ошибка: {exc}\n')


if __name__ == '__main__':
    main()
