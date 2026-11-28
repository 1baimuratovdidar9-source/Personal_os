"""Bounded, local request timings. Only route templates are recorded, no data."""
from collections import defaultdict,deque
from statistics import median
from threading import Lock
from time import perf_counter
from fastapi import APIRouter,Request
router=APIRouter(prefix='/api/v1/performance',tags=['performance'])

class Timings:
    def __init__(self):
        self.lock=Lock()
        self.calls=defaultdict(lambda:deque(maxlen=100))
    def record(self,path:str,method:str,milliseconds:float):
        if path.startswith('/api/v1/auth/') or path.startswith('/api/v1/integrations/oauth/callback'):
            return
        # Store only declared path templates; never instance identifiers or URL queries.
        if not path.startswith('/api/') and path!='/':return
        key=method+' '+path
        with self.lock:
            if len(self.calls)>=160 and key not in self.calls:return
            self.calls[key].append(round(milliseconds,2))
    def summary(self):
        with self.lock:
            rows=[]
            for path,values in self.calls.items():
                if not values:continue
                seq=sorted(values)
                rows.append({'route':path,'count':len(seq),'median_ms':round(median(seq),2),
                    'p95_ms':seq[min(len(seq)-1,int((len(seq)-1)*0.95))], 'max_ms':seq[-1]})
        return {'sample_count':sum(x['count'] for x in rows),
            'routes':sorted(rows,key=lambda x:x['p95_ms'],reverse=True)[:20],
            'scope':'this_server_process_only','stored_personal_data':False}

@router.get('')
def report(request:Request):
    return request.app.state.timings.summary()
