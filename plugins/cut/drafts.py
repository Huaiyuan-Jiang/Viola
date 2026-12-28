"""草稿管理：cut rename 给一集改名、cut delete 删一集（不带 --yes 只预览）、cut list --sort time 按最近修改排。

删除前查两样：别的集里有没有复合片段装着这一集，有没有还在跑的出片在出这一集。有就拒绝并说是谁。
改名只拦正在出片的；版本记录、现场记录跟着搬，别的集里复合片段写的集名跟着改（每集各另存一版）。
删除不是真删：时间线文件和版本记录挪进 .creator/cut/已删除/，回话里给出放在哪。
ops.py 末尾把这里的 COMMANDS 并进去，cut list 借 when() 写修改时间。
"""
import os
import sys
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone

from . import history, live, ops
from .new_files import link_new
from .ops import Bad, sec

BJ = timezone(timedelta(hours=8))
TRASH = '已删除'


def changed_at(path, doc=None):
    """这一集最近一次改动的时间（秒）：时间线里记的 updated_at，没有就用文件的修改时间。"""
    try:
        at = (doc or {}).get('updated_at')
        if isinstance(at, str):
            return datetime.fromisoformat(at.replace('Z', '+00:00')).timestamp()
    except ValueError:
        pass
    return path.stat().st_mtime


def when(ts, now=None):
    """北京时间的「（8 分钟前）」。"""
    now = now or datetime.now(BJ).timestamp()
    ago = max(0, now - ts)
    rel = ('刚刚' if ago < 60 else f'{int(ago // 60)} 分钟前' if ago < 3600 else f'{int(ago // 3600)} 小时前' if ago < 86400 else f'{int(ago // 86400)} 天前')
    return f'{datetime.fromtimestamp(ts, BJ).strftime("%m-%d %H:%M")}（{rel}）'


def facts(path, rel):
    doc = ops.load_doc(path, rel)
    clips = sum(len(t['clips']) for t in doc['tracks'])
    length = max((ops.tail(t) for t in doc['tracks']), default=0)
    return doc, clips, length, changed_at(path, doc)


def users(work, name):
    """别的集里装着这一集的复合片段：[(集名, 片段编号), …]。读不了的集跳过。"""
    found = []
    folder = ops.project_entry(work, ops.DIR)
    for entry in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        try:
            other, rel, path = ops.episode(work, entry.name)
            if os.path.normcase(other) == os.path.normcase(name):
                continue
            doc = ops.load_doc(path, rel)
        except (Bad, OSError, ValueError, RecursionError):
            continue
        for t in doc['tracks']:
            for c in t['clips']:
                if isinstance(c.get('compound'), str) and os.path.normcase(c['compound']) == os.path.normcase(name):
                    found.append((other, c['id']))
    return found


def exporting(work, name):
    """还在跑、正在出这一集的出片编号。"""
    from . import main
    rel = f'{ops.DIR}/{name}.json'
    busy = []
    for box in main.export_boxes(work, '.creator/scratch'):
        try:
            if main.final(box).get('state') in main.END:
                continue
            req = main.load(box / 'request.json') or {}
            if not isinstance(req, dict) or os.path.normcase(str(req.get('file', '')).replace('\\', '/')) != os.path.normcase(rel):
                continue
            from . import export_status as status
            pid = status.process(box)
            if main.alive(pid) and main.ours(box, pid):
                busy.append(box.name)
        except Exception:   # noqa: BLE001  读不到进程号、结果写了一半：当它不在跑，不拦用户
            continue
    return busy


def in_use(work, name):
    """有人在用就回一句拒绝的话，没有回 ''。"""
    why = []
    holders = users(work, name)
    if holders:
        why.append('这些集里的复合片段装着它：' + '、'.join(f'{e} 的 {c}' for e, c in holders[:12])
                   + '（先 cut compound 集名 片段 --open 解开，或者 cut rm 删掉那段）')
    jobs = exporting(work, name)
    if jobs:
        why.append(f'出片 {"、".join(jobs)} 正在出这一集（等它出完用 cut wait {jobs[0]}，或者先停掉）')
    return '；'.join(why)


def side_files(work, name):
    box = live.folder(work)
    return [box / f'{name}{s}' for s in ('.live.jsonl', '.live.1.jsonl', '.busy.json')]


def template_record(work, name):
    """cut template 套出来的集记着哪条字是哪个角色（.creator/cut/模板/集名.json），改名、删集时跟着走。"""
    return live.folder(work) / '模板' / f'{name}.json'


def move_exclusive(src, dst):
    # Win32 改名在目标存在时失败。其他平台的普通文件用硬链接抢占名字。
    if os.name == 'nt' or src.is_dir() or sys.platform == 'darwin' and src.name != dst.name and src.name.lower() == dst.name.lower() and os.path.lexists(dst) and os.path.samefile(src, dst):   # 苹果上只换大小写：两个名字本来就是一个文件
        os.rename(src, dst)
    else:
        link_new(src, dst)
        try:
            src.unlink(missing_ok=sys.platform == 'darwin')   # 做不了硬链接的盘上已经换过去了
        except OSError:
            dst.unlink()
            raise


