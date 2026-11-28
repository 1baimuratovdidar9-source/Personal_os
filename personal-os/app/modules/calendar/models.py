from uuid import uuid4
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base
from app.modules.tasks.models import now

class CalendarEvent(Base):
    __tablename__='calendar_events'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200))
    description:Mapped[str]=mapped_column(Text,default='')
    start_at:Mapped[str]=mapped_column(String(32),index=True)
    end_at:Mapped[str]=mapped_column(String(32))
    created_at:Mapped[str]=mapped_column(String,default=now)

class PlanBlock(Base):
    __tablename__='plan_blocks'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    task_id:Mapped[str]=mapped_column(ForeignKey('tasks.id',ondelete='CASCADE'))
    start_at:Mapped[str]=mapped_column(String(32),index=True)
    end_at:Mapped[str]=mapped_column(String(32))
    created_at:Mapped[str]=mapped_column(String,default=now)
