import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time

from .source import Rules, Unreadable, shim_parity
from . import machine


def tokens(text):
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes as w
        shell = ctypes.WinDLL('shell32')
        shell.CommandLineToArgvW.restype = ctypes.POINTER(w.LPWSTR)
        shell.CommandLineToArgvW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        count = ctypes.c_int()
        ptr = shell.CommandLineToArgvW(text, ctypes.byref(count))
        if not ptr:
            raise ValueError('命令引号无法解析。')
        try:
            return [ptr[i] for i in range(count.value)]
        finally:
            k = ctypes.WinDLL('kernel32')
            k.LocalFree.argtypes = [ctypes.c_void_p]
            k.LocalFree(ptr)
    return shlex.split(text)


def tail(path, size=65536):
    with Path(path).open('rb') as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - size))
        return f.read().decode('utf-8-sig', 'replace')


class LocalGuard:
    """替换适配器时保留 check/state/diagnose 的 JSON 接口即可。"""
    def __init__(self, cfg, snapshot=None):
        self.cfg, self.snapshot = cfg, snapshot
        self.home = Path(cfg['home']) if cfg.get('home') else None
        self.guard = self.queue = None
        self.shim = ''
        self.errors = []
        if self.home and self.home.exists():
            try:
                self.guard = Rules(self.home / 'guard.py', ['ffmpeg_blocked', 'option', 'classify'])
                self.queue = Rules(self.home / 'queue_gate.py', ['classify'])
                self.shim = shim_parity(self.guard, self.home / 'ffmpeg_shim.cs')
                expected = cfg.get('shim_sha256')
                actual = hashlib.sha256(self.shim.encode('utf-8')).hexdigest()
                if not expected or expected != actual:
                    raise Unreadable('shim 控制流未经本适配器核对，源码版本未知。')
            except (OSError, ValueError, SyntaxError, KeyError) as e:
                self.errors.append(str(e))

    def records(self):
        rows, errors = self.snapshot if self.snapshot is not None else machine.processes()
        errors = list(errors)
        data = {'jobs': [], 'frozen': []}
        pause, board, age = {}, '', None
        if self.home:
            try:
                ledger = self.home / 'frozen.json'
                data = json.loads(ledger.read_text(encoding='utf-8-sig'))
                if not isinstance(data, dict) or not isinstance(data.get('jobs'), list) or not isinstance(data.get('frozen'), list):
                    raise ValueError('账本结构不支持')
                pause = json.loads((self.home / '暂停中.json').read_text(encoding='utf-8-sig'))
                if not isinstance(pause, dict):
                    raise ValueError('暂停记录结构不支持')
                board_path = self.home / '排队列表.txt'
                board = tail(board_path, 16000)
                age = round(time.time() - board_path.stat().st_mtime, 1)
            except (OSError, ValueError) as e:
                errors.append('队列现场不完整：' + str(e))
                if not isinstance(data, dict) or not isinstance(data.get('jobs'), list) or not isinstance(data.get('frozen'), list):
                    data = {'jobs': [], 'frozen': []}
                if not isinstance(pause, dict):
                    pause = {}
        return rows, data, pause, board, age, errors

    def state(self, probe=False):
        rows, data, pause, board, age, errors = self.records()
        bypid = {p['pid']: p for p in rows}
        jobs, mismatches = [], []
        frozen = {tuple(k) for k in data['frozen'] if isinstance(k, list) and len(k) == 2}
        for job in data['jobs']:
            try:
                pid, created = job['root']
                p = bypid.get(pid)
                if not p or abs(p['created']-created) > .02:
                    mismatches.append({'pid': pid, 'reason': '进程已退出、PID 被复用或身份不可读，账本不能证明现在仍冻结。'})
                    continue
                jobs.append({**job, 'pid': pid, 'name': p.get('name'), 'command': p.get('command'),
                             'cwd': p.get('cwd') if self.snapshot is not None else machine.cwd(pid),
                             'suspended': p.get('suspended'), 'ledger_frozen': (pid, created) in frozen,
                             'wait_seconds': round(time.time()-job['since']) if job['state'] == 'waiting' else 0})
            except (KeyError, TypeError, ValueError):
                errors.append('账本条目结构无法读取。')
        tracked = {j['pid'] for j in jobs}
        untracked = []
        if self.queue:
            for p in rows:
                try:
                    a = tokens(p.get('command') or '')
                    kind = self.queue.call('classify', p['name'], a[1:]) if a else None
                    if kind and p['pid'] not in tracked:
                        untracked.append({**p, 'kind': kind, 'cwd': p.get('cwd') if self.snapshot is not None else machine.cwd(p['pid'])})
                except (ValueError, KeyError):
                    pass
        hardware = {'status': 'not_requested', 'next': '加 --probe 才会实际测试一帧系统的硬件编码（VideoToolbox）。' if sys.platform == 'darwin' else '加 --probe 才会实际测试一帧 NVENC 和 QSV。'}
        if probe:
            if self.errors or not self.guard or not self.queue or not self.cfg.get('ffmpeg'):
                hardware = {'status': 'unknown', 'reason': '未确认入口或规则，未执行探测。'}
            elif pause.get('active') or age is None or age > 10 or errors:
                hardware = {'status': 'unknown', 'reason': '暂停或现场无法确认，跳过探测。'}
            else:
                hardware = machine.probe(self.cfg['ffmpeg'], self.guard, self.queue, self.shim)
        return {'status': 'observed' if self.home and self.home.exists() else 'no_gates_found',
                'summary': '读取账本、看板及实时进程；记录冲突保留原样。' if self.home else '没有发现关卡。',
                'queue': {'waiting': sum(j['state'] == 'waiting' for j in jobs), 'jobs': jobs,
                          'untracked_candidates': untracked, 'stale_records': mismatches,
                          'board_age_seconds': age, 'pause': pause, 'board': board},
                'guard_processes': [p for p in rows if p.get('command') and self.home and str(self.home).replace('\\','/').lower() in p['command'].replace('\\','/').lower() and 'guard.py' in p['command']],
                'hardware': hardware, 'eta': None, 'next': '排队由资源和剪映状态决定，无法可靠预计结束时间；不要重复启动或自行解冻。',
                'rules': {'queue': self.queue.constants(), 'guard': self.guard.constants()} if self.guard and self.queue else {},
                'unknown': self.errors + errors + ['工作目录读不到时为 null；进程名不能证明所属 AI。', '没有调用者审计记录，无法判定哪个外部进程结束了任务。'],
                'background_limit': self.cfg.get('background_limit', {'status': 'unknown', 'reason': '没有发现执行器时限配置。'})}

    def check(self, argv):
        if not argv:
            raise ValueError('请提供命令字符串或 argv JSON 数组。')
        if not self.home or not self.home.exists():
            return {'status': 'no_gates_found', 'can_run': None, 'summary': '没有发现关卡。', 'next': '这不保证命令能执行；可配置此机器的关卡适配器。'}
        if self.errors:
            return {'status': 'unknown', 'can_run': None, 'reason': self.errors, 'next': '核对现行源码与适配器支持版本。'}
        name = argv[0].replace('\\', '/').rsplit('/', 1)[-1]
        if any(x in {';', '|', '&&', '||', '&'} for x in argv) or name.lower() in {'powershell', 'cmd', 'bash', 'pwsh', 'cmd.exe'}:
            return {'status': 'unknown', 'can_run': None, 'reason': '只分析直接程序调用，不展开 shell、管道或脚本内部命令。', 'next': '传实际重活程序的 argv JSON。'}
        args = argv[1:]
        hit = self.guard.call('classify', name, args)
        kind = self.queue.call('classify', name, args)
        reason = hit[0] if hit else None
        conditional = bool(hit and hit[1])
        window = None
        try:
            start, end = map(int, (self.home / 'allow_until.txt').read_text().split())
            window = start <= time.time() < end
            conditional = conditional or bool(hit and window)
        except (OSError, ValueError):
            pass
        fixes = []
        if hit and name.lower().startswith('ffmpeg'):
            for encoder in ('h264_nvenc', 'h264_qsv'):
                if self.guard.env['VIDEO_OK'].match(encoder):
                    fixes.append('在每个视频输出文件前显式指定 -c:v ' + encoder + '，并移除该输出的 CPU 编码设置；先用 state --probe 确认硬件。')
        if hit and not fixes:
            fixes = ['按源码所列设备参数选择硬件；持续占用规则还需运行时 CPU/GPU 采样，不能静态保证。']
        state = self.state()
        paused = state['queue']['pause'].get('active')
        waiting = state['queue']['waiting']
        unknown = list(state['unknown'])
        if state['queue']['board_age_seconds'] is None or state['queue']['board_age_seconds'] > 10:
            unknown.append('队列看板过旧，当前是否等待无法确认。')
        return {'status': 'conditional' if conditional else 'blocked' if hit else 'may_queue' if kind else 'no_rule_hit',
                'can_run': False if hit and not conditional else None,
                'reason': reason or ('剪映暂停中。' if paused and kind else '未命中静态拒绝规则；是否排队以运行时资源为准。'),
                'existing_allow_window': window,
                'queue': {'kind': kind, 'paused': paused, 'waiting_ahead_observed': waiting, 'eta': None},
                'evidence': [self.guard.evidence('classify'), self.guard.evidence('ffmpeg_blocked')] if hit else [self.queue.evidence('classify')],
                'next': fixes or ['若入队，放后台等；执行器时限需覆盖排队和执行。'],
                'limits': unknown + ['分析的是磁盘源码，不能证明常驻进程加载的版本与源码相同。', 'can_run=null 表示不能保证现在执行；不检查素材、磁盘或脚本里的编码兜底。']}

    def diagnose(self, text=None, pid=None):
        if pid is not None:
            state = self.state()
            jobs = [j for j in state['queue']['jobs'] if j['pid'] == pid]
            if jobs:
                j = jobs[0]
                return {'status': 'matched', 'reason': '账本中有身份匹配的任务。', 'job': j,
                        'pause': state['queue']['pause'], 'board': state['queue']['board'],
                        'evidence': str(self.home / 'frozen.json'), 'next': '按看板的等待原因等候；运行中却 suspended 时保留现场交给维护者，不自行解冻。'}
            events = []
            if self.home:
                try:
                    for line in tail(self.home / 'guard.log').splitlines():
                        if re.search(r'\bpid=' + str(pid) + r'\b', line) and '拦下 ' in line:
                            events.append(line)
                except OSError:
                    pass
            return {'status': 'historical_evidence' if events else 'unknown',
                    'reason': '常驻守门日志曾记载对此 PID 的拦截；PID 会复用，未核对启动时间前不能认定就是当次失败。' if events else '没有与此 PID 身份匹配的当前队列记录。进程退出不能证明被误杀。',
                    'events': events[-3:], 'evidence': str(self.home / 'guard.log') if self.home else None,
                    'next': '核对日志时间和当次进程启动时间；提供当次 stderr、执行器结束事件或含调用者的系统审计事件。'}
        text = text or ''
        matches = []
        if '[cpu_render_guard] refused ' in text and self.guard:
            m = re.search(r'\[cpu_render_guard\] refused (.*?)(?:, use|\n|$)', text)
            matches.append({'kind': 'cpu_guard_refusal', 'reason': m[1] if m else '入口拒绝',
                            'evidence': self.guard.evidence('ffmpeg_blocked'),
                            'next': '移除 libx264 等 CPU 兜底，改用实际可用的硬件编码器；两者都不可用时停下并报告，不继续兜底 CPU。'})
        if 'UnicodeDecodeError' in text and re.search(r"['\"](?:gbk|cp936)['\"]", text, re.I):
            matches.append({'kind': 'output_decode_error', 'reason': '输出解码失败；不能据此断言编码任务本身失败。',
                            'evidence': self.cfg.get('evidence', []), 'next': '先检查已有输出和后台进程；读取子进程输出时显式指定 encoding="utf-8", errors="replace"，不要直接重排。'})
        if re.search(r'TimeoutExpired|timed out|超时|时限|timeout', text, re.I):
            matches.append({'kind': 'timeout_reported', 'reason': '输入明确提到时限；仅凭该文本不能证明谁终止了进程，也不能确定触发的是哪一项时限上限。',
                            'evidence': self.cfg.get('background_limit', {}),
                            'next': '核对执行器结束事件与配置，把排队时间计入预算；分段写检查点，支持从已有统计继续。'})
        if '进程已被冻住' in text or re.search(r'第 \d+ 位|重活名额满|内存只剩|剪映暂停', text):
            matches.append({'kind': 'queue_reported', 'reason': '输入含队列提示，是否仍排队需核对当前 PID 和账本。',
                            'evidence': str(self.home / 'queue_gate.py') if self.home else None,
                            'next': '运行 diagnose --pid 或 state；不要杀掉重开，不保证剩余等待时间。'})
        return {'status': 'matched' if matches else 'unknown', 'matches': matches,
                'next': '对不上的原因不知道。提供完整 stderr 和执行器结束事件。' if not matches else '以上仅解释提供的文本；多种问题可同时存在。'}


