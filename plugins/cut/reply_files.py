"""回话里写到的文件名逐个在项目里找。导出和交付里都没有、项目里也找不到的，点名告诉成员。只读项目内的普通文件夹。"""
import os
import re
import zipfile
import unicodedata
from pathlib import Path, PurePosixPath

EXTENSIONS = ('mp4 mov mkv webm m4v avi srt ass vtt lrc wav mp3 m4a aac flac png jpg jpeg webp gif bmp svg pdf docx doc '
              'xlsx xls pptx ppt md txt html htm zip json csv tsv psd').split()   # no .ai: Claude.ai, character.ai are sites
NAME = re.compile(r'(?<![\w.\-/\\])((?:[^\s「」『』《》（）()\[\]，。、；：:"“”\'‘’`*<>|?？!！,;]+[/\\])*'
                  r'[^\s「」『』《》（）()\[\]，。、；：:"“”\'‘’`*<>|?？!！,;/\\]+\.(?:' + '|'.join(EXTENSIONS) + r'))(?![\w])', re.I)
URL = re.compile(r'(?:https?|file)://\S+', re.I)
ABSOLUTE = re.compile(r'(?<![\w/\\])(?:[A-Za-z]:[\\/]|\\\\[^\\/\s]+[\\/])[^\s「」『』《》（）()\[\]，。、；"“”\'‘’`*<>|?？!！,;]+?\.(?:'
                      + '|'.join(EXTENSIONS) + r')(?![\w])', re.I)   # 盘符:\…\导出\片.mp4: a whole path, never its tail alone
PLACEHOLDER = re.compile(r'^(?:成片名|文件名|xxx+|名字|某某|示例|example)\.', re.I)
VERSION = re.compile(r'v?\d+(?:[._-]\d+)*', re.I)   # 6.1.mp4, v2.0.md: a version number, not a file
NOT_THERE = re.compile(r'删除|删了|删掉|没有|没做|没生成|没出|未|不再|不用|不需要|不要|旧版|没用|没动|取消|去掉|换掉|没拷|没放|没传|还在你|在你那|你电脑上|'
                       r'你发来|你给的|你提供|你发的|网盘|传到|发到|上传到|链接')   # said not handed over here, or the user's, or handed elsewhere
EXAMPLE = re.compile(r'[{}]|示例|比如|例如|像|样式|格式|命名|模板|举例|类似')   # a name shown as a pattern
HANDED = re.compile(r'交了|已交|交付了|交给你|附上|附在|一并交|放(?:进|到|在)了?\s*「?(?:导出|交付)|存(?:进|到)了?\s*「?(?:导出|交付)|'
                    r'导出到|在\s*「?(?:导出|交付)」?\s*(?:文件夹)?\s*(?:里|中|下)')   # the clause says this file was handed over (成片、给你 alone are not enough)
LISTED = re.compile(r'(?:导出|交付)[^：:]{0,12}(?:里|内|下|中)?[^：:]{0,6}(?:内容|文件|有|交了|交的)[^：:]{0,6}[：:]\s*$')   # 「「导出」里的内容：」, the list below is what was handed over
ITEM = re.compile(r'^\s*(?:[-*·•]|\d+[.、)）])\s*')
STOP = r'\s「」『』《》（）()\[\]【】，。、；：:"“”\'‘’`*<>|?？!！,;→'   # 名字和路径写到这些字就断了
ENDED = re.compile(r'\.(?:' + '|'.join(EXTENSIONS) + r')(?![A-Za-z0-9])', re.I)
JOINED = re.compile(r'\.(?:' + '|'.join(EXTENSIONS) + r')(?=以?[和与及或])', re.I)   # 「甲.mp4和乙.mp4」：甲到后缀就完了
RUN_IN = re.compile(r'(?:在|到|了|是|为|叫|于|和|与|及|或|把|将|从|[放存拷移挪装写记归]进|[放存拷移写]入|[详请参]见|[请先再]看|[还也都只里]有|附上|打开|查看|双击|包括|包含)$'
                    r'|^\s*(?:[-+]|\d{1,2}\.)$')   # 「已经放在导出/清单.pdf」：路径前面连着写的是话；行首的序号也是
UNDER = re.compile(r'[/\\](?!\s|(?<=\d[/\\])\d)((?:[^' + STOP + r'/\\]| |「[^「」]*」|『[^『』]*』|《[^《》]*》|（[^（）]*）|\([^()]*\)|\[[^\[\]]*\]|【[^【】]*】)*)$')   # 斜线后面还没写到文件：接着写的是这层文件夹的名字
MOST_FILES, MOST_ZIPS, MOST_ZIP_BYTES = 50000, 20, 2 * 1024 ** 3


def names(text):
    """The file names a text writes out, with the folder it put before each (or ''); a full path (with its drive) as it is written."""
    text = URL.sub(' ', text or '')
    out = [m.group(0) for m in ABSOLUTE.finditer(text)]
    for m in NAME.finditer(ABSOLUTE.sub(' ', text)):
        raw = m.group(1).replace('\\', '/').strip('/')
        path = PurePosixPath(raw)
        if PLACEHOLDER.match(path.name) or VERSION.fullmatch(path.stem) or '..' in path.parts or ':' in raw:
            continue
        out.append(raw)
    return list(dict.fromkeys(out))


