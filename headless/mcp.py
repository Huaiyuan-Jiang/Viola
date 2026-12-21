"""The software as an MCP server for other AI programs (Claude Code, Codex, Gemini CLI, OpenCode, Cursor, Trae, CodeBuddy):
`python -m headless mcp --from <id>`, started through the fixed entry (headless/link.py).

It is a thin front: every project goes through the background service (headless/agent_host.py), which keeps the work going when the
host program closes; a project the window has open is left to the window, said at once (LOCK_HELD_SAID). Calls return quickly (hosts cut a tool call at about a minute):
`xiaowei_ask` hands the words over, `xiaowei_progress` waits a little and says where things are.

Under one of the software's own members (link.under_member) it offers no tool at all, so a member never calls the software back.
Spending stays the user's: a question that carries a quote for paid generation is not answered through here.

    python -m headless mcp --from codex            stdio, newline-delimited JSON-RPC 2.0
    python -m headless mcp --from codex --probe    one JSON line: can the software be found (no model, nothing started)"""
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import link
from .common import LOCK_HELD

PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')
WAIT_MAX = 45   # seconds a call may wait for work: hosts end a tool call at about 60
INSTRUCTIONS = (
    '小薇（Xiaowei）是这台电脑上的视频剪辑软件，里面有一组 AI 剪辑成员，用户可能也在小薇的窗口里同时看着同一个项目。'
    '用户想剪视频、加字幕、配乐、做片头片尾、导出成片时，用这些工具交给小薇做，不要自己用 ffmpeg 或脚本去剪：'
    '这样项目会留在小薇里，用户之后能在小薇窗口里接着手动改。\n'
    '一般顺序：xiaowei_projects 找已有项目（用户提到之前在小薇里剪到一半的项目，就在这里找，别新建）→ 没有就 xiaowei_open_project 新建 → '
    'xiaowei_add_files 把素材放进项目 → xiaowei_ask 把用户的原话交给小薇 → 反复 xiaowei_progress 看进度；'
    '小薇的成员有问题时（questions 不为空）把问题原样转给用户，用 xiaowei_answer 交回用户的回答，不要替用户选 → '
    '做完后成片在 exports 里；要另外出一版用 xiaowei_export。xiaowei_history 看这个项目做过什么。\n'
    '项目在小薇窗口里开着时，改它的调用会马上回一句说明，照着告诉用户，不要反复重试。\n'
    'Xiaowei is the video-editing app on this computer. For any video editing (cut, subtitles, music, export), use these tools instead '
    'of ffmpeg: find or create a project, add the footage, pass the user\'s words with xiaowei_ask, poll xiaowei_progress, relay the '
    'members\' questions to the user and answer with xiaowei_answer.')


def _schema(props=None, required=()):
    return dict(type='object', properties=props or {}, required=list(required), additionalProperties=False)


