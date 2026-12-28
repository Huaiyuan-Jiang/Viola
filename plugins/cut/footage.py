"""一份文件从头到尾用了哪份素材的哪几秒：照项目里记着的来历，一层层数到最底下。unmade.py 用它。shell/cut/post-footage.cjs 是同一套，两边用同一批场景核（tests/test_mask_told.py）。

切片段、补帧看 .creator/来历，导出、存图看 .creator/成片来历。碰到图再按指纹查 .creator/来历/图 里 traced.keep 留下的每一笔。
规矩：每一层都要对得上当时用的那一份。对不上、记录坏了、绕了回来、多得数不完的，这一层记成 lost（说不清），不猜，也不悄悄跳过。
"""
import re
from pathlib import Path

from . import masked

BOOK = '.creator/成片来历'
VIDEO = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.ts', '.mts', '.m2ts', '.flv', '.wmv', '.mpg', '.mpeg'}
IMAGE = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
BROKEN = masked.BROKEN
MOST, DEEP, FILES = 20000, 64, 5000   # 一份文件最多数这么多层；真片子到不了
NOBODY = ('', 0, '')
LOST = ('?', (), False)   # 有记录却核不上的，不能当成没记过的原片


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x < float('inf')


def _hex(x, empty=False):
    return isinstance(x, str) and (empty and not x or len(x) == 64 and all(c in '0123456789abcdef' for c in x))


def _whole(got, kind):
    """写得完整的才认。"""
    if not isinstance(got, dict) or got.get('kind') != kind or got.get('version') != 1 or not isinstance(got.get('pieces'), list) or not got['pieces'] or not _number(got.get('size')):
        return False
    if not (_hex(got.get('sha256')) if kind == 'creator.from' else _hex(got.get('quick')) and isinstance(got.get('file'), str)):
        return False
    if got.get('how') == '并排' and len(got['pieces']) < 2:
        return False
    return all(isinstance(p, dict) and isinstance(p.get('file'), str) and p['file'].strip() and all(_number(p.get(k)) for k in ('size', 'from', 'at', 'long', 'speed'))
               and (not p.get('whole') or p['whole'] is True and _number(p.get('seconds')) and p['seconds'] > 0)
               and p['long'] > 0 and ('quick' not in p or _hex(p['quick'])) and (kind == 'creator.film' or _hex(p.get('sha256'), True) and p['speed'] > 0) for p in got['pieces'])


def _job(spec):
    """活.json 写得完整的才认，和 shell/cut/post.cjs 的 readJob 同一个标准。"""
    try:
        src, rng, intent = spec['source'], spec['range'], spec['intent']
        return (spec['kind'] == 'creator.post' and spec['version'] == 1 and bool(spec['output'].strip()) and bool(src['file'].strip()) and bool(re.fullmatch('[0-9a-fA-F]{64}', src['sha256'])) and isinstance(rng['frames'], int)
                and rng['frames'] > 0 and float(rng['frame_dur']) > 0 and float(rng['first']) == float(rng['first']) and bool(intent['time']['mode'].strip()) and bool(intent['sound']['mode'].strip()))
    except BROKEN:
        return False


def _span(x):
    """这一层是送出去的那一份的第几秒到第几秒；整份都在里面的、说不准的是 None。"""
    if not x['exact']:
        return x['span']
    out = sorted((x['at'], x['end'] if x['end'] is not None else x['at'] + (x['hi'] - x['lo']) * x['k'])) if x['k'] or x['end'] is not None else (x['at'], x['at'])
    return tuple(out) if out[1] < 1e8 else None


