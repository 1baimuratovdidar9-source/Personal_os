"""Local weekly review; consistent units, local-day boundaries, no speculative AI."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.models import Task
from app.modules.goals.models import Goal
from app.modules.time_tracker.models import TimeSession
from app.modules.habits.models import HabitEntry
from app.modules.education.models import StudyTrack, StudyResult
from app.modules.settings.api import get as setting_get

router = APIRouter(prefix='/api/v1/reports', tags=['reports'])
WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']


def local_day(value: str, tz: ZoneInfo) -> date | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(tz).date()
    except ValueError:
        return None


def _week(db: Session, start: date):
    if start.weekday() != 0:
        raise HTTPException(422, 'Начало недели должно приходиться на понедельник')
    zone_name = setting_get(db, 'preferences', {'timezone': 'Asia/Almaty'}).get('timezone', 'Asia/Almaty')
    tz = ZoneInfo(zone_name)
    dates = [start + timedelta(days=i) for i in range(7)]
    previous_start = start - timedelta(days=7)
    previous_days = [previous_start + timedelta(days=i) for i in range(7)]
    valid_days = set(dates + previous_days)
    counts = {d: {'date': d.isoformat(), 'weekday': WEEKDAYS[d.weekday()], 'completed_tasks': 0,
                  'tracked_seconds': 0, 'study_seconds': 0, 'habit_checkins': 0} for d in valid_days}
    goals_count = db.query(Goal).filter(Goal.status == 'active').count()
    for t in db.scalars(select(Task).where(Task.completed_at.is_not(None))):
        d = local_day(t.completed_at, tz)
        if d in counts:
            counts[d]['completed_tasks'] += 1
    for session in db.scalars(select(TimeSession).where(TimeSession.status == 'finished')):
        d = local_day(session.started_at, tz)
        if d in counts:
            seconds = max(0, session.duration_seconds or 0)
            counts[d]['tracked_seconds'] += seconds
            if session.category == 'study':
                counts[d]['study_seconds'] += seconds
    for e in db.scalars(select(HabitEntry).where(HabitEntry.day >= previous_start.isoformat(),
                                                      HabitEntry.day <= dates[-1].isoformat())):
        try:
            d = date.fromisoformat(e.day)
        except ValueError:
            continue
        if d in counts:
            counts[d]['habit_checkins'] += 1
    results_query = select(StudyResult).where(StudyResult.taken_on >= start.isoformat(),
                                              StudyResult.taken_on <= dates[-1].isoformat())
    from sqlalchemy import func
    result_count = db.scalar(select(func.count()).select_from(StudyResult).where(
        StudyResult.taken_on >= start.isoformat(), StudyResult.taken_on <= dates[-1].isoformat())) or 0
    results = list(db.scalars(results_query.order_by(StudyResult.taken_on.desc()).limit(8)))
    tracks = {track.id: track.title for track in db.scalars(select(StudyTrack))}
    last_results = [{'track': tracks.get(r.track_id, 'Предмет'), 'section': r.section, 'score': r.score,
                     'max_score': r.max_score, 'day': r.taken_on} for r in results[:8]]
    def total(days, field):
        return sum(counts[d][field] for d in days)
    fields = ('completed_tasks', 'tracked_seconds', 'study_seconds', 'habit_checkins')
    totals = {f: total(dates, f) for f in fields}
    totals['study_results'] = result_count
    changes = {f: totals[f] - total(previous_days, f) for f in fields}
    return {'start': start.isoformat(), 'end': dates[-1].isoformat(), 'timezone':zone_name,
            'days': [counts[d] for d in dates], 'totals': totals, 'compared_to_previous': changes,
            'active_goals': goals_count, 'latest_results': last_results,
            'notes': ['Время учитывается по дню начала завершённой сессии; незавершённый таймер не включён.',
                      'Отметки привычек — только ручные; автопривычки здесь не подсчитаны.',
                      'Количество завершённых задач отражает их текущую дату завершения, а не все прошлые переходы статуса.',
                      'Баллы разных экзаменов не суммируются и не усредняются.']}


def _start(db: Session, chosen: date | None) -> date:
    tz_name = setting_get(db, 'preferences', {'timezone': 'Asia/Almaty'}).get('timezone', 'Asia/Almaty')
    today = datetime.now(ZoneInfo(tz_name)).date()
    start = chosen or (today - timedelta(days=today.weekday()))
    if start.weekday() != 0:
        raise HTTPException(422, 'Укажите понедельник')
    if start > today + timedelta(days=7) or start < today - timedelta(days=365 * 10):
        raise HTTPException(422, 'Неделя вне допустимого диапазона')
    return start

@router.get('/weekly')
def weekly(request: Request, week_start: date | None = None):
    with Session(request.app.state.engine) as db:
        return _week(db, _start(db, week_start))

@router.get('/weekly.md')
def weekly_markdown(request: Request, week_start: date | None = None):
    with Session(request.app.state.engine) as db:
        report = _week(db, _start(db, week_start))
    t = report['totals']
    lines = [f"# Personal OS — неделя {report['start']} — {report['end']}", '',
             f"Часовой пояс: {report['timezone']}", '',
             f"- Завершено задач: {t['completed_tasks']}",
             f"- Учёт времени: {t['tracked_seconds'] // 60} мин",
             f"- Время учёбы: {t['study_seconds'] // 60} мин",
             f"- Отметки привычек вручную: {t['habit_checkins']}",
             f"- Результаты пробников: {t['study_results']}", '',
             '| День | Задачи | Минуты занятий |', '|---|---:|---:|']
    for d in report['days']:
        lines.append(f"| {d['date']} | {d['completed_tasks']} | {d['study_seconds'] // 60} |")
    lines += ['', '## Ограничения подсчёта', *[f'- {n}' for n in report['notes']], '']
    return Response('\n'.join(lines), media_type='text/markdown; charset=utf-8',
                    headers={'Content-Disposition':f'attachment; filename="personal-os-week-{report["start"]}.md"'})
