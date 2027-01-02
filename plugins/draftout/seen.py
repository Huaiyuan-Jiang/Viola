"""露没露只在这里判：最后真放进草稿和安装包的每一段画面，是哪份素材的哪几秒，里面有没有该遮没遮的。

剪辑页的程序换过片以后，放的可能是截好的小片、抽好的一张图、倒好的副本，单看文件认不出来历。所以拿换片以前的时间线对回去：
这一段放的是哪份素材的哪几秒；放的是处理好的成片，就看成片的那几秒里带没带全。安装包据此停下，普通草稿据此说清是第几秒。
一刻一处画面算一段，定格、倒放、变速、画中画、转场多带的几帧都走同一条路。"""
import math
import re
from pathlib import Path

from . import masked, moved, stopped
from .compat import finite, given, in_project, post_done
from .draft import Bad, check_picture, kind_of
from .mended import records

VIDEO = set('mp4 mov mkv avi webm m4v wmv flv mts m2ts ts mxf 3gp mpg mpeg'.split())  # 和 shell/thumbs.cjs 一样
MADE = '时间线/处理过的素材/导工程用/', '时间线/倒放/'   # 剪辑页给导工程做的小片和倒放副本放在这两处
ROUNDED = .0501   # 许可行里的秒数舍到 0.1，一头最多差这么多
GRAIN = 2e-6   # 剪辑页切开的地方只记到百万分之一秒
SEAM = .0025   # 有的片源（mkv、webm）每一帧的时刻只记到毫秒：真正交接的时候和活.json 记的差不到这么多
STILL, TURNED = '（定格的那一帧）', '（倒着放的）'


def _plain(name):
    """小片名字的前半截，和 shell/cut/mended-out.cjs 的 made 同一个取名办法。"""
    return re.sub(r'^\.+|[<>:"/\\|?*\x00-\x1f]', '_', name)[:40]


# ---- 一份文件的这几秒里，该遮没遮的是哪几件 ----
def holes(work, rel, lo=0., hi=math.inf, slack=0.):
    """[dict(name 哪一件，说不清是哪件的是空的, home, kind, used 用户点过「用」, odd 没做满、对不上、成片坏了，点了「用」也不行, a, b 露着 rel 的第几秒到第几秒, why 停下来时说的话, job 改过名的文件夹里的那一件)]。
    有没有露由 check_picture 说了算，这里只多说一句是哪几件。slack：时间线上的秒数舍过，头尾各让这么一点。"""
    cut = min(slack, .2 * (hi - lo))
    lo, hi = lo + cut, hi - cut
    try:
        check_picture(work, rel, lo, None if hi == math.inf else hi - lo)
        return []
    except Bad as e:
        why = str(e)
    blank = dict(name='', home='', kind='', used=False, odd=False, a=lo, b=hi, why=why, job=None)
    try:
        return [dict(blank, **x) for x in _which(work, rel, lo, hi)] or [blank]
    except masked.BROKEN:
        return [blank]


def _which(work, rel, lo, hi):
    """check_picture 不让过的，是哪几件。有一件的记录读不出来就抛错：说不全，不能照原因放行。"""
    out, roots, masks = [], masked._roots(work, rel, lo, hi), masked._masks(work)
    one, thin = len(roots) == 1 and roots[0]['exact'], masked._thin(work, roots, masks)
    for folder in sorted((work / masked.HOME).glob('*')):
        film, choice = folder / '成片.mp4', folder / '你的决定.json'
        said = masked._json(choice) if choice.is_file() else {}
        used = said.get('state') == '用'
        if not used and not film.is_file() and not ((folder / '活.json').is_file() and masked._doubt(work, folder.name, said)):   # 后期 里还有 项目编号.txt 这样的，不是一件活
            continue
        spec = masked._spec(work, folder.name)
        kind = masked._hides(spec)
        if not (kind or spec.get('auto') and used) or masked._said(work, folder.name) == '退回':
            continue
        whole = film.is_file() and (not used or said.get('output_sha256') == masked._sha(film)) and not masked._failed(work, folder.name)
        made, rng, spans = masked._roots(work, f'{masked.HOME}/{folder.name}/成片.mp4', 0., math.inf)[0], spec['range'], []
        odd = folder.name in thin or any(folder.name in r['stale'] or folder.name in r['chain'] and not whole for r in roots)
        for r in roots:
            if folder.name in r['stale'] or folder.name in thin or folder.name in r['chain'] and not whole:
                spans.append((lo, hi))
                continue
            near = min(.49 * float(rng['frame_dur']), .49 * (r['hi'] - r['lo']), 2e-6 + float(rng['frames']) * 5e-10)
            if folder.name in masked._covered(work, r['chain']) or made['lo'] >= r['hi'] - near or made['hi'] <= r['lo'] + near \
                    or r['file'].casefold() != made['file'].casefold() and not masked._same(work, r, made):
                continue
            spans.append((max(lo, lo + made['lo'] - r['lo']), min(hi, lo + made['hi'] - r['lo'])) if one else (lo, hi))
        if spans:
            out.append(dict(name=folder.name, home=masked.HOME, kind=kind, used=used, odd=odd, a=min(a for a, _ in spans), b=max(b for _, b in spans)))
    if any(x not in {y['name'] for y in out} for r in roots for x in r['stale']):
        return []
    for job, a, b in moved.bare(work, rel, lo, hi - lo):
        out.append(dict(name=job['name'] if job['root'] else '', home=job['home'], kind=job['kind'], used=job['used'], a=a, b=b, why=moved.said(work, rel, job), job=job))
    return out


