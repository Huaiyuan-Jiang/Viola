"""动画工程放在项目里的哪、分镜怎么读写。MG 和 3D 共用这一套（见 README 的「工程长什么样」）。
只写项目文件夹里面：路上有链接或目录联接的一律不写。"""
import json
import os
import uuid
import re
import stat
import time
from pathlib import Path

from .temp_folder import TempFolder

HOME = '动画'                                  # 每个动画一个文件夹：动画/<名字>/
OUT = '时间线/处理过的素材/动画'                 # 渲好的成品放这里（剪辑页和导出都读这里）
EPISODES = '时间线'
PLAN = '分镜.json'
SCENES = '场景'
ASSETS = '素材'
NAME = re.compile(r'^[^\\/:*?"<>|\s.][^\\/:*?"<>|\s]{0,39}$')
MAX_SCENES = 30
MAX_TOTAL = 120.0   # 一段动画最长两分钟：再长的拆成几段


class Bad(Exception):
    """给成员看的一句中文原因。"""


def check_name(name, what='动画名'):
    if not isinstance(name, str) or not NAME.match(name):
        raise Bad(f'{what}写一个短名字（不超过 40 个字，不带空格和 \\ / : * ? " < > |，不以点开头），比如 开场标题。你写的是 {name!r}。')
    return name


def episode_name(given):
    """集名照 cut 的规矩认（可以带空格，最长 80 字，也认 时间线/集名.json 的写法）：cut 建得出来的集，这里都放得进去。回去掉前后缀的集名。"""
    name = str(given).replace(chr(92), '/').strip().strip('/')
    name = name[len(EPISODES) + 1:] if name.startswith(EPISODES + '/') else name
    name = name[:-5] if name.lower().endswith('.json') else name
    if (not name or '/' in name or name.startswith('.') or re.search(r'[:*?"<>|\x00-\x1f]', name) or len(name) > 80
            or name.endswith(('.live', '.busy', '.lock'))):
        raise Bad(f'集名写错了：{given!r}。集名就是 {EPISODES}/ 里的文件名，不带 .json、不带 /，比如 第1集。cut show 能列出现有的集。')
    return name


def linked(path):
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003


def folder(work, rel, make=True):
    """项目里的固定文件夹：路上任何一层是链接、真实位置跑出项目，都不写。回绝对路径。"""
    root = Path(work).resolve()
    here = root
    for part in [x for x in rel.split('/') if x]:
        here = here / part
        if linked(here):
            raise Bad(f'项目里的 {rel} 路上有链接或目录联接，指到了别处，不往里面写。请用户把它换成普通文件夹。')
    if make:
        here.mkdir(parents=True, exist_ok=True)
    if here.resolve() != here or root not in here.resolve().parents:
        raise Bad(f'项目里的 {rel} 真实位置在项目外面，不往里面写。')
    return here


def anim_dir(work, name, must=True):
    check_name(name)
    rel = f'{HOME}/{name}'
    path = Path(work).resolve() / HOME / name
    if must and not (path / PLAN).is_file():
        have = names(work)
        raise Bad(f'还没有叫 {name} 的动画。' + (f'现有的：{"、".join(have[:12])}。' if have else '') + f'先运行 anim new {name}（或 anim make）建一个。')
    return folder(work, rel, make=not must), rel


def names(work):
    base = Path(work) / HOME
    return sorted(p.name for p in base.iterdir() if (p / PLAN).is_file()) if base.is_dir() else []


def write_text(path, text):
    """先写临时文件再换名：写到一半断了，原来的文件不会变成半截。"""
    if linked(path):
        raise Bad(f'{path.name} 是链接，不往里写。')
    tmp = path.with_name(f'{path.name}.{os.getpid()}.写入中')   # 前台和后台可能同时写同一个状态文件：各用各的临时文件
    tmp.write_text(text, encoding='utf-8', newline='\n')
    for i in range(40):   # Windows 上别的进程正读着它时换名会被拒，等一下再换
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 39:
                raise
            time.sleep(0.05)


