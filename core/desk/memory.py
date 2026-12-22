"""记忆三件套，只用标准库，import 时不读不写任何文件：

1. 常驻硬规矩卡：build_sticky_card 生成一张不超过 450 字的短卡（你是谁、目录边界、怎么叫同伴、出错怎么报、不私开别的 AI 程序），
   should_reinject 判断什么时候该把它再发给模型一次（对话被压缩、卡变了、聊得太长、从没发过）。
2. 跨项目用户偏好档案 UserProfile：存在用户自己的数据目录里，不属于任何项目。AI 只能提议，用户点头后才写进正式档案。
3. 紧凑目标卡 GoalCard：目标、交付物、不做、成功标准、预计耗时，五行，能在 JSON 和展示文字之间来回转换；支持持久化到 `.creator/goal.json`。

这里不写任何人的名字、路径或账号。目录名直接复用 core/bases/base.py 的 user_dir。
"""
import contextlib
import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, fields
from pathlib import Path

from .. import events
from ..bases.base import USER_DIR_NAME, user_dir as default_user_dir, user_file

PROFILE_FILE, POOL_FILE, CHOSEN_FILE = '用户偏好.md', '待确认偏好.json', '设置里选的规矩.json'
PROJECT_HOME, GOAL_FILE = '.creator', 'goal.json'
CARD_LIMIT = 450        # 常驻硬规矩卡的字数上限
REINJECT_EVERY = 12     # 距离上次发卡过了这么多轮，就再发一次
KEEP_ALIVE = '记不清这些时重读 {kit}/说明.md。'

user_dir = default_user_dir


# ---- 一、常驻硬规矩卡

def _short(text, most):
    text = str(text)
    return text if len(text) <= most else '…' + text[-(most - 1):]


def _mates_text(mates, most=None):
    """mates 可以是 {席位名: {title: ...}} 或 席位名的列表；写成「`名字`（称呼）」。"""
    items = list(mates.items()) if isinstance(mates, dict) else [(m, {}) for m in (mates or [])]
    if most is not None and len(items) > most:
        items = items[:most]
        suffix = ' 等'
    else:
        suffix = ''
    return '、'.join(f'`{_short(name, 32)}`' + (f'（{_short(info.get("title"), 20)}）' if isinstance(info, dict) and info.get('title') else '') for name, info in items) + suffix


def build_sticky_card(seat, title, kit, work_dir, mates, hard_rules=(), persona=''):
    """一张不超过 CARD_LIMIT 字的硬规矩卡。太长时先缩短同伴名单和路径，缩到最短还放不下才从最后面去掉额外规矩；还放不下就报错，不悄悄截断。
    hard_rules：这个项目额外要守的几条，写在前面的更要紧。persona：带队那位的人设一句话（小薇.md 的一句话版），写在最前面代替「你是谁」。"""
    seat, title, kit, work_dir = _short(seat, 32), _short(str(title or '').strip(), 40), str(kit), str(work_dir).replace('\\', '/')   # names bounded: never too long to fit
    extra = [str(r).strip().rstrip('。') for r in (hard_rules or ()) if str(r).strip()]

    line = str(persona or '').strip()
    whos = [line, line.split('，')[0].rstrip('。') + '。'] if line else [None]   # the whole line; short of room, only its name: the user's rules go before it

    def card(rules, mates_most, path_most, kit_most, said):
        who = f'你是「{title}」（名字 {seat}）。' if title else f'你的名字是 {seat}。'
        if said:   # the one leading: who it is in the card's own words; a title the user gave it, and the name to type, after
            who = said + (f'在这里叫「{title}」。' if title else '') + f'命令里你的名字是 {seat}。'
        kit_here = _short(kit, kit_most)
        names = _mates_text(mates, mates_most)
        call = (f'同伴：{names}。找它们用 python {kit_here}/tool.py ask 名字 "要它做的事"，没亲眼看过的东西不替它们担保。'
                if names else '项目里只有你一位，没有同伴可找。')
        lines = ['【常驻硬规矩卡】', who,
                 f'目录：只在 {_short(work_dir, path_most)} 里读写，不碰它外面的文件。',
                 call,
                 '出错：做不成就在回话里写清哪块没做成、为什么，不假装做完；缺文件先问给你这件活的那一位。',
                 '不要在命令行里另开别的 AI 程序。']
        if rules:
            lines.append('另外：' + '；'.join(rules) + '。')
        lines.append(KEEP_ALIVE.format(kit=kit_here))
        return '\n'.join(lines)

    for keep in range(len(extra), -1, -1):   # every rule kept as long as any shorter list of mates and paths, or a shorter who, still fits
        for said in whos:
            for mates_most, path_most, kit_most in ((None, 10_000, 10_000), (3, 10_000, 10_000), (3, 40, 10_000), (2, 40, 10_000), (1, 40, 10_000), (2, 30, 30), (1, 20, 20)):
                if len(text := card(extra[:keep], mates_most, path_most, kit_most, said)) <= CARD_LIMIT:
                    return text
    raise ValueError(f'常驻硬规矩卡缩到最短也有 {len(text)} 字，超过 {CARD_LIMIT} 字。检查成员名字、称呼和路径是不是太长。')


