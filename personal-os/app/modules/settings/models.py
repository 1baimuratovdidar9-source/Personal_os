from sqlalchemy import String, JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.core.db import Base

class Setting(Base):
    __tablename__ = 'settings'
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[dict | list | str] = mapped_column(JSON)
