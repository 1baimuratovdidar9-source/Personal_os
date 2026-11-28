from uuid import uuid4
from sqlalchemy import String, Text, Integer, Float, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base
from app.modules.tasks.models import now

class Deck(Base):
    __tablename__ = 'flashcard_decks'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default='')
    track_id: Mapped[str | None] = mapped_column(String(36), ForeignKey('study_tracks.id', ondelete='SET NULL'), nullable=True, index=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False, default=now)

class Card(Base):
    __tablename__ = 'flashcards'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    deck_id: Mapped[str] = mapped_column(String(36), ForeignKey('flashcard_decks.id', ondelete='CASCADE'), nullable=False, index=True)
    front: Mapped[str] = mapped_column(Text, nullable=False)
    back: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default='')
    due_on: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    interval_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ease: Mapped[float] = mapped_column(Float, nullable=False, default=2.5)
    repetitions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lapses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String, nullable=False, default=now)
    updated_at: Mapped[str] = mapped_column(String, nullable=False, default=now, onupdate=now)

class CardReview(Base):
    __tablename__ = 'flashcard_reviews'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey('flashcards.id', ondelete='CASCADE'), nullable=False, index=True)
    rating: Mapped[str] = mapped_column(String(10), nullable=False)
    reviewed_on: Mapped[str] = mapped_column(String, nullable=False, default=now)
    local_day: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    old_interval_days: Mapped[int] = mapped_column(Integer, nullable=False)
    new_interval_days: Mapped[int] = mapped_column(Integer, nullable=False)
