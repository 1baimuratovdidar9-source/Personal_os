from datetime import date,datetime,timedelta,timezone
from typing import Literal
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from app.modules.settings.api import get as setting_get
from app.modules.time_tracker.models import TimeSession
from .models import Habit,HabitEntry
router=APIRouter(prefix='/api/v1/habits',tags=['habits'])
class HabitIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    frequency:Literal['daily','weekly']='daily'
    weekly_target:int=Field(5,ge=1,le=7)
    source:Literal['manual','study','projects','rest','other']='manual'
    min_minutes:int=Field(20,ge=1,le=720)
class EntryIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    day:date
    completed:bool=True

def pick(row):return {c.name:getattr(row,c.name) for c in row.__table__.columns}
def tz(db):
    value=setting_get(db,'preferences',{'timezone':'Asia/Almaty'}).get('timezone','Asia/Almaty')
    return ZoneInfo(value)
def daily_status(db,habit,day):
    if db.scalar(select(HabitEntry).where(HabitEntry.habit_id==habit.id,HabitEntry.day==day.isoformat())):return True
    if habit.source=='manual':return False
    zone=tz(db)
    a=datetime.combine(day,datetime.min.time(),tzinfo=zone).astimezone(timezone.utc)
    b=datetime.combine(day+timedelta(days=1),datetime.min.time(),tzinfo=zone).astimezone(timezone.utc)
    # Count only completed sessions that START on this local day; no double counting across days.
    total=sum(s.duration_seconds or 0 for s in db.scalars(select(TimeSession).where(TimeSession.category==habit.source,TimeSession.status=='finished',TimeSession.started_at>=a.isoformat(),TimeSession.started_at<b.isoformat())))
    return total>=habit.min_minutes*60
@router.get('')
def list_habits(request:Request):
    with Session(request.app.state.engine) as db:
        day=datetime.now(tz(db)).date();start=day-timedelta(days=6)
        result=[]
        for h in db.scalars(select(Habit).order_by(Habit.created_at).limit(300)):
            week=[{'day':(start+timedelta(days=i)).isoformat(),'done':daily_status(db,h,start+timedelta(days=i))} for i in range(7)]
            result.append({**pick(h),'week':week,'completed_this_week':sum(x['done'] for x in week),'today':week[-1]['done']})
        return result
@router.post('',status_code=201)
def create(body:HabitIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        h=Habit(**body.model_dump());db.add(h);db.commit();return pick(h)
@router.patch('/{id}')
def edit(id:str,body:HabitIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        h=db.get(Habit,id)
        if not h:raise HTTPException(404,'Привычка не найдена')
        for k,v in body.model_dump().items():setattr(h,k,v)
        db.commit();return pick(h)
@router.post('/{id}/entry')
def mark(id:str,body:EntryIn,request:Request):
    with Session(request.app.state.engine) as db:
        h=db.get(Habit,id)
        if not h:raise HTTPException(404,'Привычка не найдена')
        if body.day>datetime.now(tz(db)).date():raise HTTPException(422,'Нельзя отмечать будущие дни')
        entry=db.scalar(select(HabitEntry).where(HabitEntry.habit_id==id,HabitEntry.day==body.day.isoformat()))
        if body.completed and not entry:db.add(HabitEntry(habit_id=id,day=body.day.isoformat()))
        elif not body.completed and entry:db.delete(entry)
        db.commit();return {'saved':True,'day':body.day}
@router.delete('/{id}')
def delete(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        h=db.get(Habit,id)
        if not h:raise HTTPException(404,'Привычка не найдена')
        db.delete(h);db.commit();return {'deleted':True}
