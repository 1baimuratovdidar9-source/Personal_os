"""One active timer, explicit manual sessions, separate opt-in app observations."""
from datetime import datetime,timezone,timedelta,date
from typing import Literal
from fastapi import APIRouter,HTTPException,Request,Query
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.datetime_utils import bounds,stamp,current,overlap
from app.modules.tasks.models import Task
from .models import TimeSession, ActivityInterval

router=APIRouter(prefix='/api/v1/time',tags=['time'])
Category=Literal['study','projects','rest','other']
class TimerStart(BaseModel):
    model_config=ConfigDict(extra='forbid')
    task_id:str|None=Field(None,max_length=36)
    category:Category='study'
class ManualIn(TimerStart):
    start_at:datetime
    end_at:datetime
class SessionOut(BaseModel):
    model_config=ConfigDict(from_attributes=True)
    id:str
    task_id:str|None
    category:str
    source:str
    status:str
    started_at:str
    ended_at:str|None
    paused_at:str|None
    paused_seconds:int
    duration_seconds:int|None


def validate_task(db,task_id):
    if task_id is not None:
        task=db.get(Task,task_id)
        if task is None or task.status=='archived':raise HTTPException(422,'Задача не найдена или находится в архиве')

def active(db):
    return db.scalar(select(TimeSession).where(TimeSession.status.in_(['running','paused'])))

def check_overlap(db,start,end,ignore_id=None):
    for s in db.scalars(select(TimeSession).where(TimeSession.started_at<end,TimeSession.ended_at>start)):
        if s.id!=ignore_id:raise HTTPException(409,'Время пересекается с другой записью')

@router.get('',response_model=list[SessionOut])
def sessions(request:Request,limit:int=Query(100,ge=1,le=300)):
    with Session(request.app.state.engine) as db:
        return list(db.scalars(select(TimeSession).order_by(TimeSession.started_at.desc()).limit(limit)))

@router.post('/manual',status_code=201,response_model=SessionOut)
def manual(body:ManualIn,request:Request):
    a,b=bounds(body.start_at,body.end_at,max_hours=16)
    duration=int((datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds())
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        validate_task(db,body.task_id)
        check_overlap(db,a,b)
        timer=active(db)
        if timer and timer.started_at<b:raise HTTPException(409,'Интервал пересекается с активным таймером')
        item=TimeSession(task_id=body.task_id,category=body.category,source='manual',status='finished',started_at=a,ended_at=b,paused_seconds=0,duration_seconds=duration)
        db.add(item);db.commit();return item

@router.get('/active',response_model=SessionOut|None)
def get_active(request:Request):
    with Session(request.app.state.engine) as db:return active(db)

@router.post('/start',status_code=201,response_model=SessionOut)
def start(body:TimerStart,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        if active(db):raise HTTPException(409,'Сначала остановите текущий таймер')
        validate_task(db,body.task_id)
        item=TimeSession(task_id=body.task_id,category=body.category,source='timer',status='running',started_at=stamp(current()),paused_seconds=0)
        db.add(item);db.commit();return item

@router.post('/pause',response_model=SessionOut)
def pause(request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        item=active(db)
        if not item or item.status!='running':raise HTTPException(409,'Нет запущенного таймера')
        item.status='paused';item.paused_at=stamp(current());db.commit();return item

@router.post('/resume',response_model=SessionOut)
def resume(request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        item=active(db)
        if not item or item.status!='paused':raise HTTPException(409,'Нет таймера на паузе')
        now=stamp(current())
        item.paused_seconds+=int((datetime.fromisoformat(now)-datetime.fromisoformat(item.paused_at)).total_seconds())
        item.paused_at=None;item.status='running';db.commit();return item

@router.post('/stop',response_model=SessionOut)
def stop(request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        item=active(db)
        if not item:raise HTTPException(409,'Нет активного таймера')
        now=stamp(current());paused=item.paused_seconds
        if item.paused_at:paused+=int((datetime.fromisoformat(now)-datetime.fromisoformat(item.paused_at)).total_seconds())
        check_overlap(db,item.started_at,now,ignore_id=item.id)
        item.ended_at=now;item.paused_at=None;item.paused_seconds=paused;item.status='finished'
        item.duration_seconds=max(0,int((datetime.fromisoformat(now)-datetime.fromisoformat(item.started_at)).total_seconds())-paused)
        db.commit()
        from app.modules.automation.api import emit_event
        emit_event(request.app.state.engine,'time.finished',{'category':item.category})
        return item

@router.delete('/{id}')
def delete(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        item=db.get(TimeSession,id)
        if not item:raise HTTPException(404,'Запись не найдена')
        if item.status in ('running','paused'):raise HTTPException(409,'Остановите таймер перед удалением')
        db.delete(item);db.commit();return {'deleted':True}

@router.get('/report/summary')
def summary(request:Request,day:date|None=None):
    with Session(request.app.state.engine) as db:
        sessions=list(db.scalars(select(TimeSession).where(TimeSession.status=='finished')))
        apps=list(db.scalars(select(ActivityInterval)))
        # Session and app-monitor totals are separate; never naively add them as productive time.
        if day:
            from zoneinfo import ZoneInfo
            from app.modules.settings.api import get
            tz=ZoneInfo(get(db,'preferences',{'timezone':'Asia/Almaty'}).get('timezone','Asia/Almaty'))
            a=datetime.combine(day,datetime.min.time(),tzinfo=tz).astimezone(timezone.utc)
            b=(datetime.combine(day,datetime.min.time(),tzinfo=tz)+timedelta(days=1)).astimezone(timezone.utc)
            def included(item):return datetime.fromisoformat(item.started_at)<b and datetime.fromisoformat(item.ended_at)>a
            # Count only visible portions; paused time cannot be segmented, so reports filter by session start for this release.
            sessions=[s for s in sessions if a<=datetime.fromisoformat(s.started_at)<b]
            apps=[x for x in apps if included(x)]
        totals={k:sum(s.duration_seconds or 0 for s in sessions if s.category==k) for k in ('study','projects','rest','other')}
        applications={}
        for x in apps:applications[x.app_name]=applications.get(x.app_name,0)+x.duration_seconds
        return {'categories':totals,'tracked_seconds':sum(totals.values()),'apps':applications,'activity_seconds':sum(applications.values()),
                'note':'Данные приложений показываются отдельно и не прибавляются к времени занятий.'}


@router.delete('/activity/history')
def clear_activity(request:Request):
    """Delete only auto-collected application intervals; preserve manual/timer sessions."""
    from sqlalchemy import delete as sql_delete
    with Session(request.app.state.engine) as db:
        result=db.execute(sql_delete(ActivityInterval))
        db.commit()
        return {'deleted':result.rowcount}


@router.get('/status')
def clock_status(request:Request):
    with Session(request.app.state.engine) as db:
        return {'active':active(db),'server_now':current().isoformat()}