def move_group(pairs, finish=None):
    # 现场记录、历史和时间线一起搬，最后更新显示名。中途失败就按反序还原。
    moved = []
    try:
        for src, dst in pairs:
            dst.parent.mkdir(parents=True, exist_ok=True)
            move_exclusive(src, dst)
            moved.append((src, dst))
        if finish:
            finish()
    except (OSError, Bad):
        failed = []
        for src, dst in reversed(moved):
            try:
                move_exclusive(dst, src)
            except OSError:
                failed.append(dst.name)
        if failed:
            raise Bad('没能全部还原，请先核对' + '、'.join(failed) + '。')
        raise


def free_name(work, name):
    # 时间线和各种旧记录都没占用的名字。
    n = 2
    while any(os.path.lexists(p) for p in (ops.episode(work, f'{name}_{n}', must=False)[2], history._box(work, f'{name}_{n}'),
                                           *side_files(work, f'{name}_{n}'), template_record(work, f'{name}_{n}'))):
        n += 1
    return f'{name}_{n}'


def cmd_rename(work, me, argv):
    p = ops.Parser(prog='cut rename', add_help=False, allow_abbrev=False)
    p.add_argument('old')
    p.add_argument('new')
    p.add_argument('--why', default='')
    a = p.parse_args(argv)
    name, rel, path = ops.episode(work, a.old)
    new, nrel, npath = ops.episode(work, a.new, must=False)
    if new == name:
        raise Bad('新名字和原来一样，没改。')
    case_only = os.path.normcase(new) == os.path.normcase(name)
    same_place = False
    if sys.platform == 'darwin' and new.lower() == name.lower():   # 苹果的盘一般不分大小写，normcase 在那里什么都不换：看两个名字是不是同一个文件
        try:
            case_only = same_place = os.path.samefile(path, path.with_name(new + '.json'))
        except OSError:   # 分大小写的盘：就是两个名字
            pass
    if case_only:
        npath = path.with_name(new + '.json')
    jobs = exporting(work, name)
    if jobs:
        raise Bad(f'出片 {"、".join(jobs)} 正在出 {name}，没改名。等它出完（cut wait {jobs[0]}）再改。')
    holders, missed = [], []
    try:
        with ExitStack() as locks:
            for key in [name] if same_place else sorted({os.path.normcase(name), os.path.normcase(new)}):   # 同一个锁文件，锁两次会把自己挡住
                locks.enter_context(live.Lock(work, key, wait=2))
            if not case_only and os.path.lexists(npath):
                raise Bad(f'已经有一集叫 {new} 了（{nrel}），没改。换个名字。')
            original = history._id(ops.read_bytes(path))
            doc, clips, length, at = facts(path, rel)
            pairs = [(path, npath)]
            moved = False
            if not case_only:
                old_box, new_box = history._box(work, name), history._box(work, new)
                other = [(old_box, new_box)]
                other.extend(zip(side_files(work, name), side_files(work, new)))
                other.append((template_record(work, name), template_record(work, new)))
                kinds = ('以前存的版本', '改动记录', '更早的改动记录', '谁在改的记录', '套模板的记录')
                kept = [f'{kind}在 .creator/{dst.as_posix().rpartition("/.creator/")[2]}' for kind, (_, dst) in zip(kinds, other) if os.path.lexists(dst)]
                if kept:
                    raise Bad(f'以前有过一集叫 {new}，它的时间线文件不在了，这些旧记录还在：{"；".join(kept)}。'
                              f'没改名，旧记录也没动，免得两集的旧版混在一起。请换个名字，比如 {free_name(work, new)}。')
                moved = old_box.is_dir()
                pairs.extend((src, dst) for src, dst in other if src.exists())

            def finish():
                if doc.get('name') == name:
                    doc['name'] = new
                    ops.stamp(doc, me, f'改名叫 {new}')
                    ops.write(npath, doc, expected=original)

            try:
                move_group(pairs, finish)
            except FileExistsError:
                raise Bad(f'已经有一集叫 {new} 了，没改。换个名字。') from None
    except live.Busy:
        raise Bad(f'{name} 这会儿有别人在改，没改名。过一会儿再试。')
    # 别的集里复合片段写的集名跟着改，每集另存一版
    for other, cid in users(work, name):
        def plan(d, cid=cid):
            t, c = ops.clip_of(d, cid)

            def apply(d2):
                ops.clip_of(d2, cid)[1]['compound'] = new
            return dict(what=f'复合片段里那一集改名叫 {new}', track=t['id'], clip=cid, at=c['start'], dur=c['duration'], tracks=[],
                        apply=apply, say=lambda d2: '')
        try:
            ops.step(work, me, other, 'rename', plan, a.why)
            holders.append(f'{other} 的 {cid}')
        except (Bad, ops.Noted) as problem:   # 改名已经成了，这一处没跟上：照实说，让 AI 自己补
            missed.append(f'{other} 的 {cid}（{ops.first_sentence(problem)}）')
    return (f'改好了：「{name}」改叫「{new}」（{nrel}），{clips} 个片段、长 {sec(length)} 秒，最近一次改动在 {when(at)}。'
            + ('版本记录和现场记录跟着搬过去了，cut history 照样能看旧版。' if moved else '')
            + (f'跟着改了 {"、".join(holders)} 里写的集名。' if holders else '')
            + (f'这几处没跟上，还写着旧名 {name}：{"、".join(missed)}。过一会儿再发一次 cut rename {new} {name} 改回去，等那一集没人改了再改一次名。' if missed else '')
            + f'以后的命令写 cut show "{new}"。'), 0


