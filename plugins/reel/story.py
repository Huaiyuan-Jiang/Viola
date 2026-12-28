"""The reel command's local index, optional role cards and opt-in story assistant."""

import json
from pathlib import Path
import sqlite3
import subprocess
import zipfile
from xml.etree.ElementTree import ParseError

from . import (
    story_budget as budget,
    story_input,
    story_db as dbs,
    story_vision as vision,
    story_checks,
    story_clues,
    story_tracks,
)

USAGE = """reel story plan|scan|analyze|find|roles|events|picks|bind|check|locate|tracks 片源 [--subs 字幕.srt 或 --track 轨号] [--script 文稿.docx]
tracks 列出片内字幕轨，--track 在本地读取文字轨，无需另转写。同一任务各次命令用同样的片源、字幕和文稿。字幕留空时找同名 .srt，文稿也可用 txt 或 md。
plan 本地测速，最多取三小段。scan 继续在本机取样，每次默认 30 秒，可加 --seconds 1至60 和 --from 秒 --to 秒。
可加 --faces 项目内模型目录，比对人脸。--faces auto 首次下载约 39 MB 的 OpenCV 模型到本项目，不上传画面。--cards-through N 把文稿前 N 段中「名字、单人图」当作待核的参考。
locate --paragraph 文稿段号  看前后主语、批注，按动作找原片台词。可用 --word 指定片中用语。
check --sheet 选段.tsv  查选段是否偏离台词、事件、人物。列名为从第几秒、用几秒、人物、事件首句、依据句。后三列至少填一列，后两列填本工具显示的原片字幕编号。
加 --episode 集名 [--video-track v1] 后，第一列改填「放在第几秒」，从时间线读取实际入点。每行限同一条画面。
bind --name 称呼 --at 秒  用已取样、只有一个人的时刻补参考。roles 列出角色。
analyze --limit 300000  只在用户明确同意后委托 DeepSeek 官方按文稿和字幕分析一批，先用 plan 看预计用量。
find --word 关键词  查台词、代称、事件。加 --with 另一个名字查同帧候选。find --image 参考图 或 --paragraph 文稿段号 [--picture 第几张] 按构图查图。events 看剧情线索。picks 看画面变化大的候选。均可加 --from 秒 --to 秒 --count 条数。"""


def options(host, argv):
    p = host.Parser(prog='reel story', add_help=False, allow_abbrev=False)
    p.add_argument(
        'action',
        choices=[
            'plan',
            'scan',
            'find',
            'roles',
            'events',
            'analyze',
            'picks',
            'bind',
            'check',
            'locate',
            'tracks',
        ],
    )
    p.add_argument('film')
    for key in ('subs', 'script', 'faces', 'word', 'name', 'image', 'sheet', 'episode'):
        p.add_argument('--' + key, default='')
    p.add_argument('--video-track', default='')
    p.add_argument('--at', type=float)
    p.add_argument('--track', type=int)
    p.add_argument('--with', dest='other', default='')
    p.add_argument('--paragraph', type=int)
    p.add_argument('--picture', type=int, default=1)
    p.add_argument('--from', dest='begin', type=float, default=0.0)
    p.add_argument('--to', dest='end', type=float)
    p.add_argument('--seconds', type=int, default=30)
    p.add_argument('--count', type=int, default=15)
    p.add_argument('--cards-through', type=int, default=0)
    p.add_argument('--limit', type=int, default=budget.MAXIMUM)
    a = p.parse_args(argv)
    if a.action == 'analyze' and (a.begin or a.end is not None):
        raise ValueError('指定时间范围只做本地查询。整片剧情分析需要另行说明发送内容并获得确认。')
    if a.track is not None and (a.subs or not 0 <= a.track <= 65535):
        raise ValueError('片内字幕给 --track 和轨号，已有字幕给 --subs，二选一。')
    if not 1 <= a.count <= 60 or not 1 <= a.seconds <= 60 or not 0 <= a.cards_through <= 100:
        raise ValueError('每次查 1 至 60 条、取样 1 至 60 秒，角色卡限文稿前 100 段。')
    if not 0 <= a.begin < (a.end if a.end is not None else 1e9) <= 1e9:
        raise ValueError('起止秒数无效。')
    if a.paragraph is not None and (not a.script or a.paragraph < 1 or a.picture < 1):
        raise ValueError('按批注图查找请给 --script 文稿.docx、正整数段号和图号。')
    if (a.episode and a.action != 'check') or (a.video_track and not a.episode):
        raise ValueError('核对实际剪辑请用 check --episode 集名，可加 --video-track v1。')
    if a.faces and a.action not in ('plan', 'scan'):
        raise ValueError('只有 plan 和 scan 需要 --faces。')
    if a.cards_through and not (a.faces and a.script):
        raise ValueError('用角色卡请同时给 --script 和 --faces。')
    return a


