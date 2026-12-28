"""照成员干活的真实环境，把常用的命令一条条走一遍，看苹果上哪些能用。只用标准库，不联网。

走的是真路：core 建项目、派活，假的 Claude Code（tools/mac/fake_cli/claude 那一套答话）被软件起起来，它在项目里照清单
（member_list.py）敲 `python .creator/…/tool.py …`，每条先问软件的把关程序，再像真的那样交给登录 shell 跑。

    包里的 python3 -B tools/mac/member_run.py --app /Applications/小薇.app/Contents/Resources/app --clip out/clip/试片.mp4 --out out/member

  --download   连要下模型的（本机转写）也试；不写就记「没试过」
  --only 字    只跑名字里有这几个字的（逗号隔开几个）；它前面要先做的（带「先」的）照跑
  --keep       试完留着项目文件夹（默认只删自己建的这一个）
  --minutes 6  全部最多几分钟；--each 60 每条最多几秒

结果：<out>/result.json、<out>/结果.md，几张能看的图和小文件抄在 <out>/产物/。没跑完时，成员的标准错误和软件对这件活的记录在 <out>/记录/。
退出码：清单走完了就是 0（哪条不能用看结果）；没走完是 1。
"""
import argparse
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAC, WIN = sys.platform == 'darwin', os.name == 'nt'
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
EP = '苹果试剪'
FAULT = '自己出了错'   # core/desk/desk.py 对插件出错的说法：退出码照样是 0，只能从话里认
OK, BAD, SKIP = '能用', '不能用', '没试过'


# ---------------------------------------------------------------- 公用

def save(path, value):
    tmp = Path(str(path) + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, path)


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def end_group(proc):
    """连它起过的一起停，只认自己起的这一个号。"""
    try:
        if WIN:
            subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], capture_output=True, creationflags=HIDE)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.kill()
        proc.wait(5)
    except (OSError, subprocess.SubprocessError):
        pass


def run(argv, seconds, cwd=None, env=None, shell=False):
    """(退出码或 None 表示到点停了, 说的话, 用时)。输出写进临时文件：留下的后台进程占着管道时也读得到头。"""
    began = time.monotonic()
    with tempfile.TemporaryFile() as log:
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, shell=shell, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=not WIN, creationflags=HIDE)
        except OSError as error:
            return 127, f'起不来：{error}', 0.0
        try:
            code = proc.wait(max(1, seconds))
        except subprocess.TimeoutExpired:
            end_group(proc)
            code = None
        log.seek(0)
        said = log.read().decode('utf-8', 'replace')
    return code, said.replace('\r\n', '\n').strip(), time.monotonic() - began


def one_line(text, most=160):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= most else text[:most] + '…'


# ---------------------------------------------------------------- 假成员：软件把它当 Claude Code 起起来

def stand_in():
    """tools/mac/fake_cli/claude 那一份：版本、登录、一轮轮的答话都照它，只换掉「这一轮干什么」。"""
    where = HERE / 'fake_cli' / 'claude'
    loader = importlib.machinery.SourceFileLoader('fake_claude', str(where))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader('fake_claude', loader))
    loader.exec_module(module)
    module.ARGS = sys.argv[1:]
    return module


class Both:
    """标准错误照样给软件，另留一份在结果里。"""

    def __init__(self, path):
        self.first, self.path = sys.stderr, path

    def write(self, text):
        self.first.write(text)
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(text)
        return len(text)

    def flush(self):
        self.first.flush()


def member():
    plan = load(os.environ.get('MEMBER_RUN_PLAN') or '', {})
    if not plan.get('out'):   # 清单还没交过来时，软件只来问版本和登录
        return stand_in().main()
    home = Path(plan['out'])
    (home / '记录').mkdir(parents=True, exist_ok=True)
    sys.stderr = Both(home / '记录' / '成员标准错误.txt')
    try:
        return member_work(plan, home)
    except BaseException:   # noqa: BLE001  从头到尾哪里错了都记下来
        sys.stderr.write(traceback.format_exc())
        raise