def public(result, action):
    # 原始命令和日志仅供本机分类。两个输出入口只接收可以公开的字段。
    def task(row):
        visible = {key:row[key] for key in ('pid','suspended','ledger_frozen','wait_seconds') if key in row}
        if row.get('state') in ('waiting','running','frozen'):
            visible['state'] = row['state']
        else:
            visible['state'] = 'unknown'
        visible['name'] = Path(str(row.get('name') or '')).name[:60]
        return visible

    out = dict(result)
    if action == 'state':
        q = result.get('queue', {})
        out['queue'] = dict(waiting=q.get('waiting'), board_age_seconds=q.get('board_age_seconds'),
                            pause={'active':q.get('pause',{}).get('active')}, jobs=[task(x) for x in q.get('jobs',[])],
                            untracked_candidates=[task(x) for x in q.get('untracked_candidates',[])],
                            stale_records=[{} for _ in q.get('stale_records',[])])
        out['guard_processes'] = [task(p) for p in out.get('guard_processes', [])]
        out['hardware'] = {k:{'status':v.get('status')} for k,v in out.get('hardware',{}).items() if k in ('h264_nvenc','h264_qsv') and isinstance(v,dict)}
        out['unknown'] = ['有部分记录无法核实。'] if out.get('unknown') else []
        out.pop('rules',None)
        out.pop('background_limit',None)
    if action == 'diagnose':
        if 'job' in out:
            out['job'] = task(out['job'])
        for key in ('board','evidence','events','pause'):
            out.pop(key,None)
        if 'matches' in out:
            out['matches'] = [{k:v for k,v in entry.items() if k != 'evidence'} for entry in out['matches']]
            for match in out['matches']:
                if match['kind'] == 'cpu_guard_refusal':
                    match['reason'] = '命令被处理器使用规则拦下。'
    return out


