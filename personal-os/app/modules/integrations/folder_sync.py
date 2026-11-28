"""Opt-in encrypted exchange through an existing shared folder.

The folder may be shared by Syncthing/Nextcloud or a removable device, but
Personal OS itself makes no network calls. This is *add-only* synchronization:
conflicts and deletions must be handled explicitly and are never silently
applied. No password or plaintext records go into the shared directory.
"""
from __future__ import annotations

import argparse
import hashlib
import fcntl
import getpass
import json
import os
import sys
import stat
import time
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.db import database_path, initialize
from app.modules.integrations.transfer import (
    MAX_ENCRYPTED, decrypt_package, encrypt_payload, evaluate, _check_password, _payload,
)

CONFIG_NAME = 'folder_sync.json'
SECRET_NAME = 'folder_sync.passphrase'
MAX_PEERS = 30


def _local_file(name: str) -> Path:
    return database_path().parent / name


def _read_private(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Недопустимый файл: {path}')
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise ValueError(f'Слишком открытые права файла {path}: нужно chmod 600')
    return path.read_bytes()


def _atomic_private(path: Path, data: bytes) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Нельзя записывать через символическую ссылку')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.parent / f'.{path.name}.{uuid4().hex}.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        # Durable directory rename on common POSIX filesystems.
        if hasattr(os, 'O_DIRECTORY'):
            dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
    finally:
        tmp.unlink(missing_ok=True)


def initialize_folder(folder: str, password: str) -> dict:
    _check_password(password)
    root = Path(folder).expanduser().absolute()
    if not root.is_dir() or root.is_symlink():
        raise ValueError('Общая папка должна существовать и не быть символической ссылкой')
    if not os.access(root, os.R_OK | os.W_OK):
        raise ValueError('Нет прав на чтение/запись общей папки')
    if _local_file(CONFIG_NAME).exists() or _local_file(SECRET_NAME).exists():
        raise ValueError('Настройка уже существует. Не перезаписывайте её без резервной копии.')
    identifier = str(uuid4())
    # This local file is *not encrypted*. Restrict to the OS user; disk encryption
    # remains necessary against physical access to an unlocked user profile.
    _atomic_private(_local_file(SECRET_NAME), password.encode('utf-8'))
    _atomic_private(_local_file(CONFIG_NAME), json.dumps({
        'schema': 1, 'device_id': identifier, 'folder': str(root),
    }, ensure_ascii=False).encode('utf-8'))
    return {'device_id': identifier, 'folder': str(root)}


def _load() -> tuple[dict, str, Path]:
    config = json.loads(_read_private(_local_file(CONFIG_NAME)))
    if set(config) != {'schema', 'device_id', 'folder'} or config['schema'] != 1:
        raise ValueError('Некорректная конфигурация синхронизации')
    ident = config['device_id']
    if str(UUID(ident)) != ident:
        raise ValueError('Некорректный идентификатор устройства')
    folder = Path(config['folder'])
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError('Папка синхронизации недоступна или является ссылкой')
    secret = _read_private(_local_file(SECRET_NAME)).decode('utf-8')
    _check_password(secret)
    return config, secret, folder


def _export_if_changed(engine, secret: str, own: Path) -> bool:
    """Avoid re-uploading an identical encrypted snapshot every timer tick."""
    raw = _payload(engine)
    parsed = json.loads(raw)
    content = json.dumps(parsed['sections'], ensure_ascii=False,
                         sort_keys=True, separators=(',', ':')).encode('utf-8')
    digest = hashlib.sha256(content).hexdigest()
    state_file = _local_file('folder_sync_export.sha256')
    if own.is_file() and not own.is_symlink() and state_file.exists():
        previous = _read_private(state_file).decode('ascii')
        if previous == digest:
            return False
    _atomic_private(own, encrypt_payload(raw, secret))
    _atomic_private(state_file, digest.encode('ascii'))
    return True


def sync_once() -> dict:
    config, secret, folder = _load()
    # Prevent overlapping runs by service timer and manual CLI. No permanent daemon.
    lock_path = _local_file('folder_sync.lock')
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if lock_path.is_symlink():
        raise ValueError('Недопустимая ссылка на lock-файл')
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        engine = initialize(database_path())
        try:
            # Export first and again after importing, so both sides eventually
            # see newly accepted records. Peer files are never overwritten.
            own = folder / f"{config['device_id']}.postransfer"
            initial_export = _export_if_changed(engine, secret, own)
            files = sorted(folder.glob('*.postransfer'))
            if len(files) > MAX_PEERS:
                raise ValueError(f'Слишком много пакетов в папке: максимум {MAX_PEERS}')
            report = {'peers': 0, 'added': 0, 'conflicts': 0,
                      'duplicates': 0, 'missing_links': 0, 'errors': []}
            for item in files:
                if item.name == own.name:
                    continue
                try:
                    if item.is_symlink() or str(UUID(item.stem)) != item.stem:
                        raise ValueError('Недопустимое имя или ссылка')
                    fd_peer = os.open(item, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
                    try:
                        st = os.fstat(fd_peer)
                        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_ENCRYPTED:
                            raise ValueError('Слишком большой или нестандартный файл')
                        with os.fdopen(fd_peer, 'rb') as stream:
                            fd_peer = -1
                            peer_bytes = stream.read(MAX_ENCRYPTED + 1)
                        if len(peer_bytes) > MAX_ENCRYPTED:
                            raise ValueError('Слишком большой файл')
                    finally:
                        if fd_peer >= 0: os.close(fd_peer)
                    sections = decrypt_package(peer_bytes, secret)
                    with Session(engine) as db:
                        r = evaluate(db, sections, apply=True)
                    report['peers'] += 1
                    for k in ('added','conflicts','duplicates','missing_links'):
                        report[k] += r[k]
                except (ValueError, OSError, TypeError) as exc:
                    # A corrupted peer must not prevent importing other peers.
                    report['errors'].append({'peer': item.stem[:36], 'error': type(exc).__name__})
            report['export_changed'] = _export_if_changed(engine, secret, own) or initial_export
            return report
        finally:
            engine.dispose()
    finally:
        os.close(fd)


def install_timer() -> Path:
    _load()  # Must be configured and protected first.
    import shlex
    unitdir = Path.home() / '.config/systemd/user'
    if unitdir.is_symlink():
        raise ValueError('Каталог systemd не должен быть символической ссылкой')
    service = '[Unit]\nDescription=Personal OS encrypted folder sync\n\n[Service]\nType=oneshot\nExecStart=' + ' '.join(shlex.quote(x) for x in [sys.executable, '-m', 'app.modules.integrations.folder_sync', 'run']) + '\nWorkingDirectory=' + shlex.quote(str(Path(__file__).resolve().parents[3])) + '\n'
    timer = '[Unit]\nDescription=Sync Personal OS encrypted packets every 15 minutes\n\n[Timer]\nOnCalendar=*:0/15\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n'
    for name, content in [('personal-os-folder-sync.service', service),('personal-os-folder-sync.timer',timer)]:
        path = unitdir / name
        if path.exists() or path.is_symlink():
            raise ValueError(f'Файл уже существует: {path}')
        _atomic_private(path, content.encode('utf-8'))
    return unitdir


def main() -> int:
    parser = argparse.ArgumentParser(description='Personal OS encrypted shared-folder sync')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('run', help='Один цикл синхронизации')
    sub.add_parser('run-extended', help='Расширенный цикл синхронизации проектов и привычек (вручную)')
    sub.add_parser('run-complete', help='Обмен v3: календарь, обучение, знания и карточки (вручную)')
    sub.add_parser('status', help='Показать настройки без секрета')
    sub.add_parser('install-timer', help='Создать systemd user units (не включать автоматически)')
    init = sub.add_parser('init', help='Настроить общую папку (запрос пароля в терминале)')
    init.add_argument('folder')
    args = parser.parse_args()
    try:
        if args.action == 'init':
            secret = getpass.getpass('Общий пароль (12+ символов): ')
            again = getpass.getpass('Повторите пароль: ')
            if secret != again:
                raise ValueError('Пароли не совпадают')
            result = initialize_folder(args.folder, secret)
        elif args.action == 'run':
            result = sync_once()
        elif args.action == 'run-extended':
            from .extended_folder_sync import sync_extended_once
            result = sync_extended_once()
        elif args.action == 'run-complete':
            from .complete_folder_sync import sync_complete_once
            result = sync_complete_once()
        elif args.action == 'status':
            c, _, _ = _load()
            result = {'device_id':c['device_id'],'folder':c['folder'],'enabled':True}
        else:
            result = {'systemd_user_dir':str(install_timer()),'enabled':False,
                      'next':'systemctl --user daemon-reload && systemctl --user enable --now personal-os-folder-sync.timer'}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, BlockingIOError) as exc:
        print(f'Ошибка: {exc}', file=sys.stderr)
        return 1

if __name__ == '__main__':
    sys.exit(main())


# Read-only status and an explicitly triggered single sync from the interface.
# Background scheduling is configured separately using the CLI/systemd user timer.
from fastapi import APIRouter, HTTPException
sync_router = APIRouter(prefix='/api/v1/integrations/folder-sync', tags=['integrations'])

@sync_router.get('/status')
def sync_status():
    try:
        config, _, _ = _load()
        return {'configured':True,'folder':config['folder'],'device_id':config['device_id']}
    except (ValueError, OSError, KeyError, TypeError):
        return {'configured':False}

@sync_router.post('/run')
def sync_run():
    try:
        return sync_once()
    except (ValueError, OSError, BlockingIOError) as exc:
        raise HTTPException(422, f'Синхронизация не выполнена: {str(exc)[:250]}') from exc
