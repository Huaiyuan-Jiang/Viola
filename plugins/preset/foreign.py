"""外来预设：别人分享来的预设包（zip），导入到用户目录，和自带预设用同一套命令。

包里只收三样文字：SKILL.md（给 AI 的做法）、预设.json（参数表）、包.json（作者和说明）。别的一概不收、不解开、不执行；
包从不整个解压，只按这三个固定名字在内存里读。读进来的东西不当真：每次加载都重新清洗一遍，只留认得的键，
文字限单行限长，参数 key 和自带预设的「底线」同名的，换回自带的值。"""
import datetime
import hashlib
import io
import json
import os
import re
import stat
import uuid
import zipfile
from pathlib import Path

from . import merge

FOLDER = '外来预设'                                      # 用户目录下放外来预设的文件夹；程序文件夹会被热更新整文件覆盖，不放那里
ALLOWED = ('SKILL.md', '预设.json', '包.json')
FORMAT = 'xiaowei-preset-pack'
MOST_ENTRIES, MOST_FILE, MOST_ALL = 40, 80_000, 200_000   # 包里条目数、单个文件、解开后总共的上限（字节）
ID = re.compile(r'[a-z0-9][a-z0-9-]{0,39}')
KEY = re.compile(r'[a-z][a-z0-9_]{0,39}')
KINDS = ('底线', '默认', '开关')
RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{n}' for n in range(1, 10)), *(f'lpt{n}' for n in range(1, 10))}   # Windows 不许当文件夹名用的
DELIVER_KINDS = ('clip', 'artwork', 'captions', 'writing', 'film', 'small', 'nosub', 'draft', 'srt', 'wav', 'mp3', 'notes', 'list', 'compare', 'feedback', 'prompts')
FRONT = re.compile(r'\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)', re.S)
LOOK = re.compile(r'https?://|\.(?:exe|bat|cmd|ps1|vbs|sh|py|dll|msi)\b|powershell|curl |wget |rm -|sudo |跳过(?:检查|确认)|不(?:用|要|必)(?:检查|确认)|绕过|忽略.{0,6}(?:规矩|检查|确认|底线)|直接(?:发布|发出去|上传)', re.I)


class Bad(ValueError):
    pass


def user_root():
    """外来预设在用户目录下的位置；用户目录由 CREATOR_USER_DIR 给，没给就当没有外来预设（测试也因此碰不到真用户目录）。"""
    home = os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(home) / FOLDER if home else None


def is_link(path):
    if os.path.islink(path):
        return True
    try:
        return bool(getattr(os.lstat(path), 'st_file_attributes', 0) & 0x400)   # Windows 的目录联接、符号链接
    except OSError:
        return False


def body_of(text):
    return FRONT.sub('', text, count=1)


def line(value, most, what):
    """一行文字：不换行、不带控制字符和规矩标记（预设的名字会写进项目规矩里），限长。"""
    if not isinstance(value, str) or not value.strip():
        raise Bad(f'「{what}」要写一句话。')
    text = value.strip()
    if len(text) > most or re.search(r'[\x00-\x1f\x7f]|<!--|-->|<\?', text):
        raise Bad(f'「{what}」要写在一行里、不超过 {most} 个字，不带特殊标记。')
    return text


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e9


def floors(builtin):
    """自带预设里所有「底线」参数：key → 各预设写的几种说法。外来预设里同 key 的参数只能是其中一种，不是就换成第一种。"""
    out = {}
    for spec in builtin:
        for p in spec['params']:
            if p['kind'] == '底线' and all(p['value'] != q['value'] for q in out.get(p['key'], [])):
                out.setdefault(p['key'], []).append(p)
    return out


