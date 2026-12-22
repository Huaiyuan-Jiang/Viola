"""`doctor`'s section 「登录和额度」: which AIs and which services (net disk, Feishu, publishing platforms, voice) are logged in on this computer
now, how many days are left where the login says when it ends, and which of them end in less than SOON days.

Only looks at what is on this computer (the files each login leaves, the harnesses' own state); never asks a server, never starts an AI and
never reads a secret out (only whether it is there, and a date). Where a plugin has its own way to read a login's state it is used; where
it has none, the line says 「查不了」.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

from . import words as W

ROOT = Path(__file__).resolve().parents[1]
SOON = 7   # days: less than this is marked
STATES = ('ok', 'missing', 'expired', 'unknown')
GROUP_WORDS = {'AI': 'login.group.ai', '网盘': 'login.group.disk', '飞书': 'login.group.feishu', '发布平台': 'login.group.publish', '配音': 'login.group.voice'}   # the group's own name stays the key; what a person reads comes from words.py


def listing_env():
    """The environment the harnesses are asked in: the one the software's own children get (a Claude session's login folder is left out,
    else Claude Code is asked about that session's login and not the one the software would use)."""
    from .common import inherited_claude_dir
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    if inherited_claude_dir(env):
        env.pop('CLAUDE_CONFIG_DIR', None)
    return env


def core_bases(limit=90):
    """The harnesses this computer lists (core `bases --json`, what the window's team page shows), whatever mode the engine is in; [] when
    they cannot be listed."""
    import json
    import subprocess
    try:
        done = subprocess.run([sys.executable, '-B', '-m', 'core', 'bases', '--json'], cwd=ROOT, capture_output=True, timeout=limit, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), env=listing_env())
        got = json.loads(done.stdout.decode('utf-8', 'replace'))
        return got if isinstance(got, list) else []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def filled(path):
    """Is there something written in this secret file (one line that is not blank)? Never the content itself. None: the file is
    there but is not text this software can read (a PowerShell `echo key > file` writes UTF-16), so it cannot be said either way."""
    try:
        return any(line.strip() for line in Path(path).read_text(encoding='utf-8-sig').splitlines())
    except UnicodeDecodeError:
        return None
    except OSError:
        return False


def item(group, name, state, days=None, note=''):
    return dict(group=group, name=name, state=state, days=days, soon=state == 'ok' and days is not None and days < SOON, note=note)


