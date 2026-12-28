"""只读稿中明写的时间、话号和页码。交片复算范围，不信手填的已核句数。"""

from collections import defaultdict
import json
import re
import shlex

from . import compare

PAGE = re.compile(r'第\s*(\d{1,5})\s*(?:页?\s*[-–—~至到]\s*第?\s*(\d{1,5})\s*)?页')
MINUTE = re.compile(r'第\s*(?:(\d{1,3})\s*(?:小时|时)\s*)?(\d{1,4})\s*分\s*(\d{1,2}(?:\.\d+)?)\s*秒')
SPAN = re.compile(r'第\s*(\d{1,6}(?:\.\d+)?)\s*秒?\s*[-–—~至到]\s*第?\s*(\d{1,6}(?:\.\d+)?)\s*秒')
CHAPTER = re.compile(r'第\s*(\d{1,5})\s*[话章卷]')
IMAGES = {'.jpg', '.png', '.jpeg', '.webp', '.bmp'}


def command(path, draft=False, *, path_args=False):
    prefix = 'python .creator/kit/tool.py footage ' + ('--draft' if draft else '--auto') + ' --text '
    # 桌面进程接收单独的路径。只给独立检查的 shlex 调用方保留原来的文字格式。
    return 'python .creator/kit/tool.py ' if path_args else prefix + shlex.quote('./' + path if path.startswith('-') else path)


def citations(line):
    times = dict.fromkeys(t for _, t in compare.citations(line))
    for mark in MINUTE.finditer(line):
        times[int(mark[1] or 0) * 3600 + int(mark[2]) * 60 + float(mark[3])] = None
    for mark in SPAN.finditer(line):
        times[float(mark[1])] = times[float(mark[2])] = None
    pages = {}
    chapter = None
    last = 0
    for mark in PAGE.finditer(line):
        for ref in CHAPTER.finditer(line, last, mark.start()):
            chapter = int(ref[1])
        last = mark.end()
        start, end = int(mark[1]), int(mark[2] or mark[1])
        if not start or not start <= end < start + 100:
            raise ValueError('页码范围不明或超过一百页')
        for n in range(start, end + 1):
            pages[chapter, n] = None
    return tuple(sorted(times)), tuple(pages)


def entries(lines):
    for n, raw in enumerate(lines, 1):
        # 保留图片说明，链接目标和文件名不再作为另一条正文。
        if len(raw) > 20000:
            raise ValueError('正文行过长，请拆行')
        line = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', raw.replace('\t', ' ').replace('\n', ' ')).strip()
        if not line:
            continue
        table = '|' in line or '｜' in line
        parts = [(str(n), line)] if table else compare.sentences([line], n)
        for loc, sentence in parts:
            times, pages = citations(sentence)
            if times or pages:
                if len(sentence) > 1500:
                    raise ValueError('引用句过长，请拆行')
                yield loc, sentence, times, pages


def group(drafts):
    """不同格式共用相同的证据，保留各版行号。文字或任一引用不同时分开出图。"""
    grouped = defaultdict(list)
    for doc, rows in drafts.items():
        for loc, sentence, times, pages in rows:
            clean = re.sub(r'[\s|｜*#]+', '', sentence)
            grouped[clean, times, pages].append((doc, loc, sentence))
    return grouped


def page_index(images):
    index = defaultdict(list)
    for pic in images:
        mark = compare.PAGE.search(pic.stem) or re.search(r'(?:^|[_ .-]|[pP])(\d{1,5})$', pic.stem)
        if not mark:
            continue
        chapter = re.search(r'(\d{1,5})\s*[话章卷]', pic.stem) or re.search(
            r'(\d{1,5})\s*[话章卷]', pic.parent.name
        )
        number = int(mark[1])
        index[None, number].append(pic)
        if chapter:
            index[int(chapter[1]), number].append(pic)
    return index


def position(spots):
    return '、'.join(f'{p.suffix} {loc}' for p, loc, _ in spots)


def row(spots, movie, times, shots, paths):
    return '\t'.join(
        [
            position(spots),
            spots[0][2],
            movie,
            ','.join(map(str, times)),
            ','.join(shots),
            json.dumps(paths, ensure_ascii=False),
        ]
    )