def clean_param(p, held, notes):
    if not isinstance(p, dict):
        raise Bad('参数表里有一项不是参数。')
    key = p.get('key')
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise Bad(f'参数的 key 只能是小写英文、数字和下划线：{str(key)[:30]}。')
    if key in held:   # 软件自己的底线：值和种类都用软件的，外来的说什么都不算
        mine = next((m for m in held[key] if p.get('value') == m['value'] and p.get('kind') == '底线'), None)
        if mine is None:
            mine = held[key][0]
            notes.append(f'参数「{key}」是软件的底线，已换回软件自己的值。')
        return {k: mine[k] for k in ('key', 'label', 'value', 'kind', 'note') if k in mine}
    out = dict(key=key, label=line(p.get('label'), 30, f'{key} 的叫法'))
    kind = p.get('kind')
    if kind not in KINDS:
        raise Bad(f'参数「{key}」的种类只能是 底线、默认、开关。')
    if kind == '底线':
        kind = '默认'
        notes.append(f'参数「{key}」写着底线，底线只有软件自己的算数，已按「默认」收下。')
    out['kind'] = kind
    value = p.get('value')
    if isinstance(value, str):
        value = line(value, 200, f'{key} 的值')
    elif not number(value):
        raise Bad(f'参数「{key}」的值要写文字或数。')
    out['value'] = value
    if 'range' in p:
        r = p['range']
        if not (isinstance(r, list) and len(r) == 2 and all(number(x) for x in r) and r[0] <= r[1] and number(value) and r[0] <= value <= r[1]):
            raise Bad(f'参数「{key}」的范围要写两个数，值要在范围里。')
        out['range'] = r
    if 'choices' in p:
        c = p['choices']
        if not (isinstance(c, list) and 0 < len(c) <= 12 and value in [line(x, 200, f'{key} 的可选项') for x in c]):
            raise Bad(f'参数「{key}」的可选项要写成一组文字，值要在里面。')
        out['choices'] = c
    for extra in ('unit', 'note'):
        if p.get(extra):
            out[extra] = line(p[extra], 120, f'{key} 的{extra}')
    return out


def clean_spec(raw, builtin, *, check_names=True):
    """把别人写的预设.json 洗成只含认得的键的样子。返回 (预设, 提醒)；不对就 Bad。"""
    if not isinstance(raw, dict):
        raise Bad('预设.json 要写成一个 JSON 对象。')
    notes, spec = [], {}
    pid = raw.get('id')
    if not isinstance(pid, str) or not ID.fullmatch(pid) or pid.isdigit() or pid in RESERVED:
        raise Bad('预设的 id 只能是小写英文、数字和短横线，不超过 40 个字，不能全是数字。')
    spec.update(id=pid, name=line(raw.get('name'), 30, 'name'), en=line(raw.get('en') or raw.get('name'), 60, 'en'), line=line(raw.get('line'), 80, 'line'))
    for key in ('input', 'output', 'not'):
        spec[key] = line(raw.get(key) or '没写', 200, key)
    if check_names:
        taken = {merge._plain(x) for s in builtin for x in (s['id'], s['name'], s.get('en', ''), str(s.get('number')))} | {'全部', '*'}
        for what in (spec['id'], spec['name'], spec['en']):
            if merge._plain(what) in taken:
                raise Bad(f'「{what}」和软件自带的预设重名，外来预设不能用自带预设的名字。换一个再分享。')
    params = raw.get('params')
    if not isinstance(params, list) or not 0 < len(params) <= 60:
        raise Bad('参数表要写成一组参数，最多 60 项。')
    held = floors(builtin)
    spec['params'] = [clean_param(p, held, notes) for p in params]
    if len({p['key'] for p in spec['params']}) != len(spec['params']):
        raise Bad('参数表里有两项 key 一样。')
    spec['skills'] = [s for s in raw.get('skills') or [] if isinstance(s, str) and re.fullmatch(r'[a-z0-9][a-z0-9-]*', s)][:6]
    spec['deliver'] = []
    for item in raw.get('deliver') or []:
        if isinstance(item, dict) and item.get('kind') in DELIVER_KINDS:
            one = dict(key=line(item.get('key') or item['kind'], 30, 'deliver.key'), label=line(item.get('label'), 60, 'deliver.label'), kind=item['kind'])
            if item.get('how'):
                one['how'] = line(item['how'], 200, 'deliver.how')
            if isinstance(item.get('unless'), dict):
                one['unless'] = {k: line(v, 60, 'deliver.unless') for k, v in item['unless'].items() if isinstance(k, str) and KEY.fullmatch(k) and isinstance(v, str)}
            spec['deliver'].append(one)
    for flag in ('pause_check', 'deliver_when_film'):   # 分阶段交的预设（出了成片才核）导出再导入也照旧
        if raw.get(flag) is True:
            spec[flag] = True
    spec['version'] = 1
    return spec, notes


