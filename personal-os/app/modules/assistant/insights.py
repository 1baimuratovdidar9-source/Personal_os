"""Deterministic on-device suggestions. No models, telemetry or mutations."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.settings.api import get as setting_get
from app.modules.tasks.models import Task
from app.modules.flashcards.models import Card
from app.modules.time_tracker.models import TimeSession
from app.modules.education.models import StudyResult, StudyTrack


def local_insights(engine, today=None):
    with Session(engine) as db:
        timezone = setting_get(db, 'preferences', {'timezone': 'Asia/Almaty'}).get('timezone', 'Asia/Almaty')
        today = today or datetime.now(ZoneInfo(timezone)).date()
        today_s = today.isoformat()
        items=[]
        active = list(db.scalars(select(Task).where(Task.status.in_(['pending','in_progress']))))
        overdue = sorted((t for t in active if t.due_date and t.due_date < today), key=lambda t:(t.due_date, -t.priority))
        due_soon = sorted((t for t in active if t.due_date and today <= t.due_date <= today+timedelta(days=3)),
                          key=lambda t:(t.due_date, -t.priority))
        if overdue:
            items.append({'kind':'deadline','severity':'attention','title':f'Просрочено задач: {len(overdue)}',
                          'detail':'Ближайшая просроченная: '+overdue[0].title,
                          'action':'Проверь сроки и реши, нужно ли изменить план. Ничего автоматически не переносится.',
                          'section':'tasks'})
        if due_soon:
            items.append({'kind':'upcoming','severity':'info','title':f'Задачи на ближайшие 3 дня: {len(due_soon)}',
                          'detail':'Следующая: '+due_soon[0].title+' ('+due_soon[0].due_date.isoformat()+')',
                          'action':'Запланируй время на выполнение в календаре.', 'section':'planning'})
        due_cards = db.scalar(select(func.count()).select_from(Card).where(Card.due_on<=today_s)) or 0
        if due_cards:
            items.append({'kind':'flashcards','severity':'info','title':f'Карточек к повторению: {due_cards}',
                          'detail':'Есть карточки, дата повторения которых наступила.',
                          'action':'Открой раздел «Карточки» и выбери колоду.', 'section':'flashcards'})
        # Do not compare different grading scales or different exam sections.
        results=list(db.scalars(select(StudyResult).order_by(StudyResult.taken_on.desc(),StudyResult.created_at.desc()).limit(80)))
        names={x.id:x.title for x in db.scalars(select(StudyTrack))}
        seen={}
        trend=None
        for r in results:
            group=(r.track_id,r.section,r.max_score)
            if group in seen:
                recent=seen[group]
                diff=round(recent.score-r.score,2)
                trend={'track':names.get(r.track_id,'Предмет'),'section':r.section,'latest':recent.score,
                       'previous':r.score,'difference':diff,'max_score':r.max_score}
                break
            seen[group]=r
        if trend is not None:
            direction='вырос' if trend['difference']>0 else 'снизился' if trend['difference']<0 else 'не изменился'
            items.append({'kind':'study','severity':'info','title':'Сравнение последних пробников',
                          'detail':f"{trend['track']} / {trend['section']}: показатель {direction} ({trend['previous']} → {trend['latest']}).",
                          'action':'Результаты сравниваются только внутри одной шкалы и секции; проверь ошибки, а не только балл.',
                          'section':'education'})
        begin=(today-timedelta(days=6)).isoformat()
        study_seconds=db.scalar(select(func.coalesce(func.sum(TimeSession.duration_seconds),0)).where(
            TimeSession.status=='finished', TimeSession.category=='study',
            TimeSession.started_at>=begin)) or 0
        if study_seconds:
            items.append({'kind':'time','severity':'info','title':'Учёт учебного времени',
                          'detail':f'По сохранённым завершённым сессиям за 7 дней: {int(study_seconds)//60} мин.',
                          'action':'Сравни фактическое время с планом в разделе «Отчёты».',
                          'section':'reports'})
        if not items:
            items.append({'kind':'starting','severity':'info','title':'Недостаточно данных для анализа',
                          'detail':'Пока нет близких дедлайнов, карточек или сопоставимых пробников.',
                          'action':'Добавь задачу с датой или результат пробника. Советы появятся автоматически.',
                          'section':'tasks'})
        return {'day':today_s,'timezone':timezone,'insights':items[:6], 'automatic_changes':False,
                'processing':'local_rules'}
