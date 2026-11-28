"""Read-only daily briefing. Deliberately does not change tasks or schedules."""
from datetime import date, datetime, timedelta, time, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import APIRouter, Request, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.modules.tasks.models import Task
from app.modules.calendar.models import CalendarEvent, PlanBlock
from app.modules.flashcards.models import Card
from app.modules.education.models import StudyResult, StudyTrack
from app.modules.settings.api import get as get_setting

router = APIRouter(prefix='/api/v1/workspace', tags=['workspace'])


def briefing_for_day(engine, day=None):
    with Session(engine) as db:
        name = get_setting(db, 'preferences', {'timezone':'Asia/Almaty'}).get('timezone','Asia/Almaty')
        try:
            tz = ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            tz = ZoneInfo('UTC'); name = 'UTC'
        day = day or datetime.now(tz).date()
        if not 2000 <= day.year <= 2100:
            raise HTTPException(422, 'Дата вне поддерживаемого диапазона')
        start = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc).isoformat(timespec='seconds')
        end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc).isoformat(timespec='seconds')
        active = list(db.scalars(select(Task).where(Task.status.in_(['pending','in_progress']))
                                 .order_by(Task.priority.desc(),Task.created_at.desc()).limit(2500)))
        overdue = sorted((t for t in active if t.due_date and t.due_date < day), key=lambda t:(t.due_date,-t.priority))
        due_today = sorted((t for t in active if t.due_date == day),key=lambda t:-t.priority)
        upcoming = sorted((t for t in active if t.due_date and day < t.due_date <= day + timedelta(days=3)),key=lambda t:t.due_date)
        fixed = list(db.scalars(select(CalendarEvent).where(CalendarEvent.end_at>start,CalendarEvent.start_at<end)
                                  .order_by(CalendarEvent.start_at).limit(100)))
        blocks = list(db.scalars(select(PlanBlock).where(PlanBlock.end_at>start,PlanBlock.start_at<end)
                                   .order_by(PlanBlock.start_at).limit(100)))
        titles = {t.id:t.title for t in active}
        agenda = sorted([{'title':e.title,'start_at':e.start_at,'end_at':e.end_at,'kind':'event'} for e in fixed] +
                        [{'title':titles.get(b.task_id) or (db.get(Task,b.task_id).title if db.get(Task,b.task_id) else '(удалённая задача)'),
                          'start_at':b.start_at,'end_at':b.end_at,'kind':'task'} for b in blocks],key=lambda x:x['start_at'])[:20]
        due_cards = int(db.scalar(select(func.count()).select_from(Card).where(Card.due_on<=day.isoformat())) or 0)
        # Keep independent grading scales separate: no average across different score maxima.
        results = list(db.scalars(select(StudyResult).where(StudyResult.taken_on <= day.isoformat())
                                  .order_by(StudyResult.taken_on.desc(),StudyResult.created_at.desc()).limit(300)))
        tracks = {x.id:x.title for x in db.scalars(select(StudyTrack))}
        distinct = {}
        for r in results:
            key = (r.track_id, r.section, r.max_score)
            if key not in distinct: distinct[key] = r
        relative = []
        for (track,section,maximum),r in distinct.items():
            if maximum is not None and maximum > 0:
                relative.append({'track':tracks.get(track,'Предмет'), 'section':section, 'score':r.score,
                                 'max_score':maximum, 'ratio':round(r.score/maximum,3), 'date':r.taken_on})
        relative.sort(key=lambda s:(s['ratio'],s['date']))
        alerts = []
        if overdue:alerts.append({'kind':'overdue','label':f'Просроченные задачи: {len(overdue)}','section':'tasks'})
        if due_today:alerts.append({'kind':'due','label':f'Дедлайн сегодня: {len(due_today)}','section':'tasks'})
        if due_cards:alerts.append({'kind':'review','label':f'Карточек к повторению: {due_cards}','section':'flashcards'})
        if upcoming:alerts.append({'kind':'upcoming','label':f'Задач на ближайшие 3 дня: {len(upcoming)}','section':'planning'})
        return {'day':day.isoformat(),'timezone':name,
                'tasks':{'active':len(active),'overdue':len(overdue),'due_today':len(due_today),'due_soon':len(upcoming),
                         'focus':[{'id':t.id,'title':t.title,'priority':t.priority,'due_date':t.due_date.isoformat() if t.due_date else None}
                                  for t in (overdue + due_today + upcoming)[:6]]},
                'agenda':agenda,'cards_due':due_cards,'alerts':alerts,
                'study_attention':relative[:5], 'automatic_changes':False,
                'note':'Подсказки основаны на сохранённых данных; они не заменяют самостоятельную оценку.'}

@router.get('/briefing')
def briefing(request:Request,day:date|None=None):
    return briefing_for_day(request.app.state.engine,day)

# Suggestions based on recent results in each independent exam/section/scale.
# They are never committed without an explicit POST by the user.
from hashlib import sha256
from pydantic import BaseModel, ConfigDict, Field


def study_suggestions(engine):
    with Session(engine) as db:
        rows=list(db.scalars(select(StudyResult).order_by(StudyResult.taken_on.desc(),StudyResult.created_at.desc()).limit(400)))
        names={t.id:t.title for t in db.scalars(select(StudyTrack))}
        seen=set();suggestions=[]
        for r in rows:
            group=(r.track_id,r.section,r.max_score)
            if group in seen:continue
            seen.add(group)
            label=f'{names.get(r.track_id,"Предмет")} — {r.section}'
            key=sha256(f'{r.track_id}|{r.section}|{r.max_score}'.encode()).hexdigest()[:20]
            detail=f'Последняя попытка: {r.score:g}'+(f' из {r.max_score:g}' if r.max_score else '')+f' ({r.taken_on})'
            suggestions.append({'key':key,'title':('Разобрать ошибки: '+label)[:200],
                                'detail':detail,'estimated_minutes':30,'track_id':r.track_id,
                                'section':r.section})
            if len(suggestions)>=8:break
        return suggestions

@router.get('/study-suggestions')
def suggestions(request:Request):
    return {'items':study_suggestions(request.app.state.engine),'automatic_changes':False}

class AcceptSuggestions(BaseModel):
    model_config=ConfigDict(extra='forbid')
    keys:list[str]=Field(min_length=1,max_length=8)

@router.post('/study-suggestions/accept')
def accept_suggestions(body:AcceptSuggestions,request:Request):
    if len(set(body.keys))!=len(body.keys):raise HTTPException(422,'Повторяющиеся рекомендации')
    choices={x['key']:x for x in study_suggestions(request.app.state.engine)}
    if any(k not in choices for k in body.keys):raise HTTPException(409,'Предложения устарели. Обнови список.')
    with Session(request.app.state.engine) as db:
        existing={x for x in db.scalars(select(Task.title).where(Task.status.in_(['pending','in_progress'])))}
        pending=[];duplicates=[]
        for k in body.keys:
            s=choices[k]
            if s['title'] in existing:
                duplicates.append(s['title']);continue
            pending.append(Task(title=s['title'],description=s['detail'],priority=2,estimated_minutes=s['estimated_minutes']))
            existing.add(s['title'])
        db.add_all(pending);db.commit()
        return {'created':len(pending),'skipped_existing':len(duplicates)}
