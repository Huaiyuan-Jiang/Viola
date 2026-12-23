"""Local clip inventory. Keep video-derived facts separate from mutable script names."""

from contextlib import contextmanager
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import time

from .story_input import digest, cues, text_file
from . import story_vision as vision, story_clues

SCHEMA = """
CREATE TABLE IF NOT EXISTS windows (t real, end real, mode text, elapsed real, PRIMARY KEY(mode,t));
CREATE TABLE IF NOT EXISTS frames (t real PRIMARY KEY, change real, light real, detail real);
CREATE TABLE IF NOT EXISTS thumbs (t real PRIMARY KEY, vector blob);
CREATE TABLE IF NOT EXISTS faces (t real, x real, width real, vector blob, PRIMARY KEY(t,x));
CREATE TABLE IF NOT EXISTS roles (version text, label text, paragraph integer, vector blob,
                                   PRIMARY KEY(version,label,paragraph));
CREATE TABLE IF NOT EXISTS seen (version text, t real, x real, label text, similarity real,
                                  PRIMARY KEY(version,t,x));
CREATE INDEX IF NOT EXISTS labels ON seen(version,label,t);
CREATE TABLE IF NOT EXISTS lines (version text, id integer, t real, end real, words text, PRIMARY KEY(version,id));
CREATE TABLE IF NOT EXISTS reports (version text, stage text, body text, PRIMARY KEY(version,stage));
CREATE TABLE IF NOT EXISTS costs (version text, tx text PRIMARY KEY, stage text, cap integer, used integer, state text);
"""


@contextmanager
def catalog(host, work, source):
    key = video_key(work, source)
    directory = host.store(work)
    p = directory / ('story-' + key + '.sqlite3')
    for tail in ('', '-journal', '-wal', '-shm'):
        f = Path(str(p) + tail)
        if host.is_link(f) or f.exists() and (not f.is_file() or f.stat().st_nlink != 1 or tail):
            raise ValueError('片库有链接或异常的临时文件，请关闭其他写入并检查缓存。')
    db = sqlite3.connect(p, timeout=4)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA journal_mode=MEMORY')
        db.execute('PRAGMA temp_store=MEMORY')
        db.executescript(SCHEMA)
        yield db
    finally:
        db.close()


def video_key(work, path):
    st = path.stat()
    return digest('v1', path.relative_to(work).as_posix(), st.st_size, st.st_mtime_ns, st.st_ino)[:28]


def inputs(host, work, source, sub, script, db):
    def file_id(p):
        return digest(p.relative_to(work), p.stat().st_size, p.stat().st_mtime_ns) if p else ''

    version = digest(file_id(sub), file_id(script))[:24]
    if db.execute('SELECT 1 FROM lines WHERE version=? LIMIT 1', (version,)).fetchone():
        return version
    rows = cues(text_file(sub)) if sub else []
    if sub and not rows:
        raise ValueError('没有读到带时间的字幕，请传 UTF-8 SRT。')
    with db:
        db.executemany(
            'INSERT OR IGNORE INTO lines VALUES(?,?,?,?,?)',
            ((version, i, t, e, text) for i, (t, e, text) in enumerate(rows, 1)),
        )
    return version


def bind(db, version, label, paragraph, vector):
    if not label.strip() or len(label) > 100:
        raise ValueError('给这个角色写一个简短的称呼。')
    with db:
        db.execute(
            'INSERT OR REPLACE INTO roles VALUES(?,?,?,?)',
            (version, label.strip(), paragraph, vector.astype('<f4').tobytes()),
        )
        db.execute('DELETE FROM seen WHERE version=?', (version,))


def identify(db, version):
    """Competing roles must be separated by a margin. Do not propagate guesses."""
    rows = db.execute('SELECT label,vector FROM roles WHERE version=?', (version,)).fetchall()
    if not rows:
        return
    vision.require_libs()
    np = vision.np
    names = [k for k, v in rows]
    matrix = np.array([np.frombuffer(v, dtype='<f4') for k, v in rows])
    if matrix.shape[1:] != (128,) or len(names) > 512:
        raise ValueError('角色模板太多或格式不符。')

    def matches():
        query = (
            'SELECT f.t,f.x,f.vector FROM faces f WHERE NOT EXISTS '
            '(SELECT 1 FROM seen s WHERE s.version=? AND s.t=f.t AND s.x=f.x)'
        )
        for t, x, blob in db.execute(query, (version,)):
            v = np.frombuffer(blob, dtype='<f4')
            name, score = vision.rank(matrix, names, v)
            yield (version, t, x, name, score)

    with db:
        db.executemany('INSERT OR REPLACE INTO seen VALUES(?,?,?,?,?)', matches())


def card_templates(db, version, detector, script, rows, end_id):
    made, skipped = [], []
    for row in rows:
        if row['id'] > end_id:
            break
        if not row['pictures'] or not row['text']:
            continue
        name, i = row['text'], row['id']
        if db.execute('SELECT 1 FROM roles WHERE version=? AND paragraph=?', (version, i)).fetchone():
            continue
        vectors, why = detector.card(script, row['pictures'][0])
        if vectors:
            bind(db, version, name, i, vectors[0])
            made.append(i)
        else:
            skipped.append(f'{i}（{why}）')
    return f'新增单人参考 {len(made)} 张。' + ('跳过第 ' + '、'.join(skipped) + ' 段。' if skipped else '')


