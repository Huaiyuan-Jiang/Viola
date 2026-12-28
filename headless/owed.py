"""What the owner asked to be handed over, and which of it the project has no version of yet: for the time-limit reminders
(unattended.CLOCK_HALF, CLOCK_WRAP) to name what is still missing instead of only saying "make a first version of each".

When a job runs out of time with the main film made, the extras (the small version, the cover, the 剪映 package,
the edit notes) are easily left out; a model may never mention the missing one, or say "after the film" and never
get there. So the reminder names them.

Only a rough look, said as such to the model: the owner's lines that list deliverables (a bullet under a line about 交付、导出,
or any bullet that names a file type), each sorted into kinds by its words; the project's files by name and type only (nothing is
opened). Nothing here follows a link or a junction, nothing is read but names and sizes, and the walk is bounded."""
import os
import re
import sys
from pathlib import Path

SKIP_TOP = {'.creator', '素材', '时间线', *(['原片备份'] if sys.platform == 'darwin' else [])}   # the owner's material and the work in progress are not hand-overs
MOST_FILES = 5000
MOST_DEPTH = 6
VIDEO = ('.mp4', '.mov', '.mkv', '.webm')
IMAGE = ('.png', '.jpg', '.jpeg', '.webp')
HEAD = re.compile(r'交付|导出|要交|产出|输出|交出|交给')
BULLET = re.compile(r'^\s*[-*•·]\s+(.+)$')   # 「1. 」「2、」这种编号行是要求的条目或一串交付的抬头，不当成一样交付
PATH = re.compile(r'[`「]((?:交付|导出)/[^`」\s]+\.[A-Za-z0-9]{2,5})[`」]')
SMALL = re.compile(r'480|720|预览|小一号|样片|留档|小样')
SMALL_NAME = re.compile(r'480|720|预览|小一号|样片|留档|小样|_small', re.I)
NAMES = {'.srt': 'SRT 字幕', '.md': 'MD 文档', '.docx': 'Word 文档', '.html': '网页', '.zip': 'zip 包', '.xlsx': 'Excel 表', '.pdf': 'PDF',
         '.csv': 'CSV 表', '.wav': 'WAV', '.mp3': 'MP3', '.txt': 'TXT', '.xml': 'XML'}
WRITTEN = ('说明', '清单', '报告', '讲义', '方案', '手册', '问答')
DOC_WORDS = ('说明', '清单', '报告', '讲义', '方案', '文案', '风险', '自查', '分镜', '标题', '记录', '问答', '手册', '提词', '对照')
EXT_WORDS = [('.md', r'\bMD\b|\.md|markdown|Markdown'), ('.docx', r'docx|Word|word'), ('.html', r'html|HTML|网页'), ('.zip', r'\bzip\b|ZIP|压缩包'),
             ('.xlsx', r'xlsx|Excel|表格'), ('.pdf', r'PDF|pdf'), ('.csv', r'CSV|csv'), ('.wav', r'WAV|wav'), ('.mp3', r'MP3|mp3'),
             ('.srt', r'SRT|srt|字幕文件'), ('.txt', r'\bTXT\b|\.txt')]


