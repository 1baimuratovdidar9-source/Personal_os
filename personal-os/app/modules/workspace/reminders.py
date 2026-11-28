"""Opt-in local desktop reminders. No web calls or private task titles."""
from __future__ import annotations
import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from app.core.db import initialize,database_path
from app.modules.workspace.api import briefing_for_day


def build_message(brief):
    tasks=brief['tasks']
    parts=[]
    if tasks['overdue']:parts.append(f"Просрочено задач: {tasks['overdue']}")
    if tasks['due_today']:parts.append(f"Дедлайнов сегодня: {tasks['due_today']}")
    if brief['cards_due']:parts.append(f"Карточек к повторению: {brief['cards_due']}")
    return ' · '.join(parts)


def state_path():
    return database_path().parent/'reminders-state.json'


def write_state(path:Path,state:dict):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    tmp=path.with_suffix('.tmp')
    if tmp.is_symlink() or path.is_symlink():raise ValueError('Symbolic links are not allowed')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(state,f,ensure_ascii=False)
    tmp.replace(path)


def notify(engine,send=False,now=None):
    brief=briefing_for_day(engine)
    now=now or datetime.now(ZoneInfo(brief['timezone']))
    msg=build_message(brief)
    if not msg:return {'status':'empty','message':''}
    if not send:return {'status':'preview','message':msg}
    if now.hour<8 or now.hour>=21:return {'status':'quiet_hours','message':msg}
    path=state_path()
    old={}
    if path.exists() and not path.is_symlink():
        try:old=json.loads(path.read_text(encoding='utf-8'))
        except (ValueError,OSError):old={}
    if old.get('day')==brief['day'] and old.get('message')==msg:
        return {'status':'already_sent','message':msg}
    binary=shutil.which('notify-send')
    if not binary:return {'status':'notify_send_missing','message':msg}
    subprocess.run([binary,'-a','Personal OS','Personal OS — напоминания',msg],check=True,timeout=10)
    write_state(path,{'day':brief['day'],'message':msg})
    return {'status':'sent','message':msg}


def install_timer():
    """Only writes unit files; never enables a timer without a user's action."""
    base=Path(os.environ.get('XDG_CONFIG_HOME',Path.home()/'.config'))/'systemd'/'user'
    base.mkdir(parents=True,exist_ok=True)
    import sys
    path=str(Path(__file__).resolve().parents[3])
    executable=str(Path(sys.executable).resolve())
    if any(c in path+executable for c in ('\n','\r','%','"')):raise ValueError('Unsupported service path')
    service=base/'personal-os-reminders.service'
    timer=base/'personal-os-reminders.timer'
    service.write_text('[Unit]\nDescription=Personal OS local reminders\n[Service]\nType=oneshot\n'+
                       f'WorkingDirectory="{path}"\n'+
                       f'ExecStart="{executable}" -m app.modules.workspace.reminders --send\n')
    timer.write_text('[Unit]\nDescription=Personal OS local reminders every hour\n[Timer]\n'+
                     'OnCalendar=hourly\nPersistent=false\nUnit=personal-os-reminders.service\n'+
                     '[Install]\nWantedBy=timers.target\n')
    return service,timer


def main():
    parser=argparse.ArgumentParser(description='Opt-in local desktop reminders; no network calls.')
    mx=parser.add_mutually_exclusive_group()
    mx.add_argument('--send',action='store_true',help='Show desktop notification after 8:00 and before 21:00')
    mx.add_argument('--install-timer',action='store_true',help='Write disabled systemd user timer units')
    args=parser.parse_args()
    if args.install_timer:
        service,timer=install_timer()
        print('Created:',service,timer)
        print('To enable manually: systemctl --user daemon-reload && systemctl --user enable --now personal-os-reminders.timer')
        return
    engine=initialize(database_path())
    try:
        result=notify(engine,send=args.send)
        print(result['status'],':',result['message'])
    finally:engine.dispose()

if __name__=='__main__':main()
