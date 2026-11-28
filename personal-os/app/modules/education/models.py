from uuid import uuid4
from sqlalchemy import String, Text, Float, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base
from app.modules.tasks.models import now

class StudyTrack(Base):
    __tablename__='study_tracks'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    kind:Mapped[str]=mapped_column(String(20),nullable=False,default='custom')
    description:Mapped[str]=mapped_column(Text,nullable=False,default='')
    target_score:Mapped[float|None]=mapped_column(Float,nullable=True)
    created_at:Mapped[str]=mapped_column(String,default=now)

class StudyResult(Base):
    __tablename__='study_results'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    track_id:Mapped[str]=mapped_column(String(36),ForeignKey('study_tracks.id',ondelete='CASCADE'),nullable=False,index=True)
    section:Mapped[str]=mapped_column(String(80),nullable=False,default='Общий')
    score:Mapped[float]=mapped_column(Float,nullable=False)
    max_score:Mapped[float|None]=mapped_column(Float,nullable=True)
    taken_on:Mapped[str]=mapped_column(String(10),nullable=False)
    notes:Mapped[str]=mapped_column(Text,nullable=False,default='')
    created_at:Mapped[str]=mapped_column(String,default=now)
