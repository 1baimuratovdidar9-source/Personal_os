import os
import sqlite3
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase
from alembic.config import Config
from alembic import command

ROOT = Path(__file__).resolve().parents[2]
class Base(DeclarativeBase):
    pass

def database_path():
    default = Path(os.environ.get('XDG_DATA_HOME', Path.home()/'.local/share'))/'personal-os'/'personal.sqlite3'
    return Path(os.path.abspath(Path(os.environ.get('PERSONAL_OS_DB', default)).expanduser()))

def initialize(path):
    # Refuse indirect writes to a different file through a symlink.
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('База данных или каталог Personal OS не должны быть символическими ссылками')
    # Before an Alembic upgrade, create a verified snapshot of the *old* schema.
    # A failed backup deliberately stops the upgrade: user data takes priority.
    if path.exists() and path.stat().st_size:
        with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as existing:
            has_revision = existing.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
            ).fetchone()
            revision = existing.execute('SELECT version_num FROM alembic_version').fetchone() if has_revision else None
        if revision and revision[0] != '0008':
            from app.core.backup import create_backup
            create_backup(path, path.parent / 'backups')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    cfg = Config(str(ROOT/'alembic.ini'))
    cfg.set_main_option('script_location', str(ROOT/'migrations'))
    cfg.attributes['db_path'] = path
    command.upgrade(cfg, 'head')
    engine = create_engine('sqlite://', creator=lambda: __import__('sqlite3').connect(path, check_same_thread=False))
    @event.listens_for(engine, 'connect')
    def configure(conn, _):
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA busy_timeout=5000')
        # WAL allows readers to proceed during writes; backup uses SQLite backup API.
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA secure_delete=ON')
    return engine
