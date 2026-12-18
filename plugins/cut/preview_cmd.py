"""剪辑页预览的全屏和预览画质：cut preview full|exit|quality 原画|1/2|1/4，不写参数只看现在的样子。

和剪辑页上点全屏按钮、选预览画质是同一件事。命令在 .creator/cut/preview-ask.json 留一个带编号的请求，
剪辑页开着时每半秒把自己现在的样子写进 preview-state.json、顺便取回请求照做（shell/cut/preview-view.js、page.js）。
命令最多等 WAIT 秒，看到页面记下了这个编号就照页面写的样子回话；页面没开着（样子很久没更新）就说人话，请求随即撤掉，免得用户后来打开剪辑页时突然全屏。
只动剪辑页的预览，时间线文件和出片都不碰。
"""
import json
import os
import secrets
import time

from . import live, ops
from .ops import Bad

WAIT = 3.0       # 最多等页面几秒
FRESH = 3.0      # 页面的样子多久以内写的算剪辑页开着（页面每 0.5 秒交一次，样子没变时主进程隔 1.5 秒才补写一次，见 shell/cut/preview-state.cjs）
QUALITY = {'1': '1', '原画': '1', 'full': '1', '1/2': '1/2', '一半': '1/2', 'half': '1/2', '1/4': '1/4', '四分之一': '1/4', 'quarter': '1/4'}
QUALITY_SAID = {'1': '原画', '1/2': '1/2', '1/4': '1/4'}
ON = ('full', 'on', '全屏', '进全屏')
OFF = ('exit', 'off', 'window', '退出', '退出全屏', '退全屏')
HOW_TO = 'cut preview full（全屏）、cut preview exit（退出全屏）、cut preview quality 原画|1/2|1/4（预览画质），不写参数只看现在的样子'


def parse(argv):
    args = list(argv)
    if '--why' in args:   # 允许带 --why，跟别的命令一样；内容不用
        i = args.index('--why')
        args = args[:i] + args[i + 2:]
    args = [x for x in args if not x.startswith('--why=')]   # --why=为什么 这种写法也认
    if not args:
        return {}
    word = args[0].strip().lower()
    if word in ON and len(args) == 1:
        return {'full': True}
    if word in OFF and len(args) == 1:
        return {'full': False}
    if word in ('quality', '画质') and len(args) == 2:
        q = QUALITY.get(args[1].strip().lower())
        if q:
            return {'quality': q}
        raise Bad(f'预览画质写的「{args[1]}」认不出。能写：原画、1/2、1/4。')
    raise Bad(f'cut preview 不认「{" ".join(args)}」。写法：{HOW_TO}。')


def read(path):
    try:
        if path.is_file() and path.stat().st_size <= 16384:   # 样子里有快捷键表（用户全改过约 3 KB），留足余量
            return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        pass
    return None


def described(s, name_of):
    full = s.get('full') is True
    w, h = (s.get('canvas') or [0, 0])[:2]
    sw, sh = (s.get('shown') or [0, 0])[:2]
    q = QUALITY_SAID.get(s.get('quality'), '原画')
    shown = ('全屏（预览铺满整个窗口' + ('，窗口也是系统全屏' if s.get('window') else '，窗口没有变成系统全屏') + '）') if full else '没有全屏'
    ep = name_of(s.get('file') or '')
    return (f'{shown}；预览画质 {q}（预览画布按 {w}×{h} 像素画，显示成 {sw}×{sh}）'
            + (f'；正在看「{ep}」' if ep else '；还没打开哪一集') + '。')


def name_of(rel):
    """时间线/第1集.json → 第1集；不是时间线里的回空"""
    return rel[len(ops.DIR) + 1:-5] if rel.startswith(ops.DIR + '/') and rel.endswith('.json') else ''


def state_now(work):
    """剪辑页刚交的样子（FRESH 秒以内）；剪辑页没开着回 None。cut zoom、cut shortcuts 也用"""
    s = read(live.folder(work) / 'preview-state.json')
    at = (s or {}).get('at')
    return s if isinstance(s, dict) and isinstance(at, (int, float)) and time.time() - at / 1000 < FRESH else None


