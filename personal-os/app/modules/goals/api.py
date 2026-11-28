from datetime import date
from typing import Literal
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from app.modules.tasks.models import Task, now
from .models import Goal

router=APIRouter(prefix='/api/v1/goals',tags=['goals'])
class GoalIn(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    title: Title
    description: str=Field('',max_length=5000)
    target_date: date | None=None
    progress_mode: Literal['manual','tasks']='manual'
    current_value: float=Field(0,ge=0,le=1e12)
    target_value: float=Field(100,gt=0,le=1e12)
    unit: str=Field('%',max_length=40)
class GoalPatch(GoalIn):
    title: Title | None=None


def get_goal(db,id):
    row=db.get(Goal,id)
    if row is None: raise HTTPException(404,'Цель не найдена')
    return row

def serialize(db,row):
    data={k:getattr(row,k) for k in ('id','title','description','status','target_date','progress_mode','current_value','target_value','unit','created_at','updated_at','archived_at')}
    counts=dict(db.execute(select(Task.status,func.count()).where(Task.goal_id==row.id,Task.status!='archived').group_by(Task.status)).all())
    total=sum(counts.values()); completed=counts.get('completed',0)
    data.update(task_count=total,completed_tasks=completed,progress=(min(100,round(100*row.current_value/row.target_value,1)) if row.progress_mode=='manual' else (round(100*completed/total,1) if total else None)))
    return data

@router.get('')
def list_goals(request:Request,status:Literal['active','archived','all']='active'):
    with Session(request.app.state.engine) as db:
        stmt=select(Goal).order_by(Goal.updated_at.desc())
        if status!='all': stmt=stmt.where(Goal.status==status)
        return [serialize(db,g) for g in db.scalars(stmt)]
@router.post('',status_code=201)
def create(body:GoalIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        row=Goal(**body.model_dump()); db.add(row); db.commit(); return serialize(db,row)
@router.get('/{id}')
def read(id:str,request:Request):
    with Session(request.app.state.engine) as db: return serialize(db,get_goal(db,id))
@router.patch('/{id}')
def update(id:str,body:GoalPatch,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        row=get_goal(db,id)
        changes=body.model_dump(exclude_unset=True)
        if any(v is None for k,v in changes.items() if k!='target_date'): raise HTTPException(422,'Поле не может быть пустым')
        for k,v in changes.items(): setattr(row,k,v)
        db.commit(); return serialize(db,row)
@router.post('/{id}/archive')
@router.post('/{id}/restore')
def archive_restore(id:str,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        row=get_goal(db,id); archive=request.url.path.endswith('/archive'); row.status='archived' if archive else 'active'; row.archived_at=now() if archive else None; db.commit(); return serialize(db,row)

@router.delete('/{id}')
def delete_goal(id:str,request:Request):
    """Delete the goal, retaining all tasks by unsetting their goal references.

    SQLite foreign keys (ON DELETE SET NULL) protect tasks, including archived
    tasks. This operation never deletes task history or scheduled blocks.
    """
    with Session(request.app.state.engine) as db:
        row=get_goal(db,id)
        linked=db.scalar(select(func.count()).select_from(Task).where(Task.goal_id==id)) or 0
        db.delete(row)
        db.commit()
        return {'deleted':True,'unlinked_tasks':linked}
