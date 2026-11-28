"""Transparent local insights and explicitly opted-in, API-key-based cloud chat.
No background sending, no collection of notes, private finances or browser history.
"""
import os,json,urllib.request,urllib.error
from typing import Literal
from fastapi import APIRouter,Request,HTTPException
from pydantic import BaseModel,Field,ConfigDict
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.modules.tasks.models import Task
from app.modules.education.models import StudyResult,StudyTrack
from app.modules.habits.models import Habit
from app.modules.projects.models import Project
from .insights import local_insights
router=APIRouter(prefix='/api/v1/assistant',tags=['assistant'])
class Ask(BaseModel):
    model_config=ConfigDict(extra='forbid')
    question:str=Field(min_length=1,max_length=800)
    provider:Literal['local','cloud']='local'
@router.get('/status')
def status():return {'local':True,'cloud_available':bool(os.environ.get('PERSONAL_OS_OPENAI_API_KEY')),'cloud_default':False,'note':'В облако отправляются только вопрос и агрегированные показатели после явного действия.'}
def snapshot(engine):
    with Session(engine) as db:
        pending=db.scalar(select(func.count()).select_from(Task).where(Task.status=='pending')) or 0
        done=db.scalar(select(func.count()).select_from(Task).where(Task.status=='completed')) or 0
        exam=db.execute(select(StudyTrack.title,StudyResult.section,StudyResult.score,StudyResult.max_score).join(StudyResult,StudyResult.track_id==StudyTrack.id).order_by(StudyResult.taken_on.desc()).limit(6)).all()
        return {'pending_tasks':pending,'completed_tasks':done,'projects':db.scalar(select(func.count()).select_from(Project)) or 0,'habits':db.scalar(select(func.count()).select_from(Habit)) or 0,'recent_results':[{'track':t,'section':s,'score':score,'max':mx} for t,s,score,mx in exam]}
@router.get('/insights')
def insights(request:Request):
    return local_insights(request.app.state.engine)

@router.post('/ask')
def ask(body:Ask,request:Request):
    data=snapshot(request.app.state.engine)
    if body.provider=='local':
        insights=local_insights(request.app.state.engine)['insights']
        q=body.question.lower()
        topics={'deadline','upcoming'} if any(k in q for k in ('дедлайн','срок','задач','план','task','schedule')) else (
            {'study','flashcards'} if any(k in q for k in ('учеб','ielts','ент','nuet','англий','карточ','пробник','экзамен','study')) else (
            {'time'} if any(k in q for k in ('врем','час','производит','time')) else set()))
        selected=[x for x in insights if x['kind'] in topics] if topics else insights
        if not selected:selected=insights[:2]
        answer='\n'.join(f"• {x['title']}. {x['detail']} {x['action']}" for x in selected[:4])
        answer+='\nЭто рекомендации на основе локальных правил. Расписание и записи не изменены.'
        return {'provider':'local','answer':answer,'shared':False}
    key=os.environ.get('PERSONAL_OS_OPENAI_API_KEY')
    if not key:raise HTTPException(503,'Облачная модель не настроена. Установи PERSONAL_OS_OPENAI_API_KEY в окружении процесса.')
    payload={'model':os.environ.get('PERSONAL_OS_OPENAI_MODEL','gpt-4.1-mini'),'input':[
       {'role':'system','content':'You are an assistant for a personal productivity dashboard. Answer in Russian. Keep advice actionable. You receive only aggregates, not private notes. Never claim to have modified data.'},
       {'role':'user','content':f"Вопрос: {body.question}\nАгрегированные данные: {json.dumps(data,ensure_ascii=False)}"}], 'max_output_tokens':450}
    req=urllib.request.Request('https://api.openai.com/v1/responses',data=json.dumps(payload).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},method='POST')
    try:
        with urllib.request.urlopen(req,timeout=20) as resp:answer=json.load(resp)
        parts=[]
        for item in answer.get('output',[]):
            for content in item.get('content',[]):
                if content.get('type')=='output_text':parts.append(content.get('text',''))
        if not parts:raise ValueError('Пустой ответ облачной модели')
        return {'provider':'cloud','answer':'\n'.join(parts),'shared':True}
    except (urllib.error.URLError,ValueError,KeyError,TimeoutError) as e:
        raise HTTPException(502,'Облачный запрос не выполнен. Проверь подключение, API-ключ и расходы.') from e