def chosen_rules():   # what the user picked in the window's settings for every seat: CHOSEN_FILE in the user folder, a list of lines
    rules = user_file(CHOSEN_FILE, [])
    return [str(r).strip() for r in rules if str(r).strip()] if isinstance(rules, list) else []


def card_hash(card):
    """卡的指纹。卡的内容变了（换了同伴、改了规矩），指纹就变，需要重发。"""
    return hashlib.sha256(card.encode('utf-8')).hexdigest()[:16]


def reinject_reason(turns_since_card, compacted, current_hash, sent_hash, every=REINJECT_EVERY):
    """该重发的原因（一句话），不用重发就是 None。
    sent_hash 是最近一次发给这个会话的卡的指纹，从没发过写 None 或空；compacted 是底座刚压缩过对话或重开了会话。"""
    if not sent_hash:
        return '这个会话还没收到过这张卡'
    if compacted:
        return '对话被压缩过，开头的规矩可能已经被摘要掉了'
    if current_hash != sent_hash:
        return '卡的内容变了'
    if turns_since_card is None or turns_since_card >= every:
        return f'距离上次发卡已经过了 {turns_since_card if turns_since_card is not None else "很多"} 轮'
    return None


def should_reinject(turns_since_card, compacted, current_hash, sent_hash, every=REINJECT_EVERY):
    return reinject_reason(turns_since_card, compacted, current_hash, sent_hash, every) is not None


# ---- 二、跨项目用户偏好档案

SECRET = re.compile(r'(?i)\b(sk|ark)-[A-Za-z0-9_-]{8,}|bearer\s+[A-Za-z0-9._~+/=-]{8,}|(api[_-]?key|token|secret|password)\s*[:=]\s*\S{6,}')
MOST_TEXT = 200   # 一条偏好最长多少字


def _canon(text):
    """One preference however it is written: blanks folded, the provenance an approval adds at the end left off."""
    return re.sub(r'（(?:来自 [^（）]*，)?\d{4}-\d\d-\d\d）$', '', ' '.join(str(text).split())).strip()


def _atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.part')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