def member_work(plan, home):
    fake = stand_in()
    plain = fake.turn

    def turn(session, prompt, model):
        if len((load(home / 'result.json', {}) or {}).get('rows') or []) >= len(plan['rows']):   # 交活时软件退回来再问的那几轮：清单不重跑
            os.environ.update(FAKE_CLI_SAY='命令清单已经跑完，没有别的要改。', FAKE_CLI_FILE='文稿/回话.txt')
            return plain(session, prompt, model)
        began, last = time.time(), '清单上的命令都跑过了。'
        try:
            with open(home / '收到的话.txt', 'a', encoding='utf-8') as f:
                f.write(prompt + '\n\n========\n\n')
            fake.out(type='system', subtype='init', cwd=os.getcwd(), session_id=session, tools=['Read', 'Write', 'Edit', 'Bash'], mcp_servers=[], model=model,
                     permissionMode='bypassPermissions', apiKeySource='none', claude_code_version=fake.VERSION)
            fake.remember(session, prompt)
            Member(fake, session, prompt, plan).go()
        except Exception as error:   # noqa: BLE001  哪一步错了都记下来，这一轮照样收得了口
            sys.stderr.write(traceback.format_exc())
            last = f'清单没跑完：{type(error).__name__}：{error}'
        fake.out(type='assistant', session_id=session, parent_tool_use_id=None,
                 message=dict(id=f'msg_member_run_{int(began)}', type='message', role='assistant', model=model, content=[dict(type='text', text=last)],
                              usage=dict(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)))
        fake.out(type='result', subtype='success', is_error=False, duration_ms=int((time.time() - began) * 1000), num_turns=1, result=last, session_id=session,
                 stop_reason='end_turn', total_cost_usd=0, usage=dict(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0),
                 modelUsage={model: dict(inputTokens=1, outputTokens=1)})
    fake.turn = turn
    return fake.main()


