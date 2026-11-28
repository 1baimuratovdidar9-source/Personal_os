"""Local synthetic benchmark (does not inspect the user's database)."""
import os
import statistics
import tempfile
import time
import resource
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app

H={'origin':'http://127.0.0.1:8000','x-personal-os':'local-ui'}

def timed(client,path,n=20):
    results=[]
    for _ in range(n):
        start=time.perf_counter()
        response=client.get(path)
        if not response.is_success:raise RuntimeError(response.text)
        results.append((time.perf_counter()-start)*1000)
    return round(statistics.median(results),2),round(sorted(results)[int(.95*(len(results)-1))],2)

def main():
    with tempfile.TemporaryDirectory(prefix='personal-os-bench-') as td:
        old=os.environ.get('PERSONAL_OS_DB')
        try:
            os.environ['PERSONAL_OS_DB']=str(Path(td)/'bench.sqlite3')
            begin=time.perf_counter()
            with TestClient(app,base_url='http://127.0.0.1:8000') as client:
                startup=(time.perf_counter()-begin)*1000
                for i in range(200):
                    r=client.post('/api/v1/tasks',headers=H,json={'title':f'Benchmark task {i}'})
                    if not r.is_success:raise RuntimeError(r.text)
                for path in ['/health','/api/v1/dashboard','/api/v1/tasks?limit=20','/api/v1/workspace/briefing']:
                    median,p95=timed(client,path)
                    print(f'{path}: median {median:.2f}ms | p95 {p95:.2f}ms')
                print(f'Startup + migration: {startup:.1f}ms')
                print('Maximum resident memory (process, not just backend):',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,'KiB')
        finally:
            if old is None:os.environ.pop('PERSONAL_OS_DB',None)
            else:os.environ['PERSONAL_OS_DB']=old
    print('Synthetic tests complete. Measure actual performance on your device.')

if __name__=='__main__':main()
