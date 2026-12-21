"""交片时把回话和交付说明里写的「发了几条」「几字」「消息号」对这件活的发话回执，已经发出去的对用户说的上限。只读项目内的文件。

只取同一件活的回执（核心交来的任务号，没有就不核）；只在一句话明说的是这条飞书消息时才拿它的数来对，拿不准就不报。"""
import json
import re
import sys
from pathlib import Path

HANDOVER_LABEL = '消息核对'

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from .main import RECEIPTS, asked_limit

HANZI = dict(zip('一二两三四五六七八九十', (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10)))
STRONG = re.compile(r'飞书|私聊|消息号|om_|发话')   # the sentence speaks of this job's feishu messages
ELSEWHERE = re.compile(r'邮件|字幕|审片|评论|文档里|云文档|群公告')   # ... or of something else sent as well: not a count to set against the receipts
COUNT = re.compile(r'(?:发了|发出了?|发送了?|共发了?|发过)\s*([0-9]{1,3}|[一二两三四五六七八九十])\s*条|([0-9]{1,3}|[一二两三四五六七八九十])\s*条(?:文字|消息|私聊|摘要)')
CHARS = re.compile(r'(?<![0-9.])([0-9]{1,4})\s*个?字(?!幕|卡|号|段|节|体)')
BOUND = re.compile(r'(?:不超过|不多于|以内|之内|上限|最多|至多|限|少于|控制在|超过|超了|多了|差)(?:设|设成|设为|定|定为|是|为)?\s*$')   # 「上限设 120 字」也是上限（原来误报成写的字数）
OTHER = re.compile(r'云文档|文档|文案|稿|标题|文件|邮件|日报|报告|简介|说明|评论|全文|详细')   # a count of something else in the same clause
MESSAGE_ID = re.compile(r'\bom_[A-Za-z0-9_]+')
TEXTS = ('.md', '.txt')
MOST_DOCS, MOST_BYTES = 60, 1024 * 1024


def sent(work, scratch, started, job=None):
    """This job's receipts, oldest first. Only the project's own scratch folder is read; another job's (another member's) never count."""
    if job is None:
        return []
    root = Path(work).resolve()
    path = (root / (scratch or '.creator/scratch') / RECEIPTS).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (isinstance(row, dict) and row.get('job') == job and isinstance(row.get('t'), (int, float)) and row['t'] >= started - 1
                and isinstance(row.get('ids'), list) and isinstance(row.get('counts'), list)):
            rows.append(row)
    return rows


def places(work, started, reply):
    """(where, line number, sentence) for the answer and the text files handed over this job, the sentences that speak of feishu messages."""
    root = Path(work).resolve()
    texts = [('回话', reply or '')]
    for top in ('交付', '导出'):
        folder = root / top
        if not folder.is_dir() or not folder.resolve().is_relative_to(root):
            continue
        for p in sorted(folder.rglob('*'))[:MOST_DOCS * 4]:
            try:
                if (p.suffix.lower() in TEXTS and p.is_file() and not p.is_symlink() and p.stat().st_mtime >= started - 1
                        and p.stat().st_size <= MOST_BYTES and p.resolve().is_relative_to(root)):
                    texts.append((p.relative_to(root).as_posix(), p.read_text(encoding='utf-8-sig', errors='replace')))
            except OSError:
                continue
            if len(texts) > MOST_DOCS:
                break
    for where, text in texts:
        for n, line in enumerate(text.splitlines(), 1):
            for sentence in re.split(r'[。；;]', line):
                if STRONG.search(sentence):
                    yield where, n, sentence


def number(token):
    return int(token) if token.isdigit() else HANZI.get(token)


def said(where, n):
    return f'回话第 {n} 行' if where == '回话' else f'{where} 第 {n} 行'


def message_chars(sentence):
    """The character counts a sentence gives this message: in a clause of its own, never a limit, never another thing's count."""
    for clause in re.split(r'[，,、（）()|]', sentence):
        for m in CHARS.finditer(clause):
            before, after = clause[:m.start()], clause[m.end():]
            if BOUND.search(before) or re.match(r'\s*(?:以内|之内|内)', after) or OTHER.search(before) or re.match(r'\s*的', after):
                continue
            yield int(m.group(1))


def reconciled(work, scratch, started, reply, task='', job=None):
    """Sentences for what the answer and the notes say of the messages sent that the receipts do not bear out."""
    rows = sent(work, scratch, started, job)
    if not rows:
        return []
    ids = [i for r in rows for i in r['ids']]
    each = '、'.join(f'{i}（{r["chars"]} 字）' for r in rows for i in r['ids'][:1]) + (f' 等 {len(ids)} 个消息号' if len(ids) > len(rows) else '')
    possible = {c for r in rows for c in r['counts'] if isinstance(c, int)}
    wrong_count, named, wrong_chars = [], set(), {}
    for where, n, sentence in places(work, started, reply):
        named.update(MESSAGE_ID.findall(sentence))
        if ELSEWHERE.search(sentence):
            continue
        for m in COUNT.finditer(sentence):
            k = number(m.group(1) or m.group(2))
            if k is not None and k != len(rows):
                wrong_count.append(f'{said(where, n)}写「{m.group(0)}」')
        for value in message_chars(sentence):
            if not any(abs(value - c) <= 1 for c in possible):
                wrong_chars.setdefault(value, []).append(said(where, n))
    out = []
    unnamed = [i for i in ids if i not in named]
    if wrong_count or (named & set(ids) and unnamed):
        told = '；'.join(wrong_count) or '只写了 ' + '、'.join(i for i in ids if i in named)
        out.append(f'这件活往飞书一共发出 {len(rows)} 次：{each}。{told}。回话和说明照回执写：发了几次、各发了什么、为什么重发。')
    for value, wheres in wrong_chars.items():
        out.append(f'{"、".join(dict.fromkeys(wheres))}写 {value} 字，回执上发出的是 '
                   + '、'.join(f'{r["chars"]} 字' for r in rows) + '（不算链接和空白）。照回执改字数。')
    asked, _ = asked_limit(task)   # 已经发出去的按回执重数，只认拿得准的上限，照发话时的数法（不算链接）
    over = [(i, r['chars'], r.get('total')) for r in rows for i in r['ids'][:1] if asked and isinstance(r.get('chars'), int) and r['chars'] > asked[0]]
    if over:
        out.append('、'.join(f'{i} 不算链接 {n} 字（算上链接 {t} 字）' for i, n, t in over) + f'，用户说了「{asked[1]}」，已经发出去了。'
                   f'回话照实告诉用户哪条超了多少；要补发就先删到 {asked[0]} 字以内。')
    return out


def handover(given):
    try:
        found = reconciled(given['work'], given.get('scratch'), float(given['started']), given.get('reply') or '', given.get('task') or '', given.get('job'))
    except (OSError, ValueError, KeyError, TypeError):
        return [dict(said='消息核对没查完（程序出错）', fixable=False, kind='incomplete', step='消息核对')]
    # 对着回执核出来的硬错有回执为证：严档逐条退回；宽档也退回，和别的插件的同类并进那一次
    return found if given.get('strict') is True else [dict(said=x, fixable=True, sure=True) for x in found]


if __name__ == '__main__':
    answer = handover(json.loads(sys.stdin.buffer.read().decode('utf-8')))
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode('utf-8'))