class UserProfile:
    """跨项目的用户偏好。正式档案是 user_dir/用户偏好.md（用户可以用记事本直接改，每条一行，以「- 」开头）；
    AI 提议的先进 user_dir/待确认偏好.json，只有用户点头（approve_preference）才写进正式档案。
    user_dir 不写就用默认的用户数据目录；写成项目里的 .creator 文件夹会被拒绝。待确认池的每次读改写都在跨进程的锁里做完。"""

    def __init__(self, target_dir=None):
        self.dir = Path(target_dir) if target_dir is not None else default_user_dir()
        if PROJECT_HOME in {p.lower() for p in self.dir.resolve().parts}:
            raise ValueError(f'用户偏好不能存进项目的 {PROJECT_HOME} 文件夹：它要跨项目用，也不该跟着项目走。')
        self.file, self.pool_file = self.dir / PROFILE_FILE, self.dir / POOL_FILE

    @contextlib.contextmanager
    def _locked(self, wait=10.0):
        """The queue's one writer at a time, across desks and processes (a lock file the system lets go of when its process dies)."""
        end = time.time() + wait
        while not (hold := events.claim(self.dir / (POOL_FILE + '.lock'))):
            if time.time() > end:
                raise ValueError('待确认偏好正被别处改写，过几秒再试。')
            time.sleep(0.05)
        try:
            yield
        finally:
            events.let_go(hold)

    def _pool(self, strict=False):
        try: data = json.loads(events.patiently(lambda: self.pool_file.read_text(encoding='utf-8-sig')))
        except FileNotFoundError: return dict(next_id=1, items=[])
        except (OSError, ValueError, RecursionError):   # nested thousands deep reads as no pool, as one cut short does
            if strict: raise ValueError(f'待确认偏好文件（{self.pool_file}）现在读不到或坏了，这次没有改，免得丢掉原来的记录。若确认文件已损坏，可先备份再删除它。') from None
            return dict(next_id=1, items=[])
        if isinstance(data, dict) and isinstance(data.get('items'), list):   # an item that is no proposal (a number, one without its text
            data['items'] = [i for i in data['items'] if isinstance(i, dict) and isinstance(i.get('text'), str) and type(i.get('id')) is int   # or id)
                             and i.get('status') in ('pending', 'approved', 'rejected')]   # is left out, the rest read as they are
            data['next_id'] = max([data['next_id'] if type(data.get('next_id')) is int else 1, *(i['id'] + 1 for i in data['items'])])
            return data
        if strict: raise ValueError(f'待确认偏好文件（{self.pool_file}）格式不对，这次没有改，免得丢掉原来的记录。若确认文件已损坏，可先备份再删除它。')
        return dict(next_id=1, items=[])

    def _save_pool(self, pool):
        _atomic(self.pool_file, json.dumps(pool, ensure_ascii=False, indent=1))

    def approved(self):
        """正式档案里的每一条（不带「- 」），按文件里的先后。"""
        try:
            text = events.readable(self.file, lambda: self.file.read_text(encoding='utf-8-sig'))   # in another encoding: named, with how to fix it
        except OSError:
            return []
        return [m.group(1).strip() for m in (re.match(r'^\s*[-*]\s+(.+)$', line) for line in text.splitlines()) if m and m.group(1).strip()]

    def pending(self):
        """待用户确认的提议：[{id, text, source_project, proposed_at}]。"""
        return [dict(i) for i in self._pool()['items'] if i['status'] == 'pending']

    def propose_preference(self, text, source_project=''):
        """AI 提议一条偏好，进待确认池，返回它的编号。不会碰正式档案。
        同样的话已经在待确认里：返回原来的编号。已经在档案里、或用户拒绝过：报错，别再提。"""
        text = ' '.join(str(text).split())
        if not text:
            raise ValueError('偏好的内容是空的。')
        if len(text) > MOST_TEXT:
            raise ValueError(f'一条偏好最多 {MOST_TEXT} 字，这条 {len(text)} 字。拆成几条，或者只写要点。')
        if SECRET.search(text):
            raise ValueError('这条里像是带了密钥或口令，偏好档案不存这些。')
        with self._locked():
            return self._propose(text, source_project)

    def _propose(self, text, source_project):
        if _canon(text) in {_canon(t) for t in self.approved()}:
            raise ValueError('这条已经在用户偏好里了。')
        pool = self._pool(strict=True)
        for item in pool['items']:
            if _canon(item['text']) == _canon(text):
                if item['status'] == 'pending':
                    return item['id']
                raise ValueError('用户拒绝过这条，不再提。' if item['status'] == 'rejected' else '这条已经在用户偏好里了。')
        project = Path(str(source_project).replace('\\', '/')).name if source_project else ''
        item = dict(id=pool['next_id'], text=text, source_project=project, proposed_at=time.strftime('%Y-%m-%d %H:%M:%S'), status='pending')
        pool['items'].append(item)
        pool['next_id'] += 1
        self._save_pool(pool)
        return item['id']

    def _find(self, pool, item_id):
        for item in pool['items']:
            if item['id'] == item_id:
                return item
        raise KeyError(f'待确认里没有 {item_id} 号偏好。')

    def approve_preference(self, item_id):
        """用户点头：这一条写进正式档案，返回写进去的那句话。只给用户操作的界面调用，AI 不调用。"""
        with self._locked():
            return self._approve(item_id)

    def _approve(self, item_id):
        pool = self._pool(strict=True)
        item = self._find(pool, item_id)
        if item['status'] != 'pending':
            raise ValueError(f'{item_id} 号偏好已经处理过了（{"写进了档案" if item["status"] == "approved" else "被拒绝了"}）。')
        when, where = str(item.get('proposed_at') or '')[:10], str(item.get('source_project') or '')   # either missing in a pool written by hand
        line = f'- {item["text"]}' + (f'（来自 {where}，{when}）' if where else f'（{when}）' if when else '')
        try:
            body = events.patiently(lambda: self.file.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            body = '# 用户偏好\n这份档案存在本机用户目录里，不属于任何项目。只有用户点过头的条目才会写进来，也可以直接用记事本改。\n\n'
        except (OSError, UnicodeDecodeError):
            raise ValueError(f'用户偏好文件（{self.file}）现在读不到或不是 UTF-8 编码，这次没有改，免得覆盖原来的内容。请检查该文件或另存为 UTF-8 后再试。') from None
        if line not in body.splitlines():
            _atomic(self.file, body.rstrip('\n') + '\n' + line + '\n')
        item['status'] = 'approved'
        self._save_pool(pool)
        return item['text']

    def reject_preference(self, item_id):
        """用户不要这一条。档案不动；同样的话以后不会再被提议。"""
        with self._locked():
            pool = self._pool(strict=True)
            item = self._find(pool, item_id)
            if item['status'] != 'pending':
                raise ValueError(f'{item_id} 号偏好已经处理过了。')
            item['status'] = 'rejected'
            self._save_pool(pool)

    def render_profile_snippet(self, max_chars=800):
        """放进开场说明的一小段：只有用户点过头的偏好，不含待确认的。放不下时留最新的，并说还有几条没放。没有偏好就是空字符串。"""
        lines = self.approved()
        if not lines or max_chars <= 0:
            return ''
        head = '用户的长期偏好（跨项目，用户点过头的，冲突时以用户当下说的为准）：'
        kept = []
        for text in reversed(lines):
            tail = f'\n（还有 {len(lines) - len(kept) - 1} 条旧的没放进来）' if len(kept) + 1 < len(lines) else ''
            candidate = head + ''.join(f'\n- {t}' for t in [text] + kept) + tail
            if len(candidate) > max_chars:
                break
            kept.insert(0, text)
        if not kept:
            return ''
        rest = len(lines) - len(kept)
        return head + ''.join(f'\n- {t}' for t in kept) + (f'\n（还有 {rest} 条旧的没放进来）' if rest else '')


def propose_preference(text, source_project='', target_dir=None):
    """AI / 小工具提议一条偏好进待确认池，绝不碰正式档案或项目目录。"""
    return UserProfile(target_dir).propose_preference(text, source_project=source_project)


# ---- 三、紧凑目标卡

LABELS = dict(goal='目标', deliverables='交付物', not_doing='不做', success='成功标准', eta='预计耗时')
ALIASES = {'目标': 'goal', '交付物': 'deliverables', '交付': 'deliverables', '交付内容': 'deliverables', '不做': 'not_doing', '不做的事': 'not_doing',
           '不包括': 'not_doing', '成功标准': 'success', '怎么算成功': 'success', '验收标准': 'success', '预计耗时': 'eta', '耗时': 'eta',
           '预计时间': 'eta', '时间': 'eta'}
MOST_FIELD = 120   # 每一行最长多少字，再长就不叫紧凑了
LINE = re.compile(r'^\s*(?:[-*•]\s+|\d+[.、)]\s*)?\**\s*([^：:*\s][^：:*]{0,7}?)\s*\**\s*[：:]\s*\**\s*(.*?)\s*$')


@dataclass(frozen=True)
class GoalCard:
    """五行目标卡。每一项一行文字；交付物、不做、成功标准有几样就用「；」隔开写在同一行。"""
    goal: str
    deliverables: str
    not_doing: str
    success: str
    eta: str

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, (list, tuple)):
                value = '；'.join(str(v).strip() for v in value if str(v).strip())
            value = ' '.join(str(value or '').split())
            if not value:
                raise ValueError(f'目标卡的「{LABELS[f.name]}」是空的。没有要写的就写「无」。')
            if len(value) > MOST_FIELD:
                raise ValueError(f'目标卡的「{LABELS[f.name]}」有 {len(value)} 字，一行最多 {MOST_FIELD} 字，请写短。')
            object.__setattr__(self, f.name, value)

    def to_dict(self):
        return {f.name: getattr(self, f.name) for f in fields(self)}

    def to_json(self):
        return json.dumps(self.to_dict(), ensure_ascii=False)

    def to_text(self):
        """展示和存档用的五行文字，parse_text 能原样读回来。"""
        return '\n'.join(f'{LABELS[f.name]}：{getattr(self, f.name)}' for f in fields(self))

    def rows(self):
        """窗口里一行一行画：[(标签, 内容)]。"""
        return [(LABELS[f.name], getattr(self, f.name)) for f in fields(self)]

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError('目标卡要是一个对象，里面有 goal、deliverables、not_doing、success、eta。')
        missing = [LABELS[f.name] for f in fields(cls) if f.name not in data]
        if missing:
            raise ValueError('目标卡缺：' + '、'.join(missing) + '。')
        return cls(**{f.name: data[f.name] for f in fields(cls)})

    @classmethod
    def from_json(cls, text):
        try:
            return cls.from_dict(json.loads(text))
        except json.JSONDecodeError as error:
            raise ValueError(f'目标卡的 JSON 读不了：{error.msg}。') from None

    @classmethod
    def parse_text(cls, text, strict=True):
        """从五行文字读出目标卡。认「目标：」「目标:」、行首的 - 或编号、加粗的标签，以及几个常见的叫法（怎么算成功、交付）。
        strict：多出来的行、重复的标签、缺的项都报错；不严格时多出来的行忽略，缺的项和重复的仍然报错。"""
        found = {}
        for line in str(text).replace('\r\n', '\n').split('\n'):
            if not line.strip():
                continue
            match = LINE.match(line)
            key = ALIASES.get(match.group(1).strip()) if match else None
            if not key:
                if strict:
                    raise ValueError(f'目标卡里多了一行：「{line.strip()[:30]}」。只写目标、交付物、不做、成功标准、预计耗时这五行。')
                continue
            if key in found:
                raise ValueError(f'目标卡里「{LABELS[key]}」写了两遍。')
            found[key] = match.group(2)
        missing = [LABELS[k] for k in LABELS if k not in found]
        if missing:
            raise ValueError('目标卡缺：' + '、'.join(missing) + '。')
        return cls(**found)

    @classmethod
    def find_in_reply(cls, reply):
        """从一段较长的回话里找出目标卡：连续的五行都对得上就算一张，有几张取最后一张（先引旧卡再写改过的那张时认改过的），找不到返回 None。
        写错的一张（比如某行太长）跳过；每处只看紧接着的五行。"""
        lines = [ln for ln in str(reply).replace('\r\n', '\n').split('\n') if ln.strip()]
        for start in range(len(lines) - len(LABELS), -1, -1):
            block = lines[start:start + len(LABELS)]
            keys = {ALIASES.get(m.group(1).strip()) if (m := LINE.match(line)) else None for line in block}
            if len(keys) == len(LABELS) and None not in keys:
                try:
                    return cls.parse_text('\n'.join(block))
                except ValueError:
                    continue
        return None


def _goal_path(project_dir):
    folder = Path(project_dir)
    return folder / GOAL_FILE if folder.name == PROJECT_HOME else folder / PROJECT_HOME / GOAL_FILE


def save_goal(project_dir, card, job=None, seat='viola'):
    """把Viola定下的五行目标卡原子写入项目的 .creator/goal.json。"""
    if not isinstance(card, GoalCard):
        card = GoalCard.from_dict(card)
    payload = dict(card.to_dict(), saved_at=time.strftime('%Y-%m-%d %H:%M:%S'), seat=seat)
    if job is not None:
        payload['job'] = job
    path = _goal_path(project_dir)
    _atomic(path, json.dumps(payload, ensure_ascii=False, indent=1) + '\n')
    return path


def read_goal(project_dir):
    """读出项目最近一次保存的五行目标卡（GoalCard），没有或读不出时返回 None。"""
    path = _goal_path(project_dir)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        return GoalCard.from_dict(data)
    except (OSError, ValueError):
        return None
