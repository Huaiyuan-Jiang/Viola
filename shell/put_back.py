"""窗口里「你改的设置被改回了，要不要恢复」背后的读写。

成员干活时，台子一轮结束会把用户文件夹里只有用户能改的文件恢复成这一轮开始时的样子（core/gate/facts.py 的 unseal），改过的版本挪进
用户文件夹的「未生效的改动」。窗口起的台子手里有窗口的钥匙，挪完在那一批的文件夹里写一份签了名的 清单.json（facts.restorable）。
这里只认钥匙验得过的清单：list 列出还没处理的几批，restore 把一批放回去（每个文件先核摘要，和清单不一样的不放），dismiss 记成不要了。
钥匙只在窗口和它自己起的进程的内存里（shell/user_wrote.cjs）。跨次启动无法验证的批次只提醒，不读取内容来展示或恢复。只给用户用：带 CREATOR_SEAT 的不办。

用法：python -B shell/put_back.py list | restore <批名> | dismiss <批名>，答案是一行 JSON。
"""
import hashlib
import hmac
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import events  # noqa: E402
from core.gate import facts  # noqa: E402   # 一加载就把钥匙从环境里拿掉

DONE = '已处理.json'
NAME = re.compile(r'^[0-9]{8}-[0-9]{6}-[0-9]+-[0-9]+$')
# 花钱的预先同意、生成预算、插件密钥、交付检查的确认表，还有软件问一次、管所有项目的回答（比如录音能不能发出去）：不给一键采用，
# 只认用户在对应页面里亲手改（被成员偷改、改回以后不能再哄用户在横幅上点一下就生效）。横幅只说没生效，请用户去对应页面重新设。
# 外部工具的几份也一样：放行写着哪个项目能用收费的工具，设置和「改到一半」里写着要起什么程序。只有各项目的开关除外，它开不了没放行的工具。
MANUAL = re.compile(r'(?:^|/)(?:不用问(?:的事)?\.md|生成预算\.json|approved_checks\.json|外部工具(?!_项目开关\.json)[^/]*\.json)$|(?:^|/)(?:插件密钥|只问一次)/', re.I)


def aside():
    return events._user_folder() / facts.ASIDE


def shown(path):
    """用户文件夹里的文件写成相对用户文件夹的样子，别处的只写文件名（不露这台电脑的路径）。"""
    try:
        return Path(path).relative_to(events._user_folder()).as_posix()
    except ValueError:
        return Path(path).name


def manifest(name):
    """一批的清单，钥匙验得过才给；验不过、没有、批名不对都是 None。"""
    folder = aside() / name
    if not facts.WINDOW_KEY or not NAME.fullmatch(name) or facts._jumps(str(aside())) or facts._jumps(str(folder)) or not folder.is_dir():
        return None
    if facts._jumps(str(folder / '清单.json')):
        return None
    got = events.peek(folder / '清单.json')
    if not isinstance(got, dict) or not isinstance(got.get('files'), dict) or not isinstance(got.get('mac'), str) or not got['mac'].isascii():
        return None
    body = {k: v for k, v in got.items() if k != 'mac'}
    mac = hmac.new(facts.WINDOW_KEY.encode('utf-8'), json.dumps(body, ensure_ascii=False, sort_keys=True).encode('utf-8'), hashlib.sha256).hexdigest()
    return got if hmac.compare_digest(mac, got['mac']) and got.get('name') == name else None   # 签的是它自己那一批的名字：抄到别的批名下不认


def unverified(name):
    folder = aside() / name
    path = folder / '清单.json'
    if not NAME.fullmatch(name) or any(facts._jumps(str(p)) for p in (aside(), folder, path)):
        return False
    raw = events.peek(path)
    return isinstance(raw, dict) and raw.get('name') == name and isinstance(raw.get('files'), dict) and isinstance(raw.get('mac'), str)


