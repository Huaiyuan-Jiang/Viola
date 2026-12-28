"""assets：项目素材的索引。找素材、查重复、查来源和提示词、查哪些没在剪辑工程里用过、记备注、登记项目外的素材位置。"""
import contextlib
import hashlib
import json
import os
import re
import sys
import time
import uuid
from functools import cached_property
from pathlib import Path

from . import by_kind, content, manage, meta, proxy

BUDGET = 100        # 一次 scan、一次 unused 最多花这么多秒，没做完的照实说，下次接着做
SKIP_DIRS = {'.creator', '.git', 'node_modules', '__pycache__', '.venv', 'venv'}
USAGE = """用法：
  assets scan                     给项目文件夹和登记过的位置建索引（只读，增量）
  assets find 词 [词…]            按文件名、路径、提示词、录音和文档转出的文字、备注找，多个词都要对上
  assets dupes                    内容一样的文件
  assets unused                   哪些素材在项目里能读的剪辑工程中没被用到
  assets info 文件                一份素材已知的全部：尺寸时长、来源、提示词、重复、被哪个工程用、哪件活改过
  assets note 文件 "备注"         记来源、授权、好坏这类事；按内容认文件，改名挪位置还在
  assets look [文件… | --all]     量画面（亮暗、颜色、绿植蓝天、人脸人数、特写、动得多少），以后 find 夜景、find 人 户外 按画面找
  assets star 文件… [--off]       加星收藏素材；assets stars 看全部加星的；assets find 词 --starred 只在加星的里找
  assets roots                    看用户登记的项目外素材位置（只读，不复制；登记和去掉只能由用户在窗口里做）
  assets lineage 文件 [--json]    一份素材的来历：模型、提示词、参考图、审片意见、入选与否、备注、哪几件活改过（加 --json 给界面和程序读）
"""+ manage.USAGE + chr(10) + by_kind.USAGE + chr(10) + proxy.USAGE
KINDS = dict(video='视频', audio='声音', image='图片', doc='文档', other='其他')


def run(args, ctx):
    work = Path(ctx['work']).resolve()
    scratch = work / ctx.get('scratch', 'scratch')
    home = work / ctx.get('data', Path(ctx.get('scratch', 'scratch')) / 'assets')
    # material 插件转出的文字在哪：核心给了长期数据目录时，各插件在同一层各有一个以插件名命名的目录；没给时在草稿目录下
    heard = [scratch / 'material'] + ([(work / ctx['data']).parent / 'material'] if ctx.get('data') else [])
    if not args or args[0] in ('help', '-h', '--help'):
        return USAGE, 0 if args else 1
    command, rest = args[0], args[1:]
    try:
        store = Store(work, home, scratch, heard)
        if command == 'find' and '--starred' in rest:   # 只在加星的里找
            return content.find_starred(store, [x for x in rest if x != '--starred'])
        actions = dict(scan=lambda: store.scan(ctx.get('emit')), find=lambda: by_kind.find(store, rest) if any(x == '--type' or x.startswith('--type=') for x in rest) else store.find(rest),
                       look=lambda: content.look(store, rest), star=lambda: content.star(store, rest), stars=lambda: content.list_stars(store),
                       list=lambda: by_kind.listing(store, rest), dupes=store.dupes,
                       unused=store.unused, info=lambda: store.info(rest), note=lambda: store.note(rest),
                       roots=lambda: store.roots_command(rest), lineage=lambda: lineage_command(work, home, rest), proxy=lambda: proxy.run(rest, work, ctx),
                       **{c: (lambda c=c: store.manage(c, rest, ctx)) for c in ('groups', 'group', 'rename', 'delete')})
        if command in actions:
            return actions[command]()
    except (Bad, manage.Bad, by_kind.Bad, proxy.Bad, content.Bad) as error:
        return str(error), 1
    except Exception as error:   # 最后一道：没想到的错也要变成一句人话，不能让整次调用崩掉
        return f'assets 插件出错了（{type(error).__name__}: {error}），这次没做成。', 1
    return f'没有 {command} 这个子命令。\n{USAGE}', 1


NOTE_MOST = 2000   # 一条备注最多多少字
MADE = ('后期/', '导出/', '时间线/')   # 软件自己做出来、放在这几处的文件：assets unused 不把它们报成没用到的素材


class Bad(Exception):
    pass


FIRST = re.compile(r'提示词|prompt|任务|job|模型|model|服务|service|同意|参考|ref', re.I)
ORIGIN = ('文字块.', 'XMP.', 'C2PA', '标签.')   # 文件里记着来源或提示词的几类；尺寸、时长、帧率不算来源


def side_lines(name, text):
    """旁车是 JSON 对象时逐项列，来历相关的（提示词、模型、哪件活、谁同意的）排前面；不是就整段给。都不截短。"""
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        return [f'  旁车 {name}：{text}']
    keys = sorted(value, key=lambda k: not FIRST.search(str(k)))
    show = lambda v: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return [f'  旁车 {name}：'] + [f'    {k}：{show(value[k])}' for k in keys]


def _why(error):
    if isinstance(error, PermissionError):
        return '没有权限读'
    if isinstance(error, FileNotFoundError):
        return '找不到（可能被移走、删了，或者盘没插上）'
    return f'读不了：{type(error).__name__}'


