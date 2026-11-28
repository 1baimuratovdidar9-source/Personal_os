from contextlib import asynccontextmanager
from time import perf_counter
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware
from app.core.db import ROOT, database_path, initialize
from app.core.instance_lock import exclusive_instance
from app.core.auth import AuthManager, config_path, router as auth_router, COOKIE_NAME
from app.modules.tasks.api import router, TaskOut
from app.modules.tasks.models import Task
from app.modules.goals.api import router as goals_router
from app.modules.notes.api import router as notes_router
from app.modules.settings.api import router as settings_router
from app.core.backup import router as backup_router
from app.modules.calendar.api import router as calendar_router
from app.modules.planning.api import router as planning_router
from app.modules.priorities.api import router as priorities_router
from app.modules.time_tracker.api import router as time_router
from app.modules.education.api import router as education_router
from app.modules.knowledge.api import router as knowledge_router
from app.modules.flashcards.api import router as flashcards_router
from app.modules.projects.api import router as projects_router
from app.modules.habits.api import router as habits_router
from app.modules.finance.api import router as finance_router
from app.modules.automation.api import router as automation_router
from app.modules.integrations.api import router as integrations_router
from app.modules.integrations.ics_import import router as ics_import_router
from app.modules.assistant.api import router as assistant_router
from app.search import router as search_router
from app.modules.reports.api import router as reports_router
from app.plugins.api import router as plugin_router
from app.core.security import router as security_router
from app.modules.integrations.task_csv import router as task_csv_router
from app.modules.vault.api import router as vault_router
from app.core.maintenance import router as maintenance_router
from app.modules.integrations.transfer import router as transfer_router
from app.modules.integrations.folder_sync import sync_router
from app.modules.workspace.api import router as workspace_router
from app.modules.flashcards.portability import router as flashcards_portability_router
from app.modules.integrations.oauth_readonly import router as oauth_router
from app.modules.integrations.transfer_extended import router as transfer_extended_router
from app.modules.integrations.extended_folder_sync import router as extended_sync_router
from app.core.performance import Timings, router as performance_router
from app.modules.integrations.transfer_complete import router as complete_router
from app.modules.integrations.google_calendar_import import router as gcal_import_router
from app.modules.integrations.remote_actions import router as remote_actions_router
from app.modules.integrations.telegram import router as telegram_router
from app.modules.integrations.complete_folder_sync import router as complete_sync_router

@asynccontextmanager
async def lifespan(app):
    app.state.db_path=database_path()
    with exclusive_instance(app.state.db_path):
        app.state.auth=AuthManager(config_path())
        app.state.engine=initialize(app.state.db_path)
        app.state.oauth_pending={}
        app.state.oauth_tokens={}
        app.state.timings=Timings()
        try:
            yield
        finally:
            app.state.oauth_pending.clear()
            app.state.oauth_tokens.clear()
            app.state.engine.dispose()
app=FastAPI(title='Personal OS',version='4.0.2rc1',lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=['localhost','127.0.0.1'])
@app.middleware('http')
async def security(request: Request, call_next):
    started=perf_counter()
    if request.method not in ('GET','HEAD','OPTIONS'):
        if request.headers.get('origin') not in ('http://127.0.0.1:8000','http://localhost:8000') or request.headers.get('x-personal-os')!='local-ui':
            return JSONResponse({'detail':'Запрос отклонён'},403)
    # Password gate is opt-in. Public files carry no personal content; every
    # other endpoint requires a valid HTTP-only cookie when protection is on.
    public = request.url.path in ('/', '/health', '/api/v1/auth/status', '/api/v1/auth/login') or request.url.path.startswith('/static/')
    if request.url.path == '/api/v1/auth/logout':
        public = True
    if request.url.path == '/api/v1/integrations/oauth/callback':
        public = True  # one-time random state is validated in callback
    auth = getattr(request.app.state, 'auth', None)
    if auth is not None and auth.enabled and not public and not auth.authenticated(request.cookies.get(COOKIE_NAME)):
        return JSONResponse({'detail': 'Требуется вход'}, 401)
    response=await call_next(request)
    route=request.scope.get('route')
    # Only the declared route pattern is collected; no path IDs, query strings or bodies.
    if route is not None and getattr(request.app.state,'timings',None):
        request.app.state.timings.record(route.path,request.method,(perf_counter()-started)*1000)
    response.headers['Content-Security-Policy']="default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cache-Control']='no-store'
    response.headers['Referrer-Policy']='no-referrer'
    return response
app.include_router(auth_router)
app.include_router(router)
app.include_router(goals_router)
app.include_router(notes_router)
app.include_router(settings_router)
app.include_router(backup_router)
app.include_router(calendar_router)
app.include_router(planning_router)
app.include_router(priorities_router)
app.include_router(time_router)
app.include_router(education_router)
app.include_router(knowledge_router)
app.include_router(flashcards_router)
app.include_router(projects_router)
app.include_router(habits_router)
app.include_router(finance_router)
app.include_router(automation_router)
app.include_router(integrations_router)
app.include_router(ics_import_router)
app.include_router(assistant_router)
app.include_router(search_router)
app.include_router(reports_router)
app.include_router(plugin_router)
app.include_router(security_router)
app.include_router(task_csv_router)
app.include_router(vault_router)
app.include_router(maintenance_router)
app.include_router(transfer_router)
app.include_router(sync_router)
app.include_router(workspace_router)
app.include_router(flashcards_portability_router)
app.include_router(oauth_router)
app.include_router(transfer_extended_router)
app.include_router(extended_sync_router)
app.include_router(performance_router)
app.include_router(complete_router)
app.include_router(gcal_import_router)
app.include_router(remote_actions_router)
app.include_router(telegram_router)
app.include_router(complete_sync_router)
@app.get('/health')
def health(): return {'status':'ok','version':'4.0.2rc1'}
@app.get('/api/v1/dashboard')
def dashboard(request: Request):
    with Session(request.app.state.engine) as db:
        counts=dict(db.execute(select(Task.status,func.count()).group_by(Task.status)).all())
        tasks=db.scalars(select(Task).where(Task.status.in_(['pending','in_progress'])).order_by(Task.priority.desc(),Task.created_at.desc()).limit(5)).all()
        return {'counts':counts,'tasks':[TaskOut.model_validate(t) for t in tasks]}
@app.get('/')
def index(): return FileResponse(ROOT/'frontend/index.html')
app.mount('/static',StaticFiles(directory=ROOT/'frontend'),name='static')