def files(root):
    """Every ordinary file of the project by name, as paths relative to it; folders whose name starts with a dot are walked apart
    (what a member keeps for itself, the user does not see). A link or junction is not followed out of the project."""
    seen, hidden, count, zips = {}, {}, 0, 0
    for top, dirs, found in os.walk(root):
        here = Path(top)
        inner = here != root and any(p.startswith('.') for p in here.relative_to(root).parts)
        dirs[:] = [d for d in dirs if not os.path.islink(here / d) and not getattr(os.lstat(here / d), 'st_file_attributes', 0) & 0x400
                   and d not in ('node_modules', '__pycache__')]
        for name in found:
            count += 1
            if count > MOST_FILES:
                return seen, hidden, False
            rel = (here / name).relative_to(root).as_posix()
            (hidden if inner else seen).setdefault(name.lower(), []).append(rel)
            if not inner and name.lower().endswith('.zip') and (zips := zips + 1) <= MOST_ZIPS:
                for inside in packed(here / name):   # 「包里有 index.html」：交的压缩包里的文件也算交了
                    seen.setdefault(PurePosixPath(inside).name.lower(), []).append(f'{rel} 里的 {inside}')
    return seen, hidden, True


def packed(path):
    """The files inside a zip handed over, with their folders in it (names only, nothing unpacked); a zip that cannot be read gives none."""
    try:
        if path.stat().st_size > MOST_ZIP_BYTES:
            return []
        with zipfile.ZipFile(path) as z:
            return [n.replace('\\', '/') for n in z.namelist()[:5000] if not n.endswith('/')]
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError):
        return []


def clauses(text):
    """The clauses of a text (by line, full stop, comma), each with the names it writes and whether it says them handed over: by an
    action of its own (交了, 放进导出, 附上), or as an item listed under a line saying what the export holds. A clause that says the
    file is not there (deleted, not made, not copied in, the user's, sent elsewhere) or shows a naming pattern gives none."""
    under = False
    for line in (text or '').splitlines():
        if line.strip() and not ITEM.match(line):
            under = bool(LISTED.search(line.strip()))
        for n, clause in enumerate(re.split(r'[。；;，,！!？?]', URL.sub(' ', line))):
            if NOT_THERE.search(clause) or EXAMPLE.search(clause):
                continue
            found = names(clause)
            if found:
                yield clause, bool(HANDED.search(clause)) or (under and n == 0 and bool(ITEM.match(line))), found


def settled(root, text, seen):
    """照实际位置写对的路径从回话里划掉，剩下的才逐个去找。文件夹名、文件名里的空格、书名号、括号、逗号会把路径断成几截，所以拿真有的文件逐字去对，
    不靠断开以后的后半截。前面多写 ./、项目文件夹名或者整条盘符路径的也算；写到「导出」「交付」的留下这两个字，「放在导出」还读得出来。
    「甲.mp4和乙.mp4」划掉了乙，就在甲后面隔开再划一遍：甲写对的也划掉，没交的留在那里，照样找得出来。"""
    low, folders, tops, tails = text.replace('\\', '/').casefold(), {'导出', '交付'}, set(), {}   # 这两个没建起来，写到了也是说那个文件夹
    for name, paths in seen.items():
        for path in paths:
            parts = re.sub(r'(?<=\.zip) 里的 ', '/', path, count=1, flags=re.I).split('/')
            folders.update(x.casefold() for x in parts[:-1])
            tops.update(x.casefold() for x in parts[:-1][:1])
            for n in range(len(parts) - 1, -1, -1):
                tail = '/'.join(parts[n:])
                if tail.casefold() not in low:
                    break
                tails[tail] = tails.get(tail, False) or n == 0
    spelled = lambda path: r'[\\/]'.join(re.escape(x) for x in path.split('/'))   # noqa: E731
    top = [r'(?:file:///)?' + spelled(root.as_posix().rstrip('/')), r'\.']
    if root.name and root.name.casefold() not in tops:   # 项目里另有同名的文件夹，就是说那一个
        top.append(r'(?:\.[\\/])?' + re.escape(root.name))
    while True:
        done, cuts = [], set()
        for tail in sorted(tails, key=len, reverse=True):
            front = f'(?:(?:{"|".join(top)})[\\\\/])?' if tails[tail] else ''
            for m in re.finditer(front + f'(?P<path>{spelled(tail)})' + r'(?!\w)(?![^' + STOP + r']*\.(?:' + '|'.join(EXTENSIONS) + r')(?!\w))', text, re.I):
                if any(a < m.end() and m.start() < b for a, b, _ in done):
                    continue
                line = text[max(0, m.start() - 200):m.start()].rpartition('\n')[2]
                if begins(line, re.split(r'[\\/]', m[0])[0], tails[tail], folders):
                    first = tail.split('/')[0]
                    done.append((m.start(), m.end(), f'{first}/ ' if first in ('导出', '交付') and '/' in tail else ' '))
                    run = re.search(r'[^' + STOP + r']*[\s「『《“"`]*$', line)[0]
                    cuts.update(m.start() - len(run) + x.end() for x in JOINED.finditer(run))
        for a, b, left in sorted([*done, *((c, c, ' ') for c in cuts)], reverse=True):
            text = text[:a] + left + text[b:]
        if not cuts:
            return text