FOLDER = dict(type='string', description='项目文件夹的完整路径（xiaowei_projects 或 xiaowei_open_project 给的）')
TOOLS = [
    dict(name='xiaowei_try', title='试一下小薇在不在',
         description='不花钱、不起 AI：看小薇在不在、是哪一版。装好以后先调一次。', inputSchema=_schema()),
    dict(name='xiaowei_projects', title='小薇里的项目',
         description='列出小薇里的项目（窗口里打开过的，以及别的 AI 建的），最近的在前。用户提到之前在小薇里做的项目时，先在这里找。',
         inputSchema=_schema(dict(query=dict(type='string', description='按名字或路径里的字筛，可不写')))),
    dict(name='xiaowei_open_project', title='新建或打开小薇项目',
         description='新建一个小薇项目，或把一个已有的文件夹当项目打开。不写 folder 就在小薇的项目文件夹里新建一个，名字用 name。',
         inputSchema=_schema(dict(folder=dict(type='string', description='已有项目或要变成项目的文件夹，可不写'),
                                  name=dict(type='string', description='新项目的名字，可不写')))),
    dict(name='xiaowei_add_files', title='把素材放进项目',
         description='把用户给的视频、音频、图片、字幕文件复制进项目的「素材」文件夹（原文件不动）。交活前先放素材。',
         inputSchema=_schema(dict(folder=FOLDER, files=dict(type='array', items=dict(type='string'), description='要放进去的文件的完整路径')),
                             ('folder', 'files'))),
    dict(name='xiaowei_ask', title='把要做的事交给小薇',
         description='把用户要做的事（尽量用用户的原话）交给小薇。交出去就回，不等做完；之后用 xiaowei_progress 看进度。',
         inputSchema=_schema(dict(folder=FOLDER, text=dict(type='string', description='要小薇做的事')), ('folder', 'text'))),
    dict(name='xiaowei_progress', title='看进度',
         description='看项目现在到哪一步：每位成员在做什么、做完没有、有没有问题在等用户回答、已经导出的成片。wait_seconds 写了就最多等这么久，有变化就早回。',
         inputSchema=_schema(dict(folder=FOLDER, wait_seconds=dict(type='integer', minimum=0, maximum=WAIT_MAX,
                                                                   description=f'最多等几秒（0 到 {WAIT_MAX}），默认 20')), ('folder',))),
    dict(name='xiaowei_answer', title='回答小薇成员的问题',
         description='把用户对某个问题的回答交回去（问题编号见 xiaowei_progress 的 questions）。只交用户自己的回答，不要替用户拿主意。花钱的报价要用户本人在小薇里点头，这里不收。',
         inputSchema=_schema(dict(folder=FOLDER, question=dict(type='integer', description='问题编号'), text=dict(type='string', description='用户的回答')),
                             ('folder', 'question', 'text'))),
    dict(name='xiaowei_export', title='导出成片',
         description='把项目里的一集时间线导出成片（不起 AI）。不写 episode 就导最近改过的那一集。一次最多等半分钟；没出完会回 running 和 job，'
                     '过一会儿带同一个 job 再调一次接着等，不要重新导出。',
         inputSchema=_schema(dict(folder=FOLDER, episode=dict(type='string', description='时间线的名字（时间线 文件夹里的文件名，不带 .json），可不写'),
                                  name=dict(type='string', description='成片的名字，可不写'),
                                  job=dict(type='string', description='上次没出完时回的 job：接着等那一件，不另出')), ('folder',))),
    dict(name='xiaowei_history', title='做过什么',
         description='看这个项目做过什么：用户交代的事、小薇成员的回话和每件活的结果，最近的在后。',
         inputSchema=_schema(dict(folder=FOLDER, limit=dict(type='integer', minimum=1, maximum=200, description='最多几条，默认 40')), ('folder',))),
    dict(name='xiaowei_stop', title='叫停',
         description='让小薇停下这个项目里正在做的活（做好的留着）。', inputSchema=_schema(dict(folder=FOLDER), ('folder',))),
]
LOCK_HELD_SAID = ('这个项目现在在小薇的窗口里开着，这里改不了它。请用户在小薇窗口里接着说；'
                  '或者在窗口里关掉这个项目（换到别的项目或关掉窗口）后，再叫我接着做。')
CONTAINED = ('小薇在这里不能用：这个程序在受限的沙盒（AppContainer）里起了小薇的入口，小薇读不到用户的项目。'
             '请用户在不加沙盒的设置里接小薇。')
MONEY = '这一步要花钱（生成的报价）。请用户本人在小薇的窗口或手机上点头，这里不替用户答应。'


class ToolError(Exception):
    pass


GONE = (ConnectionRefusedError, FileNotFoundError)   # nobody listens (the service ended): safe to start it and send again


