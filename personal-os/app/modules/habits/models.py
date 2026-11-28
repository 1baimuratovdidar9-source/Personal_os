from uuid import uuid4
from sqlalchemy import String, Integer, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base
from app.modules.tasks.models import now
class Habit(Base):
    __tablename__='habits'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    frequency:Mapped[str]=mapped_column(String(12),default='daily')
    weekly_target:Mapped[int]=mapped_column(Integer,default=5)
    source:Mapped[str]=mapped_column(String(16),default='manual')
    min_minutes:Mapped[int]=mapped_column(Integer,default=20)
    created_at:Mapped[str]=mapped_column(String,default=now)
class HabitEntry(Base):
    __tablename__='habit_entries'
    __table_args__=(UniqueConstraint('habit_id','day',name='uq_habit_day'),)
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    habit_id:Mapped[str]=mapped_column(ForeignKey('habits.id',ondelete='CASCADE'),nullable=False,index=True)
    day:Mapped[str]=mapped_column(String(10),nullable=False)
