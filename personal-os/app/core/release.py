"""Safe pre-release check and optional encrypted snapshot.

Usage:
    python -m app.core.release check
    python -m app.core.release prepare

No database migration or overwrite happens in this CLI. 'prepare' prompts
for a password, verifies the resulting snapshot in a temporary directory and
refuses to continue on corruption. No secrets are printed or saved.
"""
from __future__ import annotations

import argparse
import getpass
import json
import sqlite3
import sys
from pathlib import Path

from app.core.backup import create_encrypted_backup, verify_stored_backup
from app.core.db import database_path
from app.core.doctor import check_database
from app.core.security import audit_storage

SUPPORTED = {f'{i:04d}' for i in range(1, 9)}


def assess(path: Path) -> dict:
    if path.is_symlink() or path.parent.is_symlink():
        return {'ready': False, 'new_install': False, 'message': 'Недопустимая ссылка на базу'}
    if not path.exists():
        return {'ready': True, 'new_install': True, 'message': 'Новая установка; базы ещё нет'}
    check = check_database(path)
    audit = audit_storage(path)
    ready = bool(check['integrity'] and check['foreign_keys_ok'] and
                 check['schema'] in SUPPORTED and audit['healthy'])
    return {'ready': ready, 'new_install': False, 'schema': check['schema'],
            'integrity_ok': check['integrity'], 'foreign_keys_ok': check['foreign_keys_ok'],
            'permissions_ok': audit['healthy'],
            'message': 'База проверена' if ready else 'Требуется исправить проблемы до обновления'}


def prepare(path: Path, password: str) -> dict:
    state = assess(path)
    if not state['ready']:
        raise ValueError('Сначала исправьте ошибки диагностики')
    if state['new_install']:
        return {'ready': True, 'new_install': True, 'backup': None}
    if len(password) < 12:
        raise ValueError('Пароль должен содержать не менее 12 символов')
    archive = create_encrypted_backup(path, path.parent / 'backups', password)
    verified = verify_stored_backup(archive, password)
    if not verified['encrypted'] or verified['schema'] != state['schema']:
        raise ValueError('Проверка резервной копии не прошла')
    return {'ready': True, 'new_install': False, 'backup': str(archive),
            'backup_verified': True, 'schema': verified['schema']}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Personal OS: безопасная проверка перед обновлением')
    parser.add_argument('action', choices=['check', 'prepare'])
    args = parser.parse_args(argv)
    path = database_path()
    try:
        if args.action == 'check':
            report = assess(path)
        else:
            state = assess(path)
            if not state['ready'] or state['new_install']:
                report = state
            else:
                password = getpass.getpass('Пароль новой зашифрованной копии: ')
                if password != getpass.getpass('Повтори пароль: '):
                    raise ValueError('Пароли не совпадают')
                report = prepare(path, password)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print('Проверка остановлена: ' + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['ready'] else 1


if __name__ == '__main__':
    sys.exit(main())
