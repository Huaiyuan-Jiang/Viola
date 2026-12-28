"""根据实交稿生成定位表和并排核对页。程序不代填说话人、画面判断或审片结论。"""

import json
from pathlib import Path
import shlex
import uuid

from . import batch, compare, references, script


def draft(r, work, path, lines, videos, folder, resume):
    sheet = folder / '定位草表.tsv'
    rows = []
    for n, line in enumerate(lines, 1):
        if line.strip():
            times = references.citations(line)[0]
            seconds = ','.join(f'{t:g}' for t in times) if 1 <= len(times) <= 3 else '?'
            rows.append(f'{seconds} @{n} {line.strip()[:30]}')
    if not rows:
        raise r.Bad('正文为空，未核。')
    sheet.write_text('\n'.join(rows) + '\n', encoding='utf8')
    note = f'未核。已生成 {r.rel(work,sheet)}。把问号换成实际秒数，沿用上行画面的行可删去定位。'
    if len(videos) == 1:
        movie, form, doc = (r.rel(work, p) for p in (videos[0], sheet, path))
        words = ['footage', movie, '--proof', form, '--text', doc]
        words = ['./' + s if s.startswith('-') and i in (1, 3, 5) else s for i, s in enumerate(words)]
        if resume:
            # 填表是这一步的目的。下一步才登记填好的表，不在这里把空表当成核对依据。
            words[2] = '--register-proof'
            note += '填完后运行下方命令登记核对单。'
        note += '\npython .creator/kit/tool.py ' + (resume(*words, files=[movie, doc]) if resume else shlex.join(words))
    else:
        note += '请给出唯一的原片路径后重跑。'
    return note, 1


def resolve(r, groups, videos, images):
    index = references.page_index(images)
    durations, requests, pages, plan, issues = {}, {}, {}, [], []
    for (_, times, refs), spots in groups.items():
        doc, loc, sentence = spots[0]
        label = f'{doc.suffix} 第 {loc} 处'
        movie = None
        if times:
            matches = [m for m in videos if m.name in sentence] or videos
            if len(matches) != 1:
                issues.append(f'{label}原片不唯一或缺失，请在 footage 后指定原片。')
                continue
            movie = matches[0]
            if movie not in durations:
                durations[movie] = (r.probe(r.tools()[1], movie) or {}).get('dur') or 0
            for t in times:
                if not 0 <= t < durations[movie]:
                    issues.append(f'{label}原片第 {t:g} 秒越界或片长读不出。')
                requests[movie, t] = None
        stills = []
        for chapter, number in refs:
            found = index[chapter, number]
            if len(found) != 1:
                where = (f'第{chapter}话' if chapter else '') + f'第{number}页'
                issues.append(f'{label}{where}找到 {len(found)} 张，请核实素材目录、话号和页码。')
                continue
            pic = found[0]
            stills.append(pic)
            pages[pic] = None
        plan.append((spots, movie, times, stills))
    if issues:
        raise r.Bad(f'未核完，共 {len(issues)} 处定位有问题。' + '\n'.join(issues))
    if len(requests) > 500 or len(pages) > 500 or len(plan) > 1000:
        raise r.Bad('未核，超过 500 个时点、500 张静图或 1000 处引用。请分稿核对。')
    return plan, requests, pages


