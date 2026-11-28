"""Explainable priority recommendations; all changes to the plan need confirmation."""
from datetime import date
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.models import Task
from app.modules.settings.api import get, put

router=APIRouter(prefix='/api/v1/priorities',tags=['priorities'])
DEFAULTS={
    'balanced':{'goals':30,'urgency':30,'weakness':20,'dependencies':10,'personal':10},
    'exams':{'goals':30,'urgency':35,'weakness':25,'dependencies':5,'personal':5},
    'projects':{'goals':30,'urgency':20,'weakness':5,'dependencies':25,'personal':20},
}

class Weights(BaseModel):
    model_config=ConfigDict(extra='forbid')
    goals:int=Field(30,ge=0,le=100)
    urgency:int=Field(30,ge=0,le=100)
    weakness:int=Field(20,ge=0,le=100)
    dependencies:int=Field(10,ge=0,le=100)
    personal:int=Field(10,ge=0,le=100)
    @field_validator('personal')
    @classmethod
    def noop(cls,v):return v

class PriorityConfig(BaseModel):
    model_config=ConfigDict(extra='forbid')
    profile:Literal['balanced','exams','projects','custom']='balanced'
    weights:Weights=Weights()


def validate_config(body:PriorityConfig):
    if sum(body.weights.model_dump().values())!=100:
        from fastapi import HTTPException
        raise HTTPException(422,'Сумма весов должна равняться 100')
    return body

def score(task:Task,weights:dict,today:date|None=None):
    today=today or date.today()
    factors={'goals':85 if task.goal_id else None,'urgency':None,'weakness':task.weakness_score,
             'dependencies':task.dependency_score,'personal':{1:25,2:60,3:95}.get(task.priority,60)}
    if task.due_date:
        days=(task.due_date-today).days
        factors['urgency']=100 if days<0 else 95 if days==0 else 85 if days<=2 else 65 if days<=7 else 35 if days<=30 else 15
    available={k:v for k,v in factors.items() if v is not None and weights[k]>0}
    denom=sum(weights[k] for k in available)
    val=round(sum(weights[k]*v for k,v in available.items())/denom) if denom else 50
    if task.manual_priority:
        val={1:25,2:60,3:95}[task.priority]
    return {'task_id':task.id,'title':task.title,'score':val,'manual_override':task.manual_priority,
            'factors':factors,'applicable_weight':denom,
            'explanation':('Ручной приоритет закреплён' if task.manual_priority else
                          'Оценка рассчитана по доступным факторам; отсутствующие данные исключены')}

def config_for(db):
    data=get(db,'priority_config',PriorityConfig().model_dump())
    return validate_config(PriorityConfig.model_validate(data))

@router.get('/config')
def config(request:Request):
    with Session(request.app.state.engine) as db:return config_for(db)

@router.put('/config')
def save(body:PriorityConfig,request:Request):
    validate_config(body)
    with Session(request.app.state.engine) as db:
        put(db,'priority_config',body.model_dump());db.commit()
    return body

@router.get('')
def list_scores(request:Request):
    with Session(request.app.state.engine) as db:
        config=config_for(db)
        tasks=db.scalars(select(Task).where(Task.status.in_(['pending','in_progress']))).all()
        results=[score(t,config.weights.model_dump()) for t in tasks]
        return {'config':config,'items':sorted(results,key=lambda v:(-v['score'],v['title'].lower()))}
