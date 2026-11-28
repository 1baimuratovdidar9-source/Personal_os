from datetime import date
from typing import Literal
from fastapi import APIRouter, Request, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from .models import StudyTrack, StudyResult

router=APIRouter(prefix='/api/v1/education',tags=['education'])
PRESETS={'ielts':('IELTS','Английский язык · экзамен',None), 'ent':('ЕНТ','Единое национальное тестирование',None), 'nuet':('NUET','Nazarbayev University Entrance Test',None)}
class TrackIn(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    title: Title
    kind:Literal['ielts','ent','nuet','custom']='custom'
    description:str=Field('',max_length=3000)
    target_score:float|None=Field(None,ge=0,le=1000000)
class TrackPatch(TrackIn):
    title: Title|None=None
    kind:Literal['ielts','ent','nuet','custom']|None=None
    description:str|None=None
class ResultIn(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    track_id:str=Field(min_length=1,max_length=36)
    section:str=Field('Общий',min_length=1,max_length=80)
    score:float=Field(ge=0,le=1000000)
    max_score:float|None=Field(None,gt=0,le=1000000)
    taken_on:date
    notes:str=Field('',max_length=5000)
    @model_validator(mode='after')
    def valid_range(self):
        if self.max_score is not None and self.score>self.max_score:raise ValueError('Балл не может превышать максимум')
        return self

class ResultPatch(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    section:str|None=Field(None,min_length=1,max_length=80)
    score:float|None=Field(None,ge=0,le=1000000)
    max_score:float|None=Field(None,gt=0,le=1000000)
    taken_on:date|None=None
    notes:str|None=Field(None,max_length=5000)

def payload(obj):return {k:getattr(obj,k) for k in obj.__table__.columns.keys()}
def get(db,cls,id):
    obj=db.get(cls,id)
    if obj is None:raise HTTPException(404,'Запись не найдена')
    return obj
@router.get('/presets')
def presets():return [{'kind':k,'title':v[0],'description':v[1]} for k,v in PRESETS.items()]
@router.get('/tracks')
def tracks(request:Request):
    with Session(request.app.state.engine) as db:
        return [payload(x) for x in db.scalars(select(StudyTrack).order_by(StudyTrack.created_at,StudyTrack.title))]
@router.post('/tracks',status_code=201)
def create_track(body:TrackIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        obj=StudyTrack(**body.model_dump());db.add(obj);db.commit();return payload(obj)
@router.post('/tracks/preset/{kind}',status_code=201)
def create_preset(kind:str,request:Request):
    if kind not in PRESETS:raise HTTPException(404,'Неизвестный шаблон')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        if db.scalar(select(StudyTrack.id).where(StudyTrack.kind==kind)):
            raise HTTPException(409,'Шаблон уже добавлен')
        title,desc,_=PRESETS[kind];obj=StudyTrack(title=title,kind=kind,description=desc);db.add(obj);db.commit();return payload(obj)
@router.patch('/tracks/{id}')
def update_track(id:str,body:TrackPatch,request:Request):
    changes=body.model_dump(exclude_unset=True)
    if any(v is None for k,v in changes.items() if k=='title'):raise HTTPException(422,'Название обязательно')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        obj=get(db,StudyTrack,id)
        for k,v in changes.items():
            if k!='kind' or v is not None:setattr(obj,k,v)
        db.commit();return payload(obj)
@router.delete('/tracks/{id}')
def delete_track(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        db.delete(get(db,StudyTrack,id));db.commit();return {'deleted':True}
@router.get('/results')
def results(request:Request,track_id:str|None=None,limit:int=Query(200,ge=1,le=500)):
    with Session(request.app.state.engine) as db:
        stmt=select(StudyResult).order_by(StudyResult.taken_on.desc(),StudyResult.created_at.desc()).limit(limit)
        if track_id:stmt=stmt.where(StudyResult.track_id==track_id)
        return [payload(x) for x in db.scalars(stmt)]
@router.post('/results',status_code=201)
def create_result(body:ResultIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        get(db,StudyTrack,body.track_id)
        obj=StudyResult(**{**body.model_dump(),'taken_on':body.taken_on.isoformat()});db.add(obj);db.commit()
        from app.modules.automation.api import emit_event
        emit_event(request.app.state.engine,'study.result',{'category':body.section})
        return payload(obj)
@router.patch('/results/{id}')
def update_result(id:str,body:ResultPatch,request:Request):
    changes=body.model_dump(exclude_unset=True)
    if any(v is None for k,v in changes.items() if k not in ('max_score',)):raise HTTPException(422,'Неверное значение')
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        obj=get(db,StudyResult,id)
        for k,v in changes.items():setattr(obj,k,v.isoformat() if k=='taken_on' and v else v)
        if obj.max_score is not None and obj.score>obj.max_score:raise HTTPException(422,'Балл больше максимума')
        db.commit();return payload(obj)
@router.delete('/results/{id}')
def delete_result(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        db.delete(get(db,StudyResult,id));db.commit();return {'deleted':True}
@router.get('/analytics/{track_id}')
def analytics(track_id:str,request:Request):
    with Session(request.app.state.engine) as db:
        track=get(db,StudyTrack,track_id)
        results=list(db.scalars(select(StudyResult).where(StudyResult.track_id==track_id).order_by(StudyResult.taken_on,StudyResult.created_at)))
        sections={}
        for r in results:
            sections.setdefault(r.section,[]).append({'date':r.taken_on,'score':r.score,'max_score':r.max_score})
        return {'track':payload(track),'count':len(results),'sections':sections}

@router.get('/insights/{track_id}')
def insights(track_id: str, request: Request, days: int = Query(90)):
    """Comparable per-section, per-scale trends. No speculative score predictions."""
    from datetime import timedelta
    from app.modules.flashcards.api import local_today
    if days not in (0, 30, 90, 365):
        raise HTTPException(422, 'Период должен быть 0, 30, 90 или 365 дней')
    with Session(request.app.state.engine) as db:
        track = get(db, StudyTrack, track_id)
        floor = (local_today(db) - timedelta(days=days - 1)).isoformat() if days else None
        stmt = select(StudyResult).where(StudyResult.track_id == track_id)
        if floor:
            stmt = stmt.where(StudyResult.taken_on >= floor)
        entries = list(db.scalars(stmt.order_by(StudyResult.taken_on, StudyResult.created_at)))
        buckets: dict[tuple[str, float | None], list] = {}
        for entry in entries:
            buckets.setdefault((entry.section, entry.max_score), []).append(entry)
        groups = []
        for (section, max_score), rows in sorted(buckets.items(), key=lambda x: (x[0][0], x[0][1] or 0)):
            scores = [r.score for r in rows]
            previous = scores[-2] if len(scores) > 1 else None
            groups.append({
                'section': section,
                'max_score': max_score,
                'count': len(scores),
                'average': round(sum(scores) / len(scores), 2),
                'best': max(scores),
                'first': scores[0],
                'latest': scores[-1],
                'previous': previous,
                'change_from_previous': round(scores[-1] - previous, 2) if previous is not None else None,
                'change_from_first': round(scores[-1] - scores[0], 2) if len(scores) > 1 else None,
                'points': [{'date': r.taken_on, 'score': r.score, 'notes': r.notes} for r in rows],
            })
        return {'track': payload(track), 'days': days, 'count': len(entries), 'groups': groups,
                'note': 'Разные шкалы баллов не объединяются. Изменения описывают результаты, но не прогнозируют экзамен.'}
