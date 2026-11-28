from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session
from .models import Setting
router=APIRouter(prefix='/api/v1',tags=['settings'])
WidgetType=Literal['stats','focus','system','goals','notes','agenda','time']
WIDGETS=['stats','focus','goals','notes','agenda','time','system']
class Widget(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:WidgetType
    visible:bool=True
    size:Literal['normal','wide']='normal'
class Widgets(BaseModel):
    model_config=ConfigDict(extra='forbid')
    widgets:list[Widget]=Field(min_length=7,max_length=7)
    @field_validator('widgets')
    @classmethod
    def unique(cls,v):
        if {w.id for w in v}!=set(WIDGETS):raise ValueError('Нужны все семь виджетов без повторов')
        return v
class SettingsPatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    theme:Literal['dark','light','system']='dark'
    timezone:str=Field('Asia/Almaty',max_length=100)
    @field_validator('timezone')
    @classmethod
    def valid_zone(cls,v):
        try: ZoneInfo(v)
        except (ZoneInfoNotFoundError,ValueError):raise ValueError('Неизвестный часовой пояс')
        return v

def get(db,key,default):
    row=db.get(Setting,key);return default if row is None else row.value

def put(db,key,value):db.merge(Setting(key=key,value=value))
@router.get('/settings')
def settings(request:Request):
    with Session(request.app.state.engine) as db:return get(db,'preferences',SettingsPatch().model_dump())
@router.patch('/settings')
def update(body:SettingsPatch,request:Request):
    with Session(request.app.state.engine) as db:
        data=get(db,'preferences',SettingsPatch().model_dump());data.update(body.model_dump(exclude_unset=True));put(db,'preferences',data);db.commit();return data
@router.get('/dashboard/widgets')
def widgets(request:Request):
    with Session(request.app.state.engine) as db:
        saved=get(db,'widgets',[])
        return {'widgets':saved+[{'id':w,'visible':True,'size':'normal'} for w in WIDGETS if w not in {x['id'] for x in saved}]} if saved else {'widgets':[{'id':w,'visible':True,'size':'normal'} for w in WIDGETS]}
@router.put('/dashboard/widgets')
def update_widgets(body:Widgets,request:Request):
    with Session(request.app.state.engine) as db:
        data=body.model_dump();put(db,'widgets',data['widgets']);
        active=get(db,'active_workspace','study')
        layouts=get(db,'workspace_layouts',{})
        layouts[active]=data['widgets'];put(db,'workspace_layouts',layouts)
        db.commit();return data

# Three independent, server-persisted dashboard layouts, no schema migration.
WORKSPACE_PRESETS={
    'study': ('Учёба', []),
    'projects': ('Проекты', ['agenda','time']),
    'personal': ('Личное', ['time','goals']),
}

def _layout_for(name):
    return [{'id':w,'visible':w not in WORKSPACE_PRESETS[name][1],'size':'normal'} for w in WIDGETS]

@router.get('/dashboard/workspaces')
def workspaces(request:Request):
    with Session(request.app.state.engine) as db:
        active=get(db,'active_workspace','study')
        return {'active':active,'workspaces':[{'id':name,'title':label} for name,(label,_) in WORKSPACE_PRESETS.items()]}

@router.post('/dashboard/workspaces/{name}/activate')
def activate_workspace(name:str,request:Request):
    from fastapi import HTTPException
    if name not in WORKSPACE_PRESETS:raise HTTPException(404,'Неизвестное рабочее пространство')
    with Session(request.app.state.engine) as db:
        layouts=get(db,'workspace_layouts',{})
        old=get(db,'active_workspace','study')
        if old in WORKSPACE_PRESETS:
            layouts[old]=get(db,'widgets',_layout_for(old))
        chosen=layouts.get(name,_layout_for(name))
        Widgets(widgets=chosen)  # validate persisted layout
        put(db,'workspace_layouts',layouts)
        put(db,'widgets',chosen)
        put(db,'active_workspace',name)
        db.commit()
        return {'active':name,'widgets':chosen}
