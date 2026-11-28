"""Cross-process per-database lock for the single-user Personal OS server.

Hold it for the full API lifespan; prevent two servers from touching the
same SQLite storage or starting concurrent migrations. Does not prevent an
external SQLite editor or a manually started CLI utility from writing.
"""
from contextlib import contextmanager
from pathlib import Path
import fcntl
import os
import stat


@contextmanager
def exclusive_instance(database: Path):
    database = Path(database)
    parent = database.parent
    if parent.is_symlink() or database.is_symlink():
        raise RuntimeError('Недопустимая ссылка на каталог или базу')
    parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock_path = parent / (database.name + '.instance.lock')
    if lock_path.is_symlink():
        raise RuntimeError('Недопустимая ссылка на файл блокировки')
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    acquired = False
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError('Файл блокировки не является обычным файлом')
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except BlockingIOError as exc:
            raise RuntimeError('Personal OS уже использует эту базу данных') from exc
        yield
    finally:
        if acquired:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