def cmd_delete(work, me, argv):
    p = ops.Parser(prog='cut delete', add_help=False, allow_abbrev=False)
    p.add_argument('episode')
    p.add_argument('rest', nargs='*')
    p.add_argument('--yes', action='store_true')
    p.add_argument('--why', default='')
    a = p.parse_args(argv)
    if a.rest:
        raise Bad(f'cut delete 只删整集，后面不跟片段编号。删片段用 cut rm {a.episode} {" ".join(a.rest)}。')
    name, rel, path = ops.episode(work, a.episode)
    doc, clips, length, at = facts(path, rel)
    olds = len(history._versions(work, name, '')['versions']) if history._box(work, name).is_dir() else 0
    about = (f'「{name}」有 {clips} 个片段、长 {sec(length)} 秒，最近一次改动在 {when(at)}'
             + (f'，存着 {olds} 个旧版本' if olds else '') + '。')
    why = in_use(work, name)
    if why:
        raise Bad(f'{about}有人在用，不能删：{why}。')
    if not a.yes:
        return (f'还没删。{about}确定要删就再发一次 cut delete "{name}" --yes。'
                f'删了以后时间线文件和旧版本挪进 .creator/cut/{TRASH}/，不是真删，要拿回来能找到。'), 0
    stamp = datetime.now(BJ).strftime('%m%d_%H%M%S')
    trash = live.folder(work) / TRASH
    trash.mkdir(parents=True, exist_ok=True)
    stamp += '_' + uuid.uuid4().hex[:8]
    dest = trash / f'{name}_{stamp}.json'
    try:
        with live.Lock(work, name, wait=2):
            pairs = [(path, dest)]
            box = history._box(work, name)
            if box.is_dir():
                pairs.append((box, trash / f'{name}_{stamp}.旧版本'))
            for f in side_files(work, name):
                if f.is_file():
                    pairs.append((f, trash / f'{name}_{stamp}{f.name[len(name):]}'))
            if template_record(work, name).is_file():
                pairs.append((template_record(work, name), trash / f'{name}_{stamp}.模板.json'))
            move_group(pairs)
    except live.Busy:
        raise Bad(f'{name} 这会儿有别人在改，没删。过一会儿再试。')
    back = dest.relative_to(work).as_posix() if dest.is_relative_to(work) else dest.name
    return (f'删好了：{about}'
            f'文件挪到了 {back}，要拿回来把它复制回 {ops.DIR}/ 并改回 {name}.json。用 cut list 看剩下的集。'), 0


COMMANDS = dict(rename=cmd_rename, delete=cmd_delete)
ops.OP_WORDS.update(rename='set', delete='set')
ops.USAGE.update({
    'rename': 'cut rename 旧集名 新集名（给一集改名；版本记录跟着搬，别的集里复合片段写的名字跟着改）',
    'delete': 'cut delete 集名 [--yes]（删一整集。不带 --yes 只说这一集有多少片段、最近什么时候改的；被复合片段装着或正在出片时拒绝）',
    'list': 'cut list [--sort time] [--page 页码]（列出本项目已保存的集名、时长和片段数，每页 50 集；--sort time 按最近修改排，新的在前，带修改时间）',
})
ops.EXAMPLE.update({'rename': 'cut rename 第1集 开场', 'delete': 'cut delete 第1集_试'})
ops.HOW.update({
    'drafts': '草稿管理：cut list --sort time 按最近修改排；cut rename 旧 新 改名，别的集里复合片段写的名字跟着改；cut delete 集名 先预览，确认了再加 --yes。'
              '删除挪进 .creator/cut/已删除/，不是真删。别的集里的复合片段装着它、或者它正在出片时，删除会拒绝并说是谁在用；正在出片时也不改名。',
})
ops.HOW_OF.update({'rename': 'drafts', 'delete': 'drafts', 'list': 'drafts'})
