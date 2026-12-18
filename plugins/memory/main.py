"""memory：成员把用户以后所有项目都要的习惯交给软件。只写进项目的 .creator/记忆/提议/，这件活结束后软件收走，
出成卡片给用户确认（用户亲口说过要记住的直接记住，可撤）。记忆本身在用户目录，插件不碰。"""
import argparse
import json
import re
import time
import uuid
from pathlib import Path

TOPICS = ('画幅', '字幕', '声音', '节奏', '交付', '其他')
MOST = 200
SECRET = re.compile(r'(?i)\b(?:sk|ark|ghp|glpat)[-_][A-Za-z0-9_-]{8,}|bearer\s+\S{8,}|(?:api[_-]?key|token|secret|password|cookie)\s*[:=：]\s*\S{4,}'
                    r'|(?<![A-Za-z0-9])[A-Za-z0-9_\-]{40,}(?![A-Za-z0-9])|(?:密码|口令|密钥|验证码|授权码|账号|帐号)\s*(?:是|为|[:=：])\s*\S{3,}')
USAGE = '用法：memory remember "要记住的话" --topic 画幅|字幕|声音|节奏|交付|其他 [--said] [--replaces "旧的那条"] [--set 参数=值 …]'


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def run(args, ctx):
    p = Parser(prog='memory', add_help=False)
    p.add_argument('action', choices=('remember', 'help'))
    p.add_argument('text', nargs='?', default='')
    p.add_argument('--topic', default='其他')
    p.add_argument('--said', action='store_true')
    p.add_argument('--replaces', default='')
    p.add_argument('--set', action='append', default=[])
    try:
        a = p.parse_args(args)
    except ValueError:
        return USAGE, 1
    if a.action == 'help':
        return USAGE + '\n只交换个项目也成立的习惯，不写素材名、客户名、路径、Key、账号和密码。--said 只用在用户亲口说过要记住、以后都这样的条目上。'
    text = ' '.join(a.text.split())
    if not text:
        return '要记住的话是空的。' + USAGE, 1
    if len(text) > MOST:
        return f'一条最多 {MOST} 字，这条 {len(text)} 字。拆成几条，或者只写要点。', 1
    if SECRET.search(text) or SECRET.search(a.replaces):
        return '这条里像有账号、密码或授权码这类私密信息，记忆里不存这些。删掉后再交。', 1
    topic = a.topic if a.topic in TOPICS else '其他'
    values = {}
    for pair in a.set:
        key, eq, value = pair.partition('=')
        if not eq or not key.strip() or not value.strip():
            return '--set 写成 参数=值，比如 --set 整片响度=-14。', 1
        value = value.strip()
        try:
            value = int(value) if re.fullmatch(r'-?\d+', value) else float(value) if re.fullmatch(r'-?\d+\.\d+', value) else value
        except ValueError:
            pass
        values[key.strip()[:40]] = value if not isinstance(value, str) else value[:80]
    folder = Path(ctx['work']) / '.creator' / '记忆' / '提议'
    folder.mkdir(parents=True, exist_ok=True)
    if sum(1 for _ in folder.glob('*.json')) >= 40:
        return '这件活交的条目已经够多了，挑最要紧的交。', 1
    row = dict(text=text, topic=topic, said=a.said, replaces=' '.join(a.replaces.split()) or None, set=values or None, seat=ctx.get('seat'), job=ctx.get('job'))
    name = folder / f'{time.strftime("%Y%m%d%H%M%S")}_{uuid.uuid4().hex[:6]}.json'
    part = name.with_suffix('.part')
    part.write_text(json.dumps(row, ensure_ascii=False), encoding='utf-8')
    part.replace(name)
    return f'已交给软件（{topic}）。这件活结束后会请用户确认，确认了以后所有项目都照着做。'