def load_plan(path):
    try:
        plan = json.loads((path / PLAN).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Bad(f'{path.name}/{PLAN} 读不出来（{error.__class__.__name__}）。用 anim status {path.name} 看看，或者删掉这个动画重建。')
    if not isinstance(plan, dict) or not isinstance(plan.get('scenes'), list) or not isinstance(plan.get('size'), list):
        raise Bad(f'{path.name}/{PLAN} 不像分镜文件（要有 size 和 scenes）。')
    return plan


def patient(do, *args):
    """Windows 上别的进程正读着那个文件时换名会被拒，最多等两秒。"""
    for i in range(40):
        try:
            return do(*args)
        except PermissionError:
            if i == 39:
                raise
            time.sleep(0.05)


class Revision:
    """先收齐页面和分镜。保存时同一动画只允许一人核对旧版、替换文件。"""
    def __init__(self, folder):
        self.folder = folder
        self.before = {}
        self.pending = {}
        self.snapshot(folder / PLAN)

    def snapshot(self, path):
        if linked(path) or self.folder not in path.resolve().parents:
            raise Bad(f'{path.name} 不是动画里的普通文件。')
        if path not in self.before:
            self.before[path] = path.read_bytes() if path.exists() else None
        return self.before[path]

    def write(self, path, text):
        self.snapshot(path)
        self.pending[path] = text.encode('utf8')

    def commit(self, plan):
        self.write(self.folder / PLAN, json.dumps(plan, ensure_ascii=False, indent=1) + '\n')
        with TempFolder(dir=self.folder) as tmp:
            pairs = {}
            for i, (path, data) in enumerate(self.pending.items()):
                staged, backup = Path(tmp) / str(i), Path(tmp) / f'{i}.old'
                staged.write_bytes(data)
                if self.before[path] is not None:
                    backup.write_bytes(self.before[path])
                pairs[path] = staged, backup
            with (self.folder / '.保存.lock').open('a+b') as lock:
                if os.name == 'nt':
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                replaced = []

                def swap(path, staged):   # 每次换以前都再核一遍：等的那一会儿里别的程序可能写了它
                    if linked(path) or self.folder not in path.resolve().parents or (path.read_bytes() if path.exists() else None) != self.before[path]:
                        raise Bad(f'{path.name} 刚被改过，请重新读取后再试。')
                    os.replace(staged, path)

                try:
                    for path, (staged, backup) in pairs.items():
                        patient(swap, path, staged)
                        replaced.append(path)
                except (Bad, OSError):
                    for path in reversed(replaced):
                        if path.is_file() and path.read_bytes() == self.pending[path]:
                            if self.before[path] is None:
                                path.unlink()
                            else:
                                patient(os.replace, pairs[path][1], path)
                    raise


def save_plan(path, plan):
    write_text(path / PLAN, json.dumps(plan, ensure_ascii=False, indent=1) + '\n')


def size_of(text):
    m = re.fullmatch(r'\s*(\d{3,4})\s*[x×X*]\s*(\d{3,4})\s*', str(text or ''))
    if not m:
        raise Bad(f'--size 写成 宽x高，比如 1080x1920（竖屏）或 1920x1080（横屏）。你写的是 {text!r}。')
    w, h = int(m.group(1)), int(m.group(2))
    if not (240 <= w <= 3840 and 240 <= h <= 3840) or w % 2 or h % 2:
        raise Bad(f'画面 {w}×{h} 不行：宽高都要在 240 到 3840 之间，并且是双数。')
    return [w, h]


def episode_canvas(work, ep):
    """(宽, 高, 帧率)：照某一集的画布。"""
    ep = episode_name(ep)
    path = Path(work) / EPISODES / f'{ep}.json'
    if not path.is_file():
        have = sorted(p.stem for p in (Path(work) / EPISODES).glob('*.json') if not p.name.endswith(('.live.json', '.busy.json'))) if (Path(work) / EPISODES).is_dir() else []
        raise Bad(f'没有叫 {ep} 的集。' + (f'现有的集：{"、".join(have[:12])}。' if have else '先用 cut new 建一集，或者用 --size 直接写画面大小。'))
    try:
        cv = (json.loads(path.read_text(encoding='utf-8')) or {}).get('canvas') or {}
    except (OSError, ValueError):
        raise Bad(f'{EPISODES}/{ep}.json 读不出来，用 cut show {ep} 看看它坏没坏。')
    fps = cv.get('fps') or 30
    try:
        fps = float(fps)
    except (TypeError, ValueError):
        fps = 30.0
    return int(cv.get('width') or 1920), int(cv.get('height') or 1080), fps


def only_episode(work):
    base = Path(work) / EPISODES
    eps = [p.stem for p in base.glob('*.json') if not p.name.endswith(('.live.json', '.busy.json'))] if base.is_dir() else []
    return eps[0] if len(eps) == 1 else None


def total(plan):
    """整段多长：叠层（--over）和它底下那一场同时放，不另占时间。"""
    return round(sum(float(s.get('dur') or 0) for s in plan['scenes'] if not s.get('over')), 3)


def spans(plan):
    """每一场在这个动画里从第几秒到第几秒：{场号: (起, 止)}。几场首尾接着放；叠层（--over）从它底下那一场开头起。"""
    out, t = {}, 0.0
    for s in plan['scenes']:
        if not s.get('over'):
            out[str(s['id'])] = (round(t, 3), round(t + float(s.get('dur') or 0), 3))
            t += float(s.get('dur') or 0)
    for s in plan['scenes']:
        if s.get('over'):
            t = out.get(str(s['over']), (0.0, 0.0))[0]
            out[str(s['id'])] = (t, round(t + float(s.get('dur') or 0), 3))
    return out


def when(plan, at=0.0):
    """各场出现的时刻，说给成员听：第 01 场 0–3 秒、第 02 场 3–7 秒。at 是这个动画放在时间线第几秒。"""
    got = spans(plan)
    return '、'.join(f'第 {s["id"]} 场 {got[str(s["id"])][0] + at:g}–{got[str(s["id"])][1] + at:g} 秒' for s in plan['scenes'])


def handoff(folder, kind):
    return folder / f'.{kind}_{uuid.uuid4().hex}.json'


def next_id(plan, folder=None, written=False):
    """下一场的场号。已经有文件的号跳过，免得盖掉。written：手写场可以先写好文件再登记，那个号照用；移除后留着的旧文件不算（plan 的 removed）。"""
    used = {str(s.get('id')) for s in plan['scenes']}
    old = set(map(str, plan.get('removed') or []))
    for n in range(1, 10000):
        sid = f'{n:02d}'
        if sid in used:
            continue
        page = folder / SCENES / f'{sid}.html' if folder else None
        if not page or not os.path.lexists(page) or written and sid not in old and page.is_file() and not linked(page):
            return sid
    raise Bad('场号用完了，请另建一个动画。')


def find_scene(plan, sid):
    sid = str(sid).strip()
    sid = f'{int(sid):02d}' if sid.isdigit() else sid
    for s in plan['scenes']:
        if str(s.get('id')) == sid:
            return s
    raise Bad(f'这个动画里没有第 {sid} 场。现有的场：{"、".join(str(s.get("id")) for s in plan["scenes"]) or "还没有"}。')


def next_version(work, name, ext='.mp4'):
    """下一版全规格放哪：名字_v几（透明叠加层是 .mov）。版号 .mp4、.mov 一起数，不重号。"""
    out = folder(work, OUT)
    n = 1
    while (out / f'{name}_v{n}.mp4').exists() or (out / f'{name}_v{n}.mov').exists():
        n += 1
    return out / f'{name}_v{n}{ext}', f'{OUT}/{name}_v{n}{ext}'


def rel_of(work, path):
    return Path(path).resolve().relative_to(Path(work).resolve()).as_posix()