def plugin(path):
    """A plugin's own module (plugins/<name>/<file>), or None when it cannot be loaded: then that line says it cannot be looked at."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        return __import__(f'plugins.{path}', fromlist=['x'])
    except Exception:   # noqa: BLE001
        return None


def ais(bases, env=None):
    from core.bases.base import limits_snapshot
    from .common import claude_login, local_time
    out = []
    for b in bases or []:
        name = b.get('name')
        if name in ('fake',):
            continue
        usable = b.get('usable')
        state = 'ok' if usable is True else 'missing' if usable is False else 'unknown'
        note = (b.get('fix') if usable is False else b.get('why')) or ''
        if name == 'claude':
            if usable is True:
                if b.get('billing') == 'metered':
                    state = 'ok'
                    note = note or W.say('login.note.claude_ok')
                else:
                    login = claude_login(env)
                    state = 'expired' if login['credentials'] == 'expired' else 'ok'
                    note = W.say('login.note.claude_expired') if state == 'expired' else (note or W.say('login.note.claude_ok'))
            elif usable is False:
                login = claude_login(env)
                state = 'expired' if login['credentials'] == 'expired' else 'missing'
                note = W.say('login.note.claude_expired') if state == 'expired' else (note or W.say('login.note.claude_missing'))
            else:
                login = claude_login(env)
                state = login['credentials'] if login['credentials'] in STATES else state
                note = {'ok': W.say('login.note.claude_ok'), 'expired': W.say('login.note.claude_expired'), 'missing': W.say('login.note.claude_missing')}.get(login['credentials'], note or W.say('login.note.claude_unknown'))
        try:
            snap = limits_snapshot(name)
        except Exception:   # noqa: BLE001
            snap = {}
        at = snap.get('resetsAt') if isinstance(snap, dict) else None
        when = (snap.get('resetsText') or local_time(at, '%m-%d %H:%M')) if isinstance(at, (int, float)) and not isinstance(at, bool) and at > time.time() else None
        if when:
            note = (note + ' ' if note else '') + W.say('login.note.quota', 恢复时间=when)
        out.append(item('AI', b.get('title') or name, state, None, note.strip()))
    return out


def services(user_dir, env=None):
    out = []
    user_dir = Path(user_dir)
    old = os.environ.get('CREATOR_USER_DIR')
    os.environ['CREATOR_USER_DIR'] = str(user_dir)   # the plugins find the user's folder there
    try:
        baidu = plugin('netdisk.baidu')
        if baidu is None:
            out.append(item('网盘', '百度网盘', 'unknown', None, W.say('login.note.cannot_look')))
        elif (token := filled(user_dir / baidu.TOKEN_FILE)) is None:
            out.append(item('网盘', '百度网盘', 'unknown', None, W.say('login.note.disk_unreadable')))
        elif not token:
            out.append(item('网盘', '百度网盘', 'missing', None, W.say('login.note.disk_none')))
        else:
            left = baidu.days_left(user_dir)
            if left is None:
                out.append(item('网盘', '百度网盘', 'unknown', None, W.say('login.note.disk_unreadable')))
            elif left[0] < 0:
                out.append(item('网盘', '百度网盘', 'expired', 0, W.say('login.note.disk_expired')))
            else:
                out.append(item('网盘', '百度网盘', 'ok', int(left[0]), (W.say('login.note.disk_dated') if left[1] else W.say('login.note.disk_estimated'))))
        feishu = plugin('feishu.net')
        if feishu is None:
            out.append(item('飞书', '飞书应用', 'unknown', None, W.say('login.note.cannot_look')))
        else:
            try:
                feishu.read_credentials(user_dir)
                out.append(item('飞书', '飞书应用', 'ok', None, W.say('login.note.feishu_ok')))
            except Exception:   # noqa: BLE001
                out.append(item('飞书', '飞书应用', 'missing', None, W.say('login.note.feishu_missing')))
        grant = plugin('publish.grant')
        for platform in ('douyin', 'bilibili'):
            mod = plugin(f'publish.p_{platform}')
            if grant is None or mod is None:
                out.append(item('发布平台', platform, 'unknown', None, W.say('login.note.cannot_look')))
                continue
            rows, why = grant.accounts(platform)
            if not rows:
                out.append(item('发布平台', mod.LABEL if hasattr(mod, 'LABEL') else platform, 'missing', None, why or W.say('login.note.publish_none')))
            for account, cfg in rows.items():
                label = f'{getattr(mod, "LABEL", platform)}「{account}」'
                if not hasattr(mod, 'login_state'):
                    out.append(item('发布平台', label, 'unknown', None, W.say('login.note.publish_no_check')))
                    continue
                with tempfile.TemporaryDirectory(prefix='doctor_') as tmp:
                    try:
                        got = mod.login_state(cfg, tmp)
                    except Exception:   # noqa: BLE001
                        got = dict(state='unknown', days=None, why=W.say('login.note.publish_failed'))
                out.append(item('发布平台', label, got['state'] if got['state'] in STATES else 'unknown', got.get('days'), got.get('why') or ''))
        voice = plugin('voice.net')
        for who, file in (('ElevenLabs', 'elevenlabs.txt'), ('MiniMax 语音', 'minimax.txt')):
            folder = user_dir / (voice.KEY_FILE if voice else Path('插件密钥'))
            have = filled(folder / file)
            if have is None:
                out.append(item('配音', who, 'unknown', None, W.say('login.note.voice_unreadable')))
                continue
            out.append(item('配音', who, 'ok' if have else 'missing', None, W.say('login.note.voice_ok') if have else W.say('login.note.voice_missing')))
    finally:
        os.environ.pop('CREATOR_USER_DIR', None) if old is None else os.environ.__setitem__('CREATOR_USER_DIR', old)
    return out


def collect(bases, user_dir, env=None):
    items = ais(bases, env) + services(user_dir, env)
    return dict(items=items, soon=[f'{x["group"]} {x["name"]}' for x in items if x['soon']], expired=[f'{x["group"]} {x["name"]}' for x in items if x['state'] == 'expired'])


def lines(report):
    """The section as lines a person reads."""
    names = dict(ok=W.say('login.state.ok'), missing=W.say('login.state.missing'), expired=W.say('login.state.expired'), unknown=W.say('login.state.unknown'))
    out = [W.say('login.title') + '：']
    group = None
    for x in report['items']:
        if x['group'] != group:
            group = x['group']
            out.append('  ' + W.say(GROUP_WORDS[group]) if group in GROUP_WORDS else f'  {group}')
        days = '，' + W.say('login.days', 天数=x['days']) if x['days'] is not None and x['state'] == 'ok' else ''
        mark = '【' + W.say('login.soon_mark') + '】' if x['soon'] else ''
        out.append(f'    {x["name"]}：{names[x["state"]]}{days}{mark}' + (f'（{x["note"]}）' if x['note'] else ''))
    if report['soon']:
        out.append(W.say('login.soon_foot', 清单='、'.join(report['soon'])))
    return out
