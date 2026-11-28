from uuid import uuid4
from sqlalchemy import String, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base
from app.modules.tasks.models import now

class TimeSession(Base):
    __tablename__='time_sessions'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    task_id:Mapped[str|None]=mapped_column(ForeignKey('tasks.id',ondelete='SET NULL'))
    category:Mapped[str]=mapped_column(String(24))
    source:Mapped[str]=mapped_column(String(12))
    status:Mapped[str]=mapped_column(String(12))
    started_at:Mapped[str]=mapped_column(String(32),index=True)
    ended_at:Mapped[str|None]=mapped_column(String(32))
    paused_at:Mapped[str|None]=mapped_column(String(32))
    paused_seconds:Mapped[int]=mapped_column(Integer,default=0)
    duration_seconds:Mapped[int|None]=mapped_column(Integer)
    created_at:Mapped[str]=mapped_column(String,default=now)

class ActivityInterval(Base):
    __tablename__='activity_intervals'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    app_name:Mapped[str]=mapped_column(String(120))
    started_at:Mapped[str]=mapped_column(String(32),index=True)
    ended_at:Mapped[str]=mapped_column(String(32))
    duration_seconds:Mapped[int]=mapped_column(Integer)