LINEAGE_KEYS = dict(   # 旁车文件里各项可能叫的名字：gen 插件写中文名，别的出图工具多写英文名；先找到的算
    model=('model', '模型', 'model_name', 'Model'),
    prompt=('prompt', '提示词', 'Prompt', 'positive_prompt'),
    refs=('refs', '参考', 'references', 'reference_images', '参考图', '参考素材'),
    reviews=('reviews', '审片意见', '评审', 'review', '审片'),
    picked=('picked', '入选', '选中', 'selected'))
YES, NO = {'true', 'yes', 'y', '1', '是', '入选', '选中', 'picked', 'selected'}, {'false', 'no', 'n', '0', '否', '落选', '未入选', '没入选'}
JOB_SCAN = 200   # 最多看最近这么多件活的记录


def user_folder():
    """用户自己的数据文件夹，按核心写在 CREATOR_USER_DIR 里的那个（软件的桌子总会设好它），不在任何项目里；没写就是 None。"""
    given = os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(given) if given and Path(given).is_absolute() else None


def _roots_file(work):
    return user_folder() / '素材位置' / (hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24] + '.json')


def approved_roots(work):
    """用户登记的项目外素材位置（绝对路径）：存在用户自己的文件夹里，扫描和查来历用的是同一份。项目里的 roots.json 不再算数：
    项目里的文件 AI 改得了，不能由它决定插件能读项目外的哪里。"""
    value = _read_json(_roots_file(work), []) if user_folder() else []
    return [r for r in value if isinstance(r, str) and Path(r).is_absolute()]


def approve_root(work, place, add=True):
    """宿主（用户自己的窗口）登记或去掉一个项目外的素材位置；AI 用的 assets 命令调不到这里。返回登记后的清单。"""
    work = Path(work).resolve()
    if user_folder() is None:
        raise Bad('没有用户自己的数据文件夹（CREATOR_USER_DIR），登记不了项目外的位置。')
    place = str((work / place).resolve())
    roots = approved_roots(work)
    if add:
        if not Path(place).is_dir():
            raise Bad(f'{place} 不是一个文件夹。')
        if Path(place).is_relative_to(work):
            raise Bad('这个位置在项目文件夹里面，本来就会扫，不用登记。')
        roots = sorted(set(roots) | {place})
    else:
        roots = [r for r in roots if Path(r) != Path(place)]
    path = _roots_file(work)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'{path.name}.{os.getpid()}.part')
    temp.write_text(json.dumps(roots, ensure_ascii=False), encoding='utf-8')
    temp.replace(path)
    return roots


def _home(work, home):
    """备注和登记位置存在哪：核心给了就用给的；没给时先找长期数据目录，再找草稿目录（和 run 里没给 data 时一样）。"""
    if home:
        return Path(home)
    options = [work / '.creator' / 'plugins' / 'assets', work / 'scratch' / 'assets']
    return next((h for h in options if (h / 'notes.json').is_file() or (h / 'roots.json').is_file()), options[-1])


def _read_json(path, empty):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return empty
    return value if isinstance(value, type(empty)) else empty


def _inside(work, given, extra=()):
    """给的位置必须落在项目文件夹或登记过的素材位置里（符号链接、.. 都按真实位置算）；落在外面的不查。"""
    if not isinstance(given, str) or not given.strip() or '\x00' in given:
        raise Bad('要给一个素材文件，例如 assets lineage 素材/镜头01.mp4')
    try:
        path = (work / given.strip()).resolve()
        allowed = meta.fixed_roots(work, [r for r in extra if isinstance(r, str)])   # a registered place swapped for a link since is not one
    except (OSError, ValueError):
        raise Bad(f'{given} 不是一个能用的位置。')
    if not any(path == a or path.is_relative_to(a) for a in allowed):
        raise Bad(f'{given} 在项目文件夹和登记的素材位置之外，不查它的来历。路径相对项目文件夹写。')
    _not_internal(work, path, given)
    return path


def _not_internal(work, path, given):
    """落在 .creator 里（.creator/scratch 除外）：软件自己的内部文件，不查它的来历、不记备注。"""
    if Path(path).is_relative_to(work):
        parts = Path(path).relative_to(work).parts
        if parts and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch'):
            raise Bad(f'{given} 在 .creator 里，是软件自己的内部文件，不读也不记（.creator/scratch 除外）。')


def _shown(work, text):
    """绝对路径落在项目里的写成相对位置，别的原样。"""
    try:
        path = Path(text)
        if path.is_absolute() and path.resolve().is_relative_to(work):
            return path.resolve().relative_to(work).as_posix()
    except (OSError, ValueError):
        pass
    return text