def asked(text):
    """[(label, kind, arg)] the owner's words ask to be handed over. kinds: path (that exact file), film, small, nosub, cover (arg: how
    many), draft, ext (arg: (extensions joined by |, a word the name should have, or None))."""
    if not isinstance(text, str):
        return []
    out, seen = [], set()

    def add(label, kind, arg=None):
        if (kind, arg) not in seen:
            seen.add((kind, arg))
            out.append((label, kind, arg))
    for p in PATH.findall(text):
        add(p, 'path', p)
    head = False
    for line in text.splitlines():
        m = BULLET.match(line)
        if not m or line.rstrip().endswith(('：', ':')):   # 「3. 导出：」「交付物（放在 导出/）：」是一串交付的抬头，不是一样交付
            if line.strip():
                head = bool(HEAD.search(line))
            continue
        item = m.group(1).strip()
        core = re.sub(r'[（(][^）)]*[）)]', '', item).replace('`', '').strip(' ：:，,。')   # 括号里是规格和做法，不拿来认是哪样
        if not head and not re.search(r'mp4|视频|成片|封面|剪映|SRT|srt|MD|docx|html|网页|zip|xlsx|WAV|MP3|PDF|CSV', core):
            continue
        label, paths = re.split(r'与|和|及|以及|，|,', core)[0].strip()[:24] or core[:24], PATH.findall(item)
        kinds = len(paths)
        for x in list(paths):   # 「交付/讲义.md 与同名 .docx」：同名的另一种格式也是一样交付；只看原来写的几样（边看边加，两种同名格式就转不出来）
            for ext in re.findall(r'同名\s*`?\.?([A-Za-z]{2,5})', item):
                twin = x.rsplit('.', 1)[0] + '.' + ext.lower()
                if twin != x and twin not in paths:
                    add(twin, 'path', twin); kinds += 1
                    paths.append(twin)
        if '无字幕' in core:
            add(label, 'nosub'); kinds += 1
        if SMALL.search(core) and re.search(r'mp4|视频|预览|样片|小一号', core) and not paths:
            add(label, 'small'); kinds += 1
        if re.search(r'成片|主片|视频|mp4', core) and not kinds:
            add(label, 'film'); kinds += 1
        if '封面' in core:
            n = max(1, len(re.findall(r'横版|竖版|横屏|竖屏', core)))
            add(label if n == 1 else f'{n} 张封面（' + '、'.join(re.findall(r'横版|竖版|横屏|竖屏', core)) + '）', 'cover', n); kinds += 1
        if '剪映' in core:
            add(label, 'draft')
            continue
        if re.search(r'PR|Premiere', core) and re.search(r'xml|XML|工程', core):
            add(label, 'ext', ('.xml', None)); kinds += 1
        word = next((w for w in DOC_WORDS if w in core), None)
        for ext, rx in EXT_WORDS:
            if re.search(rx, core) and not any(x.lower().endswith(ext) for x in paths):
                add(label if not kinds else NAMES.get(ext, ext[1:]), 'ext', (ext, word if ext in ('.md', '.docx', '.txt', '.pdf', '.html') else None))
                kinds += 1
        if not kinds and word in WRITTEN:   # 「剪辑说明」「交付说明与过审风险清单」：没写格式的文字交付
            add(label, 'ext', ('.md|.docx|.txt|.pdf', word))
    if not any(k == 'film' for _, k, _ in out):   # 只要一版无字幕的，它就是主片，名字里不一定带「无字幕」
        out = [(l, 'only_nosub' if k == 'nosub' else k, a) for l, k, a in out]
    return out


def files(folder, limit=MOST_FILES):
    """[(relative path, size)] of the project's files that could be hand-overs: never under SKIP_TOP or a dot folder, never through a
    link or a junction, at most `limit` files and MOST_DEPTH folders deep."""
    root, out = Path(folder), []
    stack = [(root, 0)]
    while stack and len(out) < limit:
        here, depth = stack.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink() or (hasattr(e, 'is_junction') and e.is_junction()):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if depth == 0 and (e.name in SKIP_TOP or e.name.startswith('.')):
                        continue
                    if depth < MOST_DEPTH and not e.name.startswith('.'):
                        stack.append((Path(e.path), depth + 1))
                elif e.is_file(follow_symlinks=False):
                    out.append((Path(e.path).relative_to(root).as_posix(), e.stat(follow_symlinks=False).st_size))
            except (OSError, ValueError):
                continue
    return out[:limit]


def _has(kind, arg, have):
    names = [(p, p.rsplit('/', 1)[-1], s) for p, s in have if s > 0]
    videos = [(p, n) for p, n, s in names if n.lower().endswith(VIDEO) and s > 0 and '试看' not in n]
    if kind == 'path':
        return any(p == arg for p, _, _ in names)
    if kind == 'nosub':
        return any('无字幕' in n for _, n in videos)
    if kind == 'small':
        return any(SMALL_NAME.search(n) for _, n in videos)
    if kind in ('film', 'only_nosub'):
        return any(not SMALL_NAME.search(n) and (kind == 'only_nosub' or '无字幕' not in n) for _, n in videos)
    if kind == 'cover':
        return sum(1 for p, n, _ in names if n.lower().endswith(IMAGE) and ('封面' in p or 'cover' in p.lower()) and '剪映' not in p) >= arg
    if kind == 'draft':
        return any(n in ('draft_meta_info.json', '剪映草稿说明.txt') or ('剪映' in n and n.lower().endswith('.zip')) for _, n, _ in names)
    if kind == 'ext':
        exts, word = arg
        hits = [n for p, n, s in names if n.lower().endswith(tuple(exts.split('|'))) and s > 0 and '剪映' not in p]   # 草稿包里自带的说明不算
        return any(word is None or word in n for n in hits)
    return True


def missing(text, folder):
    """Labels of what the owner asked to be handed over that the project has no version of yet (a rough look by name and type)."""
    want = asked(text)
    if not want:
        return None   # nothing could be read off the owner's words: say nothing specific
    have = files(folder)
    return [label for label, kind, arg in want if not _has(kind, arg, have)]
