"""Suggestion-only planner: confirm proposed blocks explicitly; never rearrange fixed events."""
from datetime import date,datetime,time,timedelta,timezone
from typing import Literal
from zoneinfo import ZoneInfo
from fastapi import APIRouter,HTTPException,Query,Request
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.datetime_utils import bounds,stamp,overlap
from app.modules.settings.api import get
from app.modules.calendar.models import CalendarEvent,PlanBlock
from app.modules.calendar.api import verify_unoccupied
from app.modules.tasks.models import Task
from app.modules.priorities.api import config_for,score

router=APIRouter(prefix='/api/v1/planning',tags=['planning'])

class BlockIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    task_id:str=Field(max_length=36)
    start_at:datetime
    end_at:datetime
class BlockPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    task_id:str|None=Field(None,max_length=36)
    start_at:datetime|None=None
    end_at:datetime|None=None

class AcceptIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    blocks:list[BlockIn]=Field(min_length=1,max_length=30)

def day_window(db,day:date,start:time,end:time):
    tz=ZoneInfo(get(db,'preferences',{'timezone':'Asia/Almaty'}).get('timezone','Asia/Almaty'))
    if start>=end:raise HTTPException(422,'Время начала должно быть раньше завершения')
    local_a=datetime.combine(day,start,tzinfo=tz)
    local_b=datetime.combine(day,end,tzinfo=tz)
    return local_a.astimezone(timezone.utc),local_b.astimezone(timezone.utc),tz

def occupied(db,start,end):
    a,b=stamp(start),stamp(end)
    ranges=[]
    for model in (CalendarEvent,PlanBlock):
        ranges += [(max(start,datetime.fromisoformat(x.start_at)),min(end,datetime.fromisoformat(x.end_at)))
                  for x in db.scalars(select(model).where(model.end_at>a,model.start_at<b))]
    return sorted(ranges)

@router.get('/propose')
def propose(request:Request,day:date,start:time=time(15),end:time=time(21)):
    with Session(request.app.state.engine) as db:
        a,b,tz=day_window(db,day,start,end)
        reserved=occupied(db,a,b)
        tasks=list(db.scalars(select(Task).where(Task.status.in_(['pending','in_progress']))))
        already={x.task_id for x in db.scalars(select(PlanBlock))}
        config=config_for(db)
        scored=sorted([(score(t,config.weights.model_dump(),day),t) for t in tasks if t.id not in already],key=lambda x:-x[0]['score'])
        # Keep 20% of available time unallocated; include 10m between blocks.
        budget=int(((b-a).total_seconds()-sum((y-x).total_seconds() for x,y in reserved))*.8)
        budget=max(0,budget)
        proposals=[];skipped=[];cursor=a;used=0
        for s,t in scored:
            needed=t.estimated_minutes*60
            if used+needed>budget:
                skipped.append({'task_id':t.id,'title':t.title,'reason':'Не хватает свободного времени'});continue
            candidate=cursor;found=False
            while candidate+timedelta(seconds=needed)<=b:
                conflicting=next(((x,y) for x,y in reserved if x<candidate+timedelta(seconds=needed) and candidate<y),None)
                if conflicting:candidate=conflicting[1];continue
                found=True;break
            if not found:
                skipped.append({'task_id':t.id,'title':t.title,'reason':'Нет непрерывного интервала'});continue
            finish=candidate+timedelta(seconds=needed)
            proposals.append({'task_id':t.id,'title':t.title,'start_at':stamp(candidate),'end_at':stamp(finish),'score':s['score']})
            reserved=sorted(reserved+[(candidate,finish)])
            cursor=finish+timedelta(minutes=10)
            used+=needed
        return {'date':day,'timezone':str(tz),'blocks':proposals,'skipped':skipped,
                'warning':'Предложение не сохранено. Для применения подтвердите его.'}

