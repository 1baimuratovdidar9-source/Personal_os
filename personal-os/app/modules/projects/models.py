from uuid import uuid4
from sqlalchemy import String, Text, Integer, ForeignKey, Date
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base
from app.modules.tasks.models import now

class Project(Base):
    __tablename__='projects'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    description:Mapped[str]=mapped_column(Text,nullable=False,default='')
    status:Mapped[str]=mapped_column(String(16),nullable=False,default='active')
    mode:Mapped[str]=mapped_column(String(16),nullable=False,default='simple')
    deadline:Mapped[str|None]=mapped_column(String(10))
    created_at:Mapped[str]=mapped_column(String,default=now)

class WorkItem(Base):
    __tablename__='project_work_items'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    project_id:Mapped[str]=mapped_column(ForeignKey('projects.id',ondelete='CASCADE'),nullable=False,index=True)
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    stage:Mapped[str]=mapped_column(String(20),default='todo')
    due_on:Mapped[str|None]=mapped_column(String(10))
    task_id:Mapped[str|None]=mapped_column(ForeignKey('tasks.id',ondelete='SET NULL'))
    created_at:Mapped[str]=mapped_column(String,default=now)

class Milestone(Base):
    __tablename__='project_milestones'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    project_id:Mapped[str]=mapped_column(ForeignKey('projects.id',ondelete='CASCADE'),nullable=False,index=True)
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    due_on:Mapped[str|None]=mapped_column(String(10))
    completed:Mapped[bool]=mapped_column(default=False)