class Agent:
    """What the tools do. `source`: who calls (an id of link.FROM)."""

    def __init__(self, source):
        self.source = source
        self._service = None
        self._read = {}   # project -> (timeline cursor, the newest reply to the user so far): progress reads only what is new

    # ---- the background service ------------------------------------------------------------------------------------------
    def call(self, method, path, params=None, timeout=60.0):
        """One request to the service. Sent again only when nobody listened (the service had ended): a request that may have arrived
        (cut off, timed out) is not, so the same words are never handed over twice."""
        from . import agent_host
        from .common import resolve_real_mode
        mode = 'real' if resolve_real_mode(None, os.environ, default_real=True) else 'fake'
        for attempt in (0, 1):
            try:
                got = self._service = self._service or agent_host.connect()
            except ValueError as error:
                raise ToolError(str(error)) from None
            url = got['base_url'] + path
            data = None
            if method == 'GET':
                url += '?' + urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
            else:
                data = json.dumps(params or {}, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(url, data=data, method=method, headers={'Authorization': 'Bearer ' + got['token'],
                                                                                 'Content-Type': 'application/json', 'X-Creator-Expected-Mode': mode})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), agent_host.NoRedirect)
            try:
                with opener.open(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode('utf-8') or '{}')
            except urllib.error.HTTPError as error:
                try:
                    body = json.loads(error.read().decode('utf-8') or '{}')
                except (OSError, ValueError):
                    body = {}
                why = body.get('error') if isinstance(body.get('error'), str) else '小薇没做成这件事。'
                raise ToolError(LOCK_HELD_SAID if why == LOCK_HELD else why) from None
            except (urllib.error.URLError, ConnectionError, OSError) as error:
                reason = error.reason if isinstance(error, urllib.error.URLError) else error
                self._service = None
                if not isinstance(reason, GONE) and method != 'GET':
                    raise ToolError('小薇这一步还在处理，没在时限里回话。不要再发一遍，过一会儿用 xiaowei_progress 看。') from None
                if attempt:
                    raise ToolError('连不上小薇的后台，等一会儿再试。') from None
        raise ToolError('连不上小薇的后台。')

    def held(self, root):
        """Whether the window has this project open (then nothing here writes into it)."""
        return bool(self.call('GET', '/v1/agent/held', dict(folder=str(root))).get('held'))

    # ---- tools -----------------------------------------------------------------------------------------------------------
    def xiaowei_try(self):
        return dict(ok=True, version=link.version(), source=self.source, said='小薇在，可以用。')

    def xiaowei_projects(self, query=None):
        from . import agent_host
        out, seen = [], set()
        try:
            recents = json.loads((agent_host.window_dir() / 'recent.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            recents = []
        marks = link.registered()   # newest first: projects other AI programs made or carried on
        by_key = {_key(x['folder']): x for x in marks}
        window = {}
        for item in recents if isinstance(recents, list) else []:
            if isinstance(item, dict) and isinstance(item.get('folder'), str):
                window.setdefault(_key(item['folder']), item)
        for mark in marks:   # the ones the window has not listed yet come first: just made elsewhere, the likeliest to be asked for
            if _key(mark['folder']) not in window and _key(mark['folder']) not in seen:
                seen.add(_key(mark['folder']))
                out.append(dict(folder=mark['folder'], name=mark.get('name') or Path(mark['folder']).name, state='', from_=_from(mark)))
        for key, item in window.items():
            if key not in seen:
                seen.add(key)
                mark = by_key.get(key) or {}
                state = item.get('state') if isinstance(item.get('state'), dict) else {}
                latest = item.get('latest') if isinstance(item.get('latest'), dict) else {}
                out.append(dict(folder=item['folder'], name=item.get('name') or Path(item['folder']).name,
                                state=state.get('text') or latest.get('status') or '', from_=_from(mark) or '小薇窗口'))
        out = [dict(x, **{'from': x.pop('from_')}) for x in out if os.path.isdir(x['folder'])]
        if isinstance(query, str) and query.strip():
            q = query.strip().lower()
            out = [x for x in out if q in x['name'].lower() or q in x['folder'].lower()]
        return dict(projects=out[:30], said=f'找到 {len(out)} 个项目。' if out else '小薇里还没有项目，用 xiaowei_open_project 新建一个。')

    def xiaowei_open_project(self, folder=None, name=None):
        created = False
        if isinstance(folder, str) and folder.strip():
            target = Path(folder.strip()).expanduser()
            if not target.is_absolute():
                raise ToolError('folder 要写完整路径。')
            if _too_broad(target):
                raise ToolError('这个文件夹太大了（盘的根、用户文件夹、桌面、文档这类），不能整个当项目。在里面新建一个文件夹给这个项目用。')
            if not target.exists():
                target.mkdir(parents=True)
                created = True
        else:
            root = projects_root()
            base = _plain_name(name) or '新项目'
            target, n = root / base, 2
            while target.exists():
                target, n = root / f'{base} {n}', n + 1
            target.mkdir(parents=True)
            created = True
        if not (target / '.creator' / 'project.json').is_file():
            self.call('POST', '/v1/projects/init', dict(folder=str(target), name=_plain_name(name) or target.name))
            created = True
        noted = link.register(target, self.source, name=_plain_name(name) or None, made=True) if created else dict(name=_registered_name(target))
        return dict(folder=str(target.resolve()), name=noted['name'], created=created,
                    said=('新建好了' if created else '打开了') + f'：{target}。素材用 xiaowei_add_files 放进去，再用 xiaowei_ask 交活。')

    def xiaowei_add_files(self, folder, files):
        root = _project(folder)
        if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
            raise ToolError('files 要写成文件路径的列表。')
        if self.held(root):
            raise ToolError(LOCK_HELD_SAID)
        into = root / '素材'
        into.mkdir(exist_ok=True)
        if into.is_symlink() or not into.resolve().is_relative_to(root):
            raise ToolError('项目的素材文件夹指到了项目外面，没有放。')
        _clear_parts(into)
        done, missing = [], []
        for i, f in enumerate(files, 1):
            if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*://', f.strip()) or f.strip().lower().startswith('www.'):
                missing.append(f'第 {i} 个不是这台电脑上的文件（链接要先下载到本机）')
                continue
            src = Path(f).expanduser()
            if not src.is_file():
                missing.append(f'第 {i} 个（{src.name or f}）没找到')
                continue
            done.append(str(_put(src, into).relative_to(root)).replace('\\', '/'))
        said = f'放进去了 {len(done)} 个文件。' + (f'没放进去的：{"；".join(missing)}。' if missing else '')
        return dict(added=done, missing=missing, said=said)

    def xiaowei_ask(self, folder, text):
        root = _project(folder)
        if not isinstance(text, str) or not text.strip():
            raise ToolError('text 要写要做的事。')
        got = self.call('POST', '/v1/projects/ask', dict(folder=str(root), text=text.strip(), to='viola'))
        if got.get('submitted') is False:
            raise ToolError(got.get('why') or '没交出去。')
        link.register(root, self.source)
        from . import agent_host
        tied = bool(self._service) and agent_host.attached(self._service)
        return dict(submitted=True, said='交给小薇了，在小薇的后台做。用 xiaowei_progress 看进度；成员有问题会出现在 questions 里。' + (
            '这台电脑上小薇的后台跟着你这个程序起的，关掉这个程序会停下没做完的活。' if tied else ''))

    def xiaowei_progress(self, folder, wait_seconds=20):
        root = _project(folder)
        wait = max(0, min(WAIT_MAX, int(wait_seconds))) if isinstance(wait_seconds, (int, float)) and not isinstance(wait_seconds, bool) else 20
        end = time.monotonic() + wait
        try:   # the newest job before the last words handed over here: a finished job up to it is not their result
            after = self.call('GET', '/v1/agent/asked', dict(folder=str(root))).get('after_job')
        except ToolError:
            after = None
        first = None
        while True:
            state = (self.call('GET', '/v1/projects/state', dict(folder=str(root))) or {}).get('state') or {}
            mark = json.dumps([state.get('project'), [(s.get('code'), s.get('doing')) for s in state.get('seats') or []], state.get('for_owner')],
                              sort_keys=True, ensure_ascii=False, default=str)
            first = first or mark
            code = (state.get('project') or {}).get('code')
            moving = code == 'working' or _not_started(state, after)
            if not moving or state.get('for_owner') or mark != first or time.monotonic() >= end:
                break
            time.sleep(2)
        return self._progress(root, state, after)

    def _progress(self, root, state, after=None):
        names = state.get('names') or {}
        project = state.get('project') or {}
        last = project.get('last') or {}
        if _not_started(state, after):
            return dict(now=project.get('text'), working=False, done=False, waiting_to_start=True, last_job=None,
                        members=[dict(name=s.get('name'), now=s.get('line')) for s in state.get('seats') or []], questions=[],
                        latest_reply=None, exports=exports(root), said='交上去了，还没开始做。过一会儿再看。')
        questions = [dict(id=q.get('id'), asked_by=names.get(q.get('sender'), q.get('sender')), text=q.get('text'),
                          money=bool(link_quote(q.get('text'))), **({'choices': q['choices']} if q.get('choices') else {}))
                     for q in state.get('for_owner') or []]
        seats = [dict(name=s.get('name'), now=s.get('line')) for s in state.get('seats') or []]
        reply = None
        try:
            got = self._newest_reply(root)
            reply = got and dict(by=names.get(got.get('seat'), got.get('seat')), text=got.get('text'), files=got.get('files') or [])
        except ToolError:
            pass
        working = project.get('code') == 'working'
        said = ('还在做。' if working else '有问题等用户回答。' if questions else
                '做完了。' if last.get('code') == 'done' else f'停着（上一件：{last.get("text")}）。' if last else '停着，还没交过活。')
        return dict(now=project.get('text'), working=working, done=not working and not questions and last.get('code') == 'done',
                    last_job=dict(result=last.get('text'), why=last.get('why')) if last else None, members=seats, questions=questions,
                    latest_reply=reply, exports=exports(root), said=said)

    def _newest_reply(self, root):
        """The newest words a member said to the user: the timeline from where the last read here ended (all of it the first time)."""
        key = _key(str(root))
        cursor, reply = self._read.get(key, (None, None))
        got = self.call('GET', '/v1/projects/timeline', dict(folder=str(root), after=cursor)) or {}
        for e in reversed(got.get('events') or []):
            if e.get('layer') == 'chat' and e.get('to') == 'owner' and e.get('seat') != 'owner':
                reply = e
                break
        if isinstance(got.get('cursor'), str):
            self._read[key] = (got['cursor'], reply)
        return reply

    def xiaowei_answer(self, folder, question, text):
        root = _project(folder)
        if type(question) is not int or question < 1 or not isinstance(text, str) or not text.strip():
            raise ToolError('要写问题编号和用户的回答。')
        state = (self.call('GET', '/v1/projects/state', dict(folder=str(root))) or {}).get('state') or {}
        asked = next((q for q in state.get('for_owner') or [] if q.get('id') == question), None)
        if asked is None:   # the window's questions are not listed here: said so, not "no such question"
            raise ToolError(LOCK_HELD_SAID if self.held(root) else '没有这个问题在等回答（可能已经答过了）。先用 xiaowei_progress 看现在的问题。')
        if link_quote(asked.get('text')):
            raise ToolError(MONEY)
        got = self.call('POST', '/v1/projects/answer', dict(folder=str(root), question=question, text=text.strip(), to=asked.get('sender')))
        if got.get('submitted') is False:
            raise ToolError(got.get('why') or '没交出去。')
        return dict(answered=question, said='交回去了，成员会接着做。用 xiaowei_progress 看进度。')

    def xiaowei_export(self, folder, episode=None, name=None, job=None):
        root = _project(folder)
        if isinstance(job, str) and job.strip():
            if not re.fullmatch(r'[0-9A-Za-z_-]{1,64}', job.strip()):
                raise ToolError('job 不对：用上次 xiaowei_export 回的那个。')
            return self._export_reply(root, None, self.call('POST', '/v1/plugins/run', dict(plugin='cut', folder=str(root), args=['wait', job.strip()], timeout=WAIT_MAX),
                                                            timeout=WAIT_MAX + 30))
        lines = sorted((p for p in (root / '时间线').glob('*.json') if p.is_file()), key=lambda p: -p.stat().st_mtime) if (root / '时间线').is_dir() else []
        if isinstance(episode, str) and episode.strip():
            pick = episode.strip().removesuffix('.json').replace('时间线/', '')
            if not any(p.stem == pick for p in lines):
                raise ToolError(f'项目里没有叫「{pick}」的时间线。有的是：{"、".join(p.stem for p in lines) or "（还没有）"}。')
        elif lines:
            pick = lines[0].stem
        else:
            raise ToolError('项目里还没有剪好的时间线：先用 xiaowei_ask 让小薇剪。')
        args = ['export', pick] + (['--name', _plain_name(name)] if _plain_name(name) else [])
        return self._export_reply(root, pick, self.call('POST', '/v1/plugins/run', dict(plugin='cut', folder=str(root), args=args, timeout=WAIT_MAX),
                                                        timeout=WAIT_MAX + 30))

    @staticmethod
    def _export_reply(root, pick, got):
        """The cut plugin's answer, told for an outside AI: its member-only lines (the kit command to wait with) become `running` and `job`,
        waited on with xiaowei_export job=…."""
        result = got.get('result') if isinstance(got.get('result'), dict) else got
        ok = got.get('ok') is not False and result.get('ok') is not False
        said = str(result.get('said') or result.get('message') or result.get('error') or result.get('text') or ('导出好了。' if ok else '没导出成。'))
        running = re.search(r"later '@cut' wait ([0-9A-Za-z_-]+)", said) or (re.search(r'还在出片（编号 ([0-9A-Za-z_-]+)', said) if '没出完' in said else None)
        said = '\n'.join(x for x in said.splitlines() if '.creator/kit' not in x and not x.startswith('只运行下面这条命令'))
        said = said.replace('先用 cut wait 核对', '先用 xiaowei_export 带 job 核对').replace('请用 cut wait 核对原编号', '请用 xiaowei_export 带 job 核对')
        rest = {k: v for k, v in result.items() if k not in ('said', 'message', 'text')} if isinstance(result, dict) else result   # said once, as told below
        out = dict(ok=ok, episode=pick, result=_short(rest), exports=exports(root), said=said[:500])
        if running:
            out.update(running=True, job=running.group(1), said=said[:400] + f'\n还在出片。过一会儿用 xiaowei_export 带 job="{running.group(1)}" 接着等，不要重新导出。')
        return out

    def xiaowei_history(self, folder, limit=40):
        root = _project(folder)
        limit = max(1, min(200, int(limit))) if isinstance(limit, int) and not isinstance(limit, bool) else 40
        got = self.call('GET', '/v1/projects/timeline', dict(folder=str(root))) or {}
        state = (self.call('GET', '/v1/projects/state', dict(folder=str(root))) or {}).get('state') or {}
        names = dict(state.get('names') or {}, owner='用户')
        rows = []
        for e in got.get('events') or []:
            if e.get('layer') == 'chat' or e.get('kind') in ('end', 'wrote'):
                rows.append(dict(t=time.strftime('%m-%d %H:%M', time.localtime(e.get('t') or 0)), who=names.get(e.get('seat'), e.get('seat')),
                                 kind=e.get('kind'), text=str(e.get('text') or '')[:600]))
        marks = {_key(x['folder']): x for x in link.registered()}
        came = marks.get(_key(str(root)))
        return dict(rows=rows[-limit:], total=len(rows), started_from=came.get('label') if came and came.get('made') is True else None,
                    said=f'共 {len(rows)} 条，给了最近 {min(limit, len(rows))} 条。')

    def xiaowei_stop(self, folder):
        root = _project(folder)
        self.call('POST', '/v1/projects/cancel', dict(folder=str(root)))
        return dict(stopped=True, said='叫停了，做好的留着。要接着做就再用 xiaowei_ask 说一句。')


def link_quote(text):
    from .common import quote_tag_ids
    return quote_tag_ids(text) if isinstance(text, str) else []


def exports(root):
    folder = root / '导出'
    try:
        items = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith('.')]
    except OSError:
        return []
    items.sort(key=lambda p: -p.stat().st_mtime)
    return [dict(file=str(p), size_mb=round(p.stat().st_size / 2**20, 1), at=time.strftime('%m-%d %H:%M', time.localtime(p.stat().st_mtime)))
            for p in items[:10]]


def projects_root():
    """Where the window puts new projects (shell/projects.cjs): its setting, else 文档/小薇项目 (the older 创作者项目 while only that is)."""
    from . import agent_host
    try:
        given = json.loads((agent_host.window_dir() / 'shell-settings.json').read_text(encoding='utf-8')).get('projectsDir')
        if isinstance(given, str) and os.path.isabs(given):
            return Path(given)
    except (OSError, ValueError, AttributeError):
        pass
    if os.environ.get('CREATOR_PROJECTS_DIR'):
        return Path(os.environ['CREATOR_PROJECTS_DIR'])
    docs = Path.home() / 'Documents'
    parent = docs if docs.is_dir() else Path.home()
    fresh, old = parent / '小薇项目', parent / '创作者项目'
    return old if old.is_dir() and not fresh.exists() else fresh


def _plain_name(name):
    if not isinstance(name, str):
        return ''
    s = ''.join(c for c in name.strip() if c not in '\\/:*?"<>|' and ord(c) >= 32).strip(' .')[:60]
    return s


def _key(folder):
    try:
        return os.path.normcase(str(Path(folder).resolve()))
    except (OSError, ValueError):
        return os.path.normcase(str(folder))


def _project(folder):
    if not isinstance(folder, str) or not folder.strip():
        raise ToolError('要写项目文件夹（folder）。')
    root = Path(folder.strip()).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise ToolError('找不到这个项目文件夹，先用 xiaowei_projects 找或 xiaowei_open_project 新建。')
    if not (root / '.creator' / 'project.json').is_file():
        raise ToolError('这个文件夹还不是小薇项目，先用 xiaowei_open_project 打开它。')
    return root.resolve()


def _not_started(state, after):
    """Words were handed over here after job `after`, and no job after it has started or finished yet."""
    project = state.get('project') or {}
    last = project.get('last') or {}
    return type(after) is int and project.get('code') != 'working' and not state.get('for_owner') and (last.get('job') or 0) <= after


def _same(a, b, chunk=1 << 20):
    """The whole of two files of the same size compared (two takes can share their first megabytes)."""
    if a.stat().st_size != b.stat().st_size:
        return False
    with open(a, 'rb') as x, open(b, 'rb') as y:
        while True:
            one, two = x.read(chunk), y.read(chunk)
            if one != two:
                return False
            if not one:
                return True


PART = '.xiaowei-'   # a copy not finished yet: 素材/.xiaowei-<pid>-<random>-<name>.part, renamed to its own name only once whole


def _clear_parts(into):
    """Left by a copy whose process was killed (the host closed): never under a real name, removed here."""
    from .common import process_started
    for p in into.glob(PART + '*.part'):
        pid = p.name[len(PART):].split('-', 1)[0]
        if not pid.isdigit() or process_started(int(pid)) is None:
            try:
                p.unlink()
            except OSError:
                pass


def _put(src, into):
    """src copied into `into` under its own name, or `name (2).ext` … when a different file has it. The copy goes to a temporary name
    first and gets its real one only when whole, and never takes the place of a file that is already there."""
    n = 2
    dest = into / src.name
    while True:
        if dest.exists():
            if _same(dest, src):
                return dest
            dest, n = into / f'{src.stem} ({n}){src.suffix}', n + 1
            continue
        part = into / f'{PART}{os.getpid()}-{os.urandom(4).hex()}-{dest.name}.part'   # one per copy: calls run side by side
        try:
            shutil.copy2(src, part)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        try:
            os.link(part, dest)   # fails when the name was taken meanwhile: never replaces it
        except FileExistsError:
            part.unlink()
            continue
        except OSError:
            try:
                os.rename(part, dest)   # no hard links there: rename, which does not replace on Windows either
            except FileExistsError:
                part.unlink()
                continue
            return dest
        part.unlink()
        return dest


def _too_broad(target):
    """A drive root, the user's own folder or one of its top folders: never a project as a whole."""
    try:
        t = os.path.normcase(str(target.resolve()))
    except (OSError, ValueError):
        return True
    home = Path.home()
    broad = {os.path.normcase(str(home.resolve()))} | {os.path.normcase(str((home / x).resolve())) for x in (
        'Desktop', 'Documents', 'Downloads', 'Pictures', 'Videos', 'Music', 'OneDrive')}
    return target.resolve().parent == target.resolve() or t in broad


def _from(mark):
    """Who the project came from, for the projects list: made elsewhere, or made in the window and carried on by another program."""
    if not mark.get('label'):
        return None
    return mark['label'] if mark.get('made') is True else f"小薇窗口（{mark['label']} 接着做过）"


def _registered_name(target):
    key = _key(target)
    got = next((x for x in link.registered() if _key(x['folder']) == key), None)
    return got.get('name') if got else target.name


def _short(value):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return value if len(text) <= 4000 else dict(text=text[:4000])


# ---- the protocol --------------------------------------------------------------------------------------------------------

class Server:
    def __init__(self, source, out):
        self.source, self.out = source, out
        self.member = link.member_reason()
        self.agent = Agent(source)
        self._write = threading.Lock()
        self.working = []   # tool calls still running: answered before the process ends, even when the host closed its side first

    def send(self, msg):
        data = (json.dumps(msg, ensure_ascii=False) + '\n').encode('utf-8')
        with self._write:
            self.out.write(data)
            self.out.flush()

    def handle(self, msg):
        if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0' or not isinstance(msg.get('method'), str):
            if isinstance(msg, dict) and 'id' in msg and 'method' not in msg:
                return None   # a reply to something we never ask
            return dict(jsonrpc='2.0', id=msg.get('id') if isinstance(msg, dict) else None, error=dict(code=-32600, message='Invalid Request'))
        method, mid, params = msg['method'], msg.get('id'), msg.get('params') if isinstance(msg.get('params'), dict) else {}
        if 'id' not in msg:
            if method == 'notifications/initialized':
                pass
            return None
        if method == 'initialize':
            asked = params.get('protocolVersion')
            client = (params.get('clientInfo') or {}).get('name') if isinstance(params.get('clientInfo'), dict) else None
            if self.source == 'other' or self.source not in link.FROM:
                self.source = self.agent.source = link.source_of(None, client)
            return self.ok(mid, dict(protocolVersion=asked if asked in PROTOCOLS else PROTOCOLS[0], capabilities=dict(tools=dict(listChanged=False)),
                                     serverInfo=dict(name=link.NAME, title='小薇', version=link.version() or '0'),
                                     instructions=CONTAINED if self.member == 'container' else '' if self.member else INSTRUCTIONS))
        if method == 'ping':
            return self.ok(mid, {})
        if method == 'tools/list':
            return self.ok(mid, dict(tools=[] if self.member else TOOLS))
        if method in ('resources/list', 'prompts/list', 'resources/templates/list'):
            return self.ok(mid, {method.split('/')[0] if method != 'resources/templates/list' else 'resourceTemplates': []})
        if method == 'tools/call':
            worker = threading.Thread(target=self.call_tool, args=(mid, params), daemon=True)
            self.working = [t for t in self.working if t.is_alive()] + [worker]
            worker.start()
            return None
        return dict(jsonrpc='2.0', id=mid, error=dict(code=-32601, message=f'Method not found: {method}'))

    @staticmethod
    def ok(mid, result):
        return dict(jsonrpc='2.0', id=mid, result=result)

    def call_tool(self, mid, params):
        name, args = params.get('name'), params.get('arguments') if isinstance(params.get('arguments'), dict) else {}
        try:
            if self.member:
                raise ToolError('小薇自己的成员不能再调小薇。')
            known = {t['name']: t for t in TOOLS}
            if name not in known:
                raise ToolError(f'没有这个工具：{name}。')
            allowed = set(known[name]['inputSchema']['properties'])
            extra = set(args) - allowed
            if extra:
                raise ToolError(f'不认识的参数：{"、".join(sorted(extra))}。')
            result = getattr(self.agent, name)(**args)
            self.send(self.ok(mid, dict(content=[dict(type='text', text=json.dumps(result, ensure_ascii=False))], structuredContent=result, isError=False)))
        except ToolError as error:
            self.send(self.ok(mid, dict(content=[dict(type='text', text=str(error))], isError=True)))
        except ValueError as error:   # plain words from the software's own checks
            self.send(self.ok(mid, dict(content=[dict(type='text', text=str(error)[:500])], isError=True)))
        except Exception:   # noqa: BLE001  never the program's own text or a path to the host
            self.send(self.ok(mid, dict(content=[dict(type='text', text='小薇这一下出错了，换个说法或等一会儿再试。')], isError=True)))

    def serve(self, stdin):
        for raw in stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode('utf-8') if isinstance(line, bytes) else line)
            except ValueError:
                self.send(dict(jsonrpc='2.0', id=None, error=dict(code=-32700, message='Parse error')))
                continue
            for one in msg if isinstance(msg, list) else [msg]:
                reply = self.handle(one)
                if reply is not None:
                    self.send(reply)
        for worker in self.working:
            worker.join(WAIT_MAX + 90)