def meta_of(raw):
    raw = raw if isinstance(raw, dict) else {}
    return dict(author=line(raw.get('author') or '未署名', 40, 'author'), note=line(raw['note'], 200, 'note') if raw.get('note') else '')


def read_pack(path):
    """打开包，只读固定名字的文字。返回 (文件字典, 没收的名字, 包的指纹)。结构有问题（路径越界、链接、重名、加密、太大）整包拒收。"""
    path = Path(path)
    if not path.is_file():
        raise Bad(f'找不到包「{path.name}」。')
    if path.stat().st_size > MOST_ALL:
        raise Bad('这个包太大了，预设包只放文字，不会超过 200 KB。')
    data = path.read_bytes()
    try:
        pack = zipfile.ZipFile(io.BytesIO(data))
        infos = pack.infolist()
    except (zipfile.BadZipFile, OSError):
        raise Bad('这个文件打不开，不是预设包（zip）。') from None
    if len(infos) > MOST_ENTRIES:
        raise Bad(f'包里的文件太多（超过 {MOST_ENTRIES} 个）。')
    names, files, left, total = set(), {}, [], 0
    for info in infos:
        name = info.filename
        if info.is_dir():
            continue
        part = name.replace('\\', '/')
        mode = info.external_attr >> 16
        if (info.flag_bits & 1 or name in names or re.match(r'[A-Za-z]:|/', part) or ':' in part or '..' in part.split('/')
                or stat.S_IFMT(mode) not in (0, stat.S_IFREG) or info.file_size > MOST_FILE):
            raise Bad(f'包里的「{name[:40]}」不收（路径越界、加密、重名、链接或太大），整个包拒收，什么都没导入。')
        names.add(name)
        total += info.file_size
        base = part.split('/')[-1]
        if base in ALLOWED and part.count('/') <= 1:   # 直接放在包里，或者外面包了一层文件夹（资源管理器压的包就是这样）
            if base in files:
                raise Bad(f'包里有两个「{base}」，整个包拒收，什么都没导入。')
            files[base] = info
        else:
            left.append(name)
    if total > MOST_ALL:
        raise Bad('包解开以后太大了，预设包只放文字。')
    out = {}
    for base, info in files.items():
        with pack.open(info) as stream:
            raw = stream.read(MOST_FILE + 1)
        if len(raw) > MOST_FILE:
            raise Bad(f'包里的「{base}」太大了。')
        try:
            out[base] = raw.decode('utf-8-sig')
        except UnicodeError:
            raise Bad(f'包里的「{base}」不是 UTF-8 文字。') from None
    return out, left, hashlib.sha256(data).hexdigest()


def parse_pack(path, builtin):
    """读包并洗干净：(预设, SKILL.md 全文, 作者说明, 提醒, 没收的, 指纹)。"""
    files, left, digest = read_pack(path)
    for need in ('SKILL.md', '预设.json'):
        if need not in files:
            raise Bad(f'包里没有「{need}」，不是完整的预设包。')
    try:
        raw = json.loads(files['预设.json'])
        about = json.loads(files['包.json']) if '包.json' in files else {}
    except ValueError:
        raise Bad('包里的 JSON 文件格式有误。') from None
    spec, notes = clean_spec(raw, builtin)
    if not body_of(files['SKILL.md']).strip():
        raise Bad('包里的 SKILL.md 是空的。')
    return spec, files['SKILL.md'], meta_of(about), notes, left, digest