class Book:
    """一个项目的来历。一次问话用一本，里面记着这一次算过的，不重复算。"""

    def __init__(self, work):
        self.work, self.notes, self.films = Path(work), None, None
        self.pictures, self.traces = None, {}
        self._fit, self._alike, self._specs, self._known, self.count, self.seen = {}, {}, {}, {}, 0, set()

    def _read(self, folder, kind, broken):
        home, out = self.work / folder, []
        for p in sorted(home.glob('*.json'))[:FILES] if home.is_dir() else []:
            try:
                got = masked._json(p)
                digest = 'sha256' if kind == 'creator.from' else 'quick'
                if _whole(got, kind) and got[digest][:16] == p.stem:
                    out.append((p.stat().st_mtime, got))
                    continue
            except BROKEN:
                pass
            if re.fullmatch('[0-9a-f]{16}', p.stem):
                broken.add(p.stem)
        return [got for _, got in sorted(out, key=lambda x: -x[0])]   # 后记的在前

    def _load(self):
        if self.notes is None:
            self.bad_sha, self.bad_quick = set(), set()
            self.notes = self._read(masked.FROM, 'creator.from', self.bad_sha)
            self.films = self._read(BOOK, 'creator.film', self.bad_quick)
            self.by_sha, self.sizes = {}, set()
            for got in self.notes:
                self.by_sha.setdefault(got['sha256'], got)
                self.sizes.add(got['size'])
            self.by_quick, self.by_name, self.long = {}, {}, {got['size'] for got in self.films}
            for got in self.films:
                self.by_quick.setdefault(got['quick'], got)
                self.by_name.setdefault(got['file'].casefold(), got)
            self.jobs = [(p, p.stat().st_size) for p in sorted((self.work / masked.HOME).glob('*/成片.mp4')) if p.is_file()]

    def spec(self, name):
        """那件后期的 活.json；没有、读不出来、写得不完整的是 None。"""
        if name not in self._specs:
            try:
                got = masked._spec(self.work, name)
                self._specs[name] = got if _job(got) else None
            except BROKEN:
                self._specs[name] = None
        return self._specs[name]

    def fits(self, media, sha='', size=0, quick=''):
        """上面记着它用的是 media 的哪一份，项目里现在放着的还是不是那一份。什么都没记过的（直接问的这一份），在就算。"""
        key = (str(media), sha, size, quick)
        if key not in self._fit:
            path = self.work / str(media)
            try:
                self._fit[key] = masked._sha(path) == sha if sha else path.is_file() and (not size or path.stat().st_size == size) and (not quick or masked._quick(path) == quick)
            except BROKEN:
                self._fit[key] = False
        return self._fit[key]

    def same(self, one, two, sure=False):
        """两层是不是同一份素材（masked.py 的 _same）。"""
        key = (sure, tuple((x['file'], x['sha'], x['size'], x['quick']) for x in (one, two)))
        if key not in self._alike:
            self._alike[key] = masked._same(self.work, {k: one[k] for k in ('file', 'sha', 'size', 'quick')}, {k: two[k] for k in ('file', 'sha', 'size', 'quick')}, sure=sure)
        return self._alike[key]

    def known(self, path):
        """照内容认这个文件是哪一笔：(哪一笔, 它用了哪几截, 秒数准不准)。另存了一份的后期成片也认得。没记过的回 None。"""
        self._load()
        if path not in self._known:
            try:
                self._known[path] = self._look(path, path.stat().st_size)
            except BROKEN:
                self._known[path] = None
        return self._known[path]

    def _picture(self, path, sha=''):
        """同一张图可能取过多次，拼图里也可能有多帧。只读匹配的记录，普通照片不猜来历。"""
        if path.suffix.lower() not in IMAGE:
            return None
        if self.pictures is None:
            self.pictures = {}
            folder = self.work / masked.FROM / '图'
            if folder.is_dir() and folder.resolve() == self.work.resolve() / masked.FROM / '图':
                for file in sorted(folder.glob('*.json')):
                    if re.fullmatch(r'[0-9a-f]{16}(-[0-9a-f]{12})?', file.stem):
                        self.pictures.setdefault(file.stem[:16], []).append(file)
        if not self.pictures:
            return None
        sha = sha or masked._sha(path)
        if sha not in self.traces:
            rows = []
            try:
                for note in self.pictures.get(sha[:16], ()):
                    if note.resolve() != note.absolute() or note.stat().st_size > (8 << 20):
                        raise ValueError
                    got = masked._json(note)
                    if got['kind'] != 'creator.picture' or got['version'] != 1 or not _hex(got['sha256']) or not isinstance(got['pieces'], list):
                        raise ValueError
                    if got['sha256'] != sha:
                        continue
                    for p in got['pieces']:
                        rel = p['file']
                        if (not isinstance(rel, str) or not rel or rel.startswith(('/', '\\')) or ':' in rel or '\0' in rel or '..' in Path(rel).parts
                                or not _number(p['size']) or not _hex(p['sha256'], True) or not _hex(p.get('quick', ''), True)
                                or not (p['sha256'] or p.get('quick')) or p['from'] is not None and not _number(p['from'])
                                or 'till' in p and not _number(p['till']) or len(rows) >= MOST):
                            raise ValueError
                        rows.append(p)
                self.traces[sha] = ('p' + sha, rows, True) if rows else None
            except BROKEN:
                self.traces[sha] = LOST
        return self.traces[sha]

    def _look(self, path, size):
        if self.bad_sha and masked._sha(path)[:16] in self.bad_sha or self.bad_quick and masked._quick(path)[:16] in self.bad_quick:
            return LOST
        if size in self.sizes and (hit := self.by_sha.get(masked._sha(path))):
            return 'n' + hit['sha256'], hit['pieces'], True
        if picture := self._picture(path):
            return picture
        if size in self.long and (hit := self.by_quick.get(masked._quick(path))):
            return 'f' + hit['quick'], hit['pieces'], not hit.get('rough')
        for film, long in self.jobs:
            if long == size and masked._sha(film) == masked._sha(path):
                rel = film.relative_to(self.work).as_posix()
                return 'j' + rel, [dict(file=rel, size=size, at=0, long=1e9, speed=1, **{'from': 0})], True
        return None

    def record(self, media, sha='', size=0, quick=''):
        """media 的这一份是用什么做的：(哪一笔, 它用了哪几截, 秒数准不准)。没记过的回 None。"""
        self._load()
        path, own = self.work / str(media), Path(str(media)).suffix.lower() in VIDEO | IMAGE
        if sha[:16] in self.bad_sha or quick[:16] in self.bad_quick:
            return LOST
        if sha and sha in self.by_sha:
            return 'n' + sha, self.by_sha[sha]['pieces'], True
        if sha and (picture := self._picture(path, sha)):
            return picture
        film = lambda got: ('f' + got['quick'], got['pieces'], not got.get('rough'))   # noqa: E731
        if quick and quick in self.by_quick:
            # 旧的命令回话可能只记了用过这份素材。图还在时，优先用取图时记的准确时刻。
            if self.by_quick[quick].get('rough') and path.suffix.lower() in IMAGE and self.fits(media, sha, size, quick):
                if picture := self._picture(path, sha):
                    return picture
            return film(self.by_quick[quick])
        named = self.by_name.get(str(media).casefold()) if own else None
        if self.fits(media, sha, size, quick):
            return self.known(path) or (LOST if named else None)
        return LOST if named else None   # 光凭文件名和大小认不出内容

    def layers(self, media, lo=0.0, hi=float('inf'), at=0.0, k=1.0, end=None):
        """media 的第 lo 到 hi 秒，放在要送出去的那份文件里是第 at 秒起、每走一秒走 k 秒（倒着放的是负的）。一层层往下数，每一层一条。
        end：定格的，那一张画面从 at 一直放到第几秒。最上面那份可以是项目外面的一个文件（Path），照内容认。

        每一条：dict(file, sha, size, quick 用的是哪一份, lo, hi 它的第几秒, at, k, end 对着送出去的第几秒, exact 秒数准不准, deep 第几层, chain 上面一路核得上的是哪几件后期,
        stale 用着的是以前那一份的那几件, last 是不是最底下, lost 说不清是用什么做的, cut 在一份切出来的片段里, head、tail 这一头是不是那份片段自己的头尾, span 秒数不准的，最多落在送出去的哪几秒里)。"""
        self.count, self.seen = 0, set()
        yield from self._layers(media, lo, hi, at, k, NOBODY, (), (), True, 0, end, (), (False, False, False), None)

    def _layers(self, media, lo, hi, at, k, known, chain, stale, exact, deep, end, way, cut, span):
        path, media, (sha, size, quick) = self.work / media, media.as_posix() if isinstance(media, Path) else str(media), known
        name = masked._name(media)
        row = dict(file=media, sha=sha, size=size, quick=quick, lo=lo, hi=hi, at=at, k=k, end=end, exact=exact, deep=deep, chain=chain, stale=stale, last=True, lost=False, cut=cut[0], head=cut[1], tail=cut[2], span=span)
        # 只有直接素材和按时间切出的片段沿用原坐标。成片来历里没有各层的位置。
        row['aligned'] = deep == len(way) + 1 and all(key.startswith('n') for key in way)
        self.count += 1
        if deep > DEEP or self.count > MOST:
            if self.count <= MOST + 1 or deep > DEEP:
                yield dict(row, lost=True)
            return
        if not exact:   # 秒数说不准的，同样的几秒数一遍就够
            key = (media.casefold(), known, round(lo, 3), round(min(hi, 1e9), 3), chain, stale)
            if key in self.seen:
                return
            self.seen.add(key)
        if name:
            spec = self.spec(name)
            if not spec or name in chain or name in stale:   # 那件后期的文件夹没了、记录坏了，或者绕了回来
                yield dict(row, lost=True)
                return
            src, rng = spec['source'], spec['range']
            first, long, file = float(rng['first']) - float(src.get('start') or 0), float(rng['frames']) * float(rng['frame_dur']), src['file']
            below, still = (src['sha256'], src.get('size') or 0, src.get('quick') or ''), spec['intent']['time']['mode'] == '不变'
            if stale or not self.fits(media, *known):   # 现在的已经不是当时用的那一份：它和它底下的都说不准带没带着
                stale = (*stale, name)
            else:
                chain = (*chain, name)
            if not still:   # 变过速的，秒数对不上了：整段都算
                exact, lo, hi, span = False, 0.0, long, span or _span(row)
            yield from self._layers(file, first + lo, first + min(hi, long), at, k, below, chain, stale, exact, deep + 1, end, way, cut, span)
            # 抠像可能循环或停在末帧。背景另起一条，不能继承前景的遮挡。
            marker = 'b' + name
            try:
                for bg in masked.backgrounds(spec):
                    start, seconds, src = bg.get('start', 0), bg['seconds'], bg['file']
                    if marker in way or not isinstance(src, str) or not src or src == media or not _number(start) or not _number(seconds) or not seconds:
                        raise ValueError
                    yield from self._layers(src, start, start + seconds, at, k, (bg.get('sha256') or '', bg.get('size') or 0, bg.get('quick') or ''),
                                            (), stale, False, deep + 1, end, (*way, marker), cut, _span(row))
            except BROKEN:
                yield dict(row, lost=True)
            return
        got = self.known(path) if path.is_absolute() and path == Path(media) else self.record(media, *known)
        if not got:
            yield dict(row, lost=bool(deep) and bool(size or sha) and not media.startswith('素材/') and not self.fits(media, *known))   # 切出来的那份后来重切过、删掉了，当时那一份又没记过
            return
        key, pieces, sure = got
        if not pieces or key in way:
            yield dict(row, lost=True)
            return
        if key[0] == 'n' and not sha:   # 切出来的片段，同名重切过、大小碰巧一样的也得分得开
            row['sha'] = key[1:]
        yield dict(row, last=False)
        exact, way, span = exact and sure, (*way, key), span if sure else span or _span(row)
        if key[0] == 'p':
            # 图片的每一格在整张图显示期间都可见。视频里取到的那一帧按定格查，时刻未知就查整份来源。
            shown = _span(row)
            for p in pieces:
                first = p['from']
                low, high = (0.0, float('inf')) if first is None else (first, max(first, p.get('till', first)))
                # till 是点选的时刻，正好在遮挡开头也算碰到了。
                for start in (low, high) if high > low and first is not None else (low,):
                    yield from self._layers(p['file'], start, high, shown[0] if shown else at, 0.0,
                                            (p['sha256'], p['size'], p.get('quick', '')), chain, stale, bool(shown) and exact, deep + 1,
                                            shown[1] if shown else None, way, cut, shown)
            return
        if len(pieces) > 1 and any(p['at'] + p['long'] > q['at'] + 1e-6 for p, q in zip(pieces, pieces[1:])):
            way = (*way, 'mix')   # 并排、叠放的各层没有统一坐标
        if not sure:
            lo, hi = 0.0, float('inf')
        whole = max((p['at'] + p['long'] for p in pieces), default=0.0)
        if hi - lo < 0.01 and lo >= whole - 1e-6:   # 停在最末尾那一刻的，放的是最后那一张
            lo = hi = max(0.0, whole - 0.001)
        for p in pieces:
            speed = float(p['speed'])
            a, b = max(lo, p['at']), min(hi, p['at'] + p['long'])
            if b <= a and (hi > lo or not p['at'] - 1e-6 <= lo < p['at'] + p['long'] - 1e-6):   # 头尾相等的问的是停住的那一刻，落在这一截里就接着往下数
                continue
            b = max(a, b)
            head = p['from'] + p['long'] * speed - (b - p['at']) * speed if p.get('reverse') else p['from'] + (a - p['at']) * speed   # 用到的那几秒素材从哪儿起
            on, long, back = at + (a - lo) * k if exact else at, b - a, bool(p.get('reverse'))   # 放在第 on 秒起，一共 long 秒（这份文件的秒）
            below = (True, lo <= p['at'] + 1e-4 or cut[1], hi >= p['at'] + p['long'] - 1e-4 or cut[2]) if key[0] == 'n' else cut
            if p.get('whole'):   # 停住、循环的背景要核整段，落到输出上只报这一截。
                shown = _span(dict(row, lo=a, hi=b, at=on)) if exact else span
                yield from self._layers(p['file'], p['from'], p['from'] + p['seconds'], on, k,
                                        (p.get('sha256') or '', p['size'], p.get('quick') or ''), chain, stale, False, deep + 1, end, way, below, shown)
                continue
            yield from self._layers(p['file'], head, head + long * speed, on + long * k if back else on, (-k if back else k) / speed if speed else 0.0,
                                    (p.get('sha256') or '', p.get('size') or 0, p.get('quick') or ''), chain, stale, exact, deep + 1, on + long * k if not speed and end is None else end, way, below, span)   # 定格的一直放到这一截的结尾
