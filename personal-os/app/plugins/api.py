"""Read-only discovery + explicit, permission-limited template application."""
from __future__ import annotations

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.modules.settings.models import Setting
from app.modules.tasks.models import Task
from app.modules.notes.models import Note
from .catalog import installed_manifests, read_manifest

router = APIRouter(prefix='/api/v1/plugins', tags=['plugins'])
STATES_KEY = 'plugin-enabled-v1'


class PluginState(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool


def states(db: Session) -> dict:
    row = db.get(Setting, STATES_KEY)
    return dict(row.value) if row and isinstance(row.value, dict) else {}


@router.get('')
def catalog(request: Request):
    manifests, invalid = installed_manifests()
    with Session(request.app.state.engine) as db:
        flags = states(db)
    return {'plugins': [dict(m.model_dump(), enabled=flags.get(m.id, False)) for m in manifests],
            'invalid_files': invalid,
            'executing_external_code': False}


@router.put('/{plugin_id}/state')
def change_state(plugin_id: str, body: PluginState, request: Request):
    try:
        manifest = read_manifest(plugin_id)
    except (ValueError, OSError) as exc:
        raise HTTPException(422, 'Повреждённый манифест') from exc
    if manifest is None:
        raise HTTPException(404, 'Расширение не найдено')
    with Session(request.app.state.engine) as db:
        flags = states(db)
        flags[plugin_id] = body.enabled
        db.merge(Setting(key=STATES_KEY, value=flags))
        db.commit()
    return {'id':plugin_id, 'enabled':body.enabled}


@router.post('/{plugin_id}/actions/{action_id}/apply', status_code=201)
def apply_action(plugin_id: str, action_id: str, request: Request):
    try:
        manifest = read_manifest(plugin_id)
    except (ValueError, OSError) as exc:
        raise HTTPException(422, 'Повреждённый манифест') from exc
    if manifest is None:
        raise HTTPException(404, 'Расширение не найдено')
    action = next((a for a in manifest.actions if a.id == action_id), None)
    if action is None:
        raise HTTPException(404, 'Шаблон не найден')
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        if not states(db).get(plugin_id):
            raise HTTPException(409, 'Сначала включите расширение')
        if action.kind == 'task':
            item = Task(title=action.title, description=action.description,
                        priority=action.priority, estimated_minutes=action.estimated_minutes)
        else:
            item = Note(title=action.title, body=action.body)
        db.add(item)
        db.commit()
        if action.kind == 'task':
            from app.modules.automation.api import emit_event
            emit_event(request.app.state.engine, 'task.created', {'category': 'tasks'})
        return {'kind': action.kind, 'id': item.id, 'title': item.title}