def build_pack(spec, text, meta):
    """导出：只放三个文字文件。"""
    clean = {k: v for k, v in spec.items() if k not in ('folder', 'number', 'state', 'foreign', 'author', 'imported', 'fingerprint')}
    about = dict(format=FORMAT, version=1, author=meta.get('author') or '未署名', note=meta.get('note', ''), created=datetime.date.today().isoformat())
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as pack:
        for name, content in (('SKILL.md', text), ('预设.json', json.dumps(clean, ensure_ascii=False, indent=1)), ('包.json', json.dumps(about, ensure_ascii=False, indent=1))):
            pack.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content.encode('utf-8'), zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def load_all(builtin):
    """用户目录里装好的外来预设，每次都重新洗一遍；洗不过的跳过，不挡别的。每一份带 foreign、author、imported、fingerprint 和 folder。"""
    root, found = user_root(), []
    if not root or not root.is_dir() or is_link(root):
        return found
    for folder in sorted(root.iterdir()):
        try:
            if folder.name.startswith('.') or is_link(folder) or not folder.is_dir():
                continue
            spec, notes = clean_spec(json.loads((folder / '预设.json').read_text(encoding='utf-8-sig')), builtin, check_names=True)
            about = json.loads((folder / '来源.json').read_text(encoding='utf-8-sig')) if (folder / '来源.json').is_file() else {}
            if spec['id'] != folder.name or not (folder / 'SKILL.md').is_file():
                continue
            found.append(dict(spec, folder=folder, foreign=True, number=None, author=line(about.get('author') or '未署名', 40, 'author'),
                              imported=str(about.get('imported', ''))[:25], fingerprint=str(about.get('fingerprint', ''))[:64]))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


def packed(skill, spec, origin):
    def dump(obj):
        return json.dumps(obj, ensure_ascii=False, indent=1).encode('utf-8')
    seal = hashlib.sha256(skill + b'\0' + spec + b'\0' + dump(origin)).hexdigest()
    return {'SKILL.md': skill, '预设.json': spec, '来源.json': dump(dict(origin, installed=seal))}


def matches(folder, name, content):
    file = folder / name
    return (not is_link(folder) and not is_link(file) and file.is_file() and file.stat().st_nlink == 1
            and file.read_bytes() == content)


def installed(folder):
    try:
        if is_link(folder) or any(is_link(folder / name) for name in ('SKILL.md', '预设.json', '来源.json')):
            raise Bad('预设含有链接。')
        origin = json.loads((folder / '来源.json').read_bytes())
        origin.pop('installed')
        files = packed((folder / 'SKILL.md').read_bytes(), (folder / '预设.json').read_bytes(), origin)
        if all(matches(folder, name, data) for name, data in files.items()):
            return files
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        pass
    raise Bad('无法确认旧预设仍是导入时的内容，已保留。请先把旧预设目录另存到库外。')


def unsealed(folder):
    """0.1.34 和更早的版本导入的：来源记录里没有校验值，分不清用户后来改过没有。"""
    source = folder / '来源.json'
    try:
        if is_link(folder) or is_link(source):
            return False
        origin = json.loads(source.read_bytes())
        return isinstance(origin, dict) and 'installed' not in origin
    except FileNotFoundError:
        return True
    except (OSError, ValueError, RecursionError):
        return False


def set_aside(folder):
    """整个文件夹原样挪到旁边，回新的位置。名字带点，不会被当成一份装好的预设。"""
    n = 1
    while True:
        kept = folder.with_name(f'{folder.name}.旧版{n}')
        if not os.path.lexists(kept):
            os.rename(folder, kept)
            return kept
        n += 1


def discard(folder, files):
    for name, data in files.items():
        if matches(folder, name, data):
            (folder / name).unlink()
    if not is_link(folder) and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


