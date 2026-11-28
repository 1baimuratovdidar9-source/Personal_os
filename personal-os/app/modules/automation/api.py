"""Whitelist-only event rules, no arbitrary code execution, no remote actions.

Mutation routes call emit_event *after commit*; this function is deliberately
non-recursive and generated tasks do not trigger new automation events.
"""
from typing import Literal
from fastapi import APIRouter,Request,HTTPException,Query
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from .models import AutomationRule,AutomationRun,Notification
router=APIRouter(prefix='/api/v1/automation',tags=['automation'])
Event=Literal['task.created','task.completed','study.result','finance.transaction','time.finished']
Action=Literal['notification','create_note','create_task']
class RuleIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    enabled:bool=False
    event:Event
    filter_category:str=Field('',max_length=80)
    action:Action
    action_text:str=Field(min_length=1,max_length=200)
def pick(x):return {c.name:getattr(x,c.name) for c in x.__table__.columns}

def emit_event(engine,event,payload):
    """Best effort; failures must not roll back user's core action."""
    from app.modules.notes.models import Note
    from app.modules.tasks.models import Task
    try:
        with Session(engine) as db:
            rules=list(db.scalars(select(AutomationRule).where(AutomationRule.enabled==True,AutomationRule.event==event).limit(100)))
            for rule in rules:
                if rule.filter_category and rule.filter_category.casefold()!=str(payload.get('category','')).casefold():continue
                try:
                    detail=rule.action_text
                    if rule.action=='notification':db.add(Notification(text=detail))
                    elif rule.action=='create_note':db.add(Note(title=detail,body='Создано автоматизацией: '+event))
                    elif rule.action=='create_task':db.add(Task(title=detail,description='Создано автоматизацией: '+event))
                    db.add(AutomationRun(rule_id=rule.id,event=event,status='ok',message=detail))
                    db.flush()
                except Exception:
                    db.rollback()  # One malformed rule must not crash the source route
            db.commit()
    except Exception:
        pass
@router.get('/rules')
def list_rules(request:Request):
    with Session(request.app.state.engine) as db:
        return [pick(x) for x in db.scalars(select(AutomationRule).order_by(AutomationRule.created_at.desc()).limit(300))]
@router.post('/rules',status_code=201)
def create(body:RuleIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        r=AutomationRule(**body.model_dump());db.add(r);db.commit();return pick(r)
@router.patch('/rules/{id}')
def edit(id:str,body:RuleIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        r=db.get(AutomationRule,id)
        if not r:raise HTTPException(404,'Правило не найдено')
        for k,v in body.model_dump().items():setattr(r,k,v)
        db.commit();return pick(r)
@router.delete('/rules/{id}')
def delete(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        r=db.get(AutomationRule,id)
        if not r:raise HTTPException(404,'Правило не найдено')
        db.delete(r);db.commit();return {'deleted':True}
@router.get('/runs')
def runs(request:Request,limit:int=Query(80,ge=1,le=500)):
    with Session(request.app.state.engine) as db:
        return [pick(x) for x in db.scalars(select(AutomationRun).order_by(AutomationRun.created_at.desc()).limit(limit))]
@router.get('/notifications')
def notifications(request:Request):
    with Session(request.app.state.engine) as db:
        return [pick(x) for x in db.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(100))]
@router.post('/notifications/{id}/read')
def read(id:str,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        n=db.get(Notification,id)
        if not n:raise HTTPException(404,'Уведомление не найдено')
        n.read=True;db.commit();return pick(n)
