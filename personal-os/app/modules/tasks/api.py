from datetime import date
from typing import Literal
from fastapi import APIRouter, HTTPException, Request, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated
from sqlalchemy import select
from sqlalchemy.orm import Session
from .models import Task, now
from app.modules.goals.models import Goal

router = APIRouter(prefix='/api/v1/tasks', tags=['tasks'])
Title = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=200)]
Status = Literal['pending','in_progress','completed']
class NewTask(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Title
    description: str = Field('',max_length=5000)
    priority: int = Field(2,ge=1,le=3)
    estimated_minutes: int = Field(30, ge=5, le=360)
    manual_priority: bool = False
    weakness_score: int | None = Field(None, ge=0, le=100)
    dependency_score: int | None = Field(None, ge=0, le=100)
    due_date: date | None = None
    goal_id: str | None = Field(None,max_length=36)
class EditTask(NewTask):
    title: Title | None = None
    description: str | None = Field(None,max_length=5000)
    priority: int | None = Field(None,ge=1,le=3)
    status: Status | None = None
    estimated_minutes: int | None = Field(None, ge=5, le=360)
    manual_priority: bool | None = None
    weakness_score: int | None = Field(None, ge=0, le=100)
    dependency_score: int | None = Field(None, ge=0, le=100)
class TaskOut(NewTask):
    model_config = ConfigDict(from_attributes=True)
    id: str
    status: str
    created_at: str
    updated_at: str

def validate_goal(db, id):
    if id is not None:
        goal=db.get(Goal,id)
        if goal is None or goal.status=='archived': raise HTTPException(422,'Выберите активную цель')

def get_task(db, id):
    task = db.get(Task,id)
    if task is None: raise HTTPException(404,'Задача не найдена')
    return task

@router.get('', response_model=list[TaskOut])
def list_tasks(request: Request, status: Literal['pending','in_progress','completed','archived','active','all']='active', q: str=Query('',max_length=200), limit: int=Query(100,ge=1,le=200), offset: int=Query(0,ge=0)):
    stmt=select(Task)
    if status=='active': stmt=stmt.where(Task.status!='archived')
    elif status!='all': stmt=stmt.where(Task.status==status)
    if q: stmt=stmt.where(Task.title.contains(q,autoescape=True))
    with Session(request.app.state.engine) as db:
        return list(db.scalars(stmt.order_by(Task.priority.desc(),Task.created_at.desc()).offset(offset).limit(limit)))
@router.post('',status_code=201,response_model=TaskOut)
def create_task(body: NewTask, request: Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        validate_goal(db,body.goal_id)
        task=Task(**body.model_dump()); db.add(task); db.commit()
        from app.modules.automation.api import emit_event
        emit_event(request.app.state.engine,'task.created',{'category':'tasks'})
        return task
@router.get('/{id}',response_model=TaskOut)
def read_task(id: str, request: Request):
    with Session(request.app.state.engine) as db: return get_task(db,id)
@router.patch('/{id}',response_model=TaskOut)
def change_task(id: str, body: EditTask, request: Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        task=get_task(db,id)
        changes=body.model_dump(exclude_unset=True)
        if task.status=='archived' and 'status' in changes:
            raise HTTPException(409,'Восстановите задачу, чтобы изменить её статус')
        if any(v is None for k,v in changes.items() if k not in ('due_date','goal_id','weakness_score','dependency_score')): raise HTTPException(422,'Поле не может быть пустым')
        if 'goal_id' in changes and changes['goal_id']!=task.goal_id: validate_goal(db,changes['goal_id'])
        if 'status' in changes and changes['status']!=task.status: task.completed_at=now() if changes['status']=='completed' else None
        previous_status=task.status
        for k,v in changes.items(): setattr(task,k,v)
        db.commit()
        if task.status=='completed' and previous_status!='completed':
            from app.modules.automation.api import emit_event
            emit_event(request.app.state.engine,'task.completed',{'category':'tasks'})
        return task
@router.post('/{id}/archive',response_model=TaskOut)
def archive_task(id: str, request: Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        task=get_task(db,id); task.status='archived'; task.archived_at=now(); db.commit(); return task
@router.post('/{id}/restore',response_model=TaskOut)
def restore_task(id: str, request: Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        task=get_task(db,id)
        if task.status=='archived': task.status='completed' if task.completed_at else 'pending'; task.archived_at=None
        db.commit(); return task

@router.delete('/{id}')
def delete_task(id: str, request: Request):
    # Foreign keys are enforced by SQLite: planned blocks are removed; links
    # from time sessions and project cards are set to NULL. Explicit deletion
    # is only exposed after a confirmation in the local interface.
    with Session(request.app.state.engine) as db:
        task = get_task(db, id)
        db.delete(task)
        db.commit()
        return {'deleted': True}
