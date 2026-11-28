"""Local flashcards and a simple, explainable spaced-repetition scheduler.

Again=tomorrow; Hard=short interval; Good=normal interval; Easy=long interval.
No AI prediction and no hidden background processes.
"""
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Request, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, func, case
from sqlalchemy.orm import Session
from app.modules.settings.models import Setting
from app.modules.tasks.api import Title
from app.modules.education.models import StudyTrack
from .models import Deck, Card, CardReview

router = APIRouter(prefix='/api/v1/flashcards', tags=['flashcards'])

class DeckIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Title
    description: str = Field('', max_length=3000)
    track_id: str | None = Field(None, max_length=36)

class DeckPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Title | None = None
    description: str | None = Field(None, max_length=3000)
    track_id: str | None = Field(None, max_length=36)

class CardIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    front: str = Field(min_length=1, max_length=3000)
    back: str = Field(min_length=1, max_length=5000)
    note: str = Field('', max_length=5000)

    @field_validator('front', 'back')
    @classmethod
    def not_blank(cls, v):
        if not v.strip():
            raise ValueError('Стороны карточки не могут быть пустыми')
        return v.strip()

class CardPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    front: str | None = Field(None, min_length=1, max_length=3000)
    back: str | None = Field(None, min_length=1, max_length=5000)
    note: str | None = Field(None, max_length=5000)

    @field_validator('front', 'back')
    @classmethod
    def not_blank(cls, v):
        if v is not None and not v.strip():
            raise ValueError('Стороны карточки не могут быть пустыми')
        return v.strip() if v is not None else v

class ReviewIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    rating: Literal['again', 'hard', 'good', 'easy']


def get(db, cls, id):
    row = db.get(cls, id)
    if row is None:
        raise HTTPException(404, 'Не найдено')
    return row


def local_today(db):
    saved = db.get(Setting, 'preferences')
    tz = (saved.value or {}).get('timezone', 'Asia/Almaty') if saved and isinstance(saved.value, dict) else 'Asia/Almaty'
    try:
        return datetime.now(ZoneInfo(tz)).date()
    except (ValueError, KeyError):
        return datetime.now(ZoneInfo('Asia/Almaty')).date()


def card_data(card):
    return {name: getattr(card, name) for name in Card.__table__.columns.keys()}


def deck_data(deck):
    return {name: getattr(deck, name) for name in Deck.__table__.columns.keys()}


def next_interval(rating, interval, repetitions, ease):
    """Intervals in calendar days; a conservative SM-2-inspired variant."""
    if rating == 'again':
        return 1, 0, max(1.3, round(ease - .20, 2)), True
    if rating == 'hard':
        return (1 if interval <= 1 else max(2, round(interval * 1.2))), repetitions + 1, max(1.3, round(ease - .15, 2)), False
    if rating == 'good':
        return (1 if repetitions == 0 else 3 if repetitions == 1 else max(interval + 1, round(interval * ease))), repetitions + 1, ease, False
    if rating == 'easy':
        return (4 if repetitions == 0 else 7 if repetitions == 1 else max(interval + 1, round(interval * ease * 1.3))), repetitions + 1, min(3.0, round(ease + .15, 2)), False
    raise ValueError('Unknown rating')


@router.get('/decks')
def list_decks(request: Request):
    with Session(request.app.state.engine) as db:
        day = local_today(db).isoformat()
        rows = list(db.scalars(select(Deck).order_by(Deck.title, Deck.created_at)))
        # Single grouped query instead of two COUNT queries per deck.
        totals = {
            deck_id: (count, due or 0)
            for deck_id, count, due in db.execute(
                select(Card.deck_id, func.count(Card.id),
                       func.sum(case((Card.due_on <= day, 1), else_=0)))
                .group_by(Card.deck_id)
            )
        }
        return [{**deck_data(deck), 'total': totals.get(deck.id, (0, 0))[0],
                 'due': totals.get(deck.id, (0, 0))[1]} for deck in rows]


