"""Register or remove a per-user Linux desktop shortcut; no root access."""
import argparse
import os
import shlex
import stat
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
APP_NAME='personal-os-local'

def location():
    base=Path(os.environ.get('XDG_DATA_HOME',str(Path.home()/'.local/share'))).expanduser()
    return base/'applications'/f'{APP_NAME}.desktop',base/'personal-os'/'launcher.sh'

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['install','uninstall'])
    args=parser.parse_args()
    desktop,launcher=location()
    if args.action=='uninstall':
        for f in (desktop,launcher):
            if f.exists() and not f.is_symlink():f.unlink()
        print('Desktop launcher removed. Personal OS data untouched.')
        return
    desktop.parent.mkdir(parents=True,exist_ok=True)
    launcher.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    launcher.write_text('#!/bin/sh\nexec '+shlex.quote(str(ROOT/'start.sh'))+'\n')
    launcher.chmod(stat.S_IRUSR|stat.S_IWUSR|stat.S_IXUSR)
    # Desktop Exec paths cannot safely contain newlines or percent field codes.
    if any(x in str(launcher) for x in ('\n','\r','%','"')):raise ValueError('Unsupported launcher path')
    desktop.write_text('[Desktop Entry]\nType=Application\nName=Personal OS\nComment=Локальный центр задач и обучения\n'
                       f'Exec="{launcher}"\nIcon={ROOT / "assets" / "personal-os.svg"}\n'
                       'Terminal=true\nCategories=Office;Education;\nStartupNotify=false\n')
    desktop.chmod(0o644)
    print('Desktop launcher installed:',desktop)
    print('To run: open Personal OS from the application menu.')

if __name__=='__main__':main()
