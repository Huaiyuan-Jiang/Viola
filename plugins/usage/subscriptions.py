"""底座外的订阅读数，和模型是否接入分开。"""
import json
import os
import time
from pathlib import Path
from .common import account, allowed, small, times, user_folder, window
from . import groups
PROVIDERS = (groups.CLAUDE, 'codex')
MAX_FILE, TAIL = 4_000_000, 2_000_000   # a quota snapshot or a login file is a few KB; of a Codex session only its last 2 MB is read
LIMITS = '额度_claude.json'   # what the software's Claude members last heard, in the user's folder


def codex_home(env, options):
    return Path(options.get('codex_home') or env.get('CODEX_HOME') or Path.home()/'.codex')


def configured(provider, env, options):
    """这位用户装没装、登没登过这一家：Claude 看软件里的 Claude 成员报过额度、或者 Claude Code 的目录在；Codex 看它的目录。不让看的那家一律当没有（common.allowed）。"""
    may = allowed(options.get('_may'))
    if provider == groups.CLAUDE:
        home = Path(env.get('CLAUDE_CONFIG_DIR') or Path.home()/'.claude')
        return may('claude') and ((user_folder(env)/LIMITS).is_file() or home.is_dir())
    return bool(options.get('codex_home') or may('codex')) and codex_home(env, options).is_dir()   # 不让看就不碰 Codex 的会话记录；调用的人点名给了目录的照读


def tail(path, size=TAIL):
    """The lines of the last `size` bytes of a file (all of it when smaller), the first one dropped when the window cut it; bad bytes replaced."""
    with open(path, 'rb') as stream:
        stream.seek(0, os.SEEK_END)
        start = max(0, stream.tell() - size)
        stream.seek(start)
        lines = stream.read(size).split(b'\n')   # never more than `size`, even when the file grows meanwhile
    return [line.decode('utf-8', 'replace') for line in lines[1 if start else 0:]]

def usable(limits):
    """The windows of one Codex rate_limits record that say something: a percent or a reset time (a value out of range is not one)."""
    out = []
    for k in ('primary', 'secondary'):
        w = limits.get(k)
        if w is None:
            continue
        try:
            got = window(k, w.get('used_percent'), w.get('resets_at'), minutes=w.get('window_minutes'))
        except (ValueError, TypeError, AttributeError):
            got = window(k)
        out.append(got)
    return out

def recent(sessions, most=20):
    """The newest Codex session files, newest first. The year, month and day folders are walked newest first by name, so only
    the last few are looked at, never the whole tree; a folder or file that moves or goes meanwhile is passed over."""
    def inside(folder, pattern):
        try:
            return sorted(folder.glob(pattern), key=lambda p: p.name, reverse=True)
        except OSError:
            return []
    found = []
    for day in (d for y in inside(sessions, '*') for m in inside(y, '*') for d in inside(m, '*')):
        for p in inside(day, '*.jsonl'):
            try:
                found.append((p.stat().st_mtime, p))
            except OSError:
                continue
        if len(found) >= most:
            break
    return [p for _, p in sorted(found, key=lambda x: x[0], reverse=True)[:most]]

def rate_snapshot(a, last, windows):
    """What one session rate_limits record says, as an account reading; stale when its event time is old or cannot be read."""
    r = (last.get('payload') or last)['rate_limits']
    observed = times(last.get('timestamp'))
    fresh = observed and 0 <= time.time()-observed['unix'] <= 300
    complete = windows and all(w['used_percent'] is not None for w in windows)
    return dict(a, windows=windows, plan=r.get('plan_type'), observed_at=observed,
                source='session_snapshot', status=('known' if fresh else 'stale') if complete else 'unknown',
                reason='本地会话最后一次额度快照，非本次联网查询；时间取事件时间。')

def query_account(env, options):
    provider = options['_provider']
    a = account(provider)
    try:
        if provider == groups.CLAUDE:   # Claude Code says its limits only while it works: what the software's Claude members last heard
            if not (user_folder(env)/LIMITS).is_file():
                return dict(a, reason='软件里的 Claude 成员还没干过活：Claude Code 只在干活时报额度。', appears_after='work')
            r = json.loads(small(user_folder(env)/LIMITS, MAX_FILE).read_text(encoding='utf-8-sig'))
            spans = r.get('unifiedWindows') or ({r.get('rateLimitType') or 'limit': r} if 'utilization' in r else {})   # several windows, or the one it named
            windows = [window(k, w['utilization']*100 if isinstance(w.get('utilization'), (int,float)) else None, w.get('resetsAt'))
                       for k, w in spans.items() if isinstance(w, dict)]
            observed = times(r.get('observed_at'))
            fresh = observed and 0 <= time.time()-observed['unix'] <= 300
            known = any(w['used_percent'] is not None for w in windows)   # a reset time alone is not how much is left
            return dict(a, windows=windows, observed_at=observed, source='session_snapshot', status=('known' if fresh else 'stale') if known else 'unknown',
                        reason='软件里的 Claude 成员最后一次干活时 Claude Code 报的额度，不是这次联网查询。')
        if provider == 'codex':
            root = codex_home(env, options)
            latest = None
            undated = None   # the newest snapshot whose event time is broken: used only when no file has one with a good time
            for p in recent(root/'sessions'):
                try:
                    lines = tail(p)
                except OSError:   # moved or gone since it was listed: the next file still counts
                    continue
                for line in lines:   # a half-written last line or a broken one is skipped: the ones before it, or the next file, still count
                    if '"rate_limits"' not in line: continue
                    try:
                        row = json.loads(line)
                    except (ValueError, TypeError, RecursionError):
                        continue
                    payload = (row.get('payload') or row) if isinstance(row, dict) else None
                    found = usable(payload['rate_limits']) if isinstance(payload, dict) and isinstance(payload.get('rate_limits'), dict) else []
                    if found and times(row.get('timestamp')):   # one without a usable window or a readable time never hides the good one before it
                        stamp = times(row['timestamp'])['unix']
                        if latest is None or stamp >= latest[0]:
                            latest = stamp, row, found
                    elif found and (undated is None or undated[2] == p):
                        undated = (row, found, p)
            if latest:
                return rate_snapshot(a, latest[1], latest[2])
            if undated:
                return rate_snapshot(a, undated[0], undated[1])
            return dict(a, reason='最近二十个会话文件没有可识别额度快照。', appears_after='work')   # Codex 也只在干活时记额度
        return dict(a, reason='这一家没有只读额度读数。')
    except Exception as exc:
        code = getattr(exc,'code',None)
        return dict(a, reason=str(exc) if isinstance(exc,ValueError) else f'订阅读取失败（HTTP {code}）。' if code else f'订阅读取失败（{type(exc).__name__}）。')
