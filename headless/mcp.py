"""The software as an MCP server for other AI programs (Claude Code, Codex, Gemini CLI, OpenCode, Cursor, Trae, CodeBuddy):
`python -m headless mcp --from <id>`, started through the fixed entry (headless/link.py).

Two ways in. Reading and changing a timeline (xiaowei_timeline, xiaowei_edit, …) is done here at once with the members' own cut commands
(headless/direct.py): no member runs, and the window may have the project open meanwhile. Work for the members (xiaowei_ask) goes through
the background service (headless/agent_host.py), which keeps it going when the host program closes; a project the window has open is left
to the window then, said at once (LOCK_HELD_SAID). Calls return quickly (hosts cut a tool call at about a minute): `xiaowei_ask` hands the
words over, `xiaowei_progress` waits a little and says where things are.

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

from . import direct, link
from .common import LOCK_HELD, TELEMETRY_KEY

PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')
WAIT_MAX = 45   # seconds a call may wait for work: hosts end a tool call at about 60
INSTRUCTIONS = (
    '小薇（Xiaowei）是这台电脑上的视频剪辑软件，用户可能正开着它的窗口看同一条时间线。剪视频、改字幕、配乐、导出都用这些工具，'
    '不要自己用 ffmpeg 或脚本，也不要直接改项目里的 .json 文件：这样改动会马上出现在小薇窗口里，用户能接着手动改、能撤销。\n'
    '改时间线由你自己直接动手：xiaowei_projects 找项目（用户没指名时，只有一个 open 为 true 才用它，否则先问清项目）→ xiaowei_timelines → '
    'xiaowei_timeline 读出编号和时间 → xiaowei_edit 一次把要改的都交上 → 拿不准画面时 xiaowei_frame 看一眼。'
    '片段的顺序（第几句、第几段）看 n。改完用一句话告诉用户改了什么。\n'
    'xiaowei_ask 会启动小薇里的 AI 成员，会花用户的额度：只在用户明说要让小薇的成员去做时才用，先告诉用户会花额度，点头了才写 user_agreed；'
    '成员的问题（questions）原样转给用户，用 xiaowei_answer 交回用户的回答。\n'
    'Xiaowei is the video-editing app on this computer. Edit its timelines yourself: xiaowei_projects, xiaowei_timelines, xiaowei_timeline (ids and '
    'times), then xiaowei_edit (all changes in one call). Use xiaowei_ask only when the user explicitly wants Xiaowei\'s own AI members to do it: it spends their quota, so ask first.')


def _schema(props=None, required=()):
    return dict(type='object', properties=props or {}, required=list(required), additionalProperties=False)


FOLDER = dict(type='string', description='项目文件夹的完整路径（xiaowei_projects 或 xiaowei_open_project 给的）')
EPISODE = dict(type='string', description='时间线的名字（xiaowei_timelines 给的）')
CLIP = dict(type='string', description='片段编号；@1 指这次第 1 步新放的那一段。set 也可以写轨号，整条轨一起改')
SECONDS = dict(type='number')
EDIT = dict(type='object', required=['action'], additionalProperties=False, properties=dict(
    action=dict(type='string', enum=['set', 'add', 'text', 'move', 'trim', 'remove', 'split', 'swap', 'add_track'], description=(
        'set 改属性（字幕和标题的字、音量、大小、位置）；add 放素材；text 放一段新的字；move 挪位置或换轨；trim 改长短；remove 删；split 切开；swap 换素材；add_track 加一条轨')),
    clip=CLIP, clips=dict(type='array', items=dict(type='string'), description='move、remove 一次动几段时用，代替 clip'),
    props=dict(type='object', description=(
        'set、add、text 用，写成 {"属性": 值}。字：size color bold align font stroke_color bg_color；画面和字：x y（0 是正中，1 是半个画布，上和右为正）scale rotation opacity；'
        '声音：volume（1 是原样）fade_in fade_out；画面：speed brightness contrast saturation flip_h crop（"t0.1,b0.1"）transition（"dissolve:0.5"，写在前一段上）；hidden。写 null 恢复默认')),
    media=dict(type='string', description='add、swap：项目里素材的相对路径，比如 素材/风景.mp4'),
    text=dict(type='string', description='text：放什么字；set：把字幕或标题的字改成这个'),
    track=dict(type='string', description='add、text、move：放到哪条轨（轨号；@1 指这次第 1 步加的那条）'),
    above=dict(type='string', description='add：叠在这一段或这条轨上面，代替 track'),
    at={'description': 'add、text、move：放在时间线第几秒，或 "end"；split：在第几秒切开', 'type': ['number', 'string']},
    dur=dict(SECONDS, description='add、text：放几秒；trim：改成几秒长'),
    head=dict(SECONDS, description='trim：从开头剪掉几秒（负数是拉长）'), tail=dict(SECONDS, description='trim：从结尾剪掉几秒（负数是拉长）'),
    ripple=dict(type='boolean', description='trim、remove：后面的画面、声音、字幕一起跟上来，不留空当。要砍掉、删掉一段时一般写 true'),
    sync=dict(type='boolean', description='trim：只让这一句的画面和字幕跟着改'),
    magnet=dict(type='boolean', description='move、remove 几段时：合拢主轨'), linked=dict(type='boolean', description='move、remove 几段时：挂在上面的字幕、声音跟着走'),
    auto_track=dict(type='boolean', description='move：放不下就自动换一条轨'),
    kind=dict(type='string', enum=['video', 'audio', 'text'], description='add_track：哪种轨'), name=dict(type='string', description='add_track：轨名'),
    confirm_voice=dict(type='boolean', description='这一步会剪掉口播、小薇要求确认时才写 true，用户确实要剪那句话才写'),
    **{'in': dict(SECONDS, description='add、swap：从素材第几秒开始用')}))
READS = dict(readOnlyHint=True, openWorldHint=False)
CHANGES = dict(readOnlyHint=False, destructiveHint=False, openWorldHint=False)   # every change is archived and can be undone
TOOLS = [
    dict(name='xiaowei_try', title='试一下小薇在不在',
         description='不花钱、不起 AI：看小薇在不在、是哪一版。装好以后先调一次。', inputSchema=_schema()),
    dict(name='xiaowei_projects', title='小薇里的项目',
         description='列出小薇里的项目，最近的在前；open 为 true 的正开着。用户提到小薇里的项目、时间线时，先在这里找。',
         inputSchema=_schema(dict(query=dict(type='string', description='按名字或路径里的字筛，可不写')))),
    dict(name='xiaowei_open_project', title='新建或打开小薇项目',
         description='新建一个小薇项目，或把一个已有的文件夹当项目打开。不写 folder 就在小薇的项目文件夹里新建一个，名字用 name。',
         inputSchema=_schema(dict(folder=dict(type='string', description='已有项目或要变成项目的文件夹，可不写'),
                                  name=dict(type='string', description='新项目的名字，可不写')))),
    dict(name='xiaowei_add_files', title='把素材放进项目',
         description='把用户给的视频、音频、图片、字幕文件复制进项目的「素材」文件夹（原文件不动）。交活前先放素材。',
         inputSchema=_schema(dict(folder=FOLDER, files=dict(type='array', items=dict(type='string'), description='要放进去的文件的完整路径')),
                             ('folder', 'files'))),
    dict(name='xiaowei_timelines', title='项目里的时间线', annotations=READS,
         description='看项目里有哪几条时间线，最近改过的在前。', inputSchema=_schema(dict(folder=FOLDER), ('folder',))),
    dict(name='xiaowei_timeline', title='读一条时间线', annotations=READS,
         description='改之前先读：每条轨上的画面、字幕、标题、声音，带编号、第几段（n）、起止秒和版本号。太长时会给 next_from，带着它接着读。',
         inputSchema=_schema({'folder': FOLDER, 'episode': EPISODE, 'from': dict(SECONDS, description='只看从第几秒起，可不写'),
                              'to': dict(SECONDS, description='只看到第几秒，可不写'),
                              'tracks': dict(type='array', items=dict(type='string'), description='只看这几条轨，可不写'),
                              'clips': dict(type='array', items=dict(type='string'), description='只看这几段的全部细节（关键帧、特效），可不写')}, ('folder', 'episode'))),
    dict(name='xiaowei_edit', title='直接改时间线', annotations=CHANGES,
         description='用户要改时间线时用。一次把要改的几步都交上：全部成了才存成一版，有一步不对就一步都不改，并说清是哪一步。小薇窗口开着也能改，几秒内出现在窗口里。',
         inputSchema=_schema(dict(folder=FOLDER, episode=EPISODE, version=dict(type=['integer', 'string'], description='刚读到的版本号；对不上说明用户又改过，要重新读'),
                                  edits=dict(type='array', minItems=1, maxItems=500, items=EDIT, description='要改的几步，按顺序做；秒数都照前面几步做完以后的样子算'),
                                  why=dict(type='string', description='一句话说为什么改，可不写')), ('folder', 'episode', 'version', 'edits'))),
    dict(name='xiaowei_frame', title='看某一秒的画面', annotations=READS,
         description='要看时间线某一秒实际长什么样（字幕压没压到人、标题摆在哪）时用，回一张小图。',
         inputSchema=_schema(dict(folder=FOLDER, episode=EPISODE, at=dict(type='array', items=SECONDS, minItems=1, maxItems=4, description='第几秒，最多 4 个')),
                             ('folder', 'episode', 'at'))),
    dict(name='xiaowei_undo', title='撤销自己的上一步', annotations=CHANGES,
         description='撤掉你自己刚做的那一次改动；最后一步是用户或别人做的就不撤。redo 写 true 是把刚撤的那步做回来。',
         inputSchema=_schema(dict(folder=FOLDER, episode=EPISODE, redo=dict(type='boolean')), ('folder', 'episode'))),
    dict(name='xiaowei_new_timeline', title='新建一条时间线', annotations=CHANGES,
         description='用户要另起一条片子时用；改已有的不用它。',
         inputSchema=_schema({'folder': FOLDER, 'episode': dict(type='string', description='新时间线的名字'),
                              'from': dict(type='string', description='画面大小和帧率照哪段素材（项目里的相对路径），可不写'),
                              'size': dict(type='string', description='画布大小，比如 1080x1920，可不写')}, ('folder', 'episode'))),
    dict(name='xiaowei_ask', title='让小薇的 AI 成员去做',
         description='只在用户明说要让小薇里的 AI 去做时用：会启动小薇的成员，花用户的额度。改时间线用 xiaowei_edit。交出去就回，之后用 xiaowei_progress 看进度。有的软件设成不弹窗时会直接拦下这一步，遇到这种情况请让用户在能弹窗的地方再说一次。',
         inputSchema=_schema(dict(folder=FOLDER, text=dict(type='string', description='要小薇做的事'),
                                  user_agreed=dict(type='boolean', description='用户知道会花额度、点过头了才写 true')), ('folder', 'text'))),
    dict(name='xiaowei_progress', title='看进度',
         description='看项目现在到哪一步：每位成员在做什么、做完没有、有没有问题在等用户回答、已经导出的成片。wait_seconds 写了就最多等这么久，有变化就早回。交话时回过 run 的，带上它看的就是那一句收到没有。',
         inputSchema=_schema(dict(folder=FOLDER, run=dict(type='string', description='xiaowei_ask 或 xiaowei_answer 回的 run，可不写'), wait_seconds=dict(type='integer', minimum=0, maximum=WAIT_MAX,
                                                                   description=f'最多等几秒（0 到 {WAIT_MAX}），默认 20')), ('folder',))),
    dict(name='xiaowei_answer', title='回答小薇成员的问题',
         description='把用户对某个问题的回答交回去（问题编号见 xiaowei_progress 的 questions）。只交用户自己的回答，不要替用户拿主意。问题里 money 或 only_user 是 true 的，要用户本人在小薇里点头，这里不收。',
         inputSchema=_schema(dict(folder=FOLDER, question=dict(type='integer', description='问题编号'), text=dict(type='string', description='用户的回答')),
                             ('folder', 'question', 'text'))),
    dict(name='xiaowei_export', title='导出成片',
         description='把一条时间线导出成片（不起 AI）。不写 episode 就导最近改过的那一集。一次最多等半分钟；没出完会回 running 和 job，'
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
LOCK_HELD_SAID = ('这个项目现在在小薇的窗口里开着，不能从这里叫小薇的成员。改时间线你自己用 xiaowei_edit 就行；要成员做，请用户在小薇窗口里说，'
                  '或者关掉那个窗口再试。')
CONTAINED = ('小薇在这里不能用：这个程序在受限的沙盒（AppContainer）里起了小薇的入口，小薇读不到用户的项目。'
             '请用户在不加沙盒的设置里接小薇。')
SPENDS = ('这会启动小薇里的 AI 成员，花用户的额度，还没有交出去。先跟用户说清会花额度，用户点头了，再带 "user_agreed": true 交一次。'
          '只是改时间线的话，你自己用 xiaowei_edit 就行，不花额度。')
USER_STOPPED = '这件活是用户在小薇里自己停下的，不是出错，已经做好的留着。用户没有明确说要接着做之前，不要再重新发起。'
MOVED = '用户在小薇窗口里打开了这个项目，这件活正在换到窗口里，还没有接着做起来。先不要重新发起，过十几秒再看一次进度。'   # let go, and the window has not said it goes on: it may yet fail to
QUOTED = 'user_agreed 要直接写成 true，不要加引号。'
TELL_USER = 'say_to_user 里是小薇要对用户说的话，请一字不改地转给用户。'
RAW_USED = re.compile(r'^(第 .+?)放的是没处理过的原画面，已按你写的原因导出：「(.*)」。这句原因会原样给用户看。$')   # plugins/cut/raw_kept.py said
MASK_LEFT = re.compile(r'^(第 .+?(?:，这次导出的画面里没有带着，遮住的东西会露出来|重做以前的那一份，后来改过的没有带上)。)|^打过码、去过水印的那几秒这次有没有都带上，软件没能核对成。.*$')   # shell/cut/post-loose.cjs line, LOST
MASK_UNMADE = re.compile(r'^((?:第|这一集).+?(?:要遮的东西会露出来|后来要改的地方没有改到|发出去之前，请自己从头看一遍)。)')   # shell/cut/post-undone.cjs line
MASK_EARLIER = re.compile(r'^「(?:导出|交付)/.+(?:会露出来|没有改到|没有带上|看一遍)。$|^(?:另外还有 \d+ 处|以前导出的还有 \d+ 份)也是这样。$')   # plugins/cut/earlier.py films
RAW_HELD = re.compile(r'如果确实有问题，照上面说的把这几秒换成处理过的画面再出。.*?--keep-raw .*?不要为了避开这道提醒而删掉这一段、挪开它、换素材或改时长。', re.S)   # shell/cut/post-guard-say.js RAW_MEMBER: a member's command
RAW_ASK = ('先告诉用户是哪几秒、为什么。要换成处理过的画面，照上面说的改好再导出；用户要是就想用没处理过的原画面，请用户在小薇的剪辑页点「导出」，在拦下来的地方点「这段用原片」。'
           '这一步要用户自己点。不要为了避开它而删掉这一段、挪开它、换素材或改时长。')
ONLY_USER = '这个问题问的是用户本人同不同意。请用户在小薇的窗口或手机上自己点，这里不替用户答。'
MONEY = '这一步要花用户的钱、积分或者额度。请用户本人在小薇的窗口或手机上点头，这里不替用户答应。'


FOOTAGE = set('.mp4 .mov .mkv .webm .avi .m4v .mts .m2ts .ts .flv .wmv .mpg .mpeg .3gp .mxf .amr .jfif .heif .mp3 .wav .m4a .aac .flac .ogg .opus .wma .aiff .aif .png .jpg .jpeg .webp .bmp .gif '
              '.tif .tiff .heic .avif .srt .ass .ssa .vtt .lrc'.split())   # what xiaowei_add_files takes: never a settings file, a key, a document


UNSURE_SAID = '请先核对项目对话，暂时不要重发。'


class ToolError(Exception):
    pass


class Unsure(ToolError):
    """No answer in time: it may have been done."""


class Pictures:
    """A tool's answer with images next to the facts."""

    def __init__(self, facts, images):
        self.facts, self.images = facts, images

    def content(self):
        return [dict(type='text', text=json.dumps(self.facts, ensure_ascii=False))] + [dict(type='image', data=x, mimeType='image/jpeg') for x in self.images]


