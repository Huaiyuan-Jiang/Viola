"""交付文稿里引用的编号、页码对照实际有的。只读项目里的文字和文件名。

两样：一是「A12」这类编号，同一字母的编号在文中表格、条目开头或项目里的文件名里定义过几个，引用了没定义过的就点名；
二是逐页清单（文里或用户原话说了「逐页」），列到的页码从第 1 页到最大页之间缺哪页就点名。"""
import os
import re
from pathlib import Path

LABEL = re.compile(r'(?<![A-Za-z0-9_])([A-Z]{1,2})(\d{1,3})(?![A-Za-z0-9_])')
IN_NAME = re.compile(r'(?<![A-Za-z0-9])([A-Z]{1,2})(\d{1,3})(?![A-Za-z0-9])')   # 文件名里编号常夹在下划线中间
NOT_A_LABEL = re.compile(r'^\s*(?:纸|尺寸|大小|幅面|版式|格式|画质|帧|级|档)')
DEFINED_AT = re.compile(r'^\s*(?:\|\s*|#{1,6}\s*|[-*·•]\s*)?(?:\*\*)?([A-Z]{1,2}\d{1,3})(?:\*\*)?\s*(?:\||[.、:：）)]|\s)')
PAGES = re.compile(r'(?:第\s*)?((?:\d{1,3}\s*(?:[、，,和及]|到|至|[-~～—–])\s*)*\d{1,3})\s*页')
PER_PAGE = re.compile(r'逐页')
MOST_FILES = 20000
SOURCES = ('素材',)   # what the user brought: their labels are not this delivery's own
NOT_A_FAMILY = ('V', 'EP', 'E', 'S', 'P')   # versions, episodes, seasons, parts: V3 next week is no missing item
LATER = re.compile(r'下一版|下版|再出|下周|下次|之后|以后|后续|将来|计划|准备|打算|待出|还没出')   # what is still to be made is not cited
ELSEWHERE = re.compile(r'(?:原书|原著|原文|公式|单元格|外部|参考)\s*(?:图|表)?\s*$')   # a number of another work's or a spreadsheet's


def names(work, since=None, text=''):
    """Labels the files this delivery handed over carry in their names (第二批_A4.jpg gives A4): what is in 导出/ and 交付/ (written
    this job when `since` is given), and a file or folder at the top of the project made this job that the document names itself (a
    collage folder). The user's own folders (素材, 资料, anything this job did not write or the document does not name) never count."""
    root, found, count = Path(work).resolve(), set(), 0
    tops = [root / '导出', root / '交付']
    if since is not None and text:
        for p in root.iterdir():
            try:
                if (not p.name.startswith('.') and p.name not in ('导出', '交付', *SOURCES) and not p.is_symlink() and p.name in text
                        and (p.is_dir() or p.stat().st_mtime >= since - 1)):   # a folder's own time is not kept on copy: its files are looked at one by one below
                    tops.append(p)
            except OSError:
                continue
    for top in tops:
        walk = [(str(top.parent), [], [top.name])] if top.is_file() else os.walk(top) if top.is_dir() and not top.is_symlink() else []
        for here, dirs, files in walk:
            dirs[:] = [d for d in dirs if not d.startswith('.') and not os.path.islink(os.path.join(here, d))]
            for name in files:
                count += 1
                if count > MOST_FILES:
                    return found
                try:
                    if since is not None and os.stat(os.path.join(here, name)).st_mtime < since - 1:
                        continue
                except OSError:
                    continue
                found.update(a + str(int(b)) for a, b in IN_NAME.findall(Path(name).stem) if a not in NOT_A_FAMILY)
    return found


def labels(lines, have):
    """[(line number, label, family list, sure)] for a label cited that its family never defines. sure: the family is this delivery's
    own, named by its files (two at least); a family only a table defines, or a figure of another work, is only told."""
    defined = set(have)
    for line in lines:
        m = DEFINED_AT.match(line)
        if m:
            letters, digits = LABEL.match(m.group(1)).groups()
            defined.add(letters + str(int(digits)))
    family = {}
    for d in defined:
        letters, digits = LABEL.match(d).groups()
        family.setdefault(letters, set()).add(int(digits))
    out, told = [], set()
    for n, line in enumerate(lines, 1):
        for m in LABEL.finditer(line):
            label = m.group(1) + str(int(m.group(2)))
            if label in defined or label in told or len(family.get(m.group(1), ())) < 2 or NOT_A_LABEL.match(line[m.end():]) \
                    or m.group(1) in NOT_A_FAMILY or LATER.search(line):
                continue
            if ELSEWHERE.search(line[:m.start()]):
                continue
            told.add(label)
            owned = sum(1 for h in have if LABEL.match(h).group(1) == m.group(1)) >= 2
            out.append((n, label, sorted(family[m.group(1)]), owned and not re.search(r'(?:图|表|见)\s*$', line[:m.start()])))
    return out


def numbers(span):
    """「2、3」「12 到 25」「9、10、11」 as the page numbers they name."""
    out, parts = set(), re.split(r'\s*[、，,和及]\s*', span)
    for part in parts:
        ends = [int(x) for x in re.split(r'\s*(?:到|至|[-~～—–])\s*', part) if x.strip().isdigit()]
        if len(ends) == 2 and 0 < ends[0] <= ends[1] <= ends[0] + 200:
            out.update(range(ends[0], ends[1] + 1))
        elif len(ends) == 1:
            out.add(ends[0])
    return out


def pages(lines):
    """(pages listed, the last page named anywhere) of a per-page list: the rows of tables and lists that start with pages."""
    listed, last = set(), 0
    for line in lines:
        for m in PAGES.finditer(line):
            last = max(last, max(numbers(m.group(1)), default=0))
        head = line.split('|')[1] if line.lstrip().startswith('|') and line.count('|') >= 2 else line.lstrip()[:30] if re.match(r'\s*(?:[-*·•]\s*)?(?:\*\*)?(?:第|其余)', line) else ''
        m = PAGES.search(head)
        if m and not re.fullmatch(r'[\s|:\-]*', head):
            listed |= numbers(m.group(1))
    return listed, last


def checked(work, rel, text, task='', have=None, since=None):
    """[(sentence naming the line, sure)] of what a document handed over cites that is not there. sure: set against this delivery's own
    files or its own pages; the rest is only told."""
    lines = text.splitlines()
    out = [(f'{rel} 第 {n} 行引用了 {label}，可文中和项目里的文件只有 {label.rstrip("0123456789")}{family[0]} 到 '
            f'{label.rstrip("0123456789")}{family[-1]} 里的 {len(family)} 个。改成实际有的编号，或者补上 {label} 这一条。', sure)
           for n, label, family, sure in labels(lines, names(work, since, text) if have is None else have)]
    if PER_PAGE.search(text[:400]) or PER_PAGE.search(Path(rel).stem) or (PER_PAGE.search(task) and re.search(r'清单|列表|表', Path(rel).stem)):
        listed, last = pages(lines)
        gone = sorted(set(range(1, last + 1)) - listed) if len(listed) >= 3 else []
        if gone and len(gone) <= max(3, last // 4) and not re.search(r'只列|重点页|部分页|选列|挑', text[:400]):
            shown = '、'.join(map(str, gone))
            out.append((f'{rel} 是逐页清单，第 1 到第 {last} 页里没列第 {shown} 页。补上这几页（没问题也写一行「正常」），或者写明为什么跳过。', True))
    return out


def findings(work, rel, text, task='', have=None):
    """What a document handed over cites that is not there, as sentences naming the line (sure or not)."""
    return [said for said, _ in checked(work, rel, text, task, have)]
