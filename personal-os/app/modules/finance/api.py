"""Local manual ledger, integer minor units; no bank credentials or automatic FX."""
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal
from fastapi import APIRouter, Request, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select,func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from .models import Account, Transaction, Budget, Saving
router=APIRouter(prefix='/api/v1/finance',tags=['finance'])
Currency=Literal['KZT','USD','EUR','RUB','CNY','GBP']
Money=str
def minor(value:str,allow_negative=False):
    try:
        d=Decimal(str(value))
        if not d.is_finite() or d.as_tuple().exponent < -2 or abs(d)>100000000000:raise ValueError()
        if not allow_negative and d<0:raise ValueError()
        return int(d*100)
    except (InvalidOperation,ValueError,TypeError):raise HTTPException(422,'Сумма должна быть положительным числом с максимум двумя знаками после запятой')
def present(amount:int):return f'{Decimal(amount)/100:.2f}'
def pick(x):return {c.name:getattr(x,c.name) for c in x.__table__.columns}
class AccountIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    currency:Currency='KZT'
    opening_balance:Money=Field('0',max_length=32)
class TransactionIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    account_id:str=Field(max_length=36)
    type:Literal['income','expense']
    amount:Money=Field(min_length=1,max_length=32)
    category:str=Field('Прочее',min_length=1,max_length=80)
    description:str=Field('',max_length=2000)
    occurred_on:date
class BudgetIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    month:str=Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    currency:Currency='KZT'
    category:str=Field(min_length=1,max_length=80)
    limit:Money=Field(max_length=32)
class SavingIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    currency:Currency='KZT'
    saved:Money=Field('0',max_length=32)
    target:Money=Field(min_length=1,max_length=32)
def get(db,cls,id):
    obj=db.get(cls,id)
    if obj is None:raise HTTPException(404,'Запись не найдена')
    return obj
@router.get('/accounts')
def accounts(request:Request):
    with Session(request.app.state.engine) as db:
        rows=[]
        for a in db.scalars(select(Account).order_by(Account.created_at)):
            movements=db.scalar(select(func.coalesce(func.sum(Transaction.amount_minor),0)).where(Transaction.account_id==a.id)) or 0
            rows.append({**pick(a),'opening_balance':present(a.opening_minor),'balance':present(a.opening_minor+movements)})
        return rows
@router.post('/accounts',status_code=201)
def add_account(body:AccountIn,request:Request):
    amount=minor(body.opening_balance,allow_negative=True)
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        a=Account(title=body.title,currency=body.currency,opening_minor=amount);db.add(a);db.commit();return pick(a)
@router.delete('/accounts/{id}')
def del_account(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        a=get(db,Account,id)
        if db.scalar(select(func.count()).select_from(Transaction).where(Transaction.account_id==id)):
            raise HTTPException(409,'Сначала экспортируй и удали операции этого счёта')
        db.delete(a);db.commit();return {'deleted':True}
@router.get('/transactions')
def transactions(request:Request,limit:int=Query(200,ge=1,le=1000)):
    with Session(request.app.state.engine) as db:
        return [{**pick(t),'amount':present(abs(t.amount_minor)),'type':'income' if t.amount_minor>0 else 'expense'} for t in db.scalars(select(Transaction).order_by(Transaction.occurred_on.desc(),Transaction.created_at.desc()).limit(limit))]
@router.post('/transactions',status_code=201)
def add_transaction(body:TransactionIn,request:Request):
    value=minor(body.amount)
    if value<=0:raise HTTPException(422,'Сумма должна быть больше нуля')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        get(db,Account,body.account_id)
        t=Transaction(account_id=body.account_id,amount_minor=value if body.type=='income' else -value,category=body.category.strip(),description=body.description,occurred_on=body.occurred_on.isoformat())
        db.add(t);db.commit()
        from app.modules.automation.api import emit_event
        emit_event(request.app.state.engine,'finance.transaction',{'category':t.category})
        return pick(t)
@router.delete('/transactions/{id}')
def del_transaction(id:str,request:Request):
    with Session(request.app.state.engine) as db:db.delete(get(db,Transaction,id));db.commit();return {'deleted':True}
@router.get('/budgets')
def budgets(request:Request,month:str|None=None):
    with Session(request.app.state.engine) as db:
        stmt=select(Budget).order_by(Budget.month.desc())
        if month:stmt=stmt.where(Budget.month==month)
        result=[]
        for b in db.scalars(stmt):
            expense=db.scalar(select(func.coalesce(func.sum(-Transaction.amount_minor),0)).join(Account,Transaction.account_id==Account.id).where(Account.currency==b.currency,Transaction.amount_minor<0,Transaction.category==b.category,Transaction.occurred_on.startswith(b.month))) or 0
            result.append({**pick(b),'limit':present(b.limit_minor),'spent':present(expense),'remaining':present(b.limit_minor-expense)})
        return result
@router.post('/budgets',status_code=201)
def add_budget(body:BudgetIn,request:Request):
    value=minor(body.limit)
    if not value:raise HTTPException(422,'Лимит должен быть больше нуля')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        b=db.scalar(select(Budget).where(Budget.month==body.month,Budget.currency==body.currency,Budget.category==body.category))
        if b:b.limit_minor=value
        else:b=Budget(month=body.month,currency=body.currency,category=body.category,limit_minor=value);db.add(b)
        db.commit();return pick(b)
@router.delete('/budgets/{id}')
def del_budget(id:str,request:Request):
    with Session(request.app.state.engine) as db:db.delete(get(db,Budget,id));db.commit();return {'deleted':True}
@router.get('/savings')
def savings(request:Request):
    with Session(request.app.state.engine) as db:
        return [{**pick(s),'saved':present(s.saved_minor),'target':present(s.target_minor),'progress':round(100*s.saved_minor/s.target_minor,1)} for s in db.scalars(select(Saving).order_by(Saving.title))]
@router.post('/savings',status_code=201)
def add_saving(body:SavingIn,request:Request):
    saved,target=minor(body.saved),minor(body.target)
    if target<=0:raise HTTPException(422,'Цель должна быть больше нуля')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        s=Saving(title=body.title,currency=body.currency,saved_minor=saved,target_minor=target);db.add(s);db.commit();return pick(s)
@router.delete('/savings/{id}')
def del_saving(id:str,request:Request):
    with Session(request.app.state.engine) as db:db.delete(get(db,Saving,id));db.commit();return {'deleted':True}
@router.get('/summary')
def summary(request:Request):
    """Never add balances across currencies without actual exchange rates."""
    acc=accounts(request)
    by_currency={}
    for a in acc:by_currency[a['currency']]=present(sum(minor(x['balance'],True) for x in acc if x['currency']==a['currency']))
    return {'balances_by_currency':by_currency,'account_count':len(acc),'conversion':'Курсы валют не применяются'}