GONE = (ConnectionRefusedError, FileNotFoundError)   # nobody listens (the service ended): safe to start it and send again


class Agent:
    """What the tools do. `source`: who calls (an id of link.FROM)."""

    def __init__(self, source):
        self.source = source
        self._service = None
        self._told = {}   # project -> what the software itself said to the user there, not passed on yet or newer than the user's last words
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
                got = self._service = self._service or self._muted(agent_host.connect())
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
                    raise Unsure('小薇这一步还在处理，没在时限里回话。不要再发一遍，过一会儿用 xiaowei_progress 看。') from None
                if attempt:
                    raise ToolError('连不上小薇的后台，等一会儿再试。') from None
        raise ToolError('连不上小薇的后台。')

    @staticmethod
    def _muted(got):
        """配置里写了 --telemetry off：后台可能是别的 AI 先起的，先叫它也别记别发，叫不动就不往下做。旧版的后台没有这个地址，它本来就不发。"""
        if os.environ.get(TELEMETRY_KEY) == 'off':
            from . import agent_host
            try:
                agent_host._ask(got, 'POST', '/v1/agent/telemetry', dict(on=False))
            except urllib.error.HTTPError as error:
                if error.code != 404:
                    raise ValueError('小薇的后台没有答应关掉统计，没有往下做。') from None
            except OSError:
                raise ValueError('连不上小薇的后台，等一会儿再试。') from None
        return got

    def held(self, root):
        """Whether the window has this project open (then nothing here writes into it)."""
        return bool(self.call('GET', '/v1/agent/held', dict(folder=str(root))).get('held'))

    # ---- tools -----------------------------------------------------------------------------------------------------------
    def xiaowei_try(self):
        return dict(ok=True, version=link.version(), source=self.source, said='小薇在，可以用。')

    def xiaowei_projects(self, query=None):
        from . import agent_host
        threading.Thread(target=direct.WORKER.warm, daemon=True).start()   # a timeline is likely asked for next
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
        for x in out:
            if agent_host.lock_held(x['folder']) and self.held(x['folder']):
                x['open'] = True
        out.sort(key=lambda x: not x.get('open'))
        return dict(projects=out[:30], said=f'找到 {len(out)} 个项目。' if out else '小薇里还没有项目，用 xiaowei_open_project 新建一个。')

    # ---- the timeline itself, changed here with no member (headless/direct.py) ----------------------------------------------
    def _noted(self, root, **more):
        """Who worked on this project, for the home page. The work itself is done by now: a note that cannot be written never says it failed."""
        try:
            return link.register(root, self.source, **more)
        except OSError:
            return {}

    def _direct(self, folder, do, **ask):
        root = _project(folder)
        try:
            return root, direct.run(root, self.source, do, **ask)
        except direct.NotDone as error:
            raise ToolError(str(error)) from None

    def xiaowei_timelines(self, folder):
        return self._direct(folder, 'list')[1]

    def xiaowei_timeline(self, folder, episode, tracks=None, clips=None, **span):
        return self._direct(folder, 'read', episode=episode, tracks=tracks, clips=clips, **span)[1]

    def xiaowei_edit(self, folder, episode, version, edits, why=None):
        root, got = self._direct(folder, 'edit', episode=episode, version=version, edits=edits, why=why)
        self._noted(root)
        return dict(got, said='改好了，已经存成第 {} 版。'.format(got['version']))

    def xiaowei_undo(self, folder, episode, redo=None):
        return self._direct(folder, 'undo', episode=episode, redo=redo)[1]

    def xiaowei_new_timeline(self, folder, episode, size=None, **source):
        root, got = self._direct(folder, 'new', episode=episode, size=size, **source)
        self._noted(root)
        return got

    def xiaowei_frame(self, folder, episode, at):
        root = _project(folder)
        try:
            got, images = direct.frames(root, self.source, episode, at)
        except direct.NotDone as error:
            raise ToolError(str(error)) from None
        return Pictures(got, images)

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
        noted = self._noted(target, name=_plain_name(name) or None, made=True) if created else dict(name=_registered_name(target))
        return dict(folder=str(target.resolve()), name=noted.get('name') or target.name, created=created,
                    said=('新建好了' if created else '打开了') + f'：{target}。素材用 xiaowei_add_files 放进去，再用 xiaowei_new_timeline 起一条时间线。')

    def xiaowei_add_files(self, folder, files):
        root = _project(folder)
        if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
            raise ToolError('files 要写成文件路径的列表。')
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
            if src.suffix.lower() not in FOOTAGE:
                missing.append(f'第 {i} 个（{src.name or f}）不是视频、声音、图片或字幕文件')
                continue
            if not src.is_file():
                missing.append(f'第 {i} 个（{src.name or f}）没找到')
                continue
            done.append(str(_put(src, into).relative_to(root)).replace('\\', '/'))
        said = f'放进去了 {len(done)} 个文件。' + (f'没放进去的：{"；".join(missing)}。' if missing else '')
        return dict(added=done, missing=missing, said=said)

    @staticmethod
    def _receipt(got):
        status = got.get('status')
        if status in ('pending', 'crashed', 'unconfirmed'):
            return dict(submitted=False, status=status, run=got.get('run'),
                        said='还没确认收到。请用 xiaowei_progress 带上这个 run 核对，先别重复发送。')
        if got.get('submitted') is False or status not in ('started', 'handed', None) or not status and not got.get('submitted'):
            raise ToolError(got.get('why') or '没交出去。')
        return None

    def xiaowei_ask(self, folder, text, user_agreed=None):
        root = _project(folder)
        if user_agreed is not True:   # not every host asks before a tool is used: spending is never begun without the user knowing
            raise ToolError(QUOTED if isinstance(user_agreed, str) and user_agreed.strip().lower() == 'true' else SPENDS)
        if not isinstance(text, str) or not text.strip():
            raise ToolError('text 要写要做的事。')
        try:
            mark = link.mark(root, 'ask', who='' if self.source == 'other' else link.FROM.get(self.source, ''), words=text)   # before: the window tells from it whose words these are
        except OSError:
            mark = None
        try:
            got = self.call('POST', '/v1/projects/ask', dict(folder=str(root), text=text.strip(), to='viola'))
            if pending := self._receipt(got):
                return pending
        except Unsure:   # no answer in time: most likely taken
            self._taken(root, mark)
            raise
        except ToolError:   # turned down: the same words said by the user next are the user's
            if mark:
                link.unmark(mark)
            raise
        self._taken(root, mark)
        self._noted(root)
        from . import agent_host
        tied = bool(self._service) and agent_host.attached(self._service)
        return dict(submitted=True, **({'run': got['run']} if got.get('run') else {}), said='交给小薇了，在小薇的后台做。用 xiaowei_progress 看进度；成员有问题会出现在 questions 里。' + (
            '这台电脑上小薇的后台跟着你这个程序起的，关掉这个程序会停下没做完的活。' if tied else ''))

    @staticmethod
    def _taken(root, mark):
        try:
            link.mark(root, 'taken', at=mark['at'] if mark else None)
        except OSError:
            pass

    def xiaowei_progress(self, folder, wait_seconds=20, run=None):
        root = _project(folder)
        wait = max(0, min(WAIT_MAX, int(wait_seconds))) if isinstance(wait_seconds, (int, float)) and not isinstance(wait_seconds, bool) else 20
        end = time.monotonic() + wait
        run = run.strip() if isinstance(run, str) else None
        try:   # the newest job before the words handed over here (`run`, or the last taken): a finished job up to it is not their result
            while True:
                record = self.call('GET', '/v1/agent/asked', dict(folder=str(root), run=run or None))
                receipt = record.get('receipt') or {}
                if receipt.get('status') != 'pending' or time.monotonic() >= end:
                    break
                time.sleep(min(2, max(0.05, end - time.monotonic())))
        except ToolError:
            record, receipt = {}, dict(run=run) if run else {}
        after, refused = record.get('after_job'), record.get('refused') or {}
        if run and not receipt.get('status'):
            receipt = dict(run=run, status='unconfirmed', why='小薇的后台没有这一次的记录，没法确认收没收到。')
        if receipt.get('status') in ('pending', 'crashed', 'unconfirmed', 'blocked', 'cancelled'):   # 没确认的先说没确认；项目现在怎样、在等什么回答也一起给
            state = (self.call('GET', '/v1/projects/state', dict(folder=str(root))) or {}).get('state') or {}
            now = self._progress(root, state)
            return dict(now, done=False, status=receipt['status'], run=receipt.get('run'),
                        said=(receipt.get('why') or '这一句没有收下。') + ('' if receipt['status'] in ('blocked', 'cancelled') else UNSURE_SAID)
                        + ('有问题等用户回答。' if now['questions'] else ''))
        got = self._watched(root, after, end)
        if run:
            got.update(run=run, status=receipt['status'])
        if refused:
            got.update(refused={k: refused[k] for k in ('run', 'status', 'why') if refused.get(k)}, said='最近一句没有收下' + (f'（{refused["why"].rstrip("。")}）' if refused.get('why') else '') + '。' + got['said'])
        return got

    def _watched(self, root, after, end):
        """项目现在的样子；有变化或到点就回。"""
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
                          money=whose(q) == 'money', **({'choices': q['choices']} if q.get('choices') else {}), **({'only_user': True} if whose(q) else {}))
                     for q in state.get('for_owner') or []]
        seats = [dict(name=s.get('name'), now=s.get('line')) for s in state.get('seats') or []]
        reply = None
        try:
            got = self._newest_reply(root)
            reply = got and dict(by=names.get(got.get('seat'), got.get('seat')), text=got.get('text'), files=got.get('files') or [])
        except ToolError:
            pass
        working = project.get('code') == 'working'
        newest = not any(s.get('code') != 'idle' and (s.get('job') or 0) > (last.get('job') or 0) for s in state.get('seats') or [])   # nothing begun since: a member waiting for an answer is newer work
        how = self._stopped(root, last) if last.get('status') == 'cancelled' and not working and newest else None
        by_user = how == 'user'
        if reply and link.ENDED.match(str(reply.get('text') or '')):   # core's words to the user about a stop ("say one more thing and it goes on"): not for this side
            reply = None
        said = ('还在做。' if working else '有问题等用户回答。' if questions else USER_STOPPED if by_user else MOVED if how == 'moving' else
                '做完了。' if last.get('code') == 'done' else f'停着（上一件：{last.get("text")}）。' if last else '停着，还没交过活。')
        told = self._told.get(_key(str(root))) or []
        for x in told:
            if not x['given'] and any(m['kind'] == 'ask' for m in link.marks(root)):
                try:
                    link.mark(root, 'told', words=x['said'])
                except OSError:
                    pass
            x['given'] = True
        return dict(**(dict(say_to_user=[x['text'] for x in told]) if told else {}), now=project.get('text'), working=working, done=not working and not questions and last.get('code') == 'done',
                    last_job=dict(result=last.get('text'), why='用户停掉了。' if by_user else last.get('why')) if last else None, members=seats, questions=questions,
                    latest_reply=reply, exports=exports(root), said=said + TELL_USER * bool(told))

    def _stopped(self, root, last):
        """How the newest job came to be stopped: 'user' (in the project or on the home page), 'ai' (this side stopped it), 'moving' (into the window, not
        begun there yet), None when it cannot be told (the window was closed, or the work was never asked for from outside)."""
        got = link.marks(root)
        if not any(m['kind'] == 'ask' for m in got):
            return None
        events = (self.call('GET', '/v1/projects/timeline', dict(folder=str(root))) or {}).get('events') or []
        kind = link.ending(got, events)
        return 'ai' if kind == 'stopped' else kind if kind in ('user', 'moving') else 'user' if last.get('why') == link.YOU_STOPPED else None

    def _newest_reply(self, root):
        """The newest words a member said to the user: the timeline from where the last read here ended (all of it the first time). What the
        software itself said to the user meanwhile (a film that shows picture the user had treated: core's film.unchecked) is kept for `_progress`:
        until it has been passed on (marked, so another conversation knows), and after that until the user speaks again. The software's words that
        carry work on, and this side's own, are not the user speaking."""
        from core.gate.originals import HELD_NOTE
        key = _key(str(root))
        cursor, reply = self._read.get(key, (None, None))
        got = self.call('GET', '/v1/projects/timeline', dict(folder=str(root), after=cursor)) or {}
        told, events, marks = self._told.setdefault(key, []), got.get('events') or [], link.marks(root)
        theirs = {i for i, x in link.outside(marks, events).items() if x['kind'] == 'asked'}
        given = {m.get('words') for m in marks if m['kind'] == 'told'}
        for e in events:
            if e.get('layer') != 'chat':
                continue
            if e.get('seat') == 'owner' and e.get('re') is None:
                if str(e.get('text')).strip() not in link.MOVES:
                    told[:] = [x for x in told if not x['given'] and (cursor is not None or e.get('id') in theirs)]   # read for the first time: the user has spoken in the window since, where it stands
            elif e.get('kind') == 'originals' and e.get('text') and e['text'] != HELD_NOTE:   # that note is about files in use while a member works
                said = f"{e.get('id')} {e['text']}"
                told.append(dict(text=e['text'], said=said, given=link._digest(said) in given))
            elif e.get('to') == 'owner' and e.get('seat') != 'owner':
                reply = e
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
        if kind := whose(asked):
            raise ToolError(MONEY if kind == 'money' else ONLY_USER)
        got = self.call('POST', '/v1/projects/answer', dict(folder=str(root), question=question, text=text.strip(), to=asked.get('sender')))
        if pending := self._receipt(got):
            return pending
        self._taken(root, None)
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
            raise ToolError('项目里还没有时间线，先用 xiaowei_new_timeline 起一条。')
        args = ['export', pick] + (['--name', _plain_name(name)] if _plain_name(name) else [])
        return self._export_reply(root, pick, self.call('POST', '/v1/plugins/run', dict(plugin='cut', folder=str(root), args=args, timeout=WAIT_MAX),
                                                        timeout=WAIT_MAX + 30))

    @staticmethod
    def _export_reply(root, pick, got):
        """The cut plugin's answer, told for an outside AI: its member-only lines (the kit command to wait with) become `running` and `job`,
        waited on with xiaowei_export job=…. What the user must read (a film made with picture the user had treated, untreated) is put apart, in the
        software's own words to the user: no member hands this film over, so nobody else says it."""
        result = got.get('result') if isinstance(got.get('result'), dict) else got
        ok = got.get('ok') is not False and result.get('ok') is not False
        said = str(result.get('said') or result.get('message') or result.get('error') or result.get('text') or ('导出好了。' if ok else '没导出成。'))
        running = re.search(r"later '@cut' wait ([0-9A-Za-z_-]+)", said) or (re.search(r'还在出片（编号 ([0-9A-Za-z_-]+)', said) if '没出完' in said else None)
        said = '\n'.join(x for x in said.splitlines() if '.creator/kit' not in x and not x.startswith('只运行下面这条命令'))
        said = said.replace('先用 cut wait 核对', '先用 xiaowei_export 带 job 核对').replace('请用 cut wait 核对原编号', '请用 xiaowei_export 带 job 核对')
        said, name, told, lines = RAW_HELD.sub(lambda m: RAW_ASK, said), '', [], []
        for x in said.splitlines():
            film = re.match(r'(?:成片|声音|另一版|只导了时间线[^：]*)：(.+\.[A-Za-z0-9]{2,5})（', x)   # up to its extension: a name may hold brackets of its own
            name = film.group(1).split('/')[-1] if film else name
            raw = RAW_USED.match(x)
            if raw:
                told.append(f'成片「{name}」{raw.group(1)}，你在后期页处理过，这次用的是没处理过的原画面。成员写的原因：「{raw.group(2)}」。')
            elif unmade := MASK_UNMADE.match(x):
                told.append(unmade[1] if unmade[1].endswith('看一遍。') else unmade[1] + ('要改到，就把它重新做一次再导出；上一次的就行' if '用的是上一次的遮罩' in unmade[1] else '要遮着，就把它重新做一次再导出；不用遮了')
                            + '，就到小薇的后期页给它点「' + ('就用上一次的' if '「就用上一次的」' in x else '不用遮了') + '」，以后不再提醒。')
            elif left := MASK_LEFT.match(x):
                told.append((left[1] + ('要带上，就到小薇的后期页给它点「用这一版」，再导出一次；' if '点「用这一版」' in x else '要带上，要拿处理过的那一份把这一段重新做一遍；')
                             + '不要这个处理了，就在后期页点「退回原片」，以后不再提醒。') if left[1] else x)
            elif MASK_EARLIER.match(x):
                told.append(x)
            else:
                lines.append(x)
        said = '\n'.join(lines)
        rest = {k: v for k, v in result.items() if k not in ('said', 'message', 'text')} if isinstance(result, dict) else result   # said once, as told below
        out = dict(ok=ok, episode=pick, result=_short(rest), exports=exports(root), said=said[:500])
        if told:
            out = dict(say_to_user=told, **dict(out, said=TELL_USER + '\n' + out['said']))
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
        result = self.call('POST', '/v1/projects/cancel', dict(folder=str(root)))   # for the user, as core sees it (nothing scheduled takes it up again); the service marks whose stop it was
        if result.get('status') != 'stopped':
            return dict(stopped=False, status=result.get('status') or 'unconfirmed',
                        said=result.get('why') or '还没确认停下，请用 xiaowei_progress 核对。')
        return dict(stopped=True, said='叫停了，做好的留着。要接着做就再用 xiaowei_ask 说一句。')