def begins(line, first, full, folders):
    """这条路径是不是从这里写起（line 是这一行前面的字）。前面是空白、标点或者连着写的话都算；
    是别的文件夹名的前半截（「旧导出/…」「交付/导出/…」）不算，那是另一个位置。"""
    if not line:
        return True
    near = re.search(r'[^/\\]*$', line)[0]
    if any((near[n:] + first).casefold() in folders for n in range(len(near))):
        return False
    if line[-1].isalnum() or line[-1] in '_./\\-&+~@#$%=^':
        run = ENDED.split(re.search(r'[^' + STOP + r']*$', line)[0])[-1]   # 前面连着写的，从上一个文件名以后算起
        above = [x.casefold() for x in re.split(r'[\\/]', run)[:-1]]
        if not full and line[-1] in '和与及或':   # 「交付/口播和字幕.srt」写的是那个文件夹里的一个文件，不是两样
            return not above
        return bool(RUN_IN.search(line)) and not any(x in folders for x in above)
    if full and line[-1].isspace():
        return True
    under = UNDER.search(line)
    return not under or bool(ENDED.search(under[1]) or RUN_IN.search(under[1].rstrip()))


def absent(work, text, rest=None):
    """[(the name as written, a sentence, sure)] for each file the text names that is not where it says or nowhere the user can see.
    sure: its clause says it was handed over and the file is nowhere the user can see; a wrong folder or a name in passing is only told.
    rest, when given, is filled with the lines of the text without the paths that are right (the same lines, by number)."""
    root = Path(work).resolve()
    if not any(True for _ in clauses(text)):
        return []
    try:
        seen, hidden, whole = files(root)
    except OSError:
        return []
    text = settled(root, text, seen)
    if rest is not None:
        rest.extend(text.splitlines())
    wanted = {}
    for clause, handed, found in clauses(text):
        for raw in found:
            wanted[raw] = wanted.get(raw, False) or handed and not raw.startswith('.')   # a member's own .creator path is only told
    out = []
    for raw, handed in wanted.items():
        if ABSOLUTE.fullmatch(raw):   # a full path: inside the project, looked at where it says; outside it, not read and not told
            rel = inside(root, raw)
            if rel is not None and not (root / rel).is_file():
                out.append((raw, f'回话写了 {raw}，项目里这个位置没有这个文件。把漏交的文件补进去，或者把回话里这条路径改成实际交的文件。',
                            handed and not rel.startswith('.')))
            continue
        name = PurePosixPath(raw).name.lower()
        there = [p for n, ps in seen.items() if alike(n, name) for p in ps]
        if there and ('/' not in raw or any(at(p, raw) for p in there)):
            continue
        if there:
            out.append((raw, f'回话写了 {raw}，这个位置没有这个文件，它在 {"、".join(there[:3])}。回话照实际位置写，或者把文件放到写的位置。', False))
        elif not whole:
            continue   # too many files to have looked at them all: said nothing, not a guess
        elif kept := [p for n, ps in hidden.items() if alike(n, name) for p in ps]:
            out.append((raw, f'回话写了 {raw}，导出和交付里都没有这个文件，只在用户看不到的 {kept[0]} 有一份。'
                             f'把它复制到导出里（交付记录跟着补一行），或者把回话里这个名字删掉。', handed))
        else:
            out.append((raw, f'回话写了 {raw}，导出、交付和项目里都没有这个文件。把漏交的文件补进导出，或者把回话里这个名字改成实际交的文件。', handed))
    return out


def inside(root, raw):
    """The path relative to the project of a full path written in an answer, or None when it is outside the project (never looked at)."""
    try:
        full = os.path.normcase(os.path.abspath(raw))
        base = os.path.normcase(str(root))
    except (ValueError, OSError):
        return None
    if not full.startswith(base.rstrip('\\/') + os.sep):
        return None
    return os.path.abspath(raw)[len(base.rstrip('\\/')) + 1:].replace('\\', '/')


def at(have, said):
    """写明了文件夹的，要照写的那条路径打得开：大小写随系统，全角半角、圈码不同就是另一个文件。"""
    have, said = have.casefold(), said.casefold()
    return have == said or have.endswith(('/' + said, '.zip 里的 ' + said))


def folded(name):
    return unicodedata.normalize('NFKC', name).casefold()


def alike(have, said):
    """The same file name, or one the sentence ran into (「成片片名.mp4」) or cut at a space (「片 名.mp4」 read as 「名.mp4」)."""
    have, said = folded(have), folded(said)
    return have == said or len(have) >= 6 and said.endswith(have) or len(said) >= 6 and have.endswith(said) and have[-len(said) - 1] in ' _-》」』）)】'   # 「《片名》清单.docx」写成书名号后面那截
