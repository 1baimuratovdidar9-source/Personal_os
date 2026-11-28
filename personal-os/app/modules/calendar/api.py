from datetime import datetime, timezone
from typing import Annotated
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.datetime_utils import bounds, overlap
from .models import CalendarEvent, PlanBlock

router=APIRouter(prefix='/api/v1/calendar',tags=['calendar'])
Title=Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=200)]

class EventIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    description:str=Field('',max_length=5000)
    start_at:datetime
    end_at:datetime
class EventPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title|None=None
    description:str|None=Field(None,max_length=5000)
    start_at:datetime|None=None
    end_at:datetime|None=None
class EventOut(BaseModel):
    model_config=ConfigDict(from_attributes=True)
    id:str
    title:str
    description:str
    start_at:str
    end_at:str


def verify_unoccupied(db,start,end,exclude_id=None):
    # Both fixed events and confirmed task blocks reserve time.
    for model in (CalendarEvent,PlanBlock):
        for other in db.scalars(select(model).where(model.start_at<end,model.end_at>start)):
            if model is CalendarEvent and other.id==exclude_id:continue
            raise HTTPException(409,'Время занято событием или запланированной задачей')

@router.get('',response_model=list[EventOut])
def events(request:Request, from_at:datetime|None=None,to_at:datetime|None=None,limit:int=Query(200,ge=1,le=500)):
    if from_at and to_at and from_at>=to_at:raise HTTPException(422,'Неверный диапазон')
    stmt=select(CalendarEvent)
    if from_at:
        from app.core.datetime_utils import stamp
        stmt=stmt.where(CalendarEvent.end_at>stamp(from_at))
    if to_at:
        from app.core.datetime_utils import stamp
        stmt=stmt.where(CalendarEvent.start_at<stamp(to_at))
    with Session(request.app.state.engine) as db:return list(db.scalars(stmt.order_by(CalendarEvent.start_at).limit(limit)))

@router.post('',response_model=EventOut,status_code=201)
def create_event(body:EventIn,request:Request):
    a,b=bounds(body.start_at,body.end_at)
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        verify_unoccupied(db,a,b)
        item=CalendarEvent(title=body.title,description=body.description,start_at=a,end_at=b)
        db.add(item);db.commit();return item

@router.patch('/{id}',response_model=EventOut)
def edit_event(id:str,body:EventPatch,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        item=db.get(CalendarEvent,id)
        if not item:raise HTTPException(404,'Событие не найдено')
        changes=body.model_dump(exclude_unset=True)
        if any(v is None for v in changes.values()):raise HTTPException(422,'Нельзя очистить обязательные поля')
        a,b=bounds(changes.get('start_at',datetime.fromisoformat(item.start_at)),changes.get('end_at',datetime.fromisoformat(item.end_at)))
        verify_unoccupied(db,a,b,id)
        for k in ('title','description'):
            if k in changes:setattr(item,k,changes[k])
        item.start_at=a;item.end_at=b;db.commit();return item

@router.delete('/{id}')
def delete_event(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        item=db.get(CalendarEvent,id)
        if not item:raise HTTPException(404,'Событие не найдено')
        db.delete(item);db.commit()
        return {'deleted':True}
