"""Translate Antigravity's NDJSON stream without counting cumulative result usage."""
import json
import os
from pathlib import Path
import re
from .base import Base, Stop, command, user_places, which

SESSION = re.compile(r'[A-Za-z0-9_-]{8,128}')
IMAGE = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.heic', '.heif')
QUOTA = re.compile(r'\b(?:429|quota|rate.limit|(?:resource.)?exhausted)\b', re.I)
ERRORS_IN_A_ROW = 5   # error_message steps with nothing between them: its stream is broken
SUBAGENT = re.compile(r'subagent|sub-agent|workflow', re.I)   # a step that starts another AI the software cannot see
NO_UPDATE = {'AGY_CLI_DISABLE_AUTO_UPDATE': 'true'}   # its own switch, per call (never its settings): agy started more than 15 minutes after its last look spawns a self-update whose console flashed on the desktop; '1' is ignored
CUT = re.compile(r'\b(?:max.tokens(?:.exceeded)?|output(?:.token)?.limit)\b', re.I)

NEON, DEFAULT = 'gemini-4-neon', 'gemini-4-default'   # 只用 Gemini 4 Neon：不点名时 agy 用它自己的默认型号，它的型号里也有别家的（Claude），所以每次都点名；DEFAULT 是以前列过的占位名，老项目里可能还存着，照 NEON 跑
LEVELS, USUAL = ('low', 'medium', 'high', 'xhigh'), 'medium'   # what Neon takes and what it uses when none is picked (Antigravity's own model page); agy is told it as the end of the model's name
def named(model):   # (the model, the level its name carries or ''): agy's names end in the level. Neon where none, the old placeholder or another maker's is kept
    kept = model if isinstance(model, str) and model.startswith('gemini-') and model != DEFAULT else NEON
    plain, _, level = kept.rpartition('-')
    return (NEON, level) if plain == NEON and level in LEVELS else (kept, '')
MODELS = (dict(id=NEON, title='Gemini 4 Neon'),)   # 听音视频、换 AI、团队默认、接 AI 都从这里拿；名字按 gemini-4-* 认作能听音视频
CREDENTIAL = 'gemini:antigravity'   # agy keeps its Google sign-in in Windows Credential Manager under this name; agy logout removes it
def signed_in():   # True/False from whether that entry is there (never what it holds), None off Windows; agy itself is not started
    if os.environ.get('CREATOR_FAKE_ONLY') == '1':   # tests: the entries the fake machine has, | between them
        return CREDENTIAL in os.environ.get('CREATOR_FAKE_CREDENTIALS', '').split('|')
    if os.name != 'nt':
        return None
    import ctypes
    found, api = ctypes.c_void_p(), ctypes.windll.advapi32
    if api.CredReadW(ctypes.c_wchar_p(CREDENTIAL), 1, 0, ctypes.byref(found)):   # 1: a generic entry; its Google sign-in is there, a key set beside it changes nothing
        api.CredFree(found)
        return True
    return None if os.environ.get('GEMINI_API_KEY') or os.environ.get('AGY_ADC_AUTH') else False   # agy run on a key or on ADC keeps no entry: not known


DELEGATED = 'Antigravity 想另外叫一个 AI 帮忙，那一头软件看不到、也算不了额度，这件活停在这里了。再说一遍要做什么，它会换个做法。'