def run(host, args, ctx):
    if not args or any(t in ('-h', '--help', 'help') for t in args):
        return USAGE, 0
    try:
        return execute(host, options(host, args), ctx), 0
    except (
        host.Bad,
        ValueError,
        ParseError,
        zipfile.BadZipFile,
        KeyError,
        RuntimeError,
        sqlite3.Error,
        OSError,
        subprocess.SubprocessError,
        RecursionError,
        OverflowError,
        ImportError,
    ) as e:
        if isinstance(e, (host.Bad, ValueError)) and not isinstance(e, (UnicodeError, json.JSONDecodeError)):
            return str(e), 1
        return '片库无法处理这份输入，请检查文稿、字幕、片源和缓存是否可读。错误类型 ' + type(e).__name__, 1


def execute(host, a, ctx):
    work = Path(ctx['work']).resolve()
    source = host.inside(work, a.film, '片源')
    if not source.is_file() or source.suffix.lower() not in host.VIDEO:
        raise ValueError('一次指定一个项目内视频文件。')
    if a.action == 'tracks':
        return story_tracks.listing(host.tools()[1], source)
    from . import masked
    picked, _, _ = masked.safe(work, source, 0, None, '核对故事片源')
    if (Path(work) / picked).resolve() != Path(source).resolve():
        raise ValueError(f'请改用带遮挡的 {picked} 再核对。')
    key = dbs.video_key(work, source)
    sub = host.inside(work, a.subs, '字幕') if a.subs else None
    if a.track is not None:
        sub = story_tracks.extract(host, work, source, key, a.track)
    if sub is None and source.with_suffix('.srt').is_file():
        sub = host.inside(work, host.rel(work, source.with_suffix('.srt')), '字幕')
    if sub and (not sub.is_file() or sub.suffix.lower() != '.srt'):
        raise ValueError('字幕请选择项目内 .srt 文件。')
    script = host.inside(work, a.script, '文稿') if a.script else None
    if script and not script.is_file():
        raise ValueError('找不到指定的文稿。')
    with dbs.catalog(host, work, source) as db:
        v = dbs.inputs(host, work, source, sub, script, db)
        if a.action in ('scan', 'plan', 'analyze'):
            rows = story_input.script(script)
            if a.action == 'analyze':
                return budget.analyze(db, v, rows, key, a.limit, ctx)
            ff, fp = host.tools()
            info = host.probe(fp, source)
            if not info or info['dur'] > 86400:
                raise ValueError('无法取得有效片长，超过一天的素材请先分集。')
            detector = None
            lines = []
            if a.faces:
                directory = (
                    vision.provision(host, work)
                    if a.faces == 'auto'
                    else host.inside(work, a.faces, '本地模型目录')
                )
                for name in vision.WEIGHTS:
                    host.inside(work, host.rel(work, directory / name), '本地模型')
                detector = vision.Portraits(directory)
                if a.cards_through:
                    lines.append(dbs.card_templates(db, v, detector, script, rows, a.cards_through))
            trial = a.action == 'plan'
            seconds = min(12, a.seconds) if trial else a.seconds
            lines.append(
                dbs.scan(
                    db,
                    v,
                    ff,
                    source,
                    info,
                    detector,
                    seconds,
                    ctx.get('stopping', lambda: False),
                    trial,
                    a.begin,
                    a.end,
                )
            )
            lines.append('本地取样不发素材，不用云端 Token。每秒取两格，时间为近似，切点和身份请回原片确认。')
            if trial and (a.begin or a.end is not None):
                lines.append('这次只查选定范围，未安排云端分析。')
            elif trial:
                pending, consent, msg = budget.describe(db, v, rows, key, a.limit)
                lines.append(msg)
                if pending:
                    lines.append(
                        '可选剧情分析会把文稿正文（最多前 12000 字）与整条字幕轨分批发给 DeepSeek 官方，按量计费。'
                        '上限只管本片这份文稿和字幕的剧情分析，主对话和其他任务另计。'
                        '继续需要用户原样回复「' + consent + '」。也可只做本地或跳过。'
                    )
                elif not sub:
                    lines.append(
                        '没有同名 SRT，未安排云端分析。先用 tracks 查片内字幕，或用 --subs 指定字幕。'
                    )
            return '\n'.join(lines)
        if a.action == 'locate':
            return story_clues.locate(
                db, v, story_input.script(script), a.paragraph, a.word, a.count, a.begin, a.end or 1e9
            )
        if a.action == 'check':
            table = host.inside(work, a.sheet, '选段单')
            if not table.is_file() or table.suffix.lower() != '.tsv':
                raise ValueError('请用 --sheet 提供项目内的选段单 .tsv。')
            track = host.timeline_track(work, a.episode, a.video_track) if a.episode else None
            return story_checks.review(db, v, table, a.count, track, host.rel(work, source))
        if a.action == 'bind':
            if a.at is None or not 0 <= a.at <= 86400 or not a.name.strip():
                raise ValueError('请用 --at 指定单人参考出现的秒数，用 --name 写确认的称呼。')
            vision.require_libs()
            nearest = db.execute(
                'SELECT t FROM faces WHERE abs(t-?)<=0.5 ORDER BY abs(t-?) LIMIT 1', (a.at, a.at)
            ).fetchone()
            faces = db.execute('SELECT vector FROM faces WHERE t=?', nearest).fetchall() if nearest else []
            if len(faces) != 1:
                raise ValueError('附近没取到脸或有多人，请换一处明确的单人近景。')
            dbs.bind(
                db, v, a.name, -1 - round(2 * nearest[0]), vision.np.frombuffer(faces[0][0], dtype='<f4')
            )
            dbs.identify(db, v)
            return f'已用 {nearest[0]:g} 秒的单人画面补充参考。'
        end = a.end if a.end is not None else 1e9
        if a.action == 'find':
            if (
                sum(bool(x) for x in (a.word.strip(), a.image, a.paragraph)) > 1
                or a.other
                and not a.word.strip()
            ):
                raise ValueError('一次只查一种线索。查同框请给 --word 和 --with。')
            if a.image or a.paragraph:
                if a.image:
                    ref = host.inside(work, a.image, '参考图')
                    if not ref.is_file() or ref.stat().st_size > 16 << 20:
                        raise ValueError('请给项目内不超过 16 MB 的参考图。')
                    data = ref.read_bytes()
                else:
                    p = next((r for r in story_input.script(script) if r['id'] == a.paragraph), None)
                    images = (p['pictures'] + [j for n in p['notes'] for j in n['pictures']]) if p else []
                    if a.picture > len(images):
                        raise ValueError('该文稿段落没有指定的图片。请检查段号或图号。')
                    data = story_input.picture(script, images[a.picture - 1])
                sigs = db.execute('SELECT t, vector FROM thumbs WHERE t>=? AND t<?', (a.begin, end))
                hits = vision.references(vision.picture_frame(data), sigs, a.count)
                if not hits:
                    raise ValueError('范围内没有画面取样。先用 scan 取样。')
                return '构图相似不代表同一人，先查原图。\n' + '\n'.join(
                    f'{t:g} 秒，构图相似度 {q:.2f}' for t, q in hits
                )
            if not a.word.strip():
                raise ValueError('请用 --word 给一个称呼、台词或事件关键词。')
            if a.other.strip():
                lines = dbs.together(db, v, a.word.strip(), a.other.strip(), a.count, a.begin, end)
            else:
                lines = dbs.matches(db, v, a.word.strip(), a.count, a.begin, end)
        elif a.action == 'picks':
            lines = [
                f'{t:g} 秒 画面变化 {delta:.1f}'
                for t, delta in db.execute(
                    'SELECT t,change FROM frames WHERE t>=? AND t<? AND light BETWEEN 22 AND 240 AND detail>15 '
                    'ORDER BY change DESC,t LIMIT ?',
                    (a.begin, end, a.count),
                )
            ]
        else:
            lines = []
            if a.action == 'roles':
                lines = [
                    f'参考 {label}，相似人脸 {n} 格'
                    for label, n in db.execute(
                        'SELECT r.label,count(s.t) FROM (SELECT DISTINCT label FROM roles WHERE version=?) r '
                        'LEFT JOIN seen s ON s.label=r.label AND s.version=? GROUP BY r.label',
                        (v, v),
                    )
                ]
            for (body,) in db.execute(
                "SELECT body FROM reports WHERE version=? AND stage LIKE 'events:%' ORDER BY rowid", (v,)
            ):
                report = json.loads(body)
                if a.action == 'events':
                    lines.extend(
                        f"首句 {e['first']}  {e['start']:g}~{e['end']:g} 秒 {e['text']}"
                        for e in report['events']
                        if e['start'] < end and e['end'] > a.begin
                    )
                else:
                    lines.extend(
                        ('待确认 ' if r['uncertain'] else '剧情推断 ')
                        + r['name']
                        + ' '
                        + '、'.join(r['aliases'])
                        + ' '
                        + r['evidence']
                        for r in report['roles']
                    )
        return '\n'.join(lines[: a.count] or ['现有取样和资料中没找到，不能据此断定原片没有。'])