def listing():
    out = []
    try:
        names = sorted((p.name for p in aside().iterdir() if NAME.fullmatch(p.name)), reverse=True)
    except OSError:
        names = []
    for name in names[:facts.ASIDE_KEEP]:
        if (aside() / name / DONE).exists():
            continue
        if not (got := manifest(name)):
            if unverified(name):
                out.append(dict(name=name, unverified=True, files=[], adoptable=[]))
            continue
        lost = sorted(shown(p) for p, e in got['files'].items() if isinstance(e, list) and 'lost' in e[2:])   # 用户这一轮在窗口里改过、之后又被别人改了的
        files = sorted(shown(p) for p in got['files'])
        manual = [f for f in files if MANUAL.search(f)]
        taken = {shown(p) for p, e in got['files'].items() if isinstance(e, list) and {'lost', 'over'} & set(e[2:])}   # 本来就不放回的
        deletes = [shown(p) for p, e in got['files'].items() if e[1] == facts.GONE_FILE and shown(p) not in manual + list(taken)]
        out.append(dict(name=name, files=files, deletes=deletes, lost=lost, manual=manual, adoptable=[f for f in files if f not in manual and f not in taken],
                        t=int(got.get('t') or 0) // 10 ** 9))
    return dict(items=out)


def _matches(path, expected):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return expected == facts.GONE_FILE
    return bool(expected and not facts._jumps(path, st) and st.st_size <= facts.SEAL_FILE
                and hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected)


def renewed(now, was):
    """外部工具.json 只差登录的到期时间：成员用着要登录的工具时，软件自己随时会续期。"""
    def rest(raw):
        given = json.loads(raw)
        for spec in given['servers'].values():
            (spec.get('oauth') or {}).pop('expires_at', None)
        return given
    try:
        return rest(now) == rest(was)
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def back_to(own):
    """用户正要在窗口里改外部工具，可有窗口开的活在干：盘上的和 own（facts.users_own，用户自己的那一份）不一样的几份，先照一轮结束时那样放回去，
    改过的样子挪进「未生效的改动」，横幅照样说一声。不然窗口读进来、改一处、整份写回去，成员写的也跟着成了用户的。放不回去抛 OSError，这次就不改。"""
    user = events._user_folder()
    # kept：放回去的是哪一版，清单照它记，横幅采用时只认这一版（facts.restorable）。原来没有的那份不放：在那里 None 说的是太大没留底，不是没有
    sealed = facts.Sealed(aside=str(aside()), kept={str(user / name): data for name, data in own.items() if data is not None})
    sealed.vouch, sealed.moved = facts.WINDOW_KEY, {}
    for name, data in own.items():
        path = user / name
        plain = path.is_file() and not facts._jumps(str(path))
        now = events.patiently(path.read_bytes) if plain else None
        if now == data and plain == os.path.lexists(path):
            continue
        if name == '外部工具.json' and now and data and renewed(now, data):
            own[name] = now
            continue
        facts.wrote(path, data, removed=data is None)   # 放回的就是用户的：先留回执。别的活开工时可能把成员写的当成原来的样子记下了
        if os.path.lexists(path):
            facts._set_aside(sealed, str(path), str(user), lambda: facts._into(sealed), keep=plain and data is not None)
        else:
            sealed.moved[facts._plain_path(path)] = ['', facts.GONE_FILE]
        if data is not None:
            events.patiently(lambda: facts._write(str(path), data, False))
    try:
        facts.restorable(sealed)
    except OSError:   # 已经放回去了，只是横幅说不出来
        pass


def restore(name):
    got = manifest(name)
    if not got:
        raise ValueError('这一批改动找不到了，或者不是软件留下的，没有恢复。')
    lock = events.claim(aside() / name / '.restore.lock')
    if not lock:
        raise ValueError('这批设置正在恢复，请稍后再试。')
    try:
        return _restore(name, got)
    finally:
        events.let_go(lock)


def _current(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return 'absent'


def _restore(name, got):
    folder, done, skipped, kept_out, manual = aside() / name, [], [], [], []
    if (folder / DONE).exists():
        raise ValueError('这一批改动已经处理过了。')
    progress = folder / '已采用.json'
    try:
        prior = events.load(progress, [])
    except (ValueError, OSError):
        prior = None
    if not isinstance(prior, list) or not all(isinstance(x, str) and re.fullmatch('[0-9a-f]{64}(?::(?:absent|[0-9a-f]{64}))?', x) for x in prior):
        raise ValueError('读不到恢复进度，请核对设置后再试。')
    applied = {x for x in prior if ':' not in x}
    pending = dict(x.split(':') for x in prior if ':' in x)

    def checkpoint():
        events.save(progress, sorted(applied) + [f'{key}:{before}' for key, before in pending.items() if key not in applied])

    retry = []
    for path, entry in sorted(got['files'].items()):
        identity = hashlib.sha256(path.encode('utf8')).hexdigest()
        if identity in applied:
            continue
        rel, digest = (entry + ['', ''])[:2] if isinstance(entry, list) else ('', '')
        if MANUAL.search(shown(path)):   # 只认用户在对应页面里亲手改
            manual.append(shown(path))
            continue
        if isinstance(entry, list) and {'lost', 'over'} & set(entry[2:]):   # 挪开的那份不是用户的（用户改完又被别人改了）：不当成用户的放回去
            kept_out.append(shown(path))   # 本来就不放：不算没采用成功（横幅另有一句说它们）
            continue
        spare = None
        try:
            if facts._jumps(path):
                skipped.append(shown(path))
                continue
            before, expected = _current(path), got.get('baseline', {}).get(path)
            backup = folder / f'采用前-{identity}.bak'
            if digest == facts.GONE_FILE and before == 'absent' and _matches(backup, expected):   # 上次挪开以后还没记成功就退出了
                done.append(shown(path))
                applied.add(identity)
                continue
            # 先记换前的内容。换完还没记成功就退出时，重试只碰内容没变的文件。
            if identity in pending and pending[identity] != before:
                applied.add(identity)
                kept_out.append(shown(path))
                continue
            if not _matches(path, expected):  # 旧清单没有还原时的版本，也不覆盖
                skipped.append(shown(path))
                continue
            pending[identity] = before
            checkpoint()
            if digest == facts.GONE_FILE:
                if os.path.lexists(backup):   # 上回试的时候留下的那份不盖，换个名字
                    backup = folder / f'采用前-{identity}-{time.time_ns()}.bak'
                facts.wrote(path, removed=True)
                os.rename(path, backup)
                if not _matches(backup, expected):
                    os.link(backup, path)  # 有人又写了新版时保留新版和备份
                    skipped.append(shown(path))
                    continue
                done.append(shown(path))
                applied.add(identity)
                continue
            src = (folder / rel).resolve()
            if not rel or not src.is_relative_to(folder.resolve()) or facts._jumps(str(folder / rel)):
                skipped.append(shown(path))
                continue
            data = src.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:   # 挪进来以后又被改过：不是当时那一份，不放
                skipped.append(shown(path))
                continue
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=Path(path).parent, delete=False) as f:
                spare = Path(f.name)
                f.write(data)
            if not _matches(path, expected):   # 写新的这段时间里，那边又存过一版
                skipped.append(shown(path))
                continue
            facts.wrote(path, data)   # 先留回执再换上：有成员正在干活也算用户改的（facts._receipt）
            if expected == facts.GONE_FILE:
                os.link(spare, path)   # 原来没有这个文件：刚冒出来一个的话会失败，不盖
            else:
                os.replace(spare, path)
            done.append(shown(path))
            applied.add(identity)
        except OSError:
            skipped.append(shown(path))
            retry.append(shown(path))
        finally:
            if spare:
                try:
                    spare.unlink(missing_ok=True)
                except OSError:
                    pass
    result = dict(restored=done, skipped=skipped, kept_out=kept_out, manual=manual)
    if retry:
        checkpoint()
        result['retry'] = retry
    else:
        events.save(folder / DONE, dict(result, t=time.time()))
    return result


def dismiss(name):
    if not manifest(name) and not unverified(name):
        raise ValueError('这一批改动找不到了。')
    events.save(aside() / name / DONE, dict(dismissed=True, t=time.time()))
    return dict(ok=True)


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        if os.environ.get('CREATOR_SEAT'):
            raise ValueError('只有用户能恢复自己的改动。')
        command = argv[0] if argv else 'list'
        out = listing() if command == 'list' else restore(argv[1]) if command == 'restore' and len(argv) == 2 else \
            dismiss(argv[1]) if command == 'dismiss' and len(argv) == 2 else None
        if out is None:
            raise ValueError('不认识的操作。')
    except OSError:
        out = dict(error='恢复进度没能保存，请核对设置后再试。')
    except ValueError as error:
        out = dict(error=str(error))
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main(sys.argv[1:])
