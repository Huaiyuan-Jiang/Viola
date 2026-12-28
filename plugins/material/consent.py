"""录音要不要发给网上的转写服务，只看用户本人答过什么。答案由软件记在用户文件夹的 答复/只问一次/ 里，一家一份，所有项目、窗口和命令行都读同一份：
- 答了允许：照发。答了不发：一片都不再送。
- 没答过、这一刻读不出来：不当成不许，也不当成许。一边等一边留个字条，软件看到字条就在小薇里问用户（core/desk/standing.py，问话写在 plugin.json 的 asks）。
- 文件是别的程序也写得到的，所以每份答案都带签名，用户点的那一下由软件签上。没有签名、对不上、不是最近那一次的，都当成还没答，等软件放回原样。
这里只读答案、只写字条，没有替用户答的办法。asr_minimax.py、asr_deepseek.py 被单独起来时也按路径载入这一份，所以只用标准库。"""
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path

KEYS = {'MiniMax': 'material.send_minimax', 'DeepSeek': 'material.send_deepseek'}
FOR = 'CREATOR_ASKING_FOR'   # 转写脚本从这里知道是哪个项目、哪位成员的活在等：[项目文件夹, 成员]
LOOK, TOUCH = 0.5, 5.0   # 多久看一次答案、多久动一次字条（软件只认 30 秒内动过的）
SIGNED_BY = 'answers.send_key.json'   # 签名用的钥匙，和每一件用户最近一次是什么时候答的
PATIENCE = 24 * 3600   # 最多等一天就收工：录音还没送出去，下次再要会接着问

NO = ('用户选了不把声音发给 {name}，这份录音没有转成文字。'
      '请把这件事告诉用户，并同时说明：想让小薇听懂录音，还可以用本地转写工具，要不要装由用户定，在「设置 → 通用」里就能找到，用它转写，录音不离开这台电脑；以后想改主意，也在那里改。'
      '这两样都由用户自己来，你别动手，也别再问要不要发。要听录音的部分先放着，也别交给能直接听音频的 AI 去听（用户自己说过让它听的除外），别的活接着做。')
STOPPED = '用户改成了不把声音发给 {name}，转写到一半停下了，后面的没有再送。'
FIRST = '《{shown}》要把声音发给 {name} 才能转成文字，需要用户本人先同意，软件这就去问用户。声音还没有发出去。用户选了允许就会自动接着转，不用再发起一次。靠这份录音的活先放着，别的活接着做。'
ASKING = ('《{shown}》要把声音发给 {name} 才能转成文字，软件已经问过用户同不同意，用户还没选。声音还没有发出去。用户选了允许就会自动接着转，不用再发起一次。别替用户答，也别再问一遍。'
          '靠这份录音的活先放着，别的活接着做。')
UNASKED = ('《{shown}》要把声音发给 {name} 才能转成文字，需要用户本人同意，现在还没有问到用户。声音还没有发出去。小薇打开这个项目时会自己问；用户也可以现在就到「设置 → 通用」里选允许还是不发。'
           '选了允许就会自动接着转。靠这份录音的活先放着，别的活接着做。')


class Unanswered(Exception):
    """等到头了用户还没答，或者等的时候用户按了停：什么都没送出去。"""


def _place(*parts):
    raw = os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(raw).joinpath('答复', '只问一次', *parts) if raw and Path(raw).is_absolute() else None


def _read(path):
    try:
        got = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, AttributeError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


def answer(name):
    """True 允许，False 不发，None 没答过、这一刻读不出来、或者不是用户本人最近答的那一次。签法和 core/desk/standing.py、shell/settings.cjs 一致。"""
    got, by = _read(_place(KEYS[name] + '.json')), _read(_place(SIGNED_BY))
    said, t, mac, key = (str(v) for v in (got.get('answer'), got.get('t'), got.get('mac'), by.get('key')))
    last = str(by['last'].get(KEYS[name])) if isinstance(by.get('last'), dict) else ''
    if said not in ('yes', 'no') or not t.isdecimal() or not mac.isascii() or not re.fullmatch('[0-9a-f]{64}', key) or re.fullmatch('[0-9]{1,19}', last) and int(t) < int(last):
        return None
    ours = hmac.new(key.encode('ascii'), '\n'.join(('creator-answer-1', KEYS[name], said, t)).encode('utf-8'), hashlib.sha256).hexdigest()
    return said == 'yes' if hmac.compare_digest(mac, ours) else None


def _note(name, work):
    pid = hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24]   # 和核心认项目的算法一样
    return _place('要问', f'{pid}.{KEYS[name]}.json')


def want(name, work, seat='', new=False):
    """留字条：这个项目有活在等这个答案。new：成员又要了一次（软件照它决定停掉过的问话要不要重新问）。写不成不算错，下次再写。"""
    path = _note(name, work)
    if path is None:
        return
    try:
        if not new and path.is_file():
            os.utime(path)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
        temp.write_text(json.dumps(dict(key=KEYS[name], seat=seat, t=time.time()), ensure_ascii=False), encoding='utf-8')
        os.replace(temp, path)
    except OSError:
        pass


def asked(name):
    """软件把这句问话摆到用户面前了没有。"""
    return bool(_read(_place(KEYS[name] + '.问着.json')).get('q'))


def _stopped(work, seat, since):
    """since 以后用户按过停没有（core/desk/standing.py let_go 记的）。"""
    note = _note('MiniMax', work)
    at = _read(note.with_name(note.name.split('.')[0] + '.停.json')) if note else {}
    return any(isinstance(at.get(who), (int, float)) and at[who] > since for who in ('*', seat))


def settled(name, work='', seat='', instead=lambda: False, patience=PATIENCE, sleep=time.sleep, since=None):
    """等到有确定的答案：True 可以送，False 用户选了不发。instead 说有别的路可走了（本机转写装好了）回 None。
    since：成员什么时候要的这份转写。那以后用户按过停的，先收工，再来的「允许」不替它送出去。
    没有哪一种「没问到」「读不出来」会从这里变成不许。"""
    begun, touched = time.monotonic(), None
    while True:
        if since and work and _stopped(work, seat, since):
            raise Unanswered(name)
        got = answer(name)
        if got is not None:
            return got
        now = time.monotonic()
        if now - begun > patience:
            raise Unanswered(name)
        if touched is None or now - touched >= TOUCH:
            if instead():
                return None
            if work:
                want(name, work, seat)
            touched = now
        sleep(LOOK)


def permitted(name):
    """转写脚本送每一片以前问一次。已经允许过、中途一时读不出来的，在这里等，不停。"""
    try:
        work, seat = json.loads(os.environ.get(FOR, '')) if os.environ.get(FOR) else ('', '')
    except (ValueError, TypeError):
        work, seat = '', ''
    return settled(name, work, seat)