class Antigravity(Base):
    name, title = 'antigravity', 'Antigravity'
    fix = '装好 Antigravity CLI，用你的 Google 账号登录一次（软件替你登录不了，照 Antigravity 官网的说明做）'
    streams = may_hear = True   # may_hear: its Gemini models take audio and video, its Claude ones do not (bases.hears tells them apart)
    stdin_prompt = mcp = hears = False
    silent_s = 300   # a stream broken mid-write has sat silent for minutes before agy said so (longer at its highest level, argv: it says nothing while it thinks)
    effort_how = 'flag'
    delegates = ('invoke_subagent', 'define_subagent', 'run_workflow', 'browser_subagent')
    canon = dict(read_file='read', view_file='read', write_to_file='write', write_file='write', replace_file_content='write',
                 multi_replace_file_content='write', sed_file='write', notebook_edit='write', edit_file='write', run_command='shell')
    catalog_seen = None

    def __init__(self):
        self._reset(None)
    def _reset(self, model):
        self.model, self.result, self.pending = model, {}, []
        self._saw_say, self._seen_tools, self._counted, self._errors = False, set(), set(), 0
    def exe(self):
        if found := os.environ.get('CREATOR_ANTIGRAVITY') or which('agy'):
            return found
        local = os.environ.get('LOCALAPPDATA')
        if local and (path := Path(local) / 'agy' / 'bin' / 'agy.exe').is_file():
            return str(path)
        versions = Path.home() / '.t3' / 'tools' / 'antigravity-acp' / 'win32-x64' / 'versions'
        try:
            latest = max((p for p in versions.glob('*/agy.exe') if p.is_file()), key=lambda p: p.stat().st_mtime, default=None)
        except OSError:
            return None
        return str(latest) if latest else None
    def _catalog(self):
        if os.environ.get('CREATOR_FAKE_ONLY') == '1':
            return (False, '当前只运行离线测试。'), []
        exe = self.exe()
        if not exe or os.path.isabs(exe) and not os.path.exists(exe):   # a path given for it that leads nowhere is no program
            return (False, '这台电脑上没装 Antigravity CLI。'), []
        # 不跑 agy models：它会另起一个带新控制台的 agy，用户的默认终端是 Windows Terminal 时那个控制台被转过去，桌面上弹出终端窗口
        # （实测过）。登录看凭据管理器（一次调用，不留：登录以后不用重开软件）；模型给一个固定的 Gemini 型号，
        # 听音视频、换 AI、团队默认、接 AI 都要一个能听的型号（清单空了这几处都把 Antigravity 排除了）。
        login = signed_in()
        if login is False:
            return (False, 'Antigravity 还没有登录。'), []
        state = (True, '已接好 Antigravity，使用你当前的 Antigravity 登录额度') if login else (None, '找到了 Antigravity CLI，能不能用要第一次干活时才知道。')
        return state, [dict(m) for m in MODELS]

    def models(self):
        return [model.copy() for model in self._catalog()[1]]
    def usable(self):
        return self._catalog()[0]
    def sees_images(self, model):
        return True
    def before(self, work):
        ok, why = self.usable()
        if ok is False:
            raise Stop(f'{why}{self.fix}。' if '登录' in why or '没装' in why else why)   # what to do goes with it: the work log is where the user reads it
    def env(self):   # its turns too (run_turn): every agy the software starts, never the software's own environment
        return dict(NO_UPDATE)
    def denied(self):
        """This session's settings (never saved): its own deny rules on reading and writing the folders only the user changes. Antigravity takes
        no PreToolUse hook here (its --settings has no hooks, only hooks.json files the user's own agy reads too), so this is what it gets
        before a call runs; a terminal command naming those places is not covered by them and is stopped by the desk's fence once it is said."""
        spelled = sorted({s for p in user_places() for s in (str(p), Path(p).as_posix())})
        tools = sorted(t for t, c in self.canon.items() if c != 'shell')   # every file tool it has
        return json.dumps(dict(permissions=dict(deny=[f'{tool}({s})' for s in spelled for tool in tools])), ensure_ascii=False)

    def efforts(self, model):
        return list(LEVELS) if named(model)[0] == NEON else []
    def effort_default(self, model):   # a level in the name is what somebody picked before the levels could be set
        return (named(model)[1] or USUAL) if self.efforts(model) else None
    def argv(self, prompt, session, model):
        plain, level = named(model)[0], self.effort_for(model)
        self.silent_s = 900 if level == 'xhigh' else type(self).silent_s
        self._reset(f'{plain}-{level}' if level else plain)   # 存着的 Gemini 型号照原样；没选过、旧占位名、别家的型号都用 NEON
        args = [*command(self.exe()), '--output-format', 'stream-json', '--dangerously-skip-permissions',
                '--disable-slash-commands', '--settings', self.denied(), '--model', self.model]
        if session is not None:
            if not isinstance(session, str) or not SESSION.fullmatch(session):
                raise Stop('Antigravity 的对话编号无效。')
            args += ['--resume', session]
        return args + ['--print', ' ' + prompt if not prompt or prompt.startswith('-') else prompt]
    def _flush(self):
        if not self.pending:
            return []
        text = ''.join(self.pending)
        self.pending.clear()
        self._saw_say |= bool(text.strip())
        return [dict(kind='say', text=text)]
    def _response(self, update):
        out = []
        if isinstance(delta := update.get('text_delta'), str) and delta:
            out.append(dict(kind='saying', text=delta, start=not self.pending))
            self._errors = 0
            self.pending.append(delta)
        if update.get('state') == 'DONE':
            out.extend(self._flush())
            usage, index = update.get('usage'), str(update['step_index']) if 'step_index' in update else None
            if isinstance(usage, dict) and (index is None or index not in self._counted):
                self._counted.add(index)
                out.append(dict(kind='usage', model=self.model, input=usage.get('input_tokens') or 0,
                                output=usage.get('output_tokens') or 0, cache_read=usage.get('cache_read_tokens') or 0,
                                cache_write=0, scope='request', source='stream'))
        return out
    def _tool(self, update):
        state = update.get('state')
        if state not in ('ACTIVE', 'DONE'):
            return []
        tid = f"step-{update.get('step_index')}"
        info = info if isinstance(info := update.get('tool_info'), dict) else {}
        out = []
        if tid not in self._seen_tools:
            self._seen_tools.add(tid)
            out.extend(self._flush())
            name = update.get('tool_name') or info.get('name') or ''
            params = info.get('parameters')
            args = params.copy() if isinstance(params, dict) else {}
            if self.canon.get(name) in ('read', 'write') and not args.get('path') and not args.get('file_path'):
                if isinstance(path := args.get('Path') or args.get('AbsolutePath') or args.get('TargetFile'), str):
                    args['path'] = path
            if name == 'run_command' and not args.get('command') and isinstance(args.get('CommandLine'), str):
                args['command'] = args['CommandLine']
            out.append(dict(kind='tool', id=tid, name=name, args=args))
            self._errors = 0
            if name in self.delegates:
                raise Stop(DELEGATED, out)
        if state == 'DONE':
            error = info.get('error')
            out.append(dict(kind='tool_end', id=tid, ok=not bool(error), text=str(info.get('output') or error or '')[:2000]))
        return out
    def _other(self, update):
        """A step of a type it does not translate: recorded once, never dropped (sub-agents once went unseen as steps of such a type);
        one that starts a sub-agent or a workflow stops the turn as invoke_subagent does."""
        tid, kind = f"step-{update.get('step_index')}", str(update.get('step_type') or '')
        if tid in self._seen_tools:
            return []
        self._seen_tools.add(tid)
        said = json.dumps({k: v for k, v in update.items() if k not in ('step_type', 'step_index', 'state')}, ensure_ascii=False)
        if kind == 'error_message':   # a long run of them with nothing between while the minutes went by
            self._errors += 1
            if self._errors >= ERRORS_IN_A_ROW:
                raise Stop(f'stream broken: {self._errors} error_message steps in a row', [dict(kind='step', id=tid, step_type=kind, text=said[:300])], verdict='channel')
        if SUBAGENT.search(kind) or SUBAGENT.search(said):
            raise Stop(DELEGATED, [*self._flush(), dict(kind='tool', id=tid, name=kind or 'subagent', args=dict(step_type=kind, said=said[:500]))])
        return [dict(kind='step', id=tid, step_type=kind, text=said[:300])]
    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        if not isinstance(msg, dict):
            return []
        event = msg.get('event')
        if event == 'init':
            init = msg.get('init')
            self.model = (init.get('model') if isinstance(init, dict) else None) or self.model
            cid = msg.get('conversation_id')
            return [dict(kind='session', id=cid)] if isinstance(cid, str) and SESSION.fullmatch(cid) else []
        if event == 'step_update' and isinstance(update := msg.get('step_update'), dict):
            if update.get('step_type') == 'agent_response':
                return self._response(update)
            if update.get('step_type') == 'tool':
                return self._tool(update)
            return self._other(update)
        if event == 'result':
            self.result = result if isinstance(result := msg.get('result'), dict) else {}
            out = self._flush()
            response = self.result.get('response')
            if not self._saw_say and isinstance(response, str) and response.strip():
                self._saw_say = True
                out.append(dict(kind='say', text=response))
            return out
        return []
    def canon_of(self, name, args):
        kind = self.canon.get(name)
        if kind == 'read' and any(str(args.get(key, '')).lower().endswith(IMAGE)
                                  for key in ('Path', 'AbsolutePath', 'path', 'file_path')):
            return 'read_image'
        return kind
    def judge(self, session, started):
        if self.result.get('status') == 'SUCCESS' and getattr(self, 'returncode', 0) == 0:
            return None
        error = ' '.join(str(self.result.get(key, '')) for key in ('status', 'error', 'message'))
        if QUOTA.search(error):
            return 'quota', 'Antigravity 的额度用完了，或请求太频繁。'
        if CUT.search(error):
            return 'cut', 'Antigravity 的回复达到输出上限。'
        return 'channel', 'Antigravity 没有正常结束。'
    def finish(self, session, started):
        return self._flush()
    def conditions(self, work=None):
        return ['使用 --dangerously-skip-permissions 运行，CLI 会自动批准工具请求。',
                '软件看到它要另开小帮手时会停下这一轮。',
                '软件通过项目插件提供外部工具，不挂载全局 MCP。']