def compact(result, action):
    """默认答案最多十行；原始现场只由 --detail 返回。"""
    lines = []
    if action == 'check':
        lines.append(result.get('reason', result.get('summary', '无法判定。')))
        q = result.get('queue', {})
        if q:
            lines.append(f"队列分类为 {q.get('kind')}；现场排队 {q.get('waiting_ahead_observed')} 件，剪映暂停 {q.get('paused')}。")
        for e in result.get('evidence', [])[:2]:
            lines.append(f"源码依据在 {e['file']}:{e['line']} 至 {e['end_line']} 行。")
        fixes = result.get('next', [])
        lines.extend(fixes if isinstance(fixes, list) else [fixes])
        if result.get('limits'):
            lines.append('这是磁盘源码判断；不能保证运行时资源、加载版本和脚本内部命令。')
    elif action == 'state':
        lines.append(result.get('summary', '无法读取现场。'))
        q = result.get('queue', {})
        lines.append(f"身份匹配的排队任务 {q.get('waiting', 0)} 件；剪映暂停为 {q.get('pause', {}).get('active', '未知')}。")
        if q.get('board'):
            lines.append('看板原文：' + q['board'].splitlines()[0])
        candidates = q.get('jobs', []) + q.get('untracked_candidates', [])
        for p in candidates[:2]:
            lines.append(f"PID {p['pid']}，程序 {p.get('name') or '未知'}，挂起 {p.get('suspended')}，等待 {p.get('wait_seconds',0)} 秒。")
        if q.get('stale_records'):
            lines.append(f"另有 {len(q['stale_records'])} 条账本身份不符，未计入排队；现场可能正在变化。")
        h = result.get('hardware', {})
        if 'h264_nvenc' in h or 'h264_videotoolbox' in h:
            lines.append('单帧硬件实测：' + '；'.join(k + ' ' + v['status'] for k, v in h.items()) + '。')
        else:
            lines.append(h.get('reason', h.get('next', '未探测硬件。')))
        if result.get('unknown'):
            lines.append('读取限制：' + '；'.join(result['unknown'][:2]))
        lines.append('预计等待时间未知；没有当前执行器时限配置，推断不出本次的时限上限。')
    else:
        if result.get('reason'):
            lines.append(result['reason'])
        for m in result.get('matches', [])[:3]:
            lines += [m['reason'], m['next']]
            e = m.get('evidence')
            if isinstance(e, dict) and e.get('file'):
                lines.append(f"依据在 {e['file']}:{e['line']}。")
            elif isinstance(e, list) and e:
                lines.append('事故事例依据在 ' + str(e[0]))
            elif isinstance(e, dict) and e.get('source'):
                lines.append('历史依据在 ' + e['source'])
        if result.get('job'):
            j = result['job']
            lines.append(f"PID {j['pid']}，账本状态 {j['state']}，挂起 {j.get('suspended')}。")
        lines.extend(result.get('events', [])[:2])
        if isinstance(result.get('evidence'), str):
            lines.append('依据在 ' + result['evidence'])
        lines.append(result.get('next', '请保留原始输出和进程启动时间。'))
    return {'status': result['status'], **({'can_run': result['can_run']} if 'can_run' in result else {}),
            'answer': lines[:10]}


