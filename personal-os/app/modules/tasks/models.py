from datetime import datetime, timezone, date
from uuid import uuid4
from sqlalchemy import String, Text, Date, Integer, ForeignKey, Boolean
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base

def now():
    return datetime.now(timezone.utc).isoformat()
class Task(Base):
    __tablename__ = 'tasks'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(20), default='pending', index=True)
    priority: Mapped[int] = mapped_column(Integer, default=2)
    estimated_minutes: Mapped[int] = mapped_column(Integer, default=30)
    manual_priority: Mapped[bool] = mapped_column(Boolean, default=False)
    weakness_score: Mapped[int | None] = mapped_column(Integer)
    dependency_score: Mapped[int | None] = mapped_column(Integer)
    due_date: Mapped[date | None] = mapped_column(Date, index=True)
    goal_id: Mapped[str | None] = mapped_column(ForeignKey('goals.id',ondelete='SET NULL'), index=True)
    created_at: Mapped[str] = mapped_column(String, default=now)
    updated_at: Mapped[str] = mapped_column(String, default=now, onupdate=now)
    completed_at: Mapped[str | None] = mapped_column(String)
    archived_at: Mapped[str | None] = mapped_column(String)