def probe(source):
    ok = (link.ROOT / 'headless' / '__init__.py').is_file()
    return dict(ok=ok, version=link.version(), source=source, member=link.under_member(), **({} if ok else dict(why='小薇的程序文件不全。')))


def main(argv):
    source, want_probe, i = 'other', False, 0
    while i < len(argv):
        if argv[i] == '--from' and i + 1 < len(argv):
            source, i = argv[i + 1], i + 2
        elif argv[i] == '--probe':
            want_probe, i = True, i + 1
        else:
            i += 1
    source = source if source in link.FROM else 'other'
    out = sys.stdout.buffer
    sys.stdout = sys.stderr   # nothing but protocol bytes on stdout, whatever an import prints
    if want_probe:
        got = probe(source)
        out.write((json.dumps(got, ensure_ascii=False) + '\n').encode('utf-8'))
        out.flush()
        return 0 if got['ok'] else 1
    Server(source, out).serve(sys.stdin.buffer)
    return 0


def command(argv):
    """python -m headless mcp | mcp-entry | agent-host (headless/__main__.py)."""
    if argv[0] == 'mcp':
        return main(argv[1:])
    if argv[0] == 'mcp-entry':
        source = argv[argv.index('--from') + 1] if '--from' in argv[:-1] else 'other'
        try:
            got = dict(ok=True, **link.entry(source))
        except (ValueError, OSError) as error:
            got = dict(ok=False, why=str(error) if isinstance(error, ValueError) else '小薇的入口程序没放好。')
        sys.stdout.buffer.write((json.dumps(got, ensure_ascii=False) + '\n').encode('utf-8'))
        return 0 if got['ok'] else 1
    from .common import assert_owner_caller, resolve_real_mode
    from . import agent_host
    assert_owner_caller()
    return agent_host.main(resolve_real_mode(False if '--fake' in argv else None, default_real=True))
