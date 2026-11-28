from datetime import date
from uuid import uuid4
from sqlalchemy import String, Text, Date, Float
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base
from app.modules.tasks.models import now

class Goal(Base):
    __tablename__ = 'goals'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(20), default='active')
    target_date: Mapped[date | None] = mapped_column(Date)
    progress_mode: Mapped[str] = mapped_column(String(20), default='manual')
    current_value: Mapped[float] = mapped_column(Float, default=0)
    target_value: Mapped[float] = mapped_column(Float, default=100)
    unit: Mapped[str] = mapped_column(String(40), default='%')
    created_at: Mapped[str] = mapped_column(String, default=now)
    updated_at: Mapped[str] = mapped_column(String, default=now, onupdate=now)
    archived_at: Mapped[str | None] = mapped_column(String)
