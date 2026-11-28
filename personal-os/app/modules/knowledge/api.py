import json,re
from fastapi import APIRouter,Request,HTTPException,Query
from pydantic import BaseModel, ConfigDict, Field,field_validator
from sqlalchemy import select,or_,func
from sqlalchemy.orm import Session
from app.modules.tasks.api import Title
from .models import Folder, Page

router=APIRouter(prefix='/api/v1/knowledge',tags=['knowledge'])
class FolderIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    parent_id:str|None=Field(None,max_length=36)
class FolderPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title|None=None
    parent_id:str|None=Field(None,max_length=36)
class PageIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Title
    body:str=Field('',max_length=100000)
    tags:list[str]=Field(default_factory=list,max_length=20)
    folder_id:str|None=Field(None,max_length=36)
    @field_validator('tags')
    @classmethod
    def validate_tags(cls,tags):
        clean=[x.strip() for x in tags]
        if any(not x or len(x)>40 for x in clean):raise ValueError('Теги не должны быть пустыми или слишком длинными')
        if len(set(x.casefold() for x in clean))!=len(clean):raise ValueError('Теги должны быть уникальны')
        return clean
class PagePatch(PageIn):
    title:Title|None=None

def folder_data(obj):return {'id':obj.id,'title':obj.title,'parent_id':obj.parent_id,'created_at':obj.created_at}
def page_data(obj):return {'id':obj.id,'title':obj.title,'body':obj.body,'tags':json.loads(obj.tags_json),'folder_id':obj.folder_id,'created_at':obj.created_at,'updated_at':obj.updated_at}
def get(db,cls,id):
    obj=db.get(cls,id)
    if obj is None:raise HTTPException(404,'Не найдено')
    return obj

def check_folder(db,id):
    if id is not None:get(db,Folder,id)

def check_parent(db,id,parent):
    check_folder(db,parent)
    current=parent
    while current is not None:
        if current==id:raise HTTPException(422,'Цикл папок запрещён')
        current=get(db,Folder,current).parent_id

@router.get('/folders')
def folders(request:Request):
    with Session(request.app.state.engine) as db:
        return [folder_data(v) for v in db.scalars(select(Folder).order_by(Folder.title))]
@router.post('/folders',status_code=201)
def create_folder(body:FolderIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        check_folder(db,body.parent_id)
        o=Folder(**body.model_dump());db.add(o);db.commit();return folder_data(o)
@router.patch('/folders/{id}')
def update_folder(id:str,body:FolderPatch,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        o=get(db,Folder,id)
        for k,v in body.model_dump(exclude_unset=True).items():
            if k=='title' and v is None:raise HTTPException(422,'Название обязательно')
            if k=='parent_id':check_parent(db,id,v)
            setattr(o,k,v)
        db.commit();return folder_data(o)
@router.delete('/folders/{id}')
def delete_folder(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        o=get(db,Folder,id)
        if db.scalar(select(func.count()).select_from(Page).where(Page.folder_id==id)) or db.scalar(select(func.count()).select_from(Folder).where(Folder.parent_id==id)):
            raise HTTPException(409,'Папка не пуста')
        db.delete(o);db.commit();return {'deleted':True}
@router.get('/pages')
def pages(request:Request,q:str=Query('',max_length=200),folder_id:str|None=None,tag:str=Query('',max_length=40)):
    with Session(request.app.state.engine) as db:
        stmt=select(Page).order_by(Page.updated_at.desc())
        if folder_id:stmt=stmt.where(Page.folder_id==folder_id)
        if q:stmt=stmt.where(or_(Page.title.contains(q,autoescape=True),Page.body.contains(q,autoescape=True)))
        items=[page_data(p) for p in db.scalars(stmt.limit(500))]
        return [p for p in items if tag.casefold() in [t.casefold() for t in p['tags']]] if tag else items
@router.post('/pages',status_code=201)
def create_page(body:PageIn,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        check_folder(db,body.folder_id)
        data=body.model_dump(exclude={'tags'});o=Page(**data,tags_json=json.dumps(body.tags,ensure_ascii=False));db.add(o);db.commit();return page_data(o)
@router.get('/pages/{id}')
def read_page(id:str,request:Request):
    with Session(request.app.state.engine) as db:return page_data(get(db,Page,id))
@router.patch('/pages/{id}')
def update_page(id:str,body:PagePatch,request:Request):
    with Session(request.app.state.engine,expire_on_commit=False) as db:
        o=get(db,Page,id)
        for k,v in body.model_dump(exclude_unset=True).items():
            if k=='title' and v is None:raise HTTPException(422,'Название обязательно')
            if k=='folder_id':check_folder(db,v)
            if k=='tags':k='tags_json';v=json.dumps(v,ensure_ascii=False)
            setattr(o,k,v)
        db.commit();return page_data(o)
@router.delete('/pages/{id}')
def delete_page(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        db.delete(get(db,Page,id));db.commit();return {'deleted':True}

WIKI=re.compile(r'\[\[([^\[\]\n]{1,200})\]\]')
@router.get('/graph')
def graph(request:Request):
    with Session(request.app.state.engine) as db:
        pages=list(db.scalars(select(Page).order_by(Page.updated_at.desc()).limit(500)))
        by_title={p.title.casefold():p.id for p in pages}
        links=[]
        for p in pages:
            for name in set(WIKI.findall(p.body)):
                target=by_title.get(name.strip().casefold())
                if target and target!=p.id:links.append({'from':p.id,'to':target})
        return {'nodes':[{'id':p.id,'title':p.title} for p in pages],'links':links,'limited_to':500}
@router.get('/pages/{id}/backlinks')
def backlinks(id:str,request:Request):
    with Session(request.app.state.engine) as db:
        target=get(db,Page,id)
        return [{'id':p.id,'title':p.title} for p in db.scalars(select(Page)) if p.id!=target.id and target.title.casefold() in [x.strip().casefold() for x in WIKI.findall(p.body)]]
