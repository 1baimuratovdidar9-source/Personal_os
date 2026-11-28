"""Bounded, opt-in Google Drive v3 resumable upload of encrypted local backups.

No refresh token or session URI is persisted. A failed upload leaves the local
encrypted backup untouched. Never follow server-supplied redirects or arbitrary
session hosts. The caller explicitly requests this remote operation.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx

UPLOAD_URL = 'https://www.googleapis.com/upload/drive/v3/files'
CHUNK_SIZE = 1024 * 1024  # Multiple of Drive's 256 KiB requirement.
MAX_UPLOAD = 128 * 1024 * 1024
MAX_ATTEMPTS = 4


class UploadError(ValueError):
    pass


def _session_url(value: str) -> str:
    """Accept only the Drive upload endpoint to prevent a token-leaking SSRF."""
    if not isinstance(value, str) or not 0 < len(value) <= 4096:
        raise UploadError('Invalid Drive session URL')
    url = urlsplit(value)
    if (url.scheme != 'https' or url.hostname != 'www.googleapis.com' or
        url.username or url.password or url.port not in (None, 443) or
        url.fragment or url.path != '/upload/drive/v3/files' or
        not url.query):
        raise UploadError('Unexpected Drive upload host')
    return value


def _uploaded_id(response: httpx.Response) -> str:
    if len(response.content) > 64 * 1024:
        raise UploadError('Invalid Drive response size')
    value = response.json()
    identifier = value.get('id') if isinstance(value, dict) else None
    if not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9_-]{10,128}', identifier):
        raise UploadError('Drive did not confirm file ID')
    return identifier


def _position(response: httpx.Response, size: int) -> int:
    """Return next byte according to the Drive 308 Range response."""
    if response.status_code != 308:
        raise UploadError('Expected resumable status')
    header = response.headers.get('range')
    if not header:
        return 0
    match = re.fullmatch(r'bytes=0-(\d+)', header.strip())
    if not match:
        raise UploadError('Invalid Drive received range')
    n = int(match.group(1)) + 1
    if n < 0 or n >= size:
        raise UploadError('Drive received range exceeds file size')
    return n


async def upload_encrypted_file(path: Path, token: str, metadata: dict) -> dict:
    """Upload with bounded retries and server-confirmed byte offsets.

    Only metadata and ciphertext are transmitted. A new remote file is created
    on each explicit invocation; this routine never updates existing files.
    """
    size = path.stat().st_size
    if not path.is_file() or path.is_symlink() or size < 1 or size > MAX_UPLOAD:
        raise UploadError('Encrypted backup exceeds supported size')
    if path.suffix != '.posbackup':
        raise UploadError('Only encrypted backup archives are supported')
    headers = {'Authorization': 'Bearer ' + token,
               'Content-Type': 'application/json; charset=UTF-8',
               'X-Upload-Content-Type': 'application/octet-stream',
               'X-Upload-Content-Length': str(size)}
    async with httpx.AsyncClient(timeout=50, follow_redirects=False) as client:
        begin = await client.post(UPLOAD_URL,
                                  params={'uploadType': 'resumable', 'fields': 'id,name,mimeType,size'},
                                  headers=headers, json=metadata)
        begin.raise_for_status()
        if begin.status_code != 200:
            raise UploadError('Drive session was not initialized')
        session = _session_url(begin.headers.get('Location', ''))
        offset = 0
        failures = 0
        with path.open('rb') as source:
            while offset < size:
                source.seek(offset)
                data = source.read(min(CHUNK_SIZE, size - offset))
                if not data:
                    raise UploadError('Backup changed during upload')
                end = offset + len(data) - 1
                try:
                    response = await client.put(session, content=data,
                        headers={'Content-Type': 'application/octet-stream',
                                 'Content-Range': f'bytes {offset}-{end}/{size}'})
                except httpx.TransportError:
                    response = None
                if response is not None and response.status_code in (200, 201):
                    return {'id': _uploaded_id(response), 'size_bytes': size, 'resumable': True}
                if response is not None and response.status_code == 308:
                    next_offset = _position(response, size)
                    if next_offset > offset:
                        offset = next_offset
                        failures = 0
                        continue
                elif response is not None and response.status_code not in (500, 502, 503, 504):
                    response.raise_for_status()
                    raise UploadError('Drive upload rejected')
                failures += 1
                if failures >= MAX_ATTEMPTS:
                    raise UploadError('Drive did not confirm upload progress')
                # An interrupted request may have reached Google. Check its
                # accepted position rather than sending duplicate bytes.
                try:
                    status = await client.put(session, content=b'',
                        headers={'Content-Range': f'bytes */{size}', 'Content-Length': '0'})
                except httpx.TransportError:
                    continue
                if status.status_code in (200, 201):
                    return {'id': _uploaded_id(status), 'size_bytes': size, 'resumable': True}
                if status.status_code == 308:
                    offset = _position(status, size)
                elif status.status_code not in (500, 502, 503, 504):
                    status.raise_for_status()
                    raise UploadError('Drive resumable session expired')
        raise UploadError('Drive upload ended without confirmation')
