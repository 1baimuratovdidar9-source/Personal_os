from datetime import datetime,timezone
from fastapi import HTTPException

def utc(dt:datetime)->datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise HTTPException(422,'Укажите смещение часового пояса, например +05:00')
    return dt.astimezone(timezone.utc)

def stamp(dt:datetime)->str:
    return utc(dt).isoformat(timespec='seconds')

def current()->datetime:
    return datetime.now(timezone.utc)

def bounds(start:datetime,end:datetime,max_hours:int=24):
    a,b=utc(start),utc(end)
    if not a<b or (b-a).total_seconds()>max_hours*3600:
        raise HTTPException(422,'Неверный интервал времени')
    return stamp(a),stamp(b)

def overlap(a:str,b:str,c:str,d:str)->bool:
    return a<d and c<b