class Member:
    def __init__(self, fake, session, prompt, plan):
        self.fake, self.session, self.plan = fake, session, plan
        self.out, self.work = Path(plan['out']), Path.cwd()
        told = re.search(r'python (\S+?)/tool\.py', prompt)
        self.kit = told[1] if told else next((p.parent.relative_to(self.work).as_posix() for p in self.work.glob('.creator/**/tool.py')), '.creator/kit')
        self.why, asks = '', fake.allowed
        self.rows = (load(self.out / 'result.json', {}) or {}).get('rows') or []   # 上一轮断了的接着往下跑
        self.now = load(self.out / '记录' / '跑到哪.json', {}) or {}
        self.names = self.now.get('names') or {}

        def allowed(*given):   # 没让做的原因记下来：结果里要写
            self.why = asks(*given)
            return self.why
        fake.allowed = allowed

    # ---- 命令交给 shell：照 Claude Code 的做法，苹果上是登录 zsh，先读软件给的 CLAUDE_ENV_FILE
    def shell(self, command, seconds):
        env = {k: v for k, v in os.environ.items() if not k.startswith('MEMBER_RUN_')}
        if WIN:
            sh = shutil.which('bash')
            return run([sh, '-c', command], seconds, env=env) if sh else run(command, seconds, env=env, shell=True)
        sh = env.get('SHELL') if (env.get('SHELL') or '').endswith(('zsh', 'bash')) else '/bin/zsh' if MAC else '/bin/bash'
        given = env.get('CLAUDE_ENV_FILE')
        return run([sh, '-lc', (f'. "{given}"; ' if given and os.path.isfile(given) else '') + command], seconds, env=env)

    # ---- 命令里的 {v0} {t0} 这些：现在时间线上第几个画面片段、文字片段的编号
    def fill(self, text):
        line = load(self.work / '时间线' / f'{EP}.json', {}) or {}
        ids = dict(kit=self.kit, ep=EP, py=f'python {self.kit}/tool.py', clip='素材/试片.mp4', **self.names)
        for track in sorted(line.get('tracks') or [], key=lambda t: not t.get('main')):   # 主轨先数
            kind = {'video': 'v', 'audio': 'a', 'text': 't'}.get(track.get('kind'), 'o')
            ids.setdefault(kind + 'track', track.get('id'))
            for one in sorted(track.get('clips') or [], key=lambda c: c.get('start') or 0):
                ids[f'{kind}{sum(1 for k in ids if re.fullmatch(kind + "[0-9]+", k))}'] = one.get('id')
        return re.sub(r'\{([a-z]+[0-9]*)\}', lambda m: str(ids.get(m[1]) or '没有这一段'), text)

    def files(self):
        """项目里现在有哪些文件：{相对路径: (大小, 时间)}。小工具自己的信箱不算。"""
        got, box = {}, self.kit.split('/')[0]
        for top, dirs, names in os.walk(self.work):
            rel = os.path.relpath(top, self.work).replace(os.sep, '/')
            dirs[:] = [d for d in dirs if d not in ('box', 'jobs', '__pycache__')]
            if rel == box and box != '.creator':
                continue
            for name in names:
                try:
                    info = os.stat(os.path.join(top, name))
                    got[name if rel == '.' else f'{rel}/{name}'] = info.st_size, info.st_mtime_ns
                except OSError:
                    pass
        return got

    def go(self):
        plan = self.plan
        for n, row in enumerate(plan['rows']):
            if n < len(self.rows):
                continue
            row, left = dict(row), plan['until'] - time.time()
            if self.now.get('n') == n:   # 上一轮就断在这一条
                self.add(row, BAD, '跑到这一条时这一轮断了，没等到结果', command=self.now.get('command') or row.get('cmd', ''))
            elif row.get('download') and not plan['download']:
                self.add(row, SKIP, row['download'])
            elif left < 3:
                self.add(row, SKIP, '总时间用完了，没轮到它')
            else:
                save(self.out / '记录' / '跑到哪.json', dict(n=n, command=row.get('cmd') or row.get('write'), names=self.names))
                try:
                    self.one(row, min(plan['long'] if row.get('download') else plan['each'], left))
                except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:   # 一条出岔子不连累后面的
                    sys.stderr.write(traceback.format_exc())
                    self.add(row, BAD, f'这份脚本自己出了错：{type(error).__name__}：{error}')
            save(self.out / 'result.json', dict(done=False, rows=self.rows))

    def add(self, row, state, why, **more):
        self.rows.append(dict(group=row['group'], name=row['name'], state=state, why=one_line(why), command=more.pop('command', row.get('cmd', '')), **more))

    def one(self, row, seconds):
        box, before = {}, self.files()
        if 'write' in row:   # 成员自己写文件：也先问把关的
            path, text = row['write'], row['text']

            def do():
                target = self.work / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding='utf-8')
                box.update(code=0, said='写好了', used=0.0)
                return 'File created successfully at: ' + str(target)
            command = f'写文件 {path}'
            self.fake.act(self.session, 'Write', dict(file_path=str(self.work / path), content=text), do)
        else:
            command = self.fill(row['cmd'])

            def do():
                box['code'], box['said'], box['used'] = self.shell(command, seconds)
                return f'[{box["code"]}] ' + box['said'][-1500:]
            if row.get('direct'):   # 不是成员敲的
                do()
            else:
                self.fake.act(self.session, 'Bash', dict(command=command, description=row['name']), do)
        after = self.files()
        new = [p for p, was in after.items() if before.get(p) != was]
        code, said = box.get('code'), box.get('said', '')
        made = [p for p in new if re.search(row['made'], p)] if row.get('made') else []
        for key, find in (row.get('keep') or {}).items():   # 后面的命令要用的：从回话或新文件里取
            hit = re.search(find, said) or next((m for p in new if (m := re.search(find, p))), None)
            if hit:
                self.names[key] = hit[1]
        state, why = self.judge(row, box, seconds, made)
        self.add(row, state, why, command=command, code=code, seconds=round(box.get('used', 0), 1), tail=said[-1500:], fresh=sorted(new)[:12],
                 files=[dict(path=p, size=after[p][0], what=what(self.work / p)) for p in made[:6]])
        for p in made[:2]:
            keep_copy(self.work / p, self.out / '产物', f'{len(self.rows):02d}_{row["name"]}')

    def judge(self, row, box, seconds, made):
        said = box.get('said', '')
        if 'code' not in box:
            return BAD, f'把关的程序没让做：{self.why}'
        if box['code'] is None:
            return BAD, f'{round(seconds)} 秒没跑完，停掉了'
        if FAULT in said:
            return BAD, said
        if row.get('skip_if') and (hit := re.search(row['skip_if'], said)):   # 缺要下载的东西：这条路走得到，差的是下载
            return SKIP, hit[0]
        if box['code'] not in row.get('codes', (0,)):
            lines = [x for x in said.splitlines() if x.strip()]
            return BAD, f'退出码 {box["code"]}：' + (' '.join(lines[:2]) if lines else '什么都没说')
        if row.get('made') and not made:
            return BAD, '没报错，但没有留下该有的文件：' + one_line(said, 90)
        broken = [p for p in made if what(self.work / p).startswith('坏的')]
        if broken:
            return BAD, f'留下的文件打不开：{broken[0]}'
        if row.get('want') and not re.search(row['want'], said):
            return BAD, '跑完了，结果里没有该有的内容：' + one_line(said, 90)
        if row.get('never') and (hit := re.search(row['never'], said)):
            return BAD, f'还读得出「{hit[0]}」：' + one_line(said, 90)
        if row.get('film') and (wrong := film_wrong(self.work / made[0], row['film'])):
            return BAD, wrong
        return OK, row.get('say') or '跑通了' + (f'，出了 {len(made)} 个文件' if made else '')