@router.post('/decks', status_code=201)
def create_deck(body: DeckIn, request: Request):
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        if body.track_id is not None:
            get(db, StudyTrack, body.track_id)
        deck = Deck(**body.model_dump())
        db.add(deck); db.commit()
        return deck_data(deck)


@router.patch('/decks/{deck_id}')
def edit_deck(deck_id: str, body: DeckPatch, request: Request):
    changes = body.model_dump(exclude_unset=True)
    if 'title' in changes and changes['title'] is None:
        raise HTTPException(422, 'Название обязательно')
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        deck = get(db, Deck, deck_id)
        if changes.get('track_id') is not None:
            get(db, StudyTrack, changes['track_id'])
        for key, value in changes.items():
            setattr(deck, key, value)
        db.commit()
        return deck_data(deck)


@router.delete('/decks/{deck_id}')
def delete_deck(deck_id: str, request: Request):
    with Session(request.app.state.engine) as db:
        db.delete(get(db, Deck, deck_id)); db.commit()
        return {'deleted': True}


@router.get('/decks/{deck_id}/cards')
def list_cards(deck_id: str, request: Request, due_only: bool = False, limit: int = Query(500, ge=1, le=2000)):
    with Session(request.app.state.engine) as db:
        get(db, Deck, deck_id)
        stmt = select(Card).where(Card.deck_id == deck_id)
        if due_only:
            stmt = stmt.where(Card.due_on <= local_today(db).isoformat())
        cards = db.scalars(stmt.order_by(Card.due_on, Card.created_at).limit(limit))
        return [card_data(card) for card in cards]


@router.post('/decks/{deck_id}/cards', status_code=201)
def create_card(deck_id: str, body: CardIn, request: Request):
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        get(db, Deck, deck_id)
        row = Card(deck_id=deck_id, due_on=local_today(db).isoformat(), **body.model_dump())
        db.add(row); db.commit()
        return card_data(row)


@router.patch('/cards/{card_id}')
def edit_card(card_id: str, body: CardPatch, request: Request):
    changes = body.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise HTTPException(422, 'Поля не могут быть пустыми')
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = get(db, Card, card_id)
        for key, value in changes.items():
            setattr(row, key, value)
        db.commit()
        return card_data(row)


@router.delete('/cards/{card_id}')
def delete_card(card_id: str, request: Request):
    with Session(request.app.state.engine) as db:
        db.delete(get(db, Card, card_id)); db.commit()
        return {'deleted': True}


@router.post('/cards/{card_id}/review')
def review(card_id: str, body: ReviewIn, request: Request):
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        card = get(db, Card, card_id)
        day = local_today(db)
        if card.due_on > day.isoformat():
            raise HTTPException(409, 'Карточка ещё не готова к повторению')
        old_interval = card.interval_days
        interval, repetitions, ease, lapsed = next_interval(body.rating, old_interval, card.repetitions, card.ease)
        card.interval_days, card.repetitions, card.ease = interval, repetitions, ease
        if lapsed:
            card.lapses += 1
        card.due_on = (day + timedelta(days=interval)).isoformat()
        log = CardReview(card_id=card.id, rating=body.rating, local_day=day.isoformat(), old_interval_days=old_interval, new_interval_days=interval)
        db.add(log); db.commit()
        return {'card': card_data(card), 'next_due': card.due_on}


@router.get('/summary')
def summary(request: Request):
    with Session(request.app.state.engine) as db:
        day = local_today(db).isoformat()
        return {
            'today': day,
            'decks': db.scalar(select(func.count()).select_from(Deck)),
            'cards': db.scalar(select(func.count()).select_from(Card)),
            'due': db.scalar(select(func.count()).select_from(Card).where(Card.due_on <= day)),
            'reviewed_today': db.scalar(select(func.count()).select_from(CardReview).where(CardReview.local_day == day)),
        }
