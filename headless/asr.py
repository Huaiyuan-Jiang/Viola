"""The software's own local transcription (plugins/material/local_asr.py, about 240 MB in the software's own programs folder): is it
there, and when a run would need it and it is not, get it before the run starts.

The installer is the one the window uses (shell/onboard_install.py, `asr`): it resumes a broken download, checks every file, tries one
real transcription and only then puts the folder in place. Nothing outside the programs folder is touched. A failed install never
stops a run: the run goes on without it and the result says why.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import words as W

ROOT = Path(__file__).resolve().parents[1]
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
INSTALL_ARGV = [sys.executable, '-B', '-m', 'shell.onboard_install', 'asr', '--cli']   # a test puts a stand-in here
FFMPEG_ARGV = [sys.executable, '-B', '-m', 'shell.onboard_install', 'ffmpeg', '--cli']   # a test puts a stand-in here
TOOL_DIRS = ('opencode', 'codebuddy', 'dsh', 'mcode', 'ffmpeg')   # shell/onboard-ipc.cjs PATH_DIRS, in the same order
INSTALL_LIMIT = 1800   # seconds: a 240 MB download on a slow line
AUDIO = ('.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma')
VIDEO = ('.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v', '.flv', '.ts', '.mts')
SKIP = {'.creator', '导出', '时间线', '.git', 'node_modules'}
SCAN_MAX = 3000

_module = None


def local_asr():
    """plugins/material/local_asr.py, loaded by its path (it is the one place that says where the files must be)."""
    global _module
    if _module is None:
        path = ROOT / 'plugins' / 'material' / 'local_asr.py'
        spec = importlib.util.spec_from_file_location('creator_local_asr', path)
        _module = importlib.util.module_from_spec(spec)
        sys.modules['creator_local_asr'] = _module
        spec.loader.exec_module(_module)
    return _module


def status(env=None):
    """dict(installed, dir, missing, other): `other`: a transcription of the owner's own is set up (a command in the environment or a
    转写命令*.json beside a plugin), so the local one is not needed."""
    env = os.environ if env is None else env
    module = local_asr()
    if not env.get('CREATOR_PROGRAMS_DIR') and not env.get('CREATOR_LOCAL_ASR_DIR'):   # the plugin no longer looks for a home folder itself: the desk hands it this
        try:
            from core.bases.base import programs_dir
            env = dict(env, CREATOR_PROGRAMS_DIR=str(programs_dir()))
        except ImportError:
            pass
    folder = module.asr_dir(env=env)
    missing = module.missing_files(folder)
    other = any(env.get(k) for k in ('CREATOR_TRANSCRIBE_CMD', 'CREATOR_TRANSCRIBE_TIMED_CMD', 'CREATOR_TRANSCRIBE_TEXT_CMD')) or any((ROOT / 'plugins').glob('*/转写命令*.json'))
    if sys.platform == 'darwin' and not other:   # nothing may be written inside the .app: the window keeps the owner's command in the user folder there (shell/settings.cjs, cmdDir)
        from .common import effective_user_dir
        other = any((effective_user_dir(env=env) / '转写').glob('转写命令*.json'))
    return dict(installed=not missing, dir=str(folder), missing=missing, other=bool(other))


def has_sound(project):
    """Is there a sound or a video among the project's own files (the folders the software writes in are left out)?"""
    seen = 0
    for folder, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith('.')]
        if sys.platform == 'darwin' and Path(folder) == Path(project):
            dirs[:] = [d for d in dirs if d != '原片备份']   # 软件替用户留的旧样子（core/gate/originals.py），不当素材
        for name in files:
            seen += 1
            if name.lower().endswith(AUDIO + VIDEO):
                return True
            if seen > SCAN_MAX:
                return False
    return False


def install(on_line=None, argv=None, limit=INSTALL_LIMIT):
    """Run the installer to its end. dict(ok, why, code): why in the installer's own words when it failed. At `limit` seconds it is ended
    whether or not it has said anything lately (a download that hangs says nothing)."""
    argv = list(argv or INSTALL_ARGV)
    try:
        proc = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=HIDE,
                                env=dict(os.environ, PYTHONIOENCODING='utf-8'))
    except OSError as error:
        return dict(ok=False, code='start', why=W.say('asr.why.start', 原因=error))
    last, slow = None, []
    timer = threading.Timer(limit, lambda: (slow.append(1), proc.kill()))
    timer.daemon = True
    timer.start()
    try:
        for raw in proc.stdout:
            try:
                last = json.loads(raw.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if on_line:
                on_line(last)
        proc.wait(30)
    except KeyboardInterrupt:
        proc.kill()
        raise
    finally:
        timer.cancel()
        proc.stdout.close()
    if slow:
        span = f'{round(limit / 60)} 分钟' if limit >= 60 else f'{round(limit)} 秒'
        return dict(ok=False, code='slow', why=W.say('asr.why.slow', 时长=span))
    if isinstance(last, dict) and last.get('stage') == 'done' and proc.returncode == 0:
        return dict(ok=True, code='', why='')
    last = last if isinstance(last, dict) else {}
    return dict(ok=False, code=last.get('code') or 'unknown', why=last.get('why') or W.say('asr.why.unknown'))


def extend_path(env=None):
    """What the window does when it starts (shell/onboard-ipc.cjs extendPath): the folders of the programs the software installed for the user
    go at the end of this process's PATH, so ffmpeg, ffprobe and the AI programs put there are found here and by every child alike; the user's
    own come first. Without it a new computer whose ffmpeg the window installed had none in headless mode: material could not be read and
    cut could not export (a blank computer). Returns the folders added."""
    env = os.environ if env is None else env
    from core.bases.base import programs_dir
    root = programs_dir()
    key = next((k for k in env if k.upper() == 'PATH'), 'PATH')
    have = [p for p in str(env.get(key) or '').split(os.pathsep) if p]
    seen = {os.path.normcase(os.path.abspath(p)) for p in have}
    add = [str(root / d) for d in TOOL_DIRS if os.path.normcase(os.path.abspath(str(root / d))) not in seen]
    env[key] = os.pathsep.join(have + add)
    return add


def ensure_ffmpeg(argv=None, limit=600):
    """Before real work: when ffmpeg or ffprobe is on no PATH (the programs folder counted), install them the way the window does a few
    seconds after it opens (shell/onboard_install.py ffmpeg: the copy in the release package first, else the mirror). Quiet; a failed install
    never stops a run, material and cut say what is missing. Returns None when there was nothing to do, else install's dict."""
    if shutil.which('ffmpeg') and shutil.which('ffprobe'):
        return None
    return install(argv=argv or FFMPEG_ARGV, limit=limit)


def ensure(project, env=None, say=None, argv=None, force=False):
    """Before a run: when the project has sound, no transcription of any kind is set up and the local one is not installed, install it.
    Returns dict(installed, did, ok, why, dir) for the result, or None when there was nothing to do."""
    state = status(env)
    if state['installed'] or (state['other'] and not force):
        return None
    if not force and not has_sound(project):
        return None
    if say:
        say(W.say('asr.start'))
    got = install(argv=argv)
    after = status(env)
    out = dict(did=True, ok=got['ok'] and after['installed'], why=got['why'], code=got['code'], dir=after['dir'])
    if say:
        say(W.say('asr.ok') if out['ok'] else W.say('asr.fail', 原因=got['why']))
    return out