def film_wrong(path, wants):
    """成片量一遍：长度在范围里、有画面有声音。对就回 ''。"""
    code, said, _ = run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type', '-of', 'json', str(path)], 15)
    got = json.loads(said) if code == 0 and said.startswith('{') else {}
    kinds = {s.get('codec_type') for s in got.get('streams') or []}
    long = float((got.get('format') or {}).get('duration') or 0)
    if not wants[0] <= long <= wants[1]:
        return f'出来的片子 {long:.2f} 秒，应该在 {wants[0]} 到 {wants[1]} 秒之间'
    return '' if {'video', 'audio'} <= kinds else '出来的片子缺画面或声音'


def what(path):
    """一个文件看开头认得出是不是那种东西：空的、开头对不上的是坏的。"""
    try:
        size = path.stat().st_size
        with open(path, 'rb') as f:
            head = f.read(16)
    except OSError as error:
        return f'坏的：{error}'
    marks = {'.png': b'\x89PNG', '.jpg': b'\xff\xd8', '.zip': b'PK', '.docx': b'PK', '.xlsx': b'PK', '.pdf': b'%PDF', '.wav': b'RIFF'}
    mark, kind = marks.get(path.suffix.lower()), path.suffix.lower().lstrip('.')
    if not size:
        return '坏的：空文件'
    if mark and not head.startswith(mark) or kind in ('mp4', 'mov', 'm4a') and head[4:8] not in (b'ftyp', b'wide', b'mdat', b'moov', b'free'):
        return '坏的：开头不是这种文件'
    return f'{kind} {size / 1024:.0f} KB'


def keep_copy(path, folder, name):
    """给人看的：图、小片子、小文字抄一份，别的不抄（项目整个传回来太大）。"""
    most = 6 << 20 if path.suffix.lower() in ('.mp4', '.mov') else 2 << 20
    try:
        if path.is_file() and path.suffix.lower() in ('.png', '.jpg', '.mp4', '.mov', '.srt', '.otio', '.fcpxml', '.pdf', '.docx', '.xlsx') and path.stat().st_size <= most:
            folder.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r'[\\/:*?"<>|\s]+', '_', name)
            target = folder / f'{safe}{path.suffix.lower()}'
            shutil.copyfile(path, target if not target.exists() else folder / f'{safe}_2{path.suffix.lower()}')
    except OSError:
        pass


