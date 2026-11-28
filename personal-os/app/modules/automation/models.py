from uuid import uuid4
from sqlalchemy import String, Text, Boolean, ForeignKey
from sqlalchemy.orm import Mapped,mapped_column
from app.core.db import Base
from app.modules.tasks.models import now
class AutomationRule(Base):
    __tablename__='automation_rules'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    enabled:Mapped[bool]=mapped_column(Boolean,nullable=False,default=False)
    event:Mapped[str]=mapped_column(String(50),nullable=False)
    filter_category:Mapped[str]=mapped_column(String(80),nullable=False,default='')
    action:Mapped[str]=mapped_column(String(30),nullable=False)
    action_text:Mapped[str]=mapped_column(String(200),nullable=False)
    created_at:Mapped[str]=mapped_column(String,default=now)
class AutomationRun(Base):
    __tablename__='automation_runs'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    rule_id:Mapped[str]=mapped_column(ForeignKey('automation_rules.id',ondelete='CASCADE'),nullable=False,index=True)
    event:Mapped[str]=mapped_column(String(50),nullable=False)
    status:Mapped[str]=mapped_column(String(20),nullable=False)
    message:Mapped[str]=mapped_column(String(300),nullable=False,default='')
    created_at:Mapped[str]=mapped_column(String,default=now)
class Notification(Base):
    __tablename__='personal_notifications'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    text:Mapped[str]=mapped_column(String(250),nullable=False)
    read:Mapped[bool]=mapped_column(Boolean,nullable=False,default=False)
    created_at:Mapped[str]=mapped_column(String,default=now)
