"""Local, bounded, duplicate-safe flashcard CSV/TSV portability and review forecast.

Import never executes markup/scripts, changes card schedules, or replaces existing cards.
No connections to Anki or other online services are involved.
"""
import csv
import io
from datetime import timedelta
from fastapi import APIRouter, Request, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.flashcards.api import get, local_today, CardIn
from app.modules.flashcards.models import Deck, Card

router = APIRouter(prefix='/api/v1/flashcards', tags=['flashcards'])
FIELDS = ('front', 'back', 'note')
MAX_BYTES = 512 * 1024
MAX_ROWS = 1000

class CardImport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    content: str = Field(min_length=1, max_length=MAX_BYTES)


def _key(front: str, back: str) -> tuple[str, str]:
    return (' '.join(front.split()).casefold(), ' '.join(back.split()).casefold())


def _read(content: str) -> list[dict]:
    if len(content.encode('utf-8')) > MAX_BYTES:
        raise HTTPException(413, 'Файл превышает 512 КБ')
    raw = content.lstrip('\ufeff')
    # UTF-8 CSV with a header, or a simple tab-separated export.
    lines = raw.splitlines(keepends=True)
    if not lines:
        raise HTTPException(422, 'Пустой файл')
    if lines[0].startswith('#separator:tab'):
        lines = [line for line in lines if not line.startswith('#')]
        raw = ''.join(lines)
    first = raw.splitlines()[0] if raw.splitlines() else ''
    delimiter = '\t' if '\t' in first and (',' not in first or first.index('\t') < first.index(',')) else ','
    try:
        reader = csv.reader(io.StringIO(raw, newline=''), delimiter=delimiter, strict=True)
        records = []
        rows = iter(reader)
        header = next(rows, [])
        normalized = [v.strip().lower() for v in header]
        has_header = normalized in [['front', 'back'], list(FIELDS)]
        if delimiter == ',' and not has_header:
            raise ValueError('В CSV обязательны заголовки front,back,note (note необязателен)')
        if delimiter == '\t' and has_header:
            pass
        elif delimiter == '\t':
            records.append(header)
        for raw_row in rows:
            if not raw_row or all(not part.strip() for part in raw_row):
                continue
            records.append(raw_row)
            if len(records) > MAX_ROWS:
                raise HTTPException(413, f'Не более {MAX_ROWS} карточек за раз')
        if not records:
            raise ValueError('В файле нет карточек')
        validated = []
        for i, row in enumerate(records, start=1):
            if len(row) not in (2, 3):
                raise ValueError(f'Карточка {i}: требуется 2 или 3 столбца')
            try:
                card = CardIn.model_validate({'front': row[0], 'back': row[1], 'note': row[2] if len(row) == 3 else ''})
            except Exception as exc:
                raise ValueError(f'Карточка {i}: пустая сторона или слишком длинный текст') from exc
            validated.append(card.model_dump())
        return validated
    except HTTPException:
        raise
    except (csv.Error, ValueError, UnicodeError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _plan(db: Session, deck_id: str, rows: list[dict]):
    existing = {_key(front, back) for front, back in db.execute(select(Card.front, Card.back).where(Card.deck_id == deck_id))}
    seen = set(existing)
    new = []
    duplicates = 0
    for row in rows:
        key = _key(row['front'], row['back'])
        if key in seen:
            duplicates += 1
        else:
            seen.add(key)
            new.append(row)
    return new, duplicates


@router.post('/decks/{deck_id}/import/preview')
def preview(deck_id: str, body: CardImport, request: Request):
    rows = _read(body.content)
    with Session(request.app.state.engine) as db:
        get(db, Deck, deck_id)
        new, duplicates = _plan(db, deck_id, rows)
    return {'total': len(rows), 'importable': len(new), 'duplicates': duplicates, 'examples': new[:5]}


@router.post('/decks/{deck_id}/import')
def do_import(deck_id: str, body: CardImport, request: Request):
    rows = _read(body.content)
    with Session(request.app.state.engine) as db:
        get(db, Deck, deck_id)
        new, duplicates = _plan(db, deck_id, rows)
        day = local_today(db).isoformat()
        db.add_all(Card(deck_id=deck_id, due_on=day, **row) for row in new)
        db.commit()  # all-or-nothing; do not reset schedule on duplicate records
    return {'total': len(rows), 'imported': len(new), 'duplicates': duplicates}


@router.get('/decks/{deck_id}/export.csv')
def export(deck_id: str, request: Request):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\r\n')
    writer.writerow(FIELDS)
    with Session(request.app.state.engine) as db:
        get(db, Deck, deck_id)
        for card in db.scalars(select(Card).where(Card.deck_id == deck_id).order_by(Card.created_at)):
            def safe(value):
                # Spreadsheet applications can evaluate cells beginning with formula characters.
                value = str(value)
                return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value
            writer.writerow([safe(card.front), safe(card.back), safe(card.note)])
    return Response('\ufeff' + buffer.getvalue(), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': 'attachment; filename="personal-os-flashcards.csv"'})


@router.get('/forecast')
def forecast(request: Request, days: int = Query(14, ge=1, le=30)):
    with Session(request.app.state.engine) as db:
        today = local_today(db)
        end = (today + timedelta(days=days-1)).isoformat()
        counts = dict(db.execute(select(Card.due_on, func.count()).where(Card.due_on <= end).group_by(Card.due_on)).all())
    overdue = sum(n for d, n in counts.items() if d < today.isoformat())
    points = [{'day': (today + timedelta(days=i)).isoformat(),
               'due': counts.get((today + timedelta(days=i)).isoformat(), 0) + (overdue if i == 0 else 0)}
              for i in range(days)]
    return {'today': today.isoformat(), 'overdue': overdue, 'days': points}