def todo(db, duration, mode, begin=0.0, stop=None, width=12):
    end = min(duration, stop if stop is not None else duration)
    if not 0 <= begin < end:
        raise ValueError('检查取样范围，起点要早于终点且在片内。')
    done = db.execute(
        'SELECT t,end FROM windows WHERE (mode=? OR mode=?) AND end>? AND t<? ORDER BY t',
        (mode, 'faces', begin, end),
    )

    def split(a, b):
        while b - a > 1e-5:
            stop = min(a + width, b)
            yield a, stop - a
            a = stop

    t = begin
    for a, b in done:
        yield from split(t, min(end, a))
        t = max(t, b)
    yield from split(t, end)


def scan(db, version, ff, path, info, detector, seconds, stop, probe=False, begin=0.0, end=None):
    """Process a few seconds per transaction; a stop or timeout preserves prior chunks."""
    mode = 'faces' if detector else 'frames'
    remaining = list(todo(db, info['dur'], mode, begin, end))
    if not remaining:
        identify(db, version)
        return '所选范围已有取样，直接复用。'
    total = sum(n for _, n in remaining)
    if probe:
        # Each sample includes the seek and decoder startup, just like the real pass.
        remaining = [remaining[i] for i in sorted({0, len(remaining) // 2, len(remaining) - 1})]
    until = time.monotonic() + seconds
    count = 0
    spent = 0.0
    for start, length in remaining:
        if stop() or time.monotonic() >= until:
            break
        try:
            rows, people, elapsed = vision.sample(ff, path, info, start, length, 2, until, detector, stop)
        except (subprocess.TimeoutExpired, TimeoutError):
            break
        if not rows or len(rows) + 1 < length * 2:
            raise ValueError(f'{start:g} 秒附近的画面没读全，没记成已完成。')
        with db:
            db.executemany('INSERT OR REPLACE INTO frames VALUES(?,?,?,?)', (row[:4] for row in rows))
            db.executemany('INSERT OR REPLACE INTO thumbs VALUES(?,?)', ((row[0], row[4]) for row in rows))
            if detector:
                db.executemany('INSERT OR REPLACE INTO faces VALUES(?,?,?,?)', people)
            db.execute(
                'INSERT OR REPLACE INTO windows VALUES(?,?,?,?)', (start, start + length, mode, elapsed)
            )
        spent += elapsed
        count += length
    identify(db, version)
    label = '含人脸比对' if detector else '只取画面'
    if not count:
        return f'已停止，未完成新的取样。{label}，无法估时；可缩小范围或只查字幕。'
    left = max(0, total - count)
    result = f'{label}。本轮取样 {count:.1f} 秒素材，用时 {spent:.1f} 秒。'
    if left > 0.001:
        result += f'剩 {left:.1f} 秒素材，按本机速度估计还需 {math.ceil(left*spent/count)} 秒。只覆盖部分，继续可复用。'
    else:
        result += '所选范围取样已完成。'
    return result


def matches(db, version, word, limit, begin=0.0, end=1e9):
    """Return separate visual, dialogue and story evidence; a spoken name is not a face."""
    groups = []
    names = story_clues.roles(db, version, word)
    unique = names[0] if len(names) == 1 else None
    for t, label, score in db.execute(
        'SELECT t,label,max(similarity) FROM seen WHERE version=? AND t>=? AND t<? '
        'AND label=? GROUP BY label,t ORDER BY label,t',
        (version, begin, end, unique),
    ):
        if groups and groups[-1][2] == label and t - groups[-1][1] <= 1.0:
            groups[-1][1] = t
            groups[-1][3] = max(groups[-1][3], score)
        else:
            groups.append([t, t, label, score])
    result = [
        (t, f'{t:g}~{last:g} 秒 画面候选 {label} 相似度 {score:.2f}') for t, last, label, score in groups
    ]
    if len(names) > 1:
        result.append((-1.0, '称呼有歧义，未合并人脸。请从以下参考中选一个具体称呼。' + '、'.join(names[:6])))
    for i, t, last, text in db.execute(
        'SELECT id,t,end,words FROM lines WHERE version=? AND t<? AND end>? '
        'AND instr(lower(words),lower(?)) ORDER BY t LIMIT ?',
        (version, end, begin, word, limit),
    ):
        result.append((t, f'{t:g}~{last:g} 秒 字幕 {i}  {text[:140]}'))
    for (raw,) in db.execute(
        "SELECT body FROM reports WHERE version=? AND stage LIKE 'events:%'", (version,)
    ):
        for e in json.loads(raw).get('events', []):
            if e['start'] < end and e['end'] > begin and word.casefold() in str(e).casefold():
                result.append((e['start'], f"{e['start']:g}~{e['end']:g} 秒 剧情线索 {e['text'][:140]}"))
    return [s for _, s in sorted(result)[:limit]]


def together(db, version, first, second, count, begin, end):
    """Two different detections at the exact same sample instant, never neighboring reverse shots."""
    left, right = (story_clues.roles(db, version, x) for x in (first, second))
    if len(left) > 1 or len(right) > 1:
        raise ValueError('同框查询遇到重名，请先用 roles 查更具体的称呼。')
    if not left or not right:
        return []
    first, second = left[0], right[0]
    if first == second:
        raise ValueError('这两个称呼指向同一参考，不能作为两人同框。')
    query = """SELECT a.t,a.label,b.label,a.similarity,b.similarity
                 FROM seen a JOIN seen b ON a.version=b.version AND a.t=b.t
                WHERE a.version=? AND a.t>=? AND a.t<? AND a.x!=b.x AND a.label!=b.label
                  AND a.label=? AND b.label=?
                ORDER BY min(a.similarity,b.similarity) DESC,a.t LIMIT ?"""
    return [
        f'{t:g} 秒 同帧候选 {n}（{x:.2f}）、{m}（{y:.2f}）'
        for t, n, m, x, y in db.execute(query, (version, begin, end, first, second, count))
    ]