@router.get('/blocks')
def blocks(request:Request,day:date|None=None,week_start:date|None=None,from_at:datetime|None=None,to_at:datetime|None=None):
    with Session(request.app.state.engine) as db:
        stmt=select(PlanBlock).order_by(PlanBlock.start_at)
        if week_start is not None or day is not None:
            selected=week_start if week_start is not None else day
            if not 2000 <= selected.year <= 2099:raise HTTPException(422,'Дата вне диапазона')
            if week_start is not None:selected-=timedelta(days=selected.weekday())
            tz=ZoneInfo(get(db,'preferences',{'timezone':'Asia/Almaty'}).get('timezone','Asia/Almaty'))
            a=datetime.combine(selected,time.min,tzinfo=tz).astimezone(timezone.utc)
            b=datetime.combine(selected+timedelta(days=7 if week_start is not None else 1),time.min,tzinfo=tz).astimezone(timezone.utc)
            stmt=stmt.where(PlanBlock.end_at>stamp(a),PlanBlock.start_at<stamp(b))
        elif from_at or to_at:
            if from_at and to_at and from_at>=to_at:
                raise HTTPException(422,'Неверный диапазон')
            if from_at:stmt=stmt.where(PlanBlock.end_at>stamp(from_at))
            if to_at:stmt=stmt.where(PlanBlock.start_at<stamp(to_at))
        items=db.scalars(stmt.limit(500 if (from_at or to_at) else 300)).all()
        return [{'id':x.id,'task_id':x.task_id,'task_title':db.get(Task,x.task_id).title if db.get(Task,x.task_id) else '(удалено)',
                 'start_at':x.start_at,'end_at':x.end_at} for x in items]

@router.post('/accept',status_code=201)
def accept(body:AcceptIn,request:Request):
    with Session(request.app.state.engine) as db:
        ranges=[];pending=[]
        for item in body.blocks:
            task=db.get(Task,item.task_id)
            if task is None or task.status not in ('pending','in_progress'):raise HTTPException(422,'Выберите активные задачи')
            a,b=bounds(item.start_at,item.end_at,max_hours=6)
            verify_unoccupied(db,a,b)
            if any(overlap(a,b,c,d) for c,d in ranges):raise HTTPException(409,'Блоки пересекаются между собой')
            ranges.append((a,b));pending.append(PlanBlock(task_id=item.task_id,start_at=a,end_at=b))
        db.add_all(pending);db.commit()
        return {'created':len(pending)}

@router.patch('/blocks/{id}')
def edit_block(id:str,body:BlockPatch,request:Request):
    """Edit one confirmed block without moving fixed events or other blocks."""
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        item=db.get(PlanBlock,id)
        if item is None:raise HTTPException(404,'Блок не найден')
        values=body.model_dump(exclude_unset=True)
        if not values or any(v is None for v in values.values()):
            raise HTTPException(422,'Укажите новое время или задачу')
        task_id=values.get('task_id',item.task_id)
        task=db.get(Task,task_id)
        if task is None:raise HTTPException(422,'Задача не найдена')
        if task_id!=item.task_id:
            if task.status not in ('pending','in_progress'):
                raise HTTPException(422,'Выберите активную задачу')
            if db.scalar(select(PlanBlock.id).where(PlanBlock.task_id==task_id,PlanBlock.id!=id).limit(1)):
                raise HTTPException(409,'Задача уже есть в плане')
        a,b=bounds(values.get('start_at',datetime.fromisoformat(item.start_at)),
                   values.get('end_at',datetime.fromisoformat(item.end_at)),max_hours=6)
        for event in db.scalars(select(CalendarEvent).where(CalendarEvent.start_at<b,CalendarEvent.end_at>a)):
            raise HTTPException(409,'Время занято фиксированным событием')
        for other in db.scalars(select(PlanBlock).where(PlanBlock.id!=id,PlanBlock.start_at<b,PlanBlock.end_at>a)):
            raise HTTPException(409,'Время занято другой запланированной задачей')
        item.task_id=task_id;item.start_at=a;item.end_at=b
        db.commit()
        return {'id':item.id,'task_id':item.task_id,'task_title':task.title,
                'start_at':item.start_at,'end_at':item.end_at}