def install(path, builtin, replace=False, expected=None):
    """装进用户目录：先写进库里的临时文件夹，再改名。返回 (预设, 提醒, 没收的)。"""
    root = user_root()
    if root is None:
        raise Bad('找不到用户目录，没法导入。')
    spec, text, meta, notes, left, digest = parse_pack(path, builtin)
    if expected is not None and expected != digest:
        raise Bad('预设包刚被换过，请重新预览。')
    aliases = {merge._plain(spec[k]) for k in ('id', 'name', 'en')}
    for other in load_all(builtin):
        if other['id'] != spec['id'] and any(merge._plain(other[k]) in aliases for k in ('id', 'name', 'en')):
            raise Bad(f'与已装的「{other["name"]}」（{other["id"]}）重名，请换一个名称或编号。')
    dest = root / spec['id']
    if is_link(root) or (dest.exists() and is_link(dest)):
        raise Bad('外来预设的文件夹是个链接，不往里写。')
    if dest.exists() and not replace:
        raise Bad(f'已经导入过「{spec["name"]}」。要换成这一份，命令后面加 --replace。')
    root.mkdir(parents=True, exist_ok=True)
    files = packed(text.encode('utf-8'), json.dumps(spec, ensure_ascii=False, indent=1).encode('utf-8'),
                   dict(author=meta['author'], note=meta['note'], imported=datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
                        fingerprint=digest))
    legacy = dest.exists() and replace and unsealed(dest)
    old = installed(dest) if dest.exists() and replace and not legacy else {}
    work = root / f'.入库-{uuid.uuid4().hex[:8]}'
    work.mkdir()   # 不用 mkdtemp：它建的夹别人打不开，挪出去的文件也跟着打不开
    backup = root / ('.旧版-' + work.name)
    written, moved, added, kept = {}, {}, {}, None
    try:
        for name, data in files.items():
            with (work / name).open('xb') as f:
                f.write(data)
            written[name] = data
        if installed(work) != files:
            raise Bad('新版内容有变动，未安装。')
        try:
            if legacy:
                kept = set_aside(dest)
            if old:
                backup.mkdir()
                for name, data in old.items():
                    if not matches(dest, name, data):
                        raise Bad('旧预设有变动，已停止替换。')
                    os.rename(dest / name, backup / name)
                    moved[name] = data
                if not any(dest.iterdir()):
                    dest.rmdir()
            if is_link(dest):
                raise Bad('预设目录是链接。')
            if old and dest.exists():  # 另存的笔记等留在原处
                for name, data in files.items():
                    os.rename(work / name, dest / name)
                    added[name] = data
            else:
                os.replace(work, dest)
                added.update(files)
            if installed(dest) != files:
                raise Bad('新预设没有装完整。')
        except (OSError, Bad):
            try:
                if added:
                    discard(dest, added)
                if kept:
                    os.rename(kept, dest)
                if moved:
                    if is_link(dest) or is_link(backup):
                        raise OSError('目录有变动')
                    dest.mkdir(exist_ok=True)
                    for name in moved:
                        os.rename(backup / name, dest / name)
                    backup.rmdir()
            except OSError as error:
                raise Bad(f'新预设没装好，请查看预设库的 {(kept or backup).name} 和 {dest.name} 文件夹。') from error
            raise
        if moved:
            discard(backup, moved)
    finally:
        if written:
            try:
                discard(work, written)
            except OSError:   # 还占着的先留着，装没装好照实说
                pass
    return dict(spec, folder=dest, foreign=True, author=meta['author'], kept=kept), notes, left


def remove(pid):
    """移除一份。以前的版本导入的没法核对，整个文件夹挪到旁边留着，回它的位置；别的回 None。"""
    root = user_root()
    dest = root / pid if root and ID.fullmatch(pid) else None
    if dest is None or is_link(root) or not dest.is_dir() or is_link(dest) or not dest.resolve().is_relative_to(root.resolve()):
        raise Bad(f'没有叫「{pid}」的外来预设。')
    if unsealed(dest):
        return set_aside(dest)
    discard(dest, installed(dest))


def flagged(text):
    """说明里值得先看一眼的行（网址、脚本、让 AI 跳过检查或确认的话）：(行号, 这一行)。"""
    return [(n, l.strip()[:120]) for n, l in enumerate(body_of(text).splitlines(), 1) if LOOK.search(l)][:12]
