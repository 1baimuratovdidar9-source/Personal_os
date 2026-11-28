from datetime import date
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from app.modules.tasks.models import Task
from .models import Project, WorkItem, Milestone
router=APIRouter(prefix='/api/v1/projects',tags=['projects'])
class ProjectIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    description:str=Field('',max_length=5000)
    mode:Literal['simple','advanced']='simple'
    status:Literal['active','paused','completed']='active'
    deadline:date|None=None
class ProjectPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title|None=None
    description:str|None=Field(None,max_length=5000)
    mode:Literal['simple','advanced']|None=None
    status:Literal['active','paused','completed']|None=None
    deadline:date|None=None
class WorkIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    stage:Literal['backlog','todo','doing','done']='todo'
    due_on:date|None=None
    task_id:str|None=Field(None,max_length=36)
class WorkPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title|None=None
    stage:Literal['backlog','todo','doing','done']|None=None
    due_on:date|None=None
    task_id:str|None=Field(None,max_length=36)
class MilestoneIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    due_on:date|None=None

def pick(row): return {c.name:getattr(row,c.name) for c in row.__table__.columns}
def get(db,cls,id):
    r=db.get(cls,id)
    if not r:raise HTTPException(404,'Запись не найдена')
    return r
@router.get('')
def list_projects(request:Request):
    with Session(request.app.state.engine) as db:
        result=[]
        for p in db.scalars(select(Project).order_by(Project.created_at.desc()).limit(500)):
            all_items=db.scalar(select(func.count()).select_from(WorkItem).where(WorkItem.project_id==p.id))
            done=db.scalar(select(func.count()).select_from(WorkItem).where(WorkItem.project_id==p.id,WorkItem.stage=='done'))
            result.append({**pick(p),'items':all_items,'done':done,'progress':round(100*done/all_items) if all_items else 0})
        return result
@router.post('',status_code=201)
def create(body:ProjectIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        p=Project(**{**body.model_dump(), 'deadline':body.deadline.isoformat() if body.deadline else None});db.add(p);db.commit();return pick(p)
@router.patch('/{id}')
def edit(id:str,body:ProjectPatch,request:Request):
    data=body.model_dump(exclude_unset=True)
    if any(v is None for k,v in data.items() if k!='deadline'):raise HTTPException(422,'Поле обязательно')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        p=get(db,Project,id)
        for k,v in data.items():setattr(p,k,v.isoformat() if isinstance(v,date) else v)
        db.commit();return pick(p)
@router.delete('/{id}')
def delete(id:str,request:Request):
    with Session(request.app.state.engine) as db:db.delete(get(db,Project,id));db.commit();return {'deleted':True}
@router.get('/{id}/items')
def items(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        get(db,Project,id)
        return [pick(x) for x in db.scalars(select(WorkItem).where(WorkItem.project_id==id).order_by(WorkItem.created_at).limit(1000))]
@router.post('/{id}/items',status_code=201)
def add_item(id:str,body:WorkIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        get(db,Project,id)
        if body.task_id:get(db,Task,body.task_id)
        item=WorkItem(project_id=id,**{**body.model_dump(), 'due_on':body.due_on.isoformat() if body.due_on else None})
        db.add(item);db.commit();return pick(item)
@router.patch('/items/{id}')
def edit_item(id:str,body:WorkPatch,request:Request):
    data=body.model_dump(exclude_unset=True)
    if any(v is None for k,v in data.items() if k not in ('due_on','task_id')):raise HTTPException(422,'Поле обязательно')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        row=get(db,WorkItem,id)
        if data.get('task_id'):get(db,Task,data['task_id'])
        for k,v in data.items():setattr(row,k,v.isoformat() if isinstance(v,date) else v)
        db.commit();return pick(row)
@router.delete('/items/{id}')
def delete_item(id:str,request:Request):
    with Session(request.app.state.engine) as db:db.delete(get(db,WorkItem,id));db.commit();return {'deleted':True}
@router.get('/{id}/milestones')
def milestones(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        get(db,Project,id)
        return [pick(m) for m in db.scalars(select(Milestone).where(Milestone.project_id==id).order_by(Milestone.due_on))]
@router.post('/{id}/milestones',status_code=201)
def add_milestone(id:str,body:MilestoneIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        get(db,Project,id);m=Milestone(project_id=id,title=body.title,due_on=body.due_on.isoformat() if body.due_on else None)
        db.add(m);db.commit();return pick(m)
@router.post('/milestones/{id}/toggle')
def toggle(id:str,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        m=get(db,Milestone,id);m.completed=not m.completed;db.commit();return pick(m)
