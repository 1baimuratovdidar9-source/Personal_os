"""Bounded SQLite housekeeping for local machines; never VACUUM automatically."""
import sqlite3
from pathlib import Path

from fastapi import APIRouter, Request, HTTPException

router = APIRouter(prefix='/api/v1/maintenance', tags=['maintenance'])

def _snapshot(path: Path):
    try:
        with sqlite3.connect(f'file:{path}?mode=ro',uri=True,timeout=3) as db:
            page_size=db.execute('PRAGMA page_size').fetchone()[0]
            page_count=db.execute('PRAGMA page_count').fetchone()[0]
            unused=db.execute('PRAGMA freelist_count').fetchone()[0]
        wal=Path(str(path)+'-wal')
        return {'database_bytes':path.stat().st_size,
                'wal_bytes':wal.stat().st_size if wal.is_file() and not wal.is_symlink() else 0,
                'pages':page_count,'unused_pages':unused,
                'estimated_reusable_bytes':unused*page_size,
                'encrypted_database':False}
    except (OSError,sqlite3.DatabaseError) as exc:
        raise HTTPException(500, 'Не удалось получить состояние базы') from exc

@router.get('/status')
def status(request: Request):
    return _snapshot(request.app.state.db_path)

@router.post('/optimize')
def optimize(request: Request):
    """Refresh planner statistics; avoids VACUUM and full blocking checkpoints."""
    path=request.app.state.db_path
    try:
        with sqlite3.connect(path,timeout=3) as db:
            db.execute('PRAGMA optimize')
            # Deliberately no VACUUM, integrity changes or automatic deletion.
    except (OSError,sqlite3.DatabaseError) as exc:
        raise HTTPException(503, 'Оптимизация SQLite сейчас недоступна') from exc
    return {'optimized':True,'status':_snapshot(path)}