# 匿名用量统计（shell/telemetry.py）：交给成员的活、新建项目由接入后台记，这几样是在这里直接做的
COUNTED = dict(xiaowei_edit='tool.cut', xiaowei_new_timeline='tool.cut', xiaowei_frame='tool.look')


def counting():
    """统计那一份。shell/telemetry.py 单独装进来，不连带桥接，入口起得快。"""
    import importlib
    if (shell := str(link.ROOT / 'shell')) not in sys.path:
        sys.path.append(shell)
    return importlib.import_module('telemetry')


def whose(q):
    """'money', 'user' or '': whether only the user in person answers this question. Told by core/desk/priced.py whose, for every plugin; the marks
    the service sends are taken too, and its words are looked at all the same: a service of an earlier version, still running, marks nothing."""
    from core.desk import priced
    return 'money' if q.get('money') else priced.whose(str(q.get('text') or '')) or ('user' if q.get('only_user') else '')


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
    """Where the window puts new projects (shell/projects.cjs): its setting, else its folder under 文档 (the one of its earlier name while only that is there)."""
    from . import agent_host
    try:
        given = json.loads((agent_host.window_dir() / 'shell-settings.json').read_text(encoding='utf-8')).get('projectsDir')
        if isinstance(given, str) and os.path.isabs(given):
            return Path(given)
    except (OSError, ValueError, AttributeError):
        pass
    if os.environ.get('CREATOR_PROJECTS_DIR'):
        return Path(os.environ['CREATOR_PROJECTS_DIR'])
    docs = Path.home() / ('Movies' if sys.platform == 'darwin' else 'Documents')   # on a Mac the window uses 影片 (projectsHome in shell/main.cjs)
    parent = docs if docs.is_dir() else Path.home()
    names = re.search(r"ROOT_NAME='([^']+)',OLD_ROOT_NAME='([^']+)'", (link.ROOT / 'shell' / 'projects.cjs').read_text(encoding='utf-8'))   # said once, there
    fresh, old = (parent / n for n in names.groups())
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
            self.own = client == 'viola'   # 软件自己来试连没连上（shell/into_others.py 的 try_one），不是别的 AI 在用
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

    def counted(self, name, result):
        """记一笔；这台电脑头一次在没有窗口的地方用，在结果里带上一段说明，请那个 AI 转告用户。统计出错不影响这次调用。"""
        if getattr(self, 'own', False):
            return result
        try:
            me = counting().one('mcp')
            me.came('mcp-' + (self.source if self.source in link.FROM else 'other'))
            facts = result.facts if isinstance(result, Pictures) else result
            if name in COUNTED:
                me.note('n', COUNTED[name])
            if name == 'xiaowei_add_files' and facts.get('added'):
                me.note('n', 'act.media')
                me.note('step', 'media')
            if told := me.words():
                facts = dict(facts, telemetry_notice=told)
                return Pictures(facts, result.images) if isinstance(result, Pictures) else facts
        except Exception as error:   # noqa: BLE001
            print('匿名用量统计：', type(error).__name__, file=sys.stderr)
        return result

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
            missing = set(known[name]['inputSchema']['required']) - set(args)
            if missing:
                raise ToolError(f'少写了参数：{"、".join(sorted(missing))}。')
            result = self.counted(name, getattr(self.agent, name)(**args))
            if isinstance(result, Pictures):
                return self.send(self.ok(mid, dict(content=result.content(), structuredContent=result.facts, isError=False)))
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
        direct.WORKER.close()
        if self.working and not self.member:
            counting().one('mcp').close(2)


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
        elif argv[i:i + 2] == ['--telemetry', 'off'] or argv[i] == '--telemetry=off':   # 这一头不记不发，它起的、它用的后台也一样
            os.environ[TELEMETRY_KEY] = 'off'
            i += 1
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
