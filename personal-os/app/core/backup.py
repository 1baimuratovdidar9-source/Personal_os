"""Consistent local snapshots; restoration always targets a new database file."""
import argparse, base64, binascii, getpass, hashlib, json, os, re, sqlite3, tempfile, zipfile
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import FileResponse
from .db import database_path

# AES-GCM ciphertext is authenticated; scrypt slows offline password guessing.
# The limits avoid memory exhaustion on laptops with 8 GB RAM.
MAX_ENCRYPTED_SOURCE = 128 * 1024 * 1024  # encrypted copies up to 128 MiB compressed
MAX_ENCRYPTED_PAYLOAD = MAX_ENCRYPTED_SOURCE + 32
FORMAT_AAD = b"PERSONAL-OS-SECURE-BACKUP-v1\x00"
BACKUP_PATTERN = re.compile(r"personal-os-\d{8}-\d{6}-[a-f0-9]{8}\.(?:zip|posbackup)")

class BackupVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    password: str | None = Field(default=None, max_length=1024)

class EncryptedBackupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=12, max_length=1024)

def _password(password: str) -> None:
    if not isinstance(password, str) or not (12 <= len(password) <= 1024) or not password.strip():
        raise ValueError("Пароль должен содержать от 12 до 1024 символов")

def _secure_key(password: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))

def create_encrypted_backup(source: Path, directory: Path, password: str) -> Path:
    """Make a self-contained authenticated backup; transient plaintext is private and cleaned."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    _password(password)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".secure-backup-", dir=directory) as tmp:
        plain = create_backup(source, Path(tmp))
        if plain.stat().st_size > MAX_ENCRYPTED_SOURCE:
            raise ValueError("Для шифрования размер копии должен быть не более 128 МиБ")
        payload = plain.read_bytes()
        salt, nonce = os.urandom(16), os.urandom(12)
        metadata = {"format": 2, "cipher": "AES-256-GCM", "kdf": "scrypt-32768-8-1",
                    "salt": base64.b64encode(salt).decode("ascii"),
                    "nonce": base64.b64encode(nonce).decode("ascii")}
        meta_bytes = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("ascii")
        encrypted = AESGCM(_secure_key(password, salt)).encrypt(nonce, payload, FORMAT_AAD + meta_bytes)
        target = directory / (plain.stem + ".posbackup")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as out, zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as z:
                z.writestr("metadata.json", meta_bytes)
                z.writestr("payload.enc", encrypted)
        except Exception:
            target.unlink(missing_ok=True)
            raise
    return target

def restore_encrypted_backup(archive: Path, target: Path, password: str) -> Path:
    """Decrypt and validate into a NEW target; never overwrite an existing database."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    _password(password)
    with zipfile.ZipFile(archive) as z:
        if sorted(z.namelist()) != ["metadata.json", "payload.enc"]:
            raise ValueError("Неверное содержимое зашифрованной копии")
        if z.getinfo("metadata.json").file_size > 1024 or z.getinfo("payload.enc").file_size > MAX_ENCRYPTED_PAYLOAD:
            raise ValueError("Слишком большая зашифрованная копия")
        meta_bytes = z.read("metadata.json")
        try:
            m = json.loads(meta_bytes)
        except (ValueError, UnicodeDecodeError) as e:
            raise ValueError('Повреждены данные о шифровании') from e
        if not isinstance(m, dict) or set(m) != {"format", "cipher", "kdf", "salt", "nonce"} or \
           (m["format"], m["cipher"], m["kdf"]) != (2, "AES-256-GCM", "scrypt-32768-8-1"):
            raise ValueError("Неподдерживаемый формат шифрования")
        try:
            salt = base64.b64decode(m["salt"], validate=True)
            nonce = base64.b64decode(m["nonce"], validate=True)
        except (ValueError, TypeError, binascii.Error) as e:
            raise ValueError("Повреждены параметры шифрования") from e
        if len(salt) != 16 or len(nonce) != 12:
            raise ValueError("Неверные параметры шифрования")
        try:
            decrypted = AESGCM(_secure_key(password, salt)).decrypt(nonce, z.read("payload.enc"), FORMAT_AAD + meta_bytes)
        except InvalidTag as e:
            raise ValueError("Неверный пароль или повреждённая копия") from e
    target = target.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=target.parent) as tmp:
        temporary_archive = Path(tmp) / "verified.zip"
        temporary_archive.write_bytes(decrypted)
        temporary_archive.chmod(0o600)
        return restore_backup(temporary_archive, target)