def ask_page(work, want):
    """在 preview-ask.json 留一个带编号的请求，最多等 WAIT 秒看剪辑页做完。回 (做完时页面的样子或 None, 剪辑页开着没)。
    没做成的请求撤掉，免得用户后来打开剪辑页时突然照做。cut preview、cut zoom、cut shortcuts --use 都走这里"""
    box = live.folder(work)
    ask_file, state_file = box / 'preview-ask.json', box / 'preview-state.json'
    ask_id = secrets.token_hex(6)
    sent = time.time()
    data = dict(id=ask_id, at=int(sent * 1000), **want)
    tmp = ask_file.with_name(f'preview-ask.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    for n in range(5):   # Windows 上主进程恰好在读它时换名会被拒，稍等再换
        try:
            os.replace(tmp, ask_file)
            break
        except PermissionError:
            if n == 4:
                raise
            time.sleep(0.05)
    got = None
    try:
        while time.time() - sent < WAIT:
            s = read(state_file)
            if isinstance(s, dict) and s.get('done') == ask_id:
                got = s
                break
            time.sleep(0.1)
    finally:
        if (read(ask_file) or {}).get('id') == ask_id:   # 页面没做：撤掉请求，免得用户后来打开剪辑页时突然切过去
            try:
                ask_file.unlink()
            except OSError:
                pass
    return got, got is not None or state_now(work) is not None


CLOSED = '剪辑页现在没开着（软件没开，或者用户没在看「剪辑」这一页），'
REOPEN = '请用户打开软件，进这个项目的「剪辑」，再发一次这条命令。'


def cmd_preview(work, me, argv):
    want = parse(list(argv))
    got, open_now = ask_page(work, want)
    if got is None:
        if not open_now:
            return (CLOSED + ('没切成。' if want else '看不到它现在的样子。')
                    + REOPEN + '全屏和预览画质只管剪辑页的预览，出片不受影响。'), 1
        s = read(live.folder(work) / 'preview-state.json')
        return (f'剪辑页开着，但 {WAIT:g} 秒内没接到这条命令，' + ('没切成' if want else '没读到它现在的样子')
                + f'。现在它是：{described(s, name_of)}再发一次试试。'), 1
    if not want:
        return f'剪辑页开着。现在：{described(got, name_of)}', 0
    if 'quality' in want:
        did = f'预览画质切成了 {QUALITY_SAID[want["quality"]]}'
    else:
        did = '进了全屏' if want['full'] else '退出了全屏'
    if 'full' in want and (got.get('full') is True) != want['full']:
        return f'剪辑页接到了命令，但没{"进" if want["full"] else "退"}成全屏。现在：{described(got, name_of)}', 1
    if 'quality' in want and got.get('quality') != want['quality']:
        return f'剪辑页接到了命令，但预览画质没变过来。现在：{described(got, name_of)}', 1
    return (f'剪辑页{did}。现在：{described(got, name_of)}'
            '预览画质只影响剪辑页里的预览，导出的成片照原画质。'
            + ('用户按 Esc 或再点全屏按钮也能退出；要退出发 cut preview exit。' if want.get('full') else '')), 0


COMMANDS = dict(preview=cmd_preview)
ops.USAGE['preview'] = 'cut preview [full|exit|quality 原画|1/2|1/4]（剪辑页预览全屏、退出全屏、切预览画质；不写参数只看现在的样子。剪辑页要开着）'
ops.EXAMPLE['preview'] = 'cut preview full'
ops.HOW['preview'] = ('和用户在剪辑页上点全屏按钮、选预览画质是同一件事，只动剪辑页的预览，时间线和出片都不变。剪辑页要开着（软件开着、用户在「剪辑」这一页）；'
                      '没开着时命令回话会说，没切成，这时请用户打开再发。回话给出现在的样子：全不全屏、预览画质、预览画布多少像素、在看哪一集。'
                      '预览卡顿时可以切 1/2 或 1/4，看细节时切回原画。')
ops.HOW_OF['preview'] = 'preview'
