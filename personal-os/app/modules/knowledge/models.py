from uuid import uuid4
from sqlalchemy import String, Text, ForeignKey
from sqlalchemy.orm import Mapped,mapped_column
from app.core.db import Base
from app.modules.tasks.models import now

class Folder(Base):
    __tablename__='knowledge_folders'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    parent_id:Mapped[str|None]=mapped_column(String(36),ForeignKey('knowledge_folders.id',ondelete='RESTRICT'),nullable=True)
    created_at:Mapped[str]=mapped_column(String,default=now)

class Page(Base):
    __tablename__='knowledge_pages'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    body:Mapped[str]=mapped_column(Text,nullable=False,default='')
    tags_json:Mapped[str]=mapped_column(Text,nullable=False,default='[]')
    folder_id:Mapped[str|None]=mapped_column(String(36),ForeignKey('knowledge_folders.id',ondelete='SET NULL'),nullable=True)
    created_at:Mapped[str]=mapped_column(String,default=now)
    updated_at:Mapped[str]=mapped_column(String,default=now,onupdate=now)
