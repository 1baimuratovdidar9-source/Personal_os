"""Read-only unified search; bounded results and no finance/secret exposure."""
from fastapi import APIRouter, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.modules.tasks.models import Task
from app.modules.goals.models import Goal
from app.modules.notes.models import Note
from app.modules.knowledge.models import Page
from app.modules.projects.models import Project
from app.modules.calendar.models import CalendarEvent
from app.modules.flashcards.models import Card, Deck
from app.modules.education.models import StudyTrack

router = APIRouter(prefix='/api/v1', tags=['search'])

@router.get('/search')
def global_search(request: Request, q: str = Query(min_length=2, max_length=120)):
    needle = q.strip()
    if len(needle) < 2:
        return {'results': []}
    sources = (
        ('tasks', 'Задача', Task, ('title', 'description')),
        ('goals', 'Цель', Goal, ('title', 'description')),
        ('notes', 'Заметка', Note, ('title', 'body')),
        ('knowledge', 'База знаний', Page, ('title', 'body')),
        ('projects', 'Проект', Project, ('title', 'description')),
        ('calendar', 'Событие', CalendarEvent, ('title', 'description')),
        ('flashcards', 'Колода', Deck, ('title', 'description')),
        ('education', 'Учебное направление', StudyTrack, ('title',)),
    )
    results = []
    with Session(request.app.state.engine) as db:
        for section, label, model, fields in sources:
            predicates = [getattr(model, field).icontains(needle, autoescape=True) for field in fields]
            for item in db.scalars(select(model).where(or_(*predicates)).limit(8)):
                results.append({'id': item.id, 'section': section, 'label': label, 'title': item.title, **({'deck_id': item.id} if section == 'flashcards' else {'start_at': item.start_at} if section == 'calendar' else {})})
        for card in db.scalars(select(Card).where(or_(Card.front.icontains(needle, autoescape=True), Card.back.icontains(needle, autoescape=True))).limit(8)):
            results.append({'id': card.id, 'section': 'flashcards', 'label': 'Карточка', 'title': card.front[:180], 'deck_id': card.deck_id})
    return {'results': results[:48]}