# ---------------------------------------------------------------- 不经成员、直接叫一个插件（先收起的功能只能这样试）

def plugin(app, argv):
    sys.path.insert(0, app)
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    from core.for_model import kit
    ctx = dict(work=os.getcwd(), scratch='.creator/scratch', max_width=2560, emit=lambda *a, **k: None, seat='owner', listed=True, job=None, title='用户', stopping=lambda: False,
               once=lambda *a, **k: (True, ''), heard=lambda: '', mates=lambda: {}, copyable=lambda text, *a: text, resume=lambda name, *a, **k: name, handoff=lambda name, *a, **k: name)
    got = kit.run_plugin(argv[0], argv[1:], ctx)
    text, code = got if isinstance(got, tuple) else (got, 0)
    print(text)
    return code


# ---------------------------------------------------------------- 起活的那一头

def program(app):
    """.app 里窗口那个程序；检出里是 node_modules 那一份。"""
    folder = app.parents[1] / 'MacOS'
    if folder.is_dir():
        return next((p for p in sorted(folder.iterdir()) if p.is_file() and os.access(p, os.X_OK)), None)
    named = app / 'shell' / 'node_modules' / 'electron' / 'dist' / ('electron.exe' if WIN else 'electron')
    return named if named.is_file() else None


def app_env(app, exe):
    """像从访达打开那样：PATH 只有系统那几个，再让软件自己的 mac-runtime.cjs 补齐。它起不来就照同一个规矩在这里拼。"""
    keep = ('HOME', 'USER', 'LOGNAME', 'SHELL', 'TMPDIR', 'LANG', 'APPDATA', 'LOCALAPPDATA', '__CF_USER_TEXT_ENCODING')
    if WIN:   # 只为在 Windows 上试这份脚本：用户目录换成自己的
        env = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE', 'ANTHROPIC', 'CREATOR_', 'GH_', 'GITHUB_'))}
        return dict(env, PATH=str(Path(sys.executable).parent) + ';' + env.get('PATH', ''), PYTHONUTF8='1'), '这台是 Windows，只试脚本本身'
    env = {k: os.environ[k] for k in keep if os.environ.get(k)}
    env['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'
    runtime = app / 'shell' / 'mac-runtime.cjs'
    if exe and runtime.is_file():
        js = 'require(process.argv[1]).prepare(process.env,process.argv[2]);process.stdout.write("@@"+JSON.stringify(process.env))'
        code, said, _ = run([str(exe), '-e', js, str(runtime), str(app)], 20, env=dict(env, ELECTRON_RUN_AS_NODE='1'))
        if code == 0 and '@@' in said:
            got = json.loads(said.split('@@', 1)[1])
            got.pop('ELECTRON_RUN_AS_NODE', None)
            return got, '软件自己的 mac-runtime.cjs 补的环境'
    home = Path(env.get('HOME') or Path.home())
    here = [str(p) for p in (app / 'runtime/python/bin', app / 'runtime/bin') if p.is_dir()]
    env.update(APPDATA=str(home / 'Library/Application Support'), LOCALAPPDATA=str(home / 'Library/Application Support/小薇/本机'), LANG=env.get('LANG') or 'zh_CN.UTF-8',
               PATH=':'.join([*here, str(Path(sys.executable).parent), env['PATH'], '/opt/homebrew/bin', '/usr/local/bin']), PYTHONDONTWRITEBYTECODE='1')
    return env, '自己拼的环境（mac-runtime.cjs 没起来）'


def stand_in_file(folder):
    """软件要的是一个能执行的程序：写一个小壳，指回这份脚本。"""
    if WIN:
        path = folder / 'claude.cmd'
        path.write_text(f'@"{sys.executable}" -B -X utf8 "{Path(__file__).resolve()}" --as-member %*\r\n', encoding='utf-8')
    else:
        path = folder / 'claude'   # 登录文件夹不能也叫这个名字：同一处既是文件又是文件夹，成员一开口就断
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B -X utf8 "{Path(__file__).resolve()}" --as-member "$@"\n', encoding='utf-8')
        path.chmod(0o755)
    return path


def write_report(out, result):
    rows = result['rows']
    count = {s: sum(r['state'] == s for r in rows) for s in (OK, BAD, SKIP)}
    lines = ['# 成员常用的命令，在这台机器上走了一遍', '',
             f'{result["machine"]}，{result["at"]}。一共 {len(rows)} 条：能用 {count[OK]}，不能用 {count[BAD]}，没试过 {count[SKIP]}。',
             f'环境：{result["env"]}。成员是假的 AI 程序，命令和小工具是真的。', f'这件活在软件里的收场：{result["job"]}', '',
             '| 功能 | 能用或不能用 | 原因 |', '|---|---|---|']
    for r in rows:
        why = r['why'] + (f'（{r["seconds"]} 秒）' if r.get('seconds') else '')
        lines.append(f'| {r["group"]}：{r["name"]} | {r["state"]} | {why.replace("|", "/")} |')
    if count[BAD]:
        lines += ['', '## 不能用的', '']
        for r in rows:
            if r['state'] == BAD:
                lines += [f'### {r["group"]}：{r["name"]}', '', '```', '$ ' + r['command'], (r.get('tail') or r['why'])[-1200:].replace('```', "'''"), '```', '']
    (out / '结果.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return count


def main():
    p = argparse.ArgumentParser(description='照成员的真实环境跑一遍常用命令')
    p.add_argument('--app', required=True)
    p.add_argument('--clip', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--download', action='store_true')
    p.add_argument('--only', default='')
    p.add_argument('--keep', action='store_true')
    p.add_argument('--minutes', type=float, default=6)
    p.add_argument('--each', type=float, default=60)
    a = p.parse_args()
    from member_list import FILES, PLUGINS, ROWS
    app, clip, out = Path(a.app).resolve(), Path(a.clip).resolve(), Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    [(out / name).unlink(missing_ok=True) for name in ('result.json', '收到的话.txt', '假成员.jsonl', '结果.md')]
    shutil.rmtree(out / '记录', ignore_errors=True)
    (out / '记录').mkdir()
    if not clip.is_file():
        sys.exit(f'没有试片：{clip}（先跑 bash tools/mac/make_clip.sh）')
    began, exe = time.monotonic(), program(app)
    env, how = app_env(app, exe)
    if env.get('PATH') and not WIN:
        os.environ['PATH'] = env['PATH']   # 这份脚本自己也要用 ffprobe

    stamp = time.strftime('%m%d%H%M%S')
    top = (Path.home() / 'Movies' if MAC else out) / f'成员走查_{stamp}'   # 和用户的项目一样放在「影片」里
    folder, temp = top / '苹果 走查', Path(tempfile.mkdtemp(prefix='member_run_'))   # 名字里带空格：用户常这样起
    (folder / '素材').mkdir(parents=True)
    shutil.copyfile(clip, folder / '素材' / '试片.mp4')
    for name, text in FILES.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding='utf-8')
    words = [w for w in a.only.split(',') if w]
    rows = [dict(r, cmd=r.get('cmd', '').replace('{direct}', f'"{sys.executable}" -B -X utf8 "{Path(__file__).resolve()}" --plugin "{app}"'))
            for r in ROWS if not words or r.get('first') or any(w in r['name'] or w in r['group'] for w in words)]
    most = a.minutes * 60
    env.update(CREATOR_BASES='real', CREATOR_CLAUDE=str(stand_in_file(temp)), CLAUDE_CONFIG_DIR=str(temp / '登录'), MEMBER_RUN_PLAN=str(temp / 'plan.json'),
               CREATOR_TELEMETRY='off', PYTHONDONTWRITEBYTECODE='1', FAKE_CLI_LOG=str(out / '假成员.jsonl'))
    if exe:   # 窗口起后台时交的就是这个（shell/main.cjs）
        env['CREATOR_CUT_APP'] = json.dumps([str(exe)] if (app.parents[1] / 'MacOS').is_dir() else [str(exe), str(app / 'shell')], ensure_ascii=False)
    result = dict(done=False, rows=[], job='没开成工', env=how, machine=machine(), at=time.strftime('%Y-%m-%d %H:%M:%S'), project=str(folder))
    code, said, used = run([sys.executable, '-B', '-m', 'core', 'project', str(folder), '--base', 'claude', '--model', 'sonnet', '--trade', '剪辑', '--plugins', ','.join(PLUGINS)], 40, cwd=app, env=env)
    result['made_project'] = dict(code=code, seconds=round(used, 1), said=said[-600:])
    until, done = time.time() + most - (time.monotonic() - began) - 20, -1
    save(temp / 'plan.json', dict(out=str(out), rows=rows, download=a.download, each=a.each, long=max(a.each, 240), until=until))
    result['asked'] = []
    while code == 0 and done < len(result['rows']) < len(rows) and (not result['asked'] or time.time() < until - 5):   # 断了、又往前走了的，再叫它接着跑
        done = len(result['rows'])
        code, said, used = run([sys.executable, '-B', '-m', 'core', 'ask', str(folder), '--', '把清单上的命令一条条跑一遍' if not done else '接着把剩下的跑完'],
                               until - time.time() + 30, cwd=app, env=env)
        result['rows'] = (load(out / 'result.json', {}) or {}).get('rows') or []
        try:
            answer = json.loads(said[said.index('{'):])
        except ValueError:
            answer = {}
        result['job'] = one_line(f'{answer.get("status")}，{answer.get("why") or answer.get("reply")}' if answer else '到点还没收工，停掉了' if code is None else said[-300:] or f'退出码 {code}，什么都没说', 300)
        result['asked'].append(dict(code=code, seconds=round(used, 1), said=said[-1500:], rows=len(result['rows'])))
        if code is None:
            run([sys.executable, '-B', '-m', 'core', 'cancel', str(folder)], 20, cwd=app, env=env)
        else:
            code = 0
    ran = len(result['rows'])
    if not result['asked']:
        result['job'] = '项目没建成：' + one_line(said, 300)
    if ran < len(rows):
        keep_records(folder, out / '记录')
        result['rows'] += [dict(group=r['group'], name=r['name'], state=SKIP, why='成员这一轮断了，没轮到它', command=r.get('cmd', '')) for r in rows[ran:]]
    result.update(done=True, seconds=round(time.monotonic() - began, 1))
    save(out / 'result.json', result)
    write_report(out, result)
    shutil.rmtree(temp, ignore_errors=True)
    if not a.keep:
        unlock(top)
        shutil.rmtree(top, ignore_errors=True)
    print((out / '结果.md').read_text(encoding='utf-8'))
    return 0 if ran == len(rows) else 1


def keep_records(folder, to):
    """没跑完时，软件自己对这件活的记录抄一份：每件活那一层的小文字文件，大的和下面的文件夹不抄。"""
    for path in sorted((folder / '.creator' / 'jobs').glob('*/*')):
        try:
            if path.is_file() and path.suffix in ('.json', '.jsonl', '.txt', '.sh', '.log') and path.stat().st_size < 512 << 10:
                (to / path.parent.name).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, to / path.parent.name / path.name)
        except OSError:
            pass


def unlock(top):
    """试片会被软件设成只读，删自己建的文件夹以前先解开。"""
    for folder, _, names in os.walk(top):
        for name in names:
            try:
                os.chmod(os.path.join(folder, name), 0o600)
            except OSError:
                pass


def machine():
    import platform
    return f'macOS {platform.mac_ver()[0]}（{platform.machine()}）' if MAC else f'{platform.system()} {platform.release()}（{platform.machine()}）'


if __name__ == '__main__':
    if sys.argv[1:2] == ['--as-member']:
        del sys.argv[1]
        sys.exit(member())
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8', errors='backslashreplace')
    if sys.argv[1:2] == ['--plugin']:
        sys.exit(plugin(sys.argv[2], sys.argv[3:]))
    sys.path.insert(0, str(HERE))
    sys.exit(main())