@router.delete('/blocks')
def clear_blocks(request:Request,day:date,scope:Literal['day','week']='day'):
    """Explicitly remove confirmed blocks for one local day or calendar week.

    Fixed calendar events and underlying tasks are never deleted.
    """
    if not 2000<=day.year<=2099:raise HTTPException(422,'Дата вне диапазона')
    start=day-timedelta(days=day.weekday()) if scope=='week' else day
    with Session(request.app.state.engine) as db:
        tz=ZoneInfo(get(db,'preferences',{'timezone':'Asia/Almaty'}).get('timezone','Asia/Almaty'))
        a=stamp(datetime.combine(start,time.min,tzinfo=tz))
        b=stamp(datetime.combine(start+timedelta(days=7 if scope=='week' else 1),time.min,tzinfo=tz))
        found=list(db.scalars(select(PlanBlock).where(PlanBlock.end_at>a,PlanBlock.start_at<b)))
        for item in found:db.delete(item)
        db.commit()
        return {'deleted':len(found)}

@router.delete('/blocks/{id}')
def delete(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        block=db.get(PlanBlock,id)
        if not block:raise HTTPException(404,'Блок не найден')
        db.delete(block);db.commit();return {'deleted':True}

@router.get('/week-preview')
def week_preview(request:Request, week_start:date, start:time=time(15), end:time=time(21)):
    """Seven-day proposal. Read-only; each unscheduled task appears at most once."""
    monday=week_start-timedelta(days=week_start.weekday())
    if not 2000 <= monday.year <= 2099:raise HTTPException(422,'Дата вне диапазона')
    with Session(request.app.state.engine) as db:
        config=config_for(db)
        tasks=list(db.scalars(select(Task).where(Task.status.in_(['pending','in_progress'])).limit(2500)))
        scheduled={x for x in db.scalars(select(PlanBlock.task_id))}
        remaining={t.id:t for t in tasks if t.id not in scheduled}
        week=[]; all_blocks=[]
        for day_offset in range(7):
            day=monday+timedelta(days=day_offset)
            a,b,tz=day_window(db,day,start,end)
            reserved=occupied(db,a,b)
            busy=sum((y-x).total_seconds() for x,y in reserved)
            available=max(0,int((b-a).total_seconds()-busy))
            budget=int(available*.8)
            used=0; cursor=a; blocks=[]
            ordered=sorted(remaining.values(),key=lambda t:-score(t,config.weights.model_dump(),day)['score'])
            for task in ordered:
                if len(blocks)>=6 or len(all_blocks)>=30:break
                seconds=task.estimated_minutes*60
                if seconds>budget-used:continue
                candidate=cursor
                while candidate+timedelta(seconds=seconds)<=b:
                    conflict=next(((x,y) for x,y in reserved if x<candidate+timedelta(seconds=seconds) and candidate<y),None)
                    if conflict: candidate=conflict[1];continue
                    break
                if candidate+timedelta(seconds=seconds)>b:continue
                finish=candidate+timedelta(seconds=seconds)
                record={'task_id':task.id,'title':task.title,'start_at':stamp(candidate),'end_at':stamp(finish),
                        'score':score(task,config.weights.model_dump(),day)['score']}
                blocks.append(record);all_blocks.append(record)
                reserved.append((candidate,finish));reserved.sort()
                cursor=finish+timedelta(minutes=10);used+=seconds
                del remaining[task.id]
            week.append({'day':day.isoformat(),'blocks':blocks,'free_minutes':available//60,
                         'unallocated_minutes':max(0,(available-used)//60)})
        return {'week_start':monday.isoformat(),'timezone':str(tz),'days':week,'blocks':all_blocks,
                'remaining_tasks':len(remaining),'warning':'Ничего не сохранено. Принятие требует явного подтверждения.'}