router=APIRouter(prefix='/api/v1/backups',tags=['backups'])

def validate(path):
    with sqlite3.connect(path) as db:
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:raise ValueError('Повреждённая база')
        if db.execute('PRAGMA foreign_key_check').fetchone():raise ValueError('Нарушены связи базы')
        revision=db.execute('SELECT version_num FROM alembic_version').fetchone()[0]
        if revision not in ('0001','0002','0003','0004','0005','0006','0007','0008'):raise ValueError('Неподдерживаемая версия схемы')
        return revision

def create_backup(source, directory):
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    name='personal-os-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8]+'.zip'
    target=directory/name
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        snapshot=Path(tmp)/'personal.sqlite3'
        with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(snapshot) as dst:src.backup(dst)
        revision=validate(snapshot)
        manifest={'format':1,'schema':revision,'created_at':datetime.now(timezone.utc).isoformat(),'sha256':hashlib.sha256(snapshot.read_bytes()).hexdigest()}
        fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'wb') as f, zipfile.ZipFile(f,'w',compression=zipfile.ZIP_DEFLATED) as z:
                z.write(snapshot,'personal.sqlite3');z.writestr('manifest.json',json.dumps(manifest,indent=2))
        except Exception:
            target.unlink(missing_ok=True);raise
    return target

def restore_backup(archive,target):
    target=target.expanduser().resolve();target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    if target.exists() or any(Path(str(target)+s).exists() for s in ('-wal','-shm','-journal')):raise ValueError('Файл назначения уже существует. Выберите новое имя.')
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        if sorted(z.namelist())!=['manifest.json','personal.sqlite3']:raise ValueError('Неверное содержимое копии')
        if z.getinfo('manifest.json').file_size>10000 or z.getinfo('personal.sqlite3').file_size>1024**3:raise ValueError('Слишком большая копия')
        m=json.loads(z.read('manifest.json'))
        if not isinstance(m,dict) or m.get('format')!=1:raise ValueError('Неподдерживаемый формат копии')
        snapshot=Path(tmp)/'snapshot.sqlite3'
        digest=hashlib.sha256();copied=0
        with z.open('personal.sqlite3') as src, snapshot.open('wb') as dst:
            while block:=src.read(1024*1024):
                copied+=len(block)
                if copied>1024**3:raise ValueError('Слишком большая копия')
                digest.update(block);dst.write(block)
        snapshot.chmod(0o600)
        if digest.hexdigest()!=m.get('sha256'):raise ValueError('Контрольная сумма не совпадает')
        if validate(snapshot)!=m.get('schema'):raise ValueError('Версия схемы не совпадает')
        os.link(snapshot,target) # atomic, fails if another process created target
    return target

def verify_stored_backup(archive: Path, password: str | None = None) -> dict:
    """Verify a saved archive by restoring ONLY to a temporary DB, never active DB."""
    if archive.is_symlink() or not archive.is_file():
        raise ValueError('Копия не найдена')
    with tempfile.TemporaryDirectory(prefix='.verify-backup-', dir=archive.parent) as tmp:
        target = Path(tmp) / 'verified.sqlite3'
        if archive.suffix == '.posbackup':
            if password is None:
                raise ValueError('Укажите пароль зашифрованной копии')
            restore_encrypted_backup(archive, target, password)
        elif archive.suffix == '.zip':
            restore_backup(archive, target)
        else:
            raise ValueError('Неподдерживаемый формат копии')
        return {'valid': True, 'encrypted': archive.suffix == '.posbackup',
                'schema': validate(target), 'size_bytes': target.stat().st_size}


