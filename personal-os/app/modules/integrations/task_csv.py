"""Offline task CSV bridge, atomic imports and duplicate-safe previews."""
import csv
import io
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.api import NewTask
from app.modules.tasks.models import Task, now

router = APIRouter(prefix='/api/v1/integrations/tasks', tags=['integrations'])
FIELDS = ('title', 'description', 'status', 'priority', 'estimated_minutes', 'due_date')
MAX_BYTES = 512 * 1024
MAX_ROWS = 500
STATUSES = {'pending', 'in_progress', 'completed', 'archived'}


class ImportText(BaseModel):
    model_config = ConfigDict(extra='forbid')
    content: str = Field(min_length=1, max_length=MAX_BYTES)


def _normalize(title: str, due: date | None) -> tuple[str, str]:
    return (' '.join(title.split()).casefold(), due.isoformat() if due else '')


def _rows(content: str) -> list[dict]:
    if len(content.encode('utf-8')) > MAX_BYTES:
        raise HTTPException(413, 'CSV превышает 512 КБ')
    text = content.lstrip('\ufeff')
    try:
        reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError('Неверная строка заголовков CSV')
        if set(reader.fieldnames) != set(FIELDS):
            raise ValueError('Нужны столбцы: ' + ', '.join(FIELDS))
        records = []
        for line_number, raw in enumerate(reader, start=2):
            if line_number > MAX_ROWS + 1:
                raise HTTPException(413, f'Не более {MAX_ROWS} задач за один импорт')
            if None in raw or any(v is None for v in raw.values()):
                raise ValueError(f'Строка {line_number}: неправильное количество столбцов')
            status = raw['status'].strip() or 'pending'
            if status not in STATUSES:
                raise ValueError(f'Строка {line_number}: неизвестный статус')
            try:
                task = NewTask.model_validate({
                    'title': raw['title'],
                    'description': raw['description'],
                    'priority': raw['priority'].strip() or '2',
                    'estimated_minutes': raw['estimated_minutes'].strip() or '30',
                    'due_date': raw['due_date'].strip() or None,
                })
            except ValidationError as e:
                raise ValueError(f'Строка {line_number}: проверь название, дату, приоритет и длительность') from e
            records.append({'data': task.model_dump(), 'status': status})
        return records
    except HTTPException:
        raise
    except (csv.Error, ValueError, UnicodeError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _plan(session: Session, rows: list[dict]):
    existing = {_normalize(title, due) for title, due in session.execute(select(Task.title, Task.due_date))}
    seen = set(existing)
    selected, duplicates = [], 0
    for row in rows:
        data = row['data']
        key = _normalize(data['title'], data['due_date'])
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        selected.append(row)
    return selected, duplicates


@router.get('.csv')
def export_tasks(request: Request):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator='\r\n')
    writer.writeheader()
    with Session(request.app.state.engine) as session:
        for item in session.scalars(select(Task).order_by(Task.created_at)):
            # Excel and similar programs can execute spreadsheet formula cells.
            def safe(text):
                text = str(text)
                return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text
            writer.writerow({'title': safe(item.title), 'description': safe(item.description),
                             'status': item.status, 'priority': item.priority,
                             'estimated_minutes': item.estimated_minutes,
                             'due_date': item.due_date.isoformat() if item.due_date else ''})
    return Response('\ufeff' + output.getvalue(), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': 'attachment; filename="personal-os-tasks.csv"'})


@router.post('/preview')
def preview_tasks(body: ImportText, request: Request):
    rows = _rows(body.content)
    with Session(request.app.state.engine) as session:
        selected, duplicates = _plan(session, rows)
    return {'total': len(rows), 'importable': len(selected), 'duplicates': duplicates,
            'examples': [{'title': row['data']['title'], 'due_date': row['data']['due_date'],
                          'status': row['status']} for row in selected[:10]]}


@router.post('/import')
def import_tasks(body: ImportText, request: Request):
    rows = _rows(body.content)
    with Session(request.app.state.engine) as session:
        selected, duplicates = _plan(session, rows)
        for row in selected:
            task = Task(**row['data'], status=row['status'])
            if row['status'] == 'completed':
                task.completed_at = now()
            if row['status'] == 'archived':
                task.archived_at = now()
            session.add(task)
        session.commit()  # whole batch or nothing
    return {'total': len(rows), 'imported': len(selected), 'duplicates': duplicates}
