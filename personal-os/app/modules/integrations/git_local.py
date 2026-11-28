"""Explicitly configured, read-only local Git snapshots.

No remote fetch, clone, pull, hooks or credential access. Configuration is supplied
by the user through an environment variable, not by arbitrary browser paths.
"""
import json
import os
import subprocess
from pathlib import Path

MAX_REPOS = 8

def configured_repositories():
    raw = os.environ.get("PERSONAL_OS_GIT_REPOS", "")
    if not raw:
        return [], None
    if len(raw) > 8192:
        return [], "Список репозиториев слишком большой"
    try:
        config = json.loads(raw)
    except (TypeError, ValueError):
        return [], "PERSONAL_OS_GIT_REPOS должен содержать JSON-объект"
    if not isinstance(config, dict) or len(config) > MAX_REPOS:
        return [], f"Ожидается JSON-объект с максимум {MAX_REPOS} репозиториями"
    repos=[]
    for name, path in config.items():
        if not isinstance(name, str) or not 1 <= len(name) <= 60 or not isinstance(path, str) or not 1 <= len(path) <= 4096:
            return [], "Некорректное имя или путь репозитория"
        p=Path(path).expanduser()
        if not p.is_absolute():
            return [], "Укажи абсолютный путь для каждого репозитория"
        repos.append((name,p.resolve()))
    return repos,None


def _git(path, *args):
    # Disable index writes and programmatic prompts. Avoid git hooks/fsmonitor,
    # global config and all network subcommands.
    env = {**os.environ,
           "GIT_OPTIONAL_LOCKS":"0", "GIT_TERMINAL_PROMPT":"0",
           "GIT_CONFIG_NOSYSTEM":"1", "GIT_CONFIG_GLOBAL":os.devnull,
           "GIT_PAGER":"cat", "GIT_LFS_SKIP_SMUDGE":"1"}
    command=["git","--no-optional-locks", "-c","core.fsmonitor=false",
             "-c","core.pager=cat", "-C",str(path),*args]
    r=subprocess.run(command,env=env,capture_output=True,text=True,
                     timeout=3,check=False,encoding="utf-8",errors="replace")
    if r.returncode:
        raise RuntimeError("Git не смог прочитать репозиторий")
    return r.stdout[:12000].strip()


def repo_snapshot(name, path):
    result={"name":name,"configured":True,"available":False}
    if not path.is_dir():
        result["error"]="Каталог не существует"
        return result
    try:
        root=Path(_git(path,"rev-parse","--show-toplevel")).resolve()
        # Reject surprising directory changes (including paths outside the explicit config).
        if root!=path:
            result["error"]="Укажи корневой каталог Git-репозитория"
            return result
        branch=_git(path,"branch","--show-current")
        if not branch:
            branch="(detached HEAD)"
        count=_git(path,"status","--porcelain=v1","--untracked-files=no")
        try:
            log=_git(path,"log","-1","--format=%h%x09%s%x09%cI")
        except RuntimeError:
            # A valid freshly initialized repository has no commits yet.
            log=""
        values=log.split("\t",2)
        result.update({"available":True,"branch":branch[:100],
                       "modified_files":len(count.splitlines()) if count else 0,
                       "latest_commit": {"short_hash":values[0],
                                         "subject":values[1][:150],
                                         "date":values[2]} if len(values)==3 else None,
                       "read_only":True})
    except FileNotFoundError:
        result["error"]="Команда git не установлена"
    except subprocess.TimeoutExpired:
        result["error"]="Git не ответил за 3 секунды"
    except (RuntimeError,ValueError,OSError):
        result["error"]="Не удалось прочитать Git-репозиторий"
    return result


def snapshots():
    repos,error=configured_repositories()
    return {"configured":bool(repos),"error":error,
            "repositories":[repo_snapshot(name,path) for name,path in repos],
            "read_only":True}