def run(args, ctx):
    if args and args[0] in ('help', '--help', '-h'):
        return '写法：why check --command 命令 | why state [--probe] | why diagnose --text 报错文字（或 --pid 进程号、--log 日志文件）。加 --detail 看完整证据。'
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--config')
    parser.add_argument('--detail', action='store_true')
    sub = parser.add_subparsers(dest='action', required=True)
    c = sub.add_parser('check', add_help=False)
    c.add_argument('--command')
    c.add_argument('--argv-json')
    s = sub.add_parser('state', add_help=False)
    s.add_argument('--probe', action='store_true')
    d = sub.add_parser('diagnose', add_help=False)
    for command_parser in (c, s, d):
        command_parser.add_argument('--detail', action='store_true', default=argparse.SUPPRESS)
    g = d.add_mutually_exclusive_group(required=True)
    g.add_argument('--pid', type=int)
    g.add_argument('--text')
    g.add_argument('--log')
    try:
        a = parser.parse_args(args)
        work = Path(ctx.get('work', '.')).resolve()
        config = a.config or os.environ.get('CREATOR_WHY_CONFIG')
        path = Path(config) if config else Path(__file__).with_name('machine.local.json')
        if not path.is_absolute():
            path = work / path
        cfg = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
        if not isinstance(cfg, dict):
            raise ValueError('配置文件要写成一个 JSON 对象（花括号包起来的键和值）。')
        if cfg.get('adapter', 'local_guard') != 'local_guard':
            raise ValueError('不支持该适配器，请安装与本机关卡对应的适配器。')
        adapter = LocalGuard(cfg)
        if a.action == 'check':
            argv = json.loads(a.argv_json) if a.argv_json else tokens(a.command or '')
            if not isinstance(argv, list) or not all(isinstance(x, str) for x in argv):
                raise ValueError('argv 必须是字符串数组。')
            result = adapter.check(argv)
        elif a.action == 'state':
            result = adapter.state(a.probe)
        else:
            log = Path(a.log) if a.log else None
            if log and not log.is_absolute():
                log = work / log
            result = adapter.diagnose(tail(log) if log else a.text, a.pid)
        result = public(result, a.action)
        return json.dumps(result if a.detail else compact(result, a.action), ensure_ascii=False)
    except SystemExit:
        return json.dumps({'status': 'error', 'reason': '参数不完整或不认识。', 'next': '写法：why check --command 命令 | why state [--probe] | why diagnose --pid 进程号（或 --text 报错文字、--log 日志文件）。'}, ensure_ascii=False), 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:   # 配置里该是对象的地方是列表、JSON 套得太深：说一句，不抛调用栈
        return json.dumps({'status': 'error', 'reason': str(e) if isinstance(e, ValueError) else type(e).__name__, 'next': '检查配置、输入 JSON 和文件是否可读。'}, ensure_ascii=False), 2