@router.post('/verify')
def verify_saved(body: BackupVerifyRequest, request: Request):
    if not BACKUP_PATTERN.fullmatch(body.name):
        raise HTTPException(422, 'Недопустимое имя резервной копии')
    archive = request.app.state.db_path.parent / 'backups' / body.name
    try:
        return verify_stored_backup(archive, body.password)
    except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile,
            KeyError, TypeError, UnicodeDecodeError) as exc:
        raise HTTPException(422, 'Копия повреждена, пароль неверен или формат не поддерживается') from exc


@router.post('/encrypted')
def create_encrypted(body: EncryptedBackupRequest, request: Request):
    try:
        path = create_encrypted_backup(request.app.state.db_path, request.app.state.db_path.parent / 'backups', body.password)
    except (OSError, sqlite3.Error, ValueError) as e:
        raise HTTPException(500, 'Не удалось создать зашифрованную копию') from e
    return {'name':path.name, 'size':path.stat().st_size, 'encrypted':True}

@router.get('/health')
def storage_health(request: Request):
    path = request.app.state.db_path
    try:
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
            quick = db.execute('PRAGMA quick_check').fetchone()
            foreign = db.execute('PRAGMA foreign_key_check').fetchone()
            schema = db.execute('SELECT version_num FROM alembic_version').fetchone()
        return {'healthy':quick == ('ok',) and foreign is None, 'schema':schema[0] if schema else None,
                'size_bytes':path.stat().st_size, 'encrypted_database':False}
    except (OSError, sqlite3.Error):
        return {'healthy':False, 'schema':None, 'size_bytes':None, 'encrypted_database':False}

@router.post('')
def create(request:Request):
    try:path=create_backup(request.app.state.db_path,request.app.state.db_path.parent/'backups')
    except (OSError,sqlite3.Error,ValueError) as e:raise HTTPException(500,'Не удалось создать резервную копию') from e
    return {'name':path.name,'size':path.stat().st_size}
@router.get('')
def list_backups(request:Request):
    directory=request.app.state.db_path.parent/'backups'
    return [{'name':p.name, 'size':p.stat().st_size, **({'encrypted':True} if p.suffix=='.posbackup' else {})}
            for p in sorted(directory.glob('personal-os-*'), reverse=True)
            if p.is_file() and not p.is_symlink() and BACKUP_PATTERN.fullmatch(p.name)]
@router.get('/{name}')
def download(name:str,request:Request):
    if not BACKUP_PATTERN.fullmatch(name):raise HTTPException(404,'Копия не найдена')
    path=request.app.state.db_path.parent/'backups'/name
    if not path.is_file() or path.is_symlink():raise HTTPException(404,'Копия не найдена')
    return FileResponse(path,filename=name,media_type='application/zip')

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='cmd',required=True)
    c=sub.add_parser('create');c.add_argument('--directory',type=Path);c.add_argument('--encrypt',action='store_true',help='Шифровать копию паролем')
    r=sub.add_parser('restore');r.add_argument('archive',type=Path);r.add_argument('--target',type=Path,required=True)
    v=sub.add_parser('verify');v.add_argument('archive',type=Path)
    a=p.parse_args()
    try:
        if a.cmd=='create' and a.encrypt:
            secret=getpass.getpass('Пароль (от 12 символов): ')
            if secret != getpass.getpass('Повтори пароль: '):raise ValueError('Пароли не совпадают')
            output=create_encrypted_backup(database_path(),a.directory or database_path().parent/'backups',secret)
        elif a.cmd=='create':
            output=create_backup(database_path(),a.directory or database_path().parent/'backups')
        elif a.cmd=='verify':
            output=verify_stored_backup(a.archive,getpass.getpass('Пароль копии: ') if a.archive.suffix=='.posbackup' else None)
        elif a.archive.suffix=='.posbackup':
            output=restore_encrypted_backup(a.archive,a.target,getpass.getpass('Пароль копии: '))
        else:
            output=restore_backup(a.archive,a.target)
        print(output)
    except (ValueError,OSError,sqlite3.Error,zipfile.BadZipFile,KeyError,TypeError) as e:p.exit(1,f'Ошибка: {e}\n')
if __name__=='__main__':main()