def jobs_for(work, key):
    """项目记录里哪几件活改过它：[{job, seat, model, status}]（只读软件记下的改动清单，最近 JOB_SCAN 件；按真实位置在项目外的记录不读）。"""
    out = []
    folders = sorted((work / '.creator' / 'jobs').glob('*/result.json'), key=lambda p: (len(p.parent.name), p.parent.name))
    for result in folders[-JOB_SCAN:]:
        if not meta.within(result, [work]):
            continue
        try:
            r = json.loads(result.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        changed = r.get('changed') if isinstance(r, dict) else None
        if isinstance(changed, list) and key in {_shown(work, str(c)).replace('\\', '/') for c in changed}:
            out.append(dict(job=result.parent.name, seat=str(r.get('seat') or ''), model=str(r.get('model') or ''), status=str(r.get('status') or '')))
    return out


def _notes(table, sha, key):
    """备注：按内容指纹认的，加上记备注时位置就是这里的；同一条只算一次。"""
    mine = list(table.get(sha) or []) if sha else []
    mine += [n for ns in table.values() if isinstance(ns, list) for n in ns if isinstance(n, dict) and n.get('file') == key]
    out, seen = [], set()
    for n in mine:
        if isinstance(n, dict) and (n.get('text'), n.get('at')) not in seen:
            seen.add((n.get('text'), n.get('at')))
            out.append(dict(text=str(n.get('text', '')), at=str(n.get('at', ''))))
    return out


def _text(value):
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (list, tuple)):
        return '\n'.join(str(v) for v in value if v not in (None, '')) or None
    if isinstance(value, dict):
        named = next((value[k] for k in ('name', 'id', '名字') if isinstance(value.get(k), str) and value[k].strip()), None)
        return named or json.dumps(value, ensure_ascii=False)
    return None if value is None else str(value)


