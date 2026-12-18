"""干活记录里「运行了一条命令」换成人话（干活记录连着一排「运行了一条命令」，看不出在搜、在下、在渲染还是卡住了）。

核心的时间线只给那一句（core/desk/project.py 的 DID），但它的 id 是「活的编号:那一行在 events.jsonl 里的字节位置」。
桥接拿到新事件时按这个位置回去读那一行原始的 tool 事件，从参数里取出命令，写成「做什么：命令开头」。核心一行不改。
读不到、认不出就原样留着那一句，不猜。只读项目 .creator/jobs/ 里的记录，不碰别处。
"""
import json
import re
from pathlib import Path

PLAIN = '运行了一条命令'
SHOW = 72   # 命令开头最多摆多少字（悬停提示里是整句）
# 程序名 → 在做什么（只认常见的；认不出就留核心那句「运行了一条命令」，不把程序名摆给用户，比如「运行 for」「运行 sed」）
DOING = {
    'ffmpeg': '处理音视频', 'ffprobe': '查看音视频信息', 'magick': '处理图片', 'convert': '处理图片',
    'curl': '下载', 'wget': '下载', 'invoke-webrequest': '下载', 'iwr': '下载', 'yt-dlp': '下载视频',
    'ls': '看文件夹里有什么', 'dir': '看文件夹里有什么', 'get-childitem': '看文件夹里有什么', 'gci': '看文件夹里有什么', 'tree': '看文件夹里有什么',
    'find': '找文件', 'rg': '在文件里找字', 'grep': '在文件里找字', 'findstr': '在文件里找字', 'select-string': '在文件里找字',
    'cat': '看文件内容', 'type': '看文件内容', 'get-content': '看文件内容', 'head': '看文件内容', 'tail': '看文件内容', 'more': '看文件内容',
    'mkdir': '建文件夹', 'md': '建文件夹', 'new-item': '建文件或文件夹',
    'cp': '复制文件', 'copy': '复制文件', 'copy-item': '复制文件', 'xcopy': '复制文件', 'robocopy': '复制文件',
    'mv': '挪文件', 'move': '挪文件', 'move-item': '挪文件', 'ren': '改文件名', 'rename-item': '改文件名',
    'rm': '删文件', 'del': '删文件', 'remove-item': '删文件', 'rmdir': '删文件夹',
    'git': '用 git', 'node': '运行脚本', 'npm': '用 npm', 'npx': '用 npx', 'pip': '安装软件包',
    'echo': '输出一段字', 'write-output': '输出一段字', 'sleep': '等一会儿', 'start-sleep': '等一会儿', 'timeout': '等一会儿',
}
SHELLS = {'powershell', 'pwsh', 'cmd', 'bash', 'sh'}
LOOPS = {'for', 'while', 'until', 'if', 'foreach', 'foreach-object', '%'}   # 循环、判断：看里面那条在做什么
BODY = re.compile(r'\b(?:do|then)\s+(.+?)\s*;?\s*(?:\b(?:done|fi|else)\b|$)|\{\s*(.+?)\s*\}', re.I | re.S)


def _tokens(cmd):
    return re.findall(r'"[^"]*"|\'[^\']*\'|\S+', cmd)


def _bare(tok):
    t = tok.strip('"\'').replace('\\', '/').rstrip('/')
    t = t.rsplit('/', 1)[-1].lower()
    return t[:-4] if t.endswith('.exe') else t


def _first(cmd):
    """去掉开头的 cd ...（&&、;、换行隔开）以后的那一段。"""
    parts = [p.strip() for p in re.split(r'&&|;|\n', cmd) if p.strip()]
    for p in parts:
        if not re.match(r'^(cd|set-location|pushd|chcp|set|\$env:)\b', p, re.I):
            return p
    return parts[0] if parts else ''


def doing(cmd, depth=0):
    """一条命令在做什么（人话），认不出给 None。"""
    seg = _first(str(cmd or ''))
    toks = _tokens(seg)
    if not toks:
        return None
    prog = _bare(toks[0])
    if prog in SHELLS and depth < 2:   # powershell -Command "..."、cmd /c ...、bash -c "...": 看里面那条
        for i, t in enumerate(toks[1:], 1):
            if t.lower() in ('-command', '-c', '/c', '/k') and i + 1 < len(toks):
                return doing(' '.join(x.strip('"\'') for x in toks[i + 1:]), depth + 1)
        return None
    if prog in LOOPS:   # for f in *.mp4; do ffmpeg ...; done、foreach (...) { ... }：看 do / then / 花括号里面那条；没有或认不出给 None
        m = BODY.search(str(cmd or '')) if depth < 2 else None
        body = m and (m.group(1) or m.group(2))
        return doing(body, depth + 1) if body else None
    if prog in ('python', 'python3', 'py', 'pythonw'):
        rest = toks[1:]
        for i, t in enumerate(rest):
            if t == '-m' and i + 1 < len(rest):   # 模块名不摆（python -m whisper 写「运行了一段程序」），pip 照 pip 写
                return '安装软件包' if rest[i + 1].strip('"\'').lower() == 'pip' else '运行了一段程序'
            if t == '-c':
                return '运行一小段程序'
            if not t.startswith('-'):
                # 软件自己 .creator 里的脚本（AI 叫同伴、自查用的 kit/tool.py）不报文件名：那是软件内部的东西（干活记录里「跑脚本 tool.py」）。
                # 核心现在自己给这类命令写在做什么（问了谁、自己检查了一遍），给了就轮不到这里；这里只管核心还写「运行了一条命令」的
                if '.creator/' in t.strip('"\'').replace('\\', '/'):
                    return '用了软件给的小工具'
                return '运行了一段程序' if t.strip('"\'').lower().endswith('.py') else '运行程序'   # 别的 .py 也不报文件名
        return '运行程序'
    if prog in DOING:   # git 也照表写「用 git」，不接子命令
        return DOING[prog]
    return None


def command_of(args):
    if not isinstance(args, dict):
        return None
    for k in ('command', 'cmd', 'commandLine', 'script'):
        v = args.get(k)
        if isinstance(v, list):
            v = ' '.join(str(x) for x in v)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def words(cmd):
    """干活记录里这一步在做什么（「处理音视频」）；命令原文不摆给用户看。
    认不出在做什么就写「运行了一条命令」；命令为空回 None。"""
    flat = ' '.join((_first(str(cmd or '')) or str(cmd or '')).split())   # 开头的 cd 不摆
    if not flat:
        return None
    return doing(cmd) or '运行了一条命令'


def describe(home, events):
    """把 events 里「运行了一条命令」那几条（job 层，id 是「编号:字节位置」）换成人话；原地改，回改了几条。"""
    jobs, changed, cache = Path(home) / 'jobs', 0, {}
    for e in events:
        text = e.get('text')
        if e.get('layer') != 'work' or not isinstance(text, str) or not text.startswith(PLAIN):
            continue
        m = re.fullmatch(r'(\d+):(\d+)', str(e.get('id') or ''))
        if not m:
            continue
        path = jobs / m.group(1) / 'events.jsonl'
        try:
            f = cache.get(path)
            if f is None:
                if not path.is_file() or Path(home).resolve() not in path.resolve().parents:   # 指到项目外的联接不读
                    continue
                f = cache[path] = open(path, 'rb')
            f.seek(int(m.group(2)))
            raw = json.loads(f.readline())
        except (OSError, ValueError):
            continue
        said = words(command_of(raw.get('args'))) if isinstance(raw, dict) and raw.get('kind') == 'tool' else None
        if said:
            e['text'] = said
            changed += 1
    for f in cache.values():
        f.close()
    return changed
