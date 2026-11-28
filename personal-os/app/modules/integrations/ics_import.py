"""Local ICS import with explicitly bounded daily/weekly recurrence expansion.

No remote fetches. Unsupported recurrence rules are reported and skipped, not
silently misinterpreted. Import requires a second user confirmation in the UI.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from uuid import uuid5, NAMESPACE_URL
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.datetime_utils import bounds, stamp
from app.modules.calendar.api import verify_unoccupied
from app.modules.calendar.models import CalendarEvent
from app.modules.settings.api import get

router = APIRouter(prefix='/api/v1/integrations/calendar', tags=['integrations'])
MAX_ICS_CHARACTERS = 512 * 1024
MAX_EVENTS = 200  # VEVENT source records
MAX_OCCURRENCES = 366  # per VEVENT
MAX_EXPANDED_EVENTS = 1500  # total occurrences per import
MAX_HORIZON_DAYS = 730
WEEKDAYS = {'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6}


class ICSBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    content: str = Field(min_length=1, max_length=MAX_ICS_CHARACTERS)


def _unescape(s: str) -> str:
    return (s.replace('\\n', '\n').replace('\\N', '\n').replace('\\,', ',')
            .replace('\\;', ';').replace('\\\\', '\\'))


def _decode_date(value: str, key: str, default_zone: str) -> datetime:
    props = key.split(';')[1:]
    tzid = next((p.split('=', 1)[1] for p in props if p.upper().startswith('TZID=')), None)
    if value.endswith('Z'):
        if tzid:
            raise ValueError('Неоднозначный часовой пояс')
        try:
            return datetime.strptime(value, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise ValueError('Некорректная дата UTC') from exc
    if re.fullmatch(r'\d{8}', value):
        fmt = '%Y%m%d'
    elif re.fullmatch(r'\d{8}T\d{6}', value):
        fmt = '%Y%m%dT%H%M%S'
    else:
        raise ValueError('Неподдерживаемый формат даты')
    try:
        zone = ZoneInfo(tzid or default_zone)
        local = datetime.strptime(value, fmt).replace(tzinfo=zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError('Неизвестная зона или некорректная дата') from exc
    return local


def _recurrence_dates(event: dict, start: datetime, default_zone: str) -> list[datetime]:
    """Expand a supported finite RRULE; fail as a unit on unsupported/large rules."""
    if any(k in event for k in ('RDATE', 'RECURRENCE-ID')):
        raise ValueError('RDATE и исключения RECURRENCE-ID пока не поддерживаются')
    if 'RRULE' not in event:
        if 'EXDATE' in event:
            raise ValueError('EXDATE без RRULE не поддерживается')
        return [start]
    rule = event['RRULE'][1]
    fields: dict[str, str] = {}
    for part in rule.split(';'):
        key, sep, value = part.partition('=')
        if not sep or not value or key in fields:
            raise ValueError('Некорректное правило RRULE')
        fields[key] = value
    if set(fields) - {'FREQ', 'COUNT', 'UNTIL', 'INTERVAL', 'BYDAY'}:
        raise ValueError('В RRULE есть неподдерживаемые параметры')
    freq = fields.get('FREQ')
    if freq not in ('DAILY', 'WEEKLY'):
        raise ValueError('Поддерживаются только DAILY и WEEKLY')
    if ('COUNT' in fields) == ('UNTIL' in fields):
        raise ValueError('Нужен ровно один предел: COUNT или UNTIL')
    try:
        interval = int(fields.get('INTERVAL', '1'))
        count = int(fields['COUNT']) if 'COUNT' in fields else None
    except ValueError as exc:
        raise ValueError('Некорректный интервал или COUNT') from exc
    if not 1 <= interval <= 30 or (count is not None and not 1 <= count <= MAX_OCCURRENCES):
        raise ValueError('Интервал должен быть 1–30, COUNT — не более 366')
    byday = None
    if 'BYDAY' in fields:
        if freq != 'WEEKLY':
            raise ValueError('BYDAY поддерживается только для WEEKLY')
        tokens = fields['BYDAY'].split(',')
        if not tokens or any(token not in WEEKDAYS for token in tokens):
            raise ValueError('Поддерживаются только дни MO,TU,WE,TH,FR,SA,SU')
        byday = {WEEKDAYS[token] for token in tokens}
    if byday is None and freq == 'WEEKLY':
        byday = {start.weekday()}

    until = None
    if 'UNTIL' in fields:
        val = fields['UNTIL']
        try:
            if re.fullmatch(r'\d{8}', val):
                # DATE UNTIL means including that local calendar date.
                until = datetime.strptime(val, '%Y%m%d').date()
            elif re.fullmatch(r'\d{8}T\d{6}Z', val):
                until = datetime.strptime(val, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            else:
                raise ValueError('UNTIL должен быть YYYYMMDD или временем UTC ...Z')
        except ValueError as exc:
            raise ValueError('Некорректная дата UNTIL') from exc
        if (until.date() if isinstance(until, datetime) else until) > (start + timedelta(days=MAX_HORIZON_DAYS)).date():
            raise ValueError('Серия превышает горизонт импорта (730 дней)')

    exdates: set[datetime] = set()
    for key, value in event.get('EXDATE', []):
        dates = value.split(',')
        if len(dates) > MAX_OCCURRENCES:
            raise ValueError('Слишком много EXDATE')
        for v in dates:
            exdates.add(_decode_date(v, key, default_zone).astimezone(timezone.utc))

    chosen = []
    generated = 0
    reached_end = False
    # Calendar arithmetic on a timezone-aware start preserves the *local* clock
    # across DST transitions in a zoneinfo timezone.
    for day in range(MAX_HORIZON_DAYS + 1):
        candidate = start + timedelta(days=day)
        if until is not None:
            if isinstance(until, datetime):
                reached_end = candidate.astimezone(timezone.utc) > until
            else:
                reached_end = candidate.date() > until
            if reached_end:
                break
        if freq == 'DAILY':
            scheduled = day % interval == 0
        else:
            week_index = (candidate.date() - start.date()).days // 7
            # Align weeks to ISO Monday, not to the start weekday.
            first_monday = start.date() - timedelta(days=start.weekday())
            week_index = (candidate.date() - first_monday).days // 7
            scheduled = week_index % interval == 0 and candidate.weekday() in byday
        if not scheduled:
            continue
        generated += 1
        if generated > MAX_OCCURRENCES:
            raise ValueError('Слишком много событий в серии (максимум 366)')
        if candidate.astimezone(timezone.utc) not in exdates:
            chosen.append(candidate)
        if count is not None and generated == count:
            reached_end = True
            break
    if not reached_end:
        raise ValueError('Серия превышает горизонт импорта (730 дней)')
    return chosen


def parse_ics(content: str, default_zone: str):
    lines = []
    for raw in content.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if raw.startswith((' ', '\t')) and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    if not lines or lines[0].strip() != 'BEGIN:VCALENDAR' or lines[-1].strip() != 'END:VCALENDAR':
        raise ValueError('Файл должен содержать календарь VCALENDAR')
    events, warnings = [], []
    current = None
    count = 0
    series = 0
    for line in lines[1:-1]:
        if line == 'BEGIN:VEVENT':
            if current is not None:
                raise ValueError('Некорректная вложенность событий')
            count += 1
            if count > MAX_EVENTS:
                raise ValueError('Один импорт ограничен 200 событиями')
            current = {}
        elif line == 'END:VEVENT':
            if current is None:
                raise ValueError('Некорректная граница события')
            try:
                title = _unescape(current.get('SUMMARY', ('', ''))[1]).strip()
                if not 1 <= len(title) <= 200:
                    raise ValueError('Название должно содержать 1–200 символов')
                description = _unescape(current.get('DESCRIPTION', ('', ''))[1])
                if len(description) > 5000:
                    raise ValueError('Слишком длинное описание')
                a = current['DTSTART']; b = current['DTEND']
                local_start = _decode_date(a[1], a[0], default_zone)
                local_end = _decode_date(b[1], b[0], default_zone)
                start, end = bounds(local_start, local_end)
                uid = current.get('UID', ('', ''))[1].strip()
                if len(uid) > 300:
                    raise ValueError('Слишком длинный UID')
                identity = uid or (title + '\n' + start + '\n' + end)
                occurrences = _recurrence_dates(current, local_start, default_zone)
                if len(events) + len(occurrences) > MAX_EXPANDED_EVENTS:
                    raise ValueError('Общий лимит импорта: 1500 событий')
                duration = local_end.astimezone(timezone.utc) - local_start.astimezone(timezone.utc)
                expanded = []
                for occurrence in occurrences:
                    a_utc, b_utc = bounds(occurrence, occurrence + duration)
                    occurrence_id = identity + ('\n' + a_utc if 'RRULE' in current else '')
                    event_id = str(uuid5(NAMESPACE_URL, 'personal-os:ics:' + occurrence_id))
                    expanded.append({'id': event_id, 'title': title, 'description': description,
                                     'start_at': a_utc, 'end_at': b_utc})
                events.extend(expanded)
                if 'RRULE' in current:
                    series += 1
            except (KeyError, ValueError, HTTPException) as exc:
                detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                warnings.append(f'Событие {count}: {detail}')
            current = None
        elif current is not None and ':' in line:
            key, value = line.split(':', 1)
            name = key.split(';', 1)[0].upper()
            if name in ('RRULE', 'RDATE', 'RECURRENCE-ID', 'SUMMARY', 'DESCRIPTION', 'UID', 'DTSTART', 'DTEND'):
                current[name] = (key, value)
            elif name == 'EXDATE':
                current.setdefault(name, []).append((key, value))
    if current is not None:
        raise ValueError('Незакрытое событие')
    return events, warnings, count, series


def parsed(body: ICSBody, request: Request):
    with Session(request.app.state.engine) as db:
        prefs = get(db, 'preferences', {'timezone': 'Asia/Almaty'})
        zone = prefs.get('timezone', 'Asia/Almaty')
    try:
        return parse_ics(body.content, zone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post('/ics/preview')
def preview(body: ICSBody, request: Request):
    events, warnings, total, series = parsed(body, request)
    return {'total': total, 'valid': len(events), 'series': series, 'skipped': len(warnings),
            'warnings': warnings[:20], 'events': [
                {'title': e['title'], 'start_at': e['start_at'], 'end_at': e['end_at']} for e in events[:20]]}


@router.post('/ics/import')
def import_calendar(body: ICSBody, request: Request):
    events, warnings, total, series = parsed(body, request)
    imported = 0
    duplicates = 0
    conflicts = 0
    seen = set()
    with Session(request.app.state.engine) as db:
        for e in events:
            if e['id'] in seen or db.get(CalendarEvent, e['id']):
                duplicates += 1
                continue
            seen.add(e['id'])
            try:
                verify_unoccupied(db, e['start_at'], e['end_at'])
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                conflicts += 1
                continue
            db.add(CalendarEvent(**e))
            imported += 1
        db.commit()
    return {'total': total, 'series': series, 'imported': imported, 'duplicates': duplicates,
            'conflicts': conflicts, 'unsupported': len(warnings), 'warnings': warnings[:20]}