def render(r, work, ctx, folder, plan, frames):
    rows = ['正文位置\t原句或表行\t原片\t秒数\t帧文件\t静图']
    cards, outs = [], []
    for spots, movie, times, stills in plan:
        places = references.position(spots)
        sentence = spots[0][2]
        shots = [frames[movie, t] for t in times]
        paths = [r.rel(work, p) for p in stills]
        rows.append(
            references.row(spots, r.rel(work, movie) if movie else '', times, [f'../{batch.STILLS}/{p.name}' for p in shots], paths)
        )
        # 让页图和时间相邻。长行按组续排，所有时点和页码都保留。
        left = list(zip(shots, [f'{movie.name} {t:g} 秒' for t in times]))
        right = list(zip(stills, paths))
        for i in range(0, max(len(shots), len(stills)), 2):
            selected = (left[i : i + 2] or left[:1]) + (right[i : i + 2] or right[:1])
            cards.append((places, [p for p, _ in selected], ['，'.join(x for _, x in selected), sentence]))
    sheet = folder / script.LOCATIONS
    sheet.write_text('\n'.join(rows) + '\n', encoding='utf8')
    for n in range(0, len(cards), 5):
        out = folder / f'出处_{n//5+1}.jpg'
        r.draw_review(cards[n : n + 5], out, ctx)
        outs.append(out)
    return sheet, outs


def review(r, work, a, ctx):
    if a.checked or a.outline or a.body != 1 or a.limits:
        raise r.Bad('自动定位只用 --text 和可选的原片路径。')
    path = r.inside(work, a.text, '当前稿')
    if path.suffix.lower() not in script.TEXT or not script.regular(path):
        raise r.Bad('未核，请给出实际的 Markdown、Word 或纯文本稿。')
    images = []
    videos, _ = script.documents(work, 0, images=images)
    if a.src:
        src = r.inside(work, a.src, '原片')
        if src not in videos:
            raise r.Bad('未核，请指定项目里的原片。')
        videos = [src]
    folder = r.store(work) / f'proof_{uuid.uuid4().hex[:8]}'
    folder.mkdir()   # 不用 mkdtemp：它建的夹，共用这个项目的人打不开
    if a.draft:
        return draft(r, work, path, script.lines_of(path), videos, folder, ctx.get('resume'))
    if r.Image is None or int(ctx.get('max_width') or 1600) < 640:
        raise r.Bad('未核，生成核对页需要 Pillow 和至少 640 像素的页宽。')
    docs = [
        p
        for p in path.parent.iterdir()
        if p.with_suffix('') == path.with_suffix('') and p.suffix.lower() in script.TEXT and script.regular(p)
    ]
    bodies = {r.rel(work, p): script.digest(p) for p in docs}
    groups = references.group({p: list(references.entries(script.lines_of(p, True))) for p in sorted(docs)})
    if not groups:
        return draft(r, work, path, script.lines_of(path), videos, folder, ctx.get('resume'))
    plan, requests, pages = resolve(r, groups, videos, images)
    sources = {r.rel(work, p): script.stamp(p) for p in {*pages, *(m for m, _ in requests)}}
    checksums = {name: script.content(work / name, stamp) for name, stamp in sources.items()}
    for pic in pages:
        compare.still_hash(r, work, pic)
    frames = batch.shown(r, work, folder, requests)
    sheet, outs = render(r, work, ctx, folder, plan, frames)
    data = dict(
        bodies=bodies,
        sources=sources,
        source_sha256=checksums,
        table=script.digest(sheet),
        files={p.name: script.digest(p) for p in outs},
        stills={batch.basename(script.still_key(m, sources[r.rel(work, m)]), round(t * 1000)) + '.jpg': script.digest(p)
                for (m, t), p in frames.items()},
    )
    if any(not script.matches(work / name, stamp, checksums[name]) for name, stamp in sources.items()) or any(
        script.digest(work / name) != h for name, h in bodies.items()
    ):
        raise r.Bad('取图期间正文或素材有变，未核。请重跑。')
    (folder / script.RECEIPT).write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
    links = [r.rel(work, p) for p in outs]
    ctx.get('emit', lambda *args, **kwargs: None)('evidence', command='board', source=a.text, files=links)
    return (
        f'已定位 {len(groups)} 处，原片 {len(frames)} 帧，静图 {len(pages)} 张。出处表 {r.rel(work,sheet)}。\n'
        '请逐页看画面和原文。表中只记录出处，人物、动作和图文是否相符仍需看图确认。\n' + '\n'.join(links)
    ), 0
