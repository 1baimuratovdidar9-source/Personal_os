"""Local permission audit for the Personal OS data directory.

This does not provide encryption. It checks *only* the known app-owned files;
repair never traverses symlinks or accepts a path from the HTTP client.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix='/api/v1/security', tags=['security'])

# App-generated file formats; arbitrary files in the user's data directory
# must not be silently changed by this feature.
BACKUP_SUFFIXES = ('.zip', '.posbackup')


def _targets(database: Path):
    root = database.parent
    yield 'data_dir', root, 0o700
    yield 'database', database, 0o600
    for suffix in ('-wal', '-shm'):
        yield 'database_sidecar', Path(str(database) + suffix), 0o600
    yield 'auth', root / 'auth.json', 0o600
    # Shared-folder sync passphrase is especially sensitive: do not omit it.
    for filename in ('folder_sync.passphrase','folder_sync.json',
                     'folder_sync_export.sha256','folder_sync_extended_export.sha256','folder_sync_complete_export.sha256',
                     'folder_sync.lock'):
        yield 'sync_state', root / filename, 0o600
    backups = root / 'backups'
    yield 'backup_dir', backups, 0o700
    if backups.is_dir() and not backups.is_symlink():
        # Bounded walk of known backup files; do not follow nested directories.
        for idx, entry in enumerate(sorted(backups.iterdir())):
            if idx >= 1000:
                break
            if entry.name.startswith('personal-os-') and entry.suffix in BACKUP_SUFFIXES:
                yield 'backup', entry, 0o600


def audit_storage(database: Path) -> dict:
    findings = []
    checked = 0
    for kind, path, expected in _targets(database):
        try:
            st = path.lstat()
        except FileNotFoundError:
            continue
        checked += 1
        if stat.S_ISLNK(st.st_mode):
            findings.append({'kind': kind, 'name': path.name, 'issue': 'Символическая ссылка вместо файла или каталога', 'repairable': False})
            continue
        is_dir = kind.endswith('_dir')
        if (is_dir and not stat.S_ISDIR(st.st_mode)) or (not is_dir and not stat.S_ISREG(st.st_mode)):
            findings.append({'kind': kind, 'name': path.name, 'issue': 'Неожиданный тип объекта', 'repairable': False})
            continue
        if hasattr(os, 'getuid') and st.st_uid != os.getuid():
            findings.append({'kind': kind, 'name': path.name, 'issue': 'Файл принадлежит другому пользователю', 'repairable': False})
            continue
        mode = stat.S_IMODE(st.st_mode)
        # Flag group/other access; do not alter stricter owner permissions.
        if mode & 0o077:
            findings.append({'kind': kind, 'name': path.name,
                             'issue': f'Доступ посторонних пользователей (права {mode:03o})',
                             'repairable': True, 'expected': f'{expected:03o}'})
    return {'healthy': not findings, 'checked': checked, 'issues': findings,
            'encrypted_database': False,
            'warning': 'Проверка прав не шифрует SQLite. Другие процессы твоего пользователя могут читать данные.'}


def repair_storage(database: Path) -> dict:
    before = audit_storage(database)
    repaired = []
    # Only app-owned objects from an allowlist, with no symlinks and a fresh lstat.
    for kind, path, expected in _targets(database):
        if not any(item['kind'] == kind and item['name'] == path.name and item['repairable']
                   for item in before['issues']):
            continue
        try:
            st = path.lstat()
            if stat.S_ISLNK(st.st_mode) or (hasattr(os, 'getuid') and st.st_uid != os.getuid()):
                continue
            if kind.endswith('_dir') and not stat.S_ISDIR(st.st_mode):
                continue
            if not kind.endswith('_dir') and not stat.S_ISREG(st.st_mode):
                continue
            # Restrict group/other while retaining existing owner bits, ensuring
            # the private directory stays traversable by its owner.
            owner_bits = stat.S_IMODE(st.st_mode) & 0o700
            os.chmod(path, owner_bits or expected, follow_symlinks=False)
            repaired.append(path.name)
        except OSError:
            pass
    after = audit_storage(database)
    after['repaired'] = repaired
    return after


@router.get('/audit')
def get_audit(request: Request):
    return audit_storage(request.app.state.db_path)


@router.post('/repair')
def fix_permissions(request: Request):
    try:
        return repair_storage(request.app.state.db_path)
    except OSError as exc:
        raise HTTPException(500, 'Не удалось исправить права файлов') from exc
