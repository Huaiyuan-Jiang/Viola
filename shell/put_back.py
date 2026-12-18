"""窗口里「你改的设置被改回了，要不要恢复」背后的读写。

成员干活时，台子一轮结束会把用户文件夹里只有用户能改的文件恢复成这一轮开始时的样子（core/gate/facts.py 的 unseal），改过的版本挪进
用户文件夹的「未生效的改动」。窗口起的台子手里有窗口的钥匙，挪完在那一批的文件夹里写一份签了名的 清单.json（facts.restorable）。
这里只认钥匙验得过的清单：list 列出还没处理的几批，restore 把一批放回去（每个文件先核摘要，和清单不一样的不放），dismiss 记成不要了。
钥匙只在窗口和它自己起的进程的内存里（shell/user_wrote.cjs），成员写的清单验不过，界面上不会出现。只给用户用：带 CREATOR_SEAT 的不办。

用法：python -B shell/put_back.py list | restore <批名> | dismiss <批名>，答案是一行 JSON。
"""
import hashlib
import hmac
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import events  # noqa: E402
from core.gate import facts  # noqa: E402   # 一加载就把钥匙从环境里拿掉

DONE = '已处理.json'
NAME = re.compile(r'^[0-9]{8}-[0-9]{6}-[0-9]+-[0-9]+$')
# 花钱的预先同意、生成预算、插件密钥、交付检查的确认表：不给一键采用，只认用户在对应页面里亲手改（被成员偷改、改回以后
# 不能再哄用户在横幅上点一下就生效）。横幅只说没生效，请用户去对应页面重新设。
MANUAL = re.compile(r'(?:^|/)(?:不用问(?:的事)?\.md|生成预算\.json|approved_checks\.json)$|(?:^|/)插件密钥/', re.I)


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
    if not facts.WINDOW_KEY or not NAME.fullmatch(name) or facts._jumps(str(folder)) or not folder.is_dir():
        return None
    got = events.peek(folder / '清单.json')
    if not isinstance(got, dict) or not isinstance(got.get('files'), dict) or not isinstance(got.get('mac'), str):
        return None
    body = {k: v for k, v in got.items() if k != 'mac'}
    mac = hmac.new(facts.WINDOW_KEY.encode('utf-8'), json.dumps(body, ensure_ascii=False, sort_keys=True).encode('utf-8'), hashlib.sha256).hexdigest()
    return got if hmac.compare_digest(mac, got['mac']) and got.get('name') == name else None   # 签的是它自己那一批的名字：抄到别的批名下不认


def listing():
    out = []
    try:
        names = sorted((p.name for p in aside().iterdir() if NAME.fullmatch(p.name)), reverse=True)
    except OSError:
        names = []
    for name in names[:facts.ASIDE_KEEP]:
        if (aside() / name / DONE).exists() or not (got := manifest(name)):
            continue
        lost = sorted(shown(p) for p, e in got['files'].items() if isinstance(e, list) and 'lost' in e[2:])   # 用户这一轮在窗口里改过、之后又被别人改了的
        files = sorted(shown(p) for p in got['files'])
        manual = [f for f in files if MANUAL.search(f)]
        taken = {shown(p) for p, e in got['files'].items() if isinstance(e, list) and {'lost', 'over'} & set(e[2:])}   # 本来就不放回的
        out.append(dict(name=name, files=files, lost=lost, manual=manual, adoptable=[f for f in files if f not in manual and f not in taken],
                        t=int(got.get('t') or 0) // 10 ** 9))
    return dict(items=out)


def restore(name):
    got = manifest(name)
    if not got:
        raise ValueError('这一批改动找不到了，或者不是软件留下的，没有恢复。')
    folder, done, skipped, kept_out, manual = aside() / name, [], [], [], []
    for path, entry in sorted(got['files'].items()):
        rel, digest = (entry + ['', ''])[:2] if isinstance(entry, list) else ('', '')
        if MANUAL.search(shown(path)):   # 只认用户在对应页面里亲手改
            manual.append(shown(path))
            continue
        if isinstance(entry, list) and {'lost', 'over'} & set(entry[2:]):   # 挪开的那份不是用户的（用户改完又被别人改了）：不当成用户的放回去
            kept_out.append(shown(path))   # 本来就不放：不算没采用成功（横幅另有一句说它们）
            continue
        try:
            if digest == facts.GONE_FILE:
                facts.wrote(path, removed=True)   # 先留回执再删：赶上一轮结束也不被改回
                if os.path.lexists(path) and not facts._jumps(path):
                    os.remove(path)
                done.append(shown(path))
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
            spare = f'{path}.{os.getpid()}.restore.tmp'
            Path(spare).write_bytes(data)
            facts.wrote(path, data)   # 先留回执再换上：有成员正在干活也算用户改的（facts._receipt）
            os.replace(spare, path)
            done.append(shown(path))
        except OSError:
            skipped.append(shown(path))
    events.save(folder / DONE, dict(restored=done, skipped=skipped, kept_out=kept_out, manual=manual, t=time.time()))
    return dict(restored=done, skipped=skipped, kept_out=kept_out, manual=manual)


def dismiss(name):
    if not manifest(name):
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
    except ValueError as error:
        out = dict(error=str(error))
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main(sys.argv[1:])
