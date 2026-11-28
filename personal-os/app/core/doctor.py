"""Read-only local diagnostic tool, without printing personal records or secrets.

Run: python -m app.core.doctor  (optional --json)
It does not upgrade, repair, rewrite or lock an existing database.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from app.core.db import database_path
from app.core.security import audit_storage

EXPECTED_SCHEMA='0008'


def check_database(path:Path):
    result={'exists':path.is_file(),'schema':None,'integrity':None,'foreign_keys_ok':None,'error':None}
    if path.is_symlink() or path.parent.is_symlink():
        result['error']='Недопустимая символическая ссылка'
        return result
    if not path.is_file():
        result['error']='База ещё не создана; первый запуск создаст её'
        return result
    try:
        # URI mode=ro never creates a new file and cannot write to a live database.
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2) as conn:
            integrity=conn.execute('PRAGMA quick_check').fetchone()[0]
            fk=conn.execute('PRAGMA foreign_key_check').fetchmany(10)
            version=conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version'").fetchone()
            schema=conn.execute('SELECT version_num FROM alembic_version').fetchone() if version else None
        result.update(integrity=(integrity=='ok'),foreign_keys_ok=not bool(fk),schema=(schema[0] if schema else None))
    except (sqlite3.DatabaseError,OSError) as exc:
        result['error']=type(exc).__name__
    return result


def run_diagnostics(path:Path):
    check=check_database(path)
    audit=audit_storage(path)
    sqlcipher=bool(importlib.util.find_spec('sqlcipher3') or importlib.util.find_spec('pysqlcipher3'))
    return {'database':check,'expected_schema':EXPECTED_SCHEMA,
            'file_permissions':{'healthy':audit['healthy'],'findings':audit['issues'][:20]},
            'optional':{'sqlcipher_driver_available':sqlcipher},
            'ready':bool(check['integrity'] and check['foreign_keys_ok'] and
                         check['schema']==EXPECTED_SCHEMA and audit['healthy']),
            'limitations':['SQLite plaintext unless encrypted externally','OAuth providers require account setup',
                           'No executable third-party plugin sandbox']}


def main():
    ap=argparse.ArgumentParser(description='Personal OS: проверка локальной базы и прав, без изменений файлов')
    ap.add_argument('--json',action='store_true',help='Результат в JSON')
    args=ap.parse_args()
    report=run_diagnostics(database_path())
    if args.json:print(json.dumps(report,ensure_ascii=False,indent=2))
    else:
        db=report['database']
        print('Personal OS — локальная диагностика (только чтение)')
        print('SQLite:', 'OK' if db['integrity'] else db['error'] or 'Ошибка')
        print('Связи:', 'OK' if db['foreign_keys_ok'] else 'Требуют проверки')
        print('Схема:',db['schema'] or 'не найдена')
        print('Права файлов:', 'OK' if report['file_permissions']['healthy'] else 'Требуют проверки')
        print('SQLCipher драйвер:', 'найден' if report['optional']['sqlcipher_driver_available'] else 'отсутствует')
        if not report['ready']:print('Проверьте детали командой --json, перед исправлениями сделайте backup.')
    return 0 if report['ready'] else 1

if __name__=='__main__':sys.exit(main())
