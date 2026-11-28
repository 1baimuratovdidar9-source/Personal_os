"""Declarative, local task/note templates. No dynamic imports or network access.

Only explicit CLI installation can write extension manifests. Installed manifests are
not executable. User confirmation is required before applying an action.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.db import database_path

MAX_BYTES = 32 * 1024
MAX_EXTENSIONS = 32
IDENT = re.compile(r"[a-z][a-z0-9_-]{2,39}\Z")


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(max_length=40)
    label: str = Field(min_length=1, max_length=80)
    kind: Literal['task', 'note']
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=5000)
    body: str = Field(default='', max_length=50000)
    priority: int = Field(default=2, ge=1, le=3)
    estimated_minutes: int = Field(default=30, ge=5, le=360)

    @field_validator('id')
    @classmethod
    def id_valid(cls, value):
        if not IDENT.fullmatch(value):
            raise ValueError('Используйте латинские буквы, цифры, _ и -')
        return value


class Manifest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: Literal[1]
    id: str = Field(max_length=40)
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=1, max_length=32)
    description: str = Field(default='', max_length=300)
    actions: list[Action] = Field(min_length=1, max_length=10)

    @field_validator('id')
    @classmethod
    def id_valid(cls, value):
        if not IDENT.fullmatch(value):
            raise ValueError('Недопустимый идентификатор расширения')
        return value

    @field_validator('actions')
    @classmethod
    def actions_unique(cls, values):
        if len({a.id for a in values}) != len(values):
            raise ValueError('Идентификаторы действий должны быть уникальными')
        return values


def extension_directory() -> Path:
    return database_path().parent / 'extensions'


def _secure_directory(directory: Path):
    if directory.is_symlink():
        raise ValueError('Каталог расширений не может быть символической ссылкой')
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError('Недопустимый каталог расширений')
    directory.chmod(0o700)


def parse_manifest(content: bytes) -> Manifest:
    if len(content) > MAX_BYTES:
        raise ValueError('Размер расширения превышает 32 КиБ')
    try:
        payload = json.loads(content)
        manifest = Manifest.model_validate(payload)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError('Некорректный манифест расширения') from exc
    return manifest


def _read_file(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('Разрешён только обычный JSON-файл без символических ссылок')
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('Слишком большой файл')
    with path.open('rb') as stream:
        return stream.read(MAX_BYTES + 1)


def install_manifest(source: Path, directory: Path | None = None) -> Manifest:
    manifest = parse_manifest(_read_file(source))
    target_dir = directory or extension_directory()
    _secure_directory(target_dir)
    if len(list(target_dir.glob('*.json'))) >= MAX_EXTENSIONS:
        raise ValueError('Установлено максимальное число расширений')
    target = target_dir / (manifest.id + '.json')
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            file.write(manifest.model_dump_json(indent=2))
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return manifest


def read_manifest(extension_id: str, directory: Path | None = None) -> Manifest | None:
    if not IDENT.fullmatch(extension_id):
        return None
    root = directory or extension_directory()
    if root.is_symlink():
        raise ValueError('Каталог расширений не может быть символической ссылкой')
    path = root / (extension_id + '.json')
    if not path.exists() and not path.is_symlink():
        return None
    manifest = parse_manifest(_read_file(path))
    if manifest.id != extension_id:
        raise ValueError('Имя файла не совпадает с идентификатором расширения')
    return manifest


def installed_manifests(directory: Path | None = None) -> tuple[list[Manifest], list[str]]:
    target_dir = directory or extension_directory()
    if not target_dir.exists():
        return [], []
    if target_dir.is_symlink() or not target_dir.is_dir():
        return [], ['Каталог расширений недоступен']
    result, failures = [], []
    for path in sorted(target_dir.glob('*.json'))[:MAX_EXTENSIONS]:
        try:
            manifest = read_manifest(path.stem, target_dir)
            if manifest is not None:
                result.append(manifest)
        except (ValueError, OSError):
            failures.append(path.name)
    return result, failures


def remove_manifest(extension_id: str, directory: Path | None = None):
    if not IDENT.fullmatch(extension_id):
        raise ValueError('Некорректный ID')
    root = directory or extension_directory()
    if root.is_symlink():
        raise ValueError('Каталог расширений не может быть символической ссылкой')
    path = root / (extension_id + '.json')
    if not path.exists() and not path.is_symlink():
        raise FileNotFoundError(extension_id)
    if path.is_symlink():
        raise ValueError('Символическая ссылка вместо манифеста')
    path.unlink()


def main():
    parser = argparse.ArgumentParser(description='Локальные декларативные расширения Personal OS (без выполнения кода)')
    sub = parser.add_subparsers(dest='cmd', required=True)
    ins = sub.add_parser('install', help='Установить проверенный JSON-манифест')
    ins.add_argument('file', type=Path)
    sub.add_parser('list', help='Список установленных расширений')
    rm = sub.add_parser('remove', help='Удалить расширение (не трогает созданные задачи)')
    rm.add_argument('id')
    args = parser.parse_args()
    try:
        if args.cmd == 'install':
            entry = install_manifest(args.file)
            print(f'Установлено (по умолчанию выключено): {entry.id} — {entry.name}')
        elif args.cmd == 'list':
            extensions, errors = installed_manifests()
            for entry in extensions:
                print(f'{entry.id}: {entry.name} ({entry.version})')
            for error in errors:
                print(f'Пропущен повреждённый файл: {error}')
        else:
            remove_manifest(args.id)
            print(f'Удалено: {args.id}')
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Ошибка: {exc}\n')


if __name__ == '__main__':
    main()