# ---- 最后放着的是哪份素材的哪几秒 ----
class Look:
    """before 是换片以前的时间线，after 是要写进草稿的那一份。rows 是用户或成员说过就要原画面的那几秒。
    found：露着、又没人说过就要这样的，[dict(start, end 成片第几秒, file 哪份素材, how 怎么放的, 加上 holes 里的那几样)]；
    spots：放着没遮画面的是第几条轨的第几段，说过就要这样的也算；files：没显示出来、可是跟着文件带进去的，是哪几份文件。"""

    def __init__(self, before, after, work, rows, step, seams=()):
        self.work, self.before, self.after, self.step = Path(work), before, after, step
        self.found, self.spots, self.files, self.items, self.seen, self.rows, self.clips = [], set(), set(), [], {}, [], []
        # 剪辑页最多挪 2.4 毫秒去对真正的下一帧，时刻只记到毫秒的又早一点就算到了（第四个数）
        self.seams = [(str(x[0]).casefold(), float(x[1]), float(x[2]), max(SEAM, .0024 + float(x[3]) + 1e-5) if len(x) > 3 else SEAM) for x in seams]
        if not post_done(self.work):
            return
        self.rows = [r for r in rows if isinstance(r, dict) and finite(r.get('from')) is not None and finite(r.get('to')) is not None and r['to'] > r['from']]
        self.media = after.get('media') if isinstance(after.get('media'), dict) else {}
        self.clips = [c for t in before.get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'video' for c in t.get('clips') or []
                      if isinstance(c, dict) and isinstance(c.get('media'), str) and c['media'] and not c.get('solid')]
        for ti, track in enumerate(after.get('tracks') or []):
            if isinstance(track, dict) and track.get('kind') == 'video':
                for ci, c in enumerate(track.get('clips') or []):
                    if isinstance(c, dict) and isinstance(c.get('media'), str) and c['media'] and not c.get('solid'):
                        self.clip((ti, ci), c)
        self.found = self.unsaid()

    def stop(self):
        """安装包：有一处露着就停，跟着文件带进去、没显示出来的也停。"""
        if self.found:
            raise Bad(stopped.say(self.work, self.found, self.note()))

    def inside(self, rel, why):
        """用到的几秒都遮好了，可是 rel 这份文件要整份放进安装包，别的几秒里还有没遮的：说什么。"""
        own = next((b for t in self.after.get('tracks') or [] if isinstance(t, dict) for c in t.get('clips') or [] if isinstance(c, dict) and str(c.get('media')).replace('\\', '/') == rel
                    for b in self.owner(c, given(c, 'start', 0.), finite(c.get('duration')))), dict(media=rel))
        name = f'{rel.rsplit("/", 1)[0]} 的成片' if masked._name(rel) else Path(rel).name
        return stopped.say(self.work, [dict(h, file=name, clip=own) for h in holes(self.work, rel)] or [dict(name='', job=None, why=why)])

    def note(self):
        """用户说过用原片、成员写过原因，说的又不是这次停的这几件：讲清楚那句话管的是哪几件。"""
        out, here = [], [x for x in self.found if x['name'] and not x['hidden']]
        for head, but, rows in (('用户选了用原片的是', '不包括', [r for r in self.rows if 'why' not in r]), ('写过的原因只管', '没管', [r for r in self.rows if 'why' in r])):
            told, left = [], []
            for r in rows:
                meant = self.meant(r)
                for x in here:
                    if (x['home'], x['name']) not in meant and self.about(r, x['clip']) and x['start'] < r['to'] and x['end'] > r['from']:
                        told += [n for n in r.get('ids') or [] if re.match(r'\d{3,}(_|$)', str(n))]   # 同意过一份合成画面的，编号是「少一处|合成|…」这样一串：不是哪一件，不放行，也不念给用户听
                        left.append(x['name'] if x['home'] == masked.HOME else f'「{x["home"]}」里的 {x["name"]}')
            if told:
                left = '、'.join(dict.fromkeys(left))
                out.append(f'{head} {"、".join(dict.fromkeys(told))}，{but}{"" if left.startswith("「") else " "}{left}。')
        return ''.join(out)

    def lines(self):
        """普通草稿：看得见没遮画面的是成片第几秒。同一段里挨着的合成一句。"""
        spans = {}
        for x in self.found:
            if not x['hidden']:
                spans.setdefault((x['spot'], x['file'], x['how']), []).append((x['start'], x['end']))
        out = []
        for (_, file, how), rows in spans.items():
            joined = []
            for a, b in sorted(rows):
                if joined and a <= joined[-1][1] + .001:
                    joined[-1][1] = max(b, joined[-1][1])
                else:
                    joined.append([a, b])
            out += [f'第 {round(a, 1):g} 秒到 {round(b, 1):g} 秒的「{file}」{how}' for a, b in joined]
        return list(dict.fromkeys(out))

    def fixes(self):
        """「后期」改过名的，请用户怎么放回去。"""
        return list(dict.fromkeys(moved.how(self.work, x['job']) for x in self.found if x['job'] and not x['hidden']))

    # 说过就要原画面的 ------------------------------------------
    def about(self, row, clip):
        """这一行说的是不是这一段素材。只写了文件名的，同一刻画面里有两份同名的素材，说不清允许的是哪一份，不算。"""
        name = lambda c: Path(c['media']).name   # noqa: E731
        if row.get('file') not in (name(clip), clip['media']) or row.get('clip') and str(row['clip']) != str(clip.get('id', '')).split('~')[0]:
            return False
        near = {c['media'].replace('\\', '/') for c in self.clips if name(c) == row['file'] and (not row.get('clip') or str(c.get('id', '')).split('~')[0] == str(row['clip']))
                and finite(c.get('start'), 0.) < row['to'] and finite(c.get('start'), 0.) + finite(c.get('duration'), 0.) > row['from']}
        return len(near) < 2

    def unsaid(self):
        """说过的只放他说的那一件，照许可里的编号认。名字一样的另一件、同一刻还露着的另一件，照旧算露着；许可里没写编号的，不放。"""
        said = set()
        for row in self.rows if self.items else []:
            meant = self.meant(row)
            said |= {n for n, x in enumerate(self.items) if (x['home'], x['name']) in meant and not x['hidden'] and self.about(row, x['clip'])
                     and x['start'] >= row['from'] - ROUNDED - 1e-6 and x['end'] <= row['to'] + ROUNDED + 1e-6}
        return [x for n, x in enumerate(self.items) if n not in said]

    def meant(self, row):
        """编号用来找候选。只放行核过的成片和时段，写明重做的也要对得上重做时的指纹。"""
        out, home = set(), self.work / masked.HOME
        for no in row['ids'] if isinstance(row.get('ids'), list) else []:
            if not isinstance(no, str) or not re.fullmatch(r'\d{3,}(?:_[^/\\]+)?', no):
                continue
            here = [p for p in home.glob('*') if any((p / x).is_file() for x in ('成片.mp4', '你的决定.json')) and self.ident(p) == no]
            # 只有成员逐份核过的原因能包括没有决定的同号副本。用户的选择和旧版记录仍只管选过的那一份。
            explained = 'why' in row and 'films' in row
            away = [self.work / j['home'] / j['name'] for j in moved.jobs(self.work)
                    if j['id'] == no and j['root'] and (j['used'] or explained)]
            try:
                found = {p: self.version(p, no) for p in here + away}
                if 'films' in row:
                    versions = row['films'].get(no, [])
                else:
                    versions = self.recorded(no, found)
            except masked.BROKEN:
                continue
            agreed = [p for p, proof in found.items() if proof in versions]
            out.update((p.parent.name, p.name) for p in agreed)
            out.update((masked.HOME, x) for x in masked._covered(self.work, [p.name for p in agreed if p in here]))
        return out

    def version(self, folder, no):
        """和剪辑页 post-guard.cjs 的 proof 对照。缺片的许可只在成片还没放回来时算数。"""
        film, spec = folder / '成片.mp4', folder / '活.json'
        job = masked._json(spec)
        src, rng = job['source'], job['range']
        if not film.is_file():
            # 和 post.filmOf 一样，原名不在时只认本机点过「用」的那份内容。
            box = records(self.work)
            choice = masked._json(box / f'{no}.json') if box and (box / f'{no}.json').is_file() else {}
            if choice.get('state') == '用':
                for p in folder.iterdir():
                    if p.name.startswith('.') or p.suffix.lower()[1:] not in VIDEO:
                        continue
                    candidate = in_project(self.work, p.relative_to(self.work).as_posix())
                    if candidate and masked._sha(candidate) == str(choice.get('output_sha256')).lower():
                        film = candidate
                        break
        sha = masked._sha(film) if film.is_file() else '缺片/' + masked._sha(spec)
        return [sha, src['sha256'].lower(), rng['first'], rng['frames'], rng['frame_dur'], src.get('start') or 0]

    def recorded(self, no, found):
        """旧版换片结果只有编号。必须能从决定找到成片且时段唯一，不能拿原编号或相同的要求当凭据。"""
        box = records(self.work)
        if box and (box / f'{no}.json').is_file():
            said = masked._json(box / f'{no}.json')
            matches = [v for v in found.values() if said.get('state') == '用' and said.get('output_sha256') == v[0]]
        else:
            matches = [v for p, v in found.items() if moved._said(p) == '用']
        return matches[:1] if matches and all(v == matches[0] for v in matches) else []

    def ident(self, folder):
        try:
            return masked._spec(self.work, folder.name).get('id') or folder.name
        except masked.BROKEN:
            return folder.name

    # 一段一段对 ------------------------------------------------
    def clean(self, rel):
        """整份文件从头到尾都没有该遮没遮的：不用一段一段看。"""
        if rel not in self.seen:
            try:
                check_picture(self.work, rel)
                self.seen[rel] = True
            except Bad:
                self.seen[rel] = False
        return self.seen[rel]

    def put(self, spot, own, rel, lo, hi, start, end, speed, how='', *, back=False, flat=False, hidden=''):
        """记下一段：rel 的第 lo 到 hi 秒放在成片的 start 到 end 秒。许可只说到一半的，切开来各看各的。
        flat：从头到尾放的是同一格，或者对不出哪一秒是哪一秒，露了就算整段。hidden：没显示出来，只是跟着这份文件带进去。"""
        if self.clean(rel):
            return
        cuts = [start, end] if hidden else sorted({start, end, *(x for r in self.rows if self.about(r, own) for x in (r['from'] - ROUNDED, r['to'] + ROUNDED) if start < x < end)})
        flat = flat or bool(hidden)
        for x, y in zip(cuts, cuts[1:]):
            a, b = (lo, hi) if flat else (hi - (y - start) * speed, hi - (x - start) * speed) if back else (lo + (x - start) * speed, lo + (y - start) * speed)
            a = max(0., a)
            if (rel, a, b) not in self.seen:
                self.seen[rel, a, b] = [h for h in holes(self.work, rel, a, b, GRAIN * (1 + speed)) if not self.joint(rel, a, b, h, GRAIN * (1 + speed))]
            for h in self.seen[rel, a, b]:
                p, q = (x, y) if flat else (x + (b - h['b']) / speed, x + (b - h['a']) / speed) if back else (x + (h['a'] - a) / speed, x + (h['b'] - a) / speed)
                self.spots.add(spot)
                if hidden:
                    self.files.add(hidden)
                self.items.append(dict(h, spot=spot, start=max(x, p), end=min(y, q), file=Path(own['media']).name, how=how, hidden=hidden, clip=own))

    def joint(self, rel, lo, hi, h, near):
        """这一段正好停在剪辑页换片的接缝上，和活.json 记的只错开一两毫秒：放着的是接缝旁边那一帧，不算露。再多出一帧就不是了。"""
        if h['job'] or not h['name']:
            return False
        try:
            rows, its = masked._roots(self.work, rel, lo, hi), masked._roots(self.work, f'{masked.HOME}/{h["name"]}/成片.mp4', 0., math.inf)[0]
        except masked.BROKEN:
            return False
        r = rows[0]
        return len(rows) == 1 and r['exact'] and its['exact'] and not r['stale'] and any(
            file == r['file'].casefold() and (r['lo'] < its['lo'] and r['hi'] <= a + near and a - its['lo'] <= room or r['hi'] > its['hi'] and r['lo'] >= b - near and its['hi'] - b <= room) for file, a, b, room in self.seams)

    def lost(self, spot, c, own, why):
        """认不出放的是什么：安装包停下，普通草稿把这一段说出来。"""
        start, own = given(c, 'start', 0.) or 0., own or c
        self.spots.add(spot)
        self.items.append(dict(name='', home='', kind='', used=False, odd=False, why=why, job=None, spot=spot, start=start,
                               end=start + (finite(c.get('duration')) or 0.), file=Path(own['media']).name, how='', hidden='', clip=own))

    def clip(self, spot, c):
        rel = c['media'].replace('\\', '/')
        start, at, speed, long = given(c, 'start', 0.), given(c, 'in', 0.), given(c, 'speed', 1.), finite(c.get('duration'))
        own = self.owner(c, start, long)
        if rel.startswith(MADE) and not any(b['media'].replace('\\', '/') == rel for b in own):   # 用户自己放上去的，照平常那样看
            return self.made(spot, c, rel, own, start, long)
        if not in_project(self.work, rel) or start is None or at is None or at < 0 or not speed or speed < 0 or not long or long < 0:   # 写错了的，后面 build() 会说
            return
        end, length, own = start + long, long * speed, own[0] if len(own) == 1 else c   # 换成了成片的，还照原来那份素材的名字说
        if kind_of(rel, self.media) == 'image':
            return self.put(spot, own, rel, 0., math.inf, start, end, speed, flat=True)
        if c.get('freeze'):
            return self.put(spot, own, rel, at, at + self.step, start, end, speed, STILL, flat=True)
        info, back = self.media.get(rel) if isinstance(self.media.get(rel), dict) else {}, None
        if c.get('reverse'):
            back = next((r for r in info.get('reversed') or [] if isinstance(r, dict) and isinstance(r.get('file'), str) and in_project(self.work, r['file'])
                         and given(r, 'from', -1.) is not None and given(r, 'from', -1.) <= at + .002 and given(r, 'from', -1.) + finite(r.get('len'), 0.) >= at + length - .002), None)
        self.put(spot, own, rel, at, at + length, start, end, speed, TURNED if back else '', back=bool(back))
        if back:   # 整份倒好的副本都会放进去
            self.put(spot, own, rel, given(back, 'from', 0.), given(back, 'from', 0.) + finite(back['len'], 0.), start, end, speed, hidden=back['file'].replace('\\', '/'))

    def owner(self, c, start, long):
        """这一段是从换片以前的哪一段来的。编号重了、没写编号的，回同一时刻放着的那几段。"""
        cid = str(c.get('id') or '')
        own = [b for b in self.clips if cid and str(b.get('id')) == cid] or [b for b in self.clips if cid and str(b.get('id')) == re.sub(r'(~(?:[ab]|p[hq]?))+$', '', cid)]
        return own if len(own) == 1 else [b for b in self.clips if start is not None and long is not None and given(b, 'start', 0.) is not None
                                          and given(b, 'start', 0.) <= start + .001 and given(b, 'start', 0.) + finite(b.get('duration'), 0.) >= start + long - .001]

    def made(self, spot, c, rel, own, start, long):
        """剪辑页另外做的小片：对回换片以前的那一段。放的是处理好的成片，就看成片；放的是没处理过的那一截，就看原来那份素材。"""
        name, turned, rows, wrong = Path(rel).name, re.search(r'~p[hq]?$', str(c.get('id') or '')), [], None
        for b in own if start is not None and long and long > 0 else []:
            at, speed, full, still = given(b, 'in', 0.), given(b, 'speed', 1.), finite(b.get('duration'), 0.), bool(b.get('freeze'))
            if at is None or not speed or speed < 0:
                wrong = b
                continue
            src, back = b['media'].replace('\\', '/'), b.get('reverse') is True and not still
            gone, length = (start - given(b, 'start', 0.)) * speed, long * speed
            lo = at if still else at + full * speed - gone - length if back else at + gone
            hi = lo + (.002 if still else length)
            films = self.films(c, name, src, lo, hi, turned)
            if films or not turned and (len(own) == 1 or name.startswith(_plain(Path(src).stem) + '_')):
                rows.append((b, src, lo, hi, speed, back, still, films))
        if wrong and not rows:
            return self.lost(spot, c, wrong, f'{Path(wrong["media"]).name} 的起止时间写得不对，没法核对里面有没有没遮好的画面。改对再导出。')
        if not rows:
            return self.lost(spot, c, None, f'{name} 对不上时间线里的哪一段，没法核对里面有没有没遮好的画面。请在小薇里打开这个项目再导一次。')
        for b, src, lo, hi, speed, back, still, films in rows:
            still = still or bool(c.get('freeze'))
            how = STILL if still else TURNED if back else ''
            # 有转场的，小片前后各多带了一点
            head, turn = given(c, 'in', 0.) or 0., c.get('transition') if isinstance(c.get('transition'), dict) else {}
            info = self.media.get(rel) if isinstance(self.media.get(rel), dict) else {}
            have = finite(info.get('duration'), 0.)
            tail = min((finite(turn.get('duration'), 0.) or 0.) * speed, max(0., have - head - (hi - lo) - .1) if have else math.inf)
            parts = [(film, *self.within(src, film, lo, hi)) for film in (f'{masked.HOME}/{x}/成片.mp4' for x in films)] or [(src, max(0., lo), hi, True)]
            for file, a, z, sure in parts:
                self.put(spot, b, file, a, z, start, start + long, speed, how, back=back, flat=still or not sure)
                for x, n in ((a - head, head), (z, tail)) if sure and not (back or still) else ():
                    if n > .002:
                        self.put(spot, b, file, max(0., x), x + n, start, start + long, speed, hidden=rel)

    def films(self, c, name, src, lo, hi, turned):
        """小片是从哪一件处理好的成片里取的：[编号]。定格的图、截出来的一段，照那一件的编号取名；倒着放的名字里看不出，照用户点过「用」、管着这几秒的找，叠着做的只看最上面那件。"""
        home, prefix = self.work / masked.HOME, name.rsplit('_', 1)[0]
        named = [p.name for p in home.glob('*') if _plain(p.name) == prefix and (p / '成片.mp4').is_file()]
        if c.get('freeze') and prefix != _plain(Path(src).stem):
            return named
        if named or not turned:
            return named if turned else []
        got = {}
        for p in sorted(home.glob('*')):
            try:
                if (p / '成片.mp4').is_file() and masked._said(self.work, p.name) == '用':
                    its, a = self.lined(src, f'{masked.HOME}/{p.name}/成片.mp4', lo, hi)
                    if a is None or a > -.05 and a + hi - lo < its['hi'] - its['lo'] + .05:
                        got[p.name] = masked._covered(self.work, its['chain']) - {p.name}
            except masked.BROKEN:
                continue
        return [x for x in got if not any(x in y for y in got.values())]

    def lined(self, src, film, lo, hi):
        """成片是从哪份素材做的，素材的第 lo 秒是成片的第几秒。变过速、秒数对不上的回空的；根本不是同一份素材就抛错。"""
        one, its = masked._roots(self.work, src, lo, hi)[0], masked._roots(self.work, film, 0., math.inf)[0]
        if one['file'].casefold() != its['file'].casefold() and not masked._same(self.work, one, its):
            raise ValueError(film)
        return its, one['lo'] - its['lo'] if one['exact'] and its['exact'] else None

    def within(self, src, film, lo, hi):
        """素材的第 lo 到 hi 秒是成片的哪几秒，秒数准不准。画面停在头一帧、最后一帧的，收到成片里面。说不准的整份都看。"""
        try:
            its, a = self.lined(src, film, lo, hi)
            full = its['hi'] - its['lo']
            if a is not None:
                a = min(max(0., a), max(0., full - .002))
                return a, min(max(a + .002, a + hi - lo), full), True
        except masked.BROKEN:
            pass
        return 0., math.inf, False