def _picked(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    word = str(value).strip().lower()
    return True if word in YES else False if word in NO else None   # 认不出的不猜


def _reviews(value):
    items = value if isinstance(value, list) else [value]
    return [v if isinstance(v, dict) else dict(text=str(v).strip()) for v in items if v not in (None, '') and str(v).strip()]


def _refs(work, value):
    out = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            item = next((item[k] for k in ('path', '文件', 'file', 'rel', 'name') if isinstance(item.get(k), str) and item[k].strip()), None)
        if isinstance(item, (str, int, float)) and not isinstance(item, bool) and str(item).strip():
            out.append(_shown(work, str(item).strip()))
    return out


def _from_metadata(found):
    """文件自己身上的来源：A1111 一类写在 PNG 的 parameters 文字块里（第一段是提示词，Model: 在参数行）、纯文字的 prompt 块、XMP 描述、媒体标签。"""
    model = prompt = None
    params = found.get('文字块.parameters')
    if isinstance(params, str) and params.strip():
        prompt = re.split(r'\nNegative prompt:|\nSteps:', params, maxsplit=1)[0].strip() or None
        named = re.search(r'\bModel: ([^,\n]+)', params)
        model = named.group(1).strip() if named else None
    for name in ('文字块.prompt', '文字块.Description', 'XMP.描述', '标签.description', '标签.comment'):
        value = found.get(name)
        if not prompt and isinstance(value, str) and value.strip() and not value.lstrip().startswith(('{', '[')):   # 工作流 JSON 不是提示词
            prompt = value.strip()
    return model, prompt


def lineage(work, rel_path, home=None):
    """一份素材的来历，整理成固定形状的字典（界面和程序读这个）：
    {file, exists, kind, size_bytes, mtime, model, prompt, refs, reviews, picked, notes, jobs, sidecar}。
    只读，不建索引、不联网。素材不在、没有旁车文件、文件头读不了都不抛错：对应的项是 None 或空表，exists 写实情。
    位置落在项目文件夹和登记过的素材位置之外的，抛 Bad（文字是给用户和 AI 看的）。
    model、prompt 先取旁车文件，再取文件自己身上的；refs、reviews、picked 只来自旁车文件，没写就是空表或 None，不猜。
    mtime 是 Unix 秒。notes 来自备注文件，按内容认，改名挪位置还在。jobs 来自 .creator/jobs 里各件活的改动清单。"""
    work = Path(work).resolve()
    home = _home(work, home)
    allowed = meta.fixed_roots(work, approved_roots(work))   # the same fence for the asset and every file read for it, as real places
    path = _inside(work, rel_path, approved_roots(work))
    key = path.relative_to(work).as_posix() if path.is_relative_to(work) else path.as_posix()
    out = dict(file=key, exists=False, kind=meta.kind(path), size_bytes=None, mtime=None, model=None, prompt=None, refs=[],
               reviews=[], picked=None, notes=[], jobs=jobs_for(work, key), sidecar={})
    if not path.is_file():
        out['notes'] = _notes(_read_json(home / 'notes.json', {}), None, key)   # 文件没了，只能按记备注时的位置认
        return out
    try:
        stat = path.stat()
        out.update(exists=True, size_bytes=stat.st_size, mtime=int(stat.st_mtime))
    except OSError:
        return out
    found = {}
    if out['kind'] in ('image', 'video', 'audio'):
        try:
            found = meta.read_meta(path, stat.st_size)
        except Exception:   # 文件头截断或格式不对：照样给出别的，不抛
            found = {}
        if out['kind'] != 'image':
            found.update(meta.probe(path))
    try:
        raw = meta.sidecars(path, allowed, parsed=True)   # JSON parsed whole (2 MB at most) before anything is cut for display
    except OSError:
        raw = {}
    sources = [v for v in raw.values() if isinstance(v, dict)]
    for name, value in raw.items():
        if isinstance(value, (dict, list)):
            whole = json.dumps(value, ensure_ascii=False)
            out['sidecar'][name] = value if len(whole) <= meta.CAP else meta.capped(whole, f'旁车文件 {name} ')
        else:
            try:
                value = json.loads(value)
            except ValueError:
                value = None
            out['sidecar'][name] = value if isinstance(value, (dict, list)) else raw[name]
            sources += [value] if isinstance(value, dict) else []
    pick = lambda field: next((v for src in sources for k in LINEAGE_KEYS[field] if (v := src.get(k)) not in (None, '', [], {})), None)
    model, prompt = _from_metadata(found)
    out['model'] = _text(pick('model')) or model
    out['prompt'] = _text(pick('prompt')) or prompt
    out['refs'] = _refs(work, pick('refs') or [])
    out['reviews'] = _reviews(pick('reviews') or [])
    said = pick('picked')
    out['picked'] = None if said is None else _picked(said)
    try:
        sha = meta.fingerprint(path, stat.st_size)
    except OSError:
        sha = None
    out['notes'] = _notes(_read_json(home / 'notes.json', {}), sha, key)
    return out


def lineage_text(info):
    """lineage 的结果写成给人看的中文几行；没有的项写「没记」，不留空。"""
    kinds = KINDS.get(info['kind'], '文件')
    if not info['exists']:
        lines = [f'{info["file"]}：这个文件不在（可能被移走、改名或删了）。']
    else:
        when = time.strftime('%Y-%m-%d %H:%M', time.localtime(info['mtime']))
        lines = [f'{info["file"]}：{kinds}，{info["size_bytes"] / 1024 ** 2:.1f} MB，修改于 {when}']
    lines.append(f'  生成模型：{info["model"] or "没记"}')
    lines.append('  提示词：' + (info['prompt'].replace('\n', '\n    ') if info['prompt'] else '没记'))
    lines.append('  参考素材：' + ('、'.join(info['refs']) if info['refs'] else '没有'))
    if info['reviews']:
        lines.append(f'  审片意见（{len(info["reviews"])} 条）：')
        lines += [f'    - {r.get("text") or json.dumps(r, ensure_ascii=False)}' for r in info['reviews']]
    else:
        lines.append('  审片意见：没有')
    lines.append('  入选状态：' + ('已入选' if info['picked'] else '没入选' if info['picked'] is False else '没记'))
    lines += [f'  备注（{n["at"]}）：{n["text"]}' for n in info['notes']] or ['  备注：没有']
    lines += [f'  第 {j["job"]} 件活改过它（{j["seat"]}，{j["model"]}）' for j in info['jobs']] or ['  哪件活改过它：没有记录']
    lines.append('  旁车文件：' + ('、'.join(info['sidecar']) if info['sidecar'] else '没有，来历只能从文件自己身上读，读不到的项就是没记'))
    return '\n'.join(lines)


def lineage_command(work, home, rest):
    flags = [a for a in rest if a.startswith('--')]
    args = [a for a in rest if not a.startswith('--')]
    as_json = '--json' in flags
    try:
        if len(args) != 1 or set(flags) - {'--json'}:
            raise Bad('写法：assets lineage 文件 [--json]，例如 assets lineage 素材/镜头01.mp4 --json')
        info = lineage(work, args[0], home)
    except Bad as error:
        return (json.dumps(dict(error=str(error)), ensure_ascii=False) if as_json else str(error)), 1
    return (json.dumps(info, ensure_ascii=False, indent=1) if as_json else lineage_text(info)), 0


class Store:
    def __init__(self, work, home, scratch, heard=()):
        self.work, self.home, self.scratch, self.heard = work, home, scratch, list(heard)
        self.index = self._load('index.json', {}, cache=True)   # 「位置键」-> 一条记录

    @cached_property
    def notes(self):   # 内容指纹 -> [备注]；用到时才读
        return self._load('notes.json', {})

    @cached_property
    def roots(self):   # 用户登记的项目外素材位置（绝对路径），见 approved_roots
        return approved_roots(self.work)

    @cached_property
    def allowed(self):   # every file read for an asset stays inside these: real places fixed when it starts (a root swapped for a link is none)
        return meta.fixed_roots(self.work, self.roots)

    def _load(self, name, empty, cache=False):
        """只有文件还不存在才当成空的。读不了就停下说清楚，免得随后用空表把用户记的东西盖掉。
        索引例外：内容坏了就当空的重扫，它里面没有用户写的东西。"""
        try:
            value = json.loads((self.home / name).read_text(encoding='utf-8'))
            if not isinstance(value, type(empty)):   # 是合法的 JSON，但不是一张表（比如 [] 或 null），一样算坏了
                raise ValueError(name)
            return value
        except FileNotFoundError:
            return empty
        except ValueError:
            if cache:
                return empty
            why = '内容坏了'
        except OSError as error:
            why = _why(error)
        mine = '' if cache else '里面是用户记的备注或登记的位置，'
        raise Bad(f'{self.key(self.home / name)} 读不了（{why}），这次什么都没改。{mine}请用户看一下这个文件，不要自己删它或改它。')

    def _save(self, name, value):
        self.home.mkdir(parents=True, exist_ok=True)
        temp = self.home / f'{name}.{uuid.uuid4().hex}.part'   # 核心在同一个进程里用多个线程同时调插件，临时名每次都不一样
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=0), encoding='utf-8')
        temp.replace(self.home / name)

    def key(self, path):
        path = path.resolve()
        return path.relative_to(self.work).as_posix() if path.is_relative_to(self.work) else path.as_posix()

    def locate(self, given):
        if not given:
            raise Bad('要给一个文件，例如 assets info 素材/镜头01.mp4')
        path = (self.work / given).resolve()
        if not path.is_file():
            raise Bad(f'找不到 {given}。路径相对项目文件夹写，项目外的写完整路径。')
        if not meta.within(path, self.allowed):   # 按真实位置算：链接指到外面的、写了外面整条路径的，一样不读不记
            raise Bad('这个文件不在项目文件夹或已登记的素材目录里，不能读取或记备注。')
        _not_internal(self.work, path, given)
        return path

    # ---- 建索引

    def walk(self, roots, blocked):
        """项目里的文件。读不了的文件夹（包括找不到的登记位置）记进 blocked：[(文件夹, 原因)]。"""
        seen = set()   # real places already walked: two registered names that now point to the same place are walked once
        for root in roots:
            real = meta._real(root)   # its own path swapped for a link or a junction (even to another allowed place) is not walked
            if real is None or not meta.within(real, self.allowed):   # a registered place that is no longer where the user registered it
                blocked.append((Path(root), '登记的位置被换成了指到别处的链接或联接，没有扫'))
                continue
            if os.path.normcase(str(real)) in seen:
                continue
            seen.add(os.path.normcase(str(real)))
            for folder, dirs, files in os.walk(root, onerror=lambda e: blocked.append((Path(e.filename or root), _why(e)))):
                here = Path(folder)
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith('.') and not meta.linked(here / d)   # never into a link or a junction
                           and meta.within(here / d, self.allowed) and (here / d).resolve() not in (self.home.resolve(), self.scratch.resolve())]
                if sys.platform == 'darwin' and (here / '.creator').is_dir():
                    dirs[:] = [d for d in dirs if d != '原片备份']   # 项目最外层的这个是软件替用户留的旧样子（core/gate/originals.py），不当素材
                for name in files:
                    if not name.startswith(('.', '~$')):
                        yield here / name

    def entry(self, path, stat, sides):
        e = dict(size=stat.st_size, mtime=int(stat.st_mtime), mtime_ns=stat.st_mtime_ns, sides=sides, kind=meta.kind(path))
        if e['kind'] != 'other' or meta.is_project(path):
            e['sha'] = meta.fingerprint(path, stat.st_size)
            if e['kind'] in ('image', 'video', 'audio'):
                try:
                    e['meta'] = meta.read_meta(path, stat.st_size)
                except OSError:
                    raise
                except Exception:   # 文件头截断或格式不对：照样进索引（按名字找得到、能查重复），只是尺寸和来源没读出来
                    e['meta'] = {'注意': '文件头不完整或格式不对，尺寸和文件里记的来源没读出来'}
                if e['kind'] in ('video', 'audio'):
                    e['meta'].update(meta.probe(path))
                e['sidecar'] = meta.sidecars(path, self.allowed)
                e['generated'] = meta.generated_hint(e['meta'], e['sidecar'])
        return e

    def prefix(self, folder):
        """这个文件夹下面的记录的位置键前缀；项目文件夹自己是空串（下面全部）。"""
        rel = self.key(folder)
        return '' if rel == '.' else rel.rstrip('/') + '/'

    def scan(self, emit=None):
        started, seen, fresh, failed, blocked, unfinished = time.monotonic(), set(), 0, [], [], False
        for path in self.walk([self.work] + [Path(r) for r in self.roots], blocked):
            if time.monotonic() - started > BUDGET:
                unfinished = True
                break
            if not meta.within(path, self.allowed):   # 链接指到项目和登记位置以外：不算指纹、不读、不进索引，旧记录也随之去掉
                continue
            try:
                key = self.key(path)
            except OSError as error:   # 连位置都认不出：认不出它原来的记录，这次一条旧记录都不删
                failed.append(f'{path}（{_why(error)}）')
                unfinished = True
                continue
            seen.add(key)   # 先记作见过：后面读不了也不当成「没了」
            try:
                stat = path.stat()
                sides = meta.sidecar_stamp(path, self.allowed)
                old = self.index.get(key)
                if old and (old['size'], old.get('mtime_ns'), old.get('sides')) == (stat.st_size, stat.st_mtime_ns, sides):
                    continue
                self.index[key] = self.entry(path, stat, sides)
            except Exception as error:   # 一个文件读不了不挡别的；旧记录（如果有）先留着
                failed.append(f'{key}（{_why(error)}）')
                continue
            fresh += 1
            if fresh % 500 == 0:   # 中途存一次，撞上时限或出意外时前面的不白扫
                self._save('index.json', self.index)
        keep, sure = [], not unfinished   # 读不了的文件夹（拔掉的盘也在这里）下面的记录留着
        for folder, _ in blocked:
            try:
                keep.append(self.prefix(folder))
            except OSError:   # 连这个文件夹的位置都认不出：认不出哪些记录在它下面，这次一条旧记录都不删
                sure = False
        if sure:
            for gone in set(self.index) - seen:
                if not gone.startswith(tuple(keep)):
                    del self.index[gone]
        self._save('index.json', self.index)
        counts = {}
        for e in self.index.values():
            counts[e['kind']] = counts.get(e['kind'], 0) + 1
        summary = '、'.join(f'{KINDS[k]} {n}' for k, n in sorted(counts.items(), key=lambda kv: -kv[1]))
        if callable(emit):
            emit('scanned', files=len(self.index), fresh=fresh, unfinished=unfinished, failed=len(failed) + len(blocked))
        where = f'，另有 {len(self.roots)} 个项目外的位置' if self.roots else ''
        lines = [f'索引里有 {len(self.index)} 个文件（{summary or "空"}）{where}，这次新算了 {fresh} 个。'
                 + ('还没扫完（一次最多扫 100 秒），再跑一次 assets scan 接着扫，扫过的不会重算。' if unfinished
                    else '这一遍走完了，但有些没扫到，见下面。' if failed or blocked else '扫完了。')]
        if blocked:
            lines.append(f'{len(blocked)} 个文件夹读不了，里面的文件这次没扫到，旧记录留着没删，查到的可能是旧的：'
                         + '、'.join(f'{self.shown(f)}（{why}）' for f, why in blocked[:20]) + ('……' if len(blocked) > 20 else ''))
        if failed:
            lines.append(f'{len(failed)} 个文件没扫到，查它们的结果不可信：' + '、'.join(failed[:20]) + ('……' if len(failed) > 20 else ''))
        return '\n'.join(lines), 0

    def shown(self, path):
        try:
            return self.key(path)
        except OSError:
            return str(path)

    def need_index(self):
        if not self.index:
            raise Bad('还没有建索引，先跑 assets scan。')

    # ---- 查

    def whole(self, source):
        """整份文件的指纹。大文件读一遍要好一会儿，大小和修改时间都没变就用上次记下的。"""
        path = self.locate(source)
        stat = path.stat()
        book = self._load('整份指纹.json', {}, cache=True)
        known = book.get(source)
        if isinstance(known, list) and known[:2] == [stat.st_size, stat.st_mtime_ns] and len(known) == 3:
            return known[2]
        with path.open('rb') as f:
            sha = hashlib.file_digest(f, 'sha256').hexdigest()
        with contextlib.suppress(OSError):   # 记不下只是下次再读一遍，不影响这次查
            self._save('整份指纹.json', dict(book, **{source: [stat.st_size, stat.st_mtime_ns, sha]}))
        return sha

    def transcripts(self):
        """material 插件转出来的文字，按内容指纹前 10 位对上素材。只读 manifest 里列着的分段，而且分段按真实位置要在它那份
        manifest 的文件夹里，那个文件夹又要在 material 文件夹里，一路上哪一层是链接或联接都不读（成员写得到
        scratch/material，往 manifest 里写绝对路径或 ../.. 就能借 assets find 读到项目外的任意文件）。"""
        out = {}
        for folder in self.heard:
            for manifest in folder.glob('*/manifest.json'):
                base = manifest.parent
                try:
                    if meta.linked(base) or meta.linked(manifest) or not meta.within(base, [folder]):
                        continue
                    data = json.loads(manifest.read_text(encoding='utf-8'))
                    segs = data.get('segments', [])
                    parts = []
                    for s in segs:
                        name = s['file']
                        part = base / name
                        if not isinstance(name, str) or not name or Path(name).is_absolute() or Path(name).drive or meta.linked(part) or not meta.within(part, [base]):
                            raise ValueError(name)
                        parts.append(part.read_text(encoding='utf-8', errors='replace'))
                    key = base.name.rsplit('-', 1)[-1]
                    source, digest = data.get('source'), data.get('fingerprint')
                    if isinstance(source, str) and source in self.index and digest:
                        entry = self.index[source]
                        # 大文件索引仍用头尾。这里只核实有转写的来源，避免把换过的原片认成老片。
                        if digest != entry.get('sha') and digest != self.whole(source):
                            continue
                        key = ('source', source)
                    out[key] = '\n'.join(parts)
                except (Bad, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):   # 几千层嵌套的清单当没有
                    continue
        return out

    def find(self, words):
        self.need_index()
        if not words:
            raise Bad('要给要找的词，例如 assets find 下雨 夜景。没找到时换几个说法再找（中文、英文、同义词）。')
        heard, hits, seen = self.transcripts(), [], content.looked(self)
        for key, e in self.index.items():
            fields = dict(名字=key, 画面=content.seen_text(seen, e), 来源=json.dumps(e.get('meta', {}), ensure_ascii=False),
                          旁车=json.dumps(e.get('sidecar', {}), ensure_ascii=False),
                          转出的文字=heard.get(('source', key), heard.get(e.get('sha', '')[:10], '')),
                          备注=' '.join(n['text'] for n in self.notes_for(key, e)))
            where = {}
            for w in words:
                place = next((name for name, text in fields.items() if w.lower() in text.lower()), None)
                if place is None:
                    break
                where[w] = (place, meta.short(fields[place], w))
            else:
                hits.append((key, e, where))
        if not hits:
            unlooked = sum(1 for e in self.index.values() if e['kind'] in ('video', 'image') and not content.seen_text(seen, e))
            return (f'没找到同时对上「{" ".join(words)}」的素材。换几个说法再找，或者少给几个词。录音和视频要先用 material 转过，里面说的话才搜得到。'
                    + (f'还有 {unlooked} 份视频和图片没量过画面，按画面找（夜景、人、蓝天…）先 assets look --all。' if unlooked else '')), 0
        lines = [f'找到 {len(hits)} 个：']
        for key, e, where in hits[:50]:
            why = '；'.join(f'「{w}」在{place}' + (f'：…{snip}…' if place != '名字' and snip else '') for w, (place, snip) in where.items())
            lines.append(f'- {key}（{self.describe(e)}）{why}')
        if len(hits) > 50:
            lines.append(f'只列了前 50 个，还有 {len(hits) - 50} 个，多给一个词缩小范围。')
        return '\n'.join(lines), 0

    @staticmethod
    def describe(e):
        bits = [KINDS[e['kind']] if e['kind'] != 'other' else '文件', e.get('meta', {}).get('尺寸', '')]
        if e.get('meta', {}).get('时长秒'):
            bits.append(f'{e["meta"]["时长秒"]} 秒')
        if e.get('generated'):
            bits.append('AI 生成')
        return '，'.join(b for b in bits if b)

    def groups(self):
        by = {}
        for key, e in self.index.items():
            if e.get('sha') and e['size'] > 0:
                by.setdefault(e['sha'], []).append(key)
        return {sha: sorted(keys, key=lambda k: self.index[k]['mtime']) for sha, keys in by.items() if len(keys) > 1}

    def dupes(self):
        self.need_index()
        groups = self.groups()
        if not groups:
            return '没有内容一样的文件。转过码、裁过的同一段素材算不同的文件，这里查不出来。', 0
        sure = {s: k for s, k in groups.items() if self.index[k[0]]['size'] <= meta.WHOLE}
        maybe = {s: k for s, k in groups.items() if s not in sure}
        waste = sum(self.index[keys[0]]['size'] * (len(keys) - 1) for keys in sure.values())
        lines = []
        if sure:
            lines.append(f'{len(sure)} 组内容逐字节一样的文件，多占了 {waste / 1024 ** 2:.1f} MB（每组第一个最早）：')
            lines += ['- ' + ' = '.join(keys) for keys in sorted(sure.values(), key=lambda k: -self.index[k[0]]['size'])[:40]]
            lines += [f'……还有 {len(sure) - 40} 组没列出来。'] if len(sure) > 40 else []
        if maybe:
            lines.append(f'{len(maybe)} 组疑似一样（都超过 64MB，只比了大小和开头结尾各 4MB，中间没比）：')
            lines += ['- ' + ' ≈ '.join(keys) for keys in sorted(maybe.values(), key=lambda k: -self.index[k[0]]['size'])[:40]]
            lines += [f'……还有 {len(maybe) - 40} 组没列出来。'] if len(maybe) > 40 else []
        lines.append('删哪个由用户定，不要自己删。')
        return '\n'.join(lines), 0

    def projects(self, deadline=None):
        """[(工程位置, 不分大小写的文字或 None, 读不了的原因)]"""
        out = []
        keys = list(self.index)
        episodes = self.work / '时间线'   # 本软件自己的时间线：上次 scan 之后才建、改的也要读，不然刚剪的片子里的素材全算没用到
        if episodes.is_dir() and not meta.linked(episodes):
            for path in sorted(episodes.glob('*.json')):   # 按原路径认链接：self.key 会先 resolve，链接就认不出了
                key = path.relative_to(self.work).as_posix()
                if key not in self.index and not path.name.startswith(('.', '~$')) and not meta.linked(path) and path.is_file():
                    keys.append(key)
        for key in keys:
            path = Path(key) if Path(key).is_absolute() else self.work / key
            if meta.is_project(path) and not meta.linked(path) and meta.within(path, self.allowed):   # an old record of a place no longer allowed is not read
                if deadline and time.monotonic() > deadline:
                    out.append((key, None, '到了时限，没读'))
                    continue
                try:
                    text, why = meta.read_project(path)
                except OSError as error:
                    text, why = None, _why(error)
                out.append((key, None if text is None else text.casefold(), why))   # 空文件是读得了的空工程，不是读不了
        return out

    def used_by(self, key, projects):
        name = Path(key).name
        return [p for p, text, _ in projects if text and p != key and meta.mentioned(name, text)]

    LIMITS = ('只按文件名找，不分大小写：工程里只写编号、不写文件名的素材认不出来，会被算成没找到；'
              '同名的两个文件分不开，一个被用到另一个也算用到。照这个结果删文件前先请用户确认。')

    def unused(self):
        self.need_index()
        deadline = time.monotonic() + BUDGET
        projects = self.projects(deadline)
        readable = [p for p, text, _ in projects if text is not None]
        unreadable = [f'{p}（{why}）' for p, text, why in projects if text is None]
        media = sorted(k for k, e in self.index.items() if e['kind'] in ('video', 'audio', 'image'))
        if not readable:
            lines = [f'不知道哪些没用过：项目里没有找到能读的剪辑工程文件，所以没法查 {len(media)} 个素材有没有被用到。'
                     '工程可能存在剪辑软件自己的数据库里、在项目文件夹外面，或者是认不出的格式。可以从剪辑软件导出一份 FCPXML、EDL 或 XML 放进项目再查。']
            if unreadable:
                lines.append('找到但读不了的工程：' + '、'.join(unreadable))
            return '\n'.join(lines), 0
        used, unused, made, checked = {}, [], [], 0
        for key in media:
            if time.monotonic() > deadline:
                break
            refs = self.used_by(key, projects)
            (used.__setitem__(key, refs) if refs else made.append(key) if key.startswith(MADE) else unused.append(key))
            checked += 1
        lines = [f'查了 {len(readable)} 个能读的工程：{"、".join(readable)}。']
        if unreadable:
            lines.append(f'另有 {len(unreadable)} 个读不了（里面用了什么不知道，下面的「没找到」不算它们）：' + '、'.join(unreadable))
        if checked < len(media):
            lines.append(f'到了 {BUDGET} 秒的时限，{len(media)} 个素材只查了前 {checked} 个（按位置排序），后面的没查，不要当成没用过。')
        lines.append(f'在这些工程里没找到的素材 {len(unused)} 个：' if unused else '查过的每个素材都至少被一个工程提到。')
        lines += [f'- {k}（{self.describe(self.index[k])}）' for k in unused[:100]]
        if len(unused) > 100:
            lines.append(f'只列了前 100 个，共 {len(unused)} 个。')
        if made:   # 出片时换进去的后期成片、导出的成片、时间线下的备份：软件做出来的，不在轨道上也不是没用的素材
            lines.append(f'另有 {len(made)} 个是软件做出来的文件（在 {"、".join(sorted({k.split("/")[0] + "/" for k in made}))} 里：后期做好的成片出片时会换进去，'
                         '导出的是成片，时间线下面的是备份和处理过的素材），不算没用到的素材，不要当成能删的。')
        lines.append(f'被用到的 {len(used)} 个。' + self.LIMITS)
        return '\n'.join(lines), 0

    def info(self, rest):
        path = self.locate(rest[0] if rest else '')
        key = self.key(path)
        e = self.index.get(key)
        if not e:
            raise Bad(f'{key} 不在索引里，先跑 assets scan。')
        sha = e.get('sha', '')
        lines = [f'{key}：{self.describe(e)}，{e["size"] / 1024 ** 2:.1f} MB，修改于 {time.strftime("%Y-%m-%d %H:%M", time.localtime(e["mtime"]))}']
        for k, v in e.get('meta', {}).items():
            lines.append(f'  {k}：{v}')
        for k, v in e.get('sidecar', {}).items():
            lines += side_lines(k, v)
        if not e.get('sidecar') and not any(k.startswith(ORIGIN) for k in e.get('meta', {})):
            lines.append('  文件里和旁边都没有记来源或提示词。')
        same = [k for k in self.groups().get(sha, []) if k != key]
        label = '内容一样的' if e['size'] <= meta.WHOLE else '可能一样的（超过 64MB，只比了大小和开头结尾）'
        lines.append(f'  {label}：' + ('、'.join(same) if same else '没有'))
        projects = self.projects(time.monotonic() + BUDGET)
        refs = self.used_by(key, projects)
        unreadable = [p for p, text, _ in projects if not text]
        if refs:
            lines.append('  被这些工程提到：' + '、'.join(refs))
        elif any(t for _, t, _ in projects):
            lines.append('  能读的工程里都没提到它' + (f'；另有 {len(unreadable)} 个工程读不了，用没用到不知道' if unreadable else ''))
        else:
            lines.append('  项目里没有能读的工程，用没用到不知道')
        lines += [f'  备注（{n["at"]}）：{n["text"]}' for n in self.notes_for(key, e)]
        lines += [f'  {job}' for job in self.jobs_touching(key)]
        return '\n'.join(lines), 0

    def notes_for(self, key, e):
        """按内容认的备注；索引里没算指纹的「其他」文件，按记备注时的位置认。"""
        if e.get('sha'):
            return self.notes.get(e['sha'], [])
        return [n for ns in self.notes.values() for n in ns if n.get('file') == key]

    def jobs_touching(self, key):
        """项目记录里哪几件活改过它（只读软件记下的改动清单，最近 200 件）。"""
        return [f'第 {j["job"]} 件活改过它（{j["seat"]}，{j["model"]}）' for j in jobs_for(self.work, key)]

    def note(self, rest):
        if len(rest) < 2 or not rest[1].strip():
            raise Bad('写法：assets note 文件 "备注"，例如 assets note 素材/a.mp4 "片源：某某电影 01:02:03，只能用 10 秒"')
        text = re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', rest[1]).strip()   # 控制字符不记：以后 info 原样交回去
        if len(text) > NOTE_MOST:   # 每次 info 都整段交回去，太长的备注会占满成员一次能读的量
            raise Bad(f'备注最多 {NOTE_MOST} 个字，这条有 {len(text)} 个字。长的说明放进项目里的文件，备注里写一句和文件名。')
        path = self.locate(rest[0])
        sha = meta.fingerprint(path, path.stat().st_size)
        # notes 用到时才读，也就是在这里、写之前才读，别的席位刚记的不会被盖掉
        self.notes.setdefault(sha, []).append(dict(text=text, at=time.strftime('%Y-%m-%d %H:%M'), file=self.key(path)))
        self._save('notes.json', self.notes)
        tail = '' if path.stat().st_size <= meta.WHOLE else '这份文件超过 64MB，按大小和开头结尾认，开头结尾都一样的另一份文件也会显示这条备注。'
        return '记下了。以后这份文件改名、挪位置，只要内容没变，assets info 都能看到这条备注。' + tail, 0

    def manage(self, command, rest, ctx=None):
        """分组、改名、删除（做法在 manage.py）：挪了、删了的文件，索引里的记录跟着改，不用重扫。"""
        text, moved, gone = manage.run(command, rest, self.work, ctx)
        if moved or gone:
            for old, new in moved:
                if old in self.index:
                    self.index[new] = self.index.pop(old)
            for key in gone:
                self.index.pop(key, None)
            self._save('index.json', self.index)
        return text, 0

    def roots_command(self, rest):
        if rest:   # 登记位置决定插件能读项目外的哪里：只能由用户在自己的窗口里做（approve_root），AI 的命令不行
            raise Bad('项目外的素材位置只能由用户在窗口里登记或去掉，你不要替用户登记。需要的话告诉用户要登记哪个文件夹。')
        return (('项目外的素材位置：' + '、'.join(self.roots)) if self.roots else '还没有登记项目外的素材位置。'), 0
