from fastapi import APIRouter, Request, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, or_
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from .models import Note
router=APIRouter(prefix='/api/v1/notes',tags=['notes'])
class NoteIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title: Title
    body: str=Field('',max_length=50000)
class NotePatch(NoteIn):
    title: Title | None=None
class NoteOut(NoteIn):
    model_config=ConfigDict(from_attributes=True)
    id:str
    created_at:str
    updated_at:str

def get_note(db,id):
    row=db.get(Note,id)
    if row is None: raise HTTPException(404,'Заметка не найдена')
    return row
@router.get('',response_model=list[NoteOut])
def list_notes(request:Request,q:str=Query('',max_length=200)):
    with Session(request.app.state.engine) as db:
        stmt=select(Note).order_by(Note.updated_at.desc())
        if q: stmt=stmt.where(or_(Note.title.contains(q,autoescape=True),Note.body.contains(q,autoescape=True)))
        return list(db.scalars(stmt))
@router.post('',status_code=201,response_model=NoteOut)
def create(body:NoteIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        row=Note(**body.model_dump()); db.add(row);db.commit();return row
@router.get('/{id}',response_model=NoteOut)
def read(id:str,request:Request):
    with Session(request.app.state.engine) as db:return get_note(db,id)
@router.patch('/{id}',response_model=NoteOut)
def update(id:str,body:NotePatch,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        row=get_note(db,id);changes=body.model_dump(exclude_unset=True)
        if any(v is None for v in changes.values()): raise HTTPException(422,'Поле не может быть пустым')
        for k,v in changes.items():setattr(row,k,v)
        db.commit();return row
@router.delete('/{id}')
def delete(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        db.delete(get_note(db,id));db.commit();return {'deleted':True}
