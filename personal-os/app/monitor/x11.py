"""Explicit opt-in, foreground X11 application-category sampler (not enabled by default).

Usage: python -m app.monitor.x11 --enable --interval 30
Press Ctrl+C to stop. Captures only /proc comm names, never window titles or URLs.
"""
import argparse,re,sqlite3,subprocess,time,shutil,os,fcntl,sys
from datetime import datetime,timezone,timedelta
from uuid import uuid4
from app.core.db import database_path,initialize

def cmd(*args):
    return subprocess.run(args,capture_output=True,text=True,timeout=3,check=True).stdout

def active_app():
    match=re.search(r'0x[0-9a-fA-F]+',cmd('xprop','-root','_NET_ACTIVE_WINDOW'))
    if not match or int(match.group(),16)==0:return None
    pid=re.search(r'\b(\d+)\b',cmd('xprop','-id',match.group(),'_NET_WM_PID'))
    if not pid:return None
    name=open(f'/proc/{pid.group(1)}/comm',encoding='utf-8').read().strip()
    return re.sub(r'[^a-zA-Z0-9_.-]','_',name)[:120] or None

def main():
    parser=argparse.ArgumentParser(description='Включаемый вручную монитор активных приложений X11')
    parser.add_argument('--enable',action='store_true',help='Явное согласие на сбор названий программ')
    parser.add_argument('--interval',type=int,default=30)
    parser.add_argument('--idle-seconds',type=int,default=120)
    parser.add_argument('--exclude',default='',help='Имена приложений через запятую (например firefox,keepassxc)')
    parser.add_argument('--retention-days',type=int,default=30)
    args=parser.parse_args()
    if not args.enable:parser.error('Мониторинг выключен. Для запуска укажите --enable')
    if not (5<=args.interval<=300):parser.error('Интервал должен быть от 5 до 300 секунд')
    if not (1<=args.retention_days<=365):parser.error('Срок хранения от 1 до 365 дней')
    excluded={n.strip().lower() for n in args.exclude.split(',') if n.strip()}
    if not os.environ.get('DISPLAY') or not shutil.which('xprop') or not shutil.which('xprintidle'):
        parser.error('Нужна сессия X11, пакеты xorg-xprop и xprintidle; Wayland пока не поддерживается')
    engine=initialize(database_path());engine.dispose()
    lock=open(database_path().parent/'activity-monitor.lock','a+')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:parser.error('Монитор уже запущен в другом терминале')
    print('Мониторинг приложений включён. Только названия процессов, без URL и заголовков. Ctrl+C — остановить.',flush=True)
    try:
        while True:
            beginning=datetime.now(timezone.utc)
            try:
                app=active_app()
                idle=int(cmd('xprintidle').strip())/1000
            except (subprocess.SubprocessError,ValueError,OSError):app=None;idle=float('inf')
            time.sleep(args.interval)
            finished=datetime.now(timezone.utc)
            # A long suspend/sleep must not count as activity.
            seconds=int((finished-beginning).total_seconds())
            try:end_idle=int(cmd('xprintidle').strip())/1000
            except (subprocess.SubprocessError,ValueError,OSError):continue
            if not app or app.lower() in excluded or idle>=args.idle_seconds or end_idle>=args.idle_seconds or seconds>args.interval+5:continue
            with sqlite3.connect(database_path()) as db:
                cutoff=(finished-timedelta(days=args.retention_days)).isoformat(timespec='seconds')
                db.execute('DELETE FROM activity_intervals WHERE started_at < ?', (cutoff,))
                db.execute('INSERT INTO activity_intervals(id,app_name,started_at,ended_at,duration_seconds) VALUES (?,?,?,?,?)',
                           (str(uuid4()),app,beginning.isoformat(timespec='seconds'),finished.isoformat(timespec='seconds'),seconds))
    except KeyboardInterrupt:
        print('\nМониторинг остановлен.')
if __name__=='__main__':main()
