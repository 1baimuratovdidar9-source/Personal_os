from uuid import uuid4
from sqlalchemy import String, Integer, BigInteger, ForeignKey, UniqueConstraint, Text
from sqlalchemy.orm import Mapped,mapped_column
from app.core.db import Base
from app.modules.tasks.models import now
class Account(Base):
    __tablename__='finance_accounts'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(150),nullable=False)
    currency:Mapped[str]=mapped_column(String(3),nullable=False,default='KZT')
    opening_minor:Mapped[int]=mapped_column(BigInteger,nullable=False,default=0)
    created_at:Mapped[str]=mapped_column(String,default=now)
class Transaction(Base):
    __tablename__='finance_transactions'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    account_id:Mapped[str]=mapped_column(ForeignKey('finance_accounts.id',ondelete='RESTRICT'),nullable=False,index=True)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    category:Mapped[str]=mapped_column(String(80),nullable=False,default='Прочее')
    description:Mapped[str]=mapped_column(Text,nullable=False,default='')
    occurred_on:Mapped[str]=mapped_column(String(10),nullable=False,index=True)
    created_at:Mapped[str]=mapped_column(String,default=now)
class Budget(Base):
    __tablename__='finance_budgets'
    __table_args__=(UniqueConstraint('month','currency','category',name='uq_budget_month_currency_category'),)
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    month:Mapped[str]=mapped_column(String(7),nullable=False)
    currency:Mapped[str]=mapped_column(String(3),nullable=False,default='KZT')
    category:Mapped[str]=mapped_column(String(80),nullable=False)
    limit_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
class Saving(Base):
    __tablename__='finance_savings'
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid4()))
    title:Mapped[str]=mapped_column(String(200),nullable=False)
    currency:Mapped[str]=mapped_column(String(3),nullable=False,default='KZT')
    saved_minor:Mapped[int]=mapped_column(BigInteger,nullable=False,default=0)
    target_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
