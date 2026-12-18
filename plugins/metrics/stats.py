"""本地的算：每条作品的转粉率，A/B 两组怎么比（样本够不够、差多少、差得是不是只是碰巧），以及一页报告。只用标准库。"""
import html
import math
import statistics

METRICS = ('plays', 'likes', 'comments', 'shares', 'favorites', 'completion_rate', 'avg_watch_seconds', 'followers_gained', 'followers_per_k', 'like_rate')
NAMES = dict(plays='播放', likes='点赞', comments='评论', shares='分享', favorites='收藏', completion_rate='完播率', avg_watch_seconds='平均观看秒数',
             followers_gained='涨粉', followers_per_k='千播涨粉', like_rate='点赞率')


def value(row, metric):
    """一行账里某个指标的值；缺的字段回 None，不当成 0。"""
    if metric == 'followers_per_k':
        return row['followers_gained'] * 1000 / row['plays'] if row.get('followers_gained') is not None and row.get('plays') else None
    if metric == 'like_rate':
        return row['likes'] / row['plays'] if row.get('likes') is not None and row.get('plays') else None
    return row.get(metric)


def rank_sum_p(a, b):
    """两组数「是不是同一个样子」的双侧 p 值（Mann-Whitney U，正态近似，带并列修正）。样本小的时候只是个参考。"""
    n1, n2 = len(a), len(b)
    pooled = sorted([(v, 0) for v in a] + [(v, 1) for v in b])
    ranks, ties, i = {}, 0.0, 0
    n = len(pooled)
    while i < n:
        j = i
        while j + 1 < n and pooled[j + 1][0] == pooled[i][0]:
            j += 1
        for k in range(i, j + 1):
            ranks[k] = (i + j) / 2 + 1
        size = j - i + 1
        ties += size ** 3 - size
        i = j + 1
    r1 = sum(ranks[k] for k in range(n) if pooled[k][1] == 0)
    u1 = r1 - n1 * (n1 + 1) / 2
    sigma2 = n1 * n2 / 12 * ((n + 1) - ties / (n * (n - 1))) if n > 1 else 0
    if sigma2 <= 0:
        return 1.0
    z = max(abs(u1 - n1 * n2 / 2) - 0.5, 0) / math.sqrt(sigma2)
    return math.erfc(z / math.sqrt(2))


def compare(groups, metric, base, min_n=10, min_diff=0.2, alpha=0.1):
    """groups：{组名: [行…]}（只放满 72 小时的）。base 组当 A，别的组各和它比一次。回 [{组, n, 均值, 中位数, 相对 A, p, 结论}]。"""
    vals = {g: [v for v in (value(r, metric) for r in rows) if v is not None] for g, rows in groups.items()}
    a = vals.get(base, [])
    out = []
    for name in sorted(vals):
        b = vals[name]
        row = dict(group=name, n=len(b), mean=statistics.fmean(b) if b else None, median=statistics.median(b) if b else None)
        if name != base:
            row['rel'] = (row['mean'] - statistics.fmean(a)) / statistics.fmean(a) if a and b and statistics.fmean(a) else None
            row['p'] = rank_sum_p(a, b) if a and b else None
            if len(a) < min_n or len(b) < min_n:
                row['verdict'] = f'样本不够（{base} 有 {len(a)} 条，{name} 有 {len(b)} 条，每边至少要 {min_n} 条），留 {base}。'
            elif row['rel'] is None:
                row['verdict'] = f'{base} 的均值是 0，没法算相对差，留 {base}。'
            elif abs(row['rel']) < min_diff or row['p'] >= alpha:
                row['verdict'] = f'{name} 和 {base} 差 {row["rel"]:+.0%}（p={row["p"]:.2f}），没到「至少差 {min_diff:.0%} 且 p 小于 {alpha}」，留 {base}。'
            else:
                win = name if row['rel'] > 0 else base
                row['verdict'] = f'{name} 比 {base} {"高" if row["rel"] > 0 else "低"} {abs(row["rel"]):.0%}（p={row["p"]:.2f}），{win} 胜。'
        out.append(row)
    return out


def num(x, digits=1):
    if x is None:
        return '没有'
    return f'{x:.{digits}f}' if isinstance(x, float) and not float(x).is_integer() else f'{int(x):,}'


def pct(x):
    return '没有' if x is None else f'{x * 100:.1f}%'


def totals(rows):
    plays = sum(r.get('plays') or 0 for r in rows)
    gained = sum(r.get('followers_gained') or 0 for r in rows)
    return dict(videos=len(rows), plays=plays, followers=gained, per_k=(gained * 1000 / plays) if plays else None)


def cell(text):
    """表格里一格的文字：竖线会把一行劈成两格，换行会把一行变成两行，所以标题里有这两样时换成空格和斜杠。"""
    return ' '.join(str(text).split()).replace('|', '/')


def report(tracks, now_rows, settled_rows, comparisons, when, rule):
    """一页报告（Markdown）。tracks 是跟踪单，now_rows 是每条作品账上最近的一行，settled_rows 是满 72 小时的最近一行。"""
    t = totals(list(settled_rows.values()))
    lines = [f'# 数据回收报告（{when}）', '',
             f'跟踪 {len(tracks)} 条作品，其中 {len(settled_rows)} 条满了 72 小时、账上有数；{sum(1 for i in tracks if i not in now_rows)} 条一次还没取到。',
             f'满 72 小时的合计：播放 {num(t["plays"])}，涨粉 {num(t["followers"])}，千播涨粉 {num(t["per_k"], 2)}。', '',
             '## 每条作品', '', '| 作品 | 组 | 数据时点 | 播放 | 点赞 | 完播率 | 涨粉 | 千播涨粉 |', '| --- | --- | --- | --- | --- | --- | --- | --- |']
    for ident, track in sorted(tracks.items(), key=lambda kv: kv[1].get('published') or 0):
        row = now_rows.get(ident)
        name, group = cell(track.get('title') or ident), cell(track.get('group') or '没分组')
        if row is None:
            lines.append(f'| {name} | {group} | 还没取到 | | | | | |')
            continue
        age = row.get('age_h')
        mark = '满 72 小时' if row.get('settled') else f'才 {age:.0f} 小时，不算数' if isinstance(age, (int, float)) else '没写发布时间，不算数'
        lines.append(f'| {name} | {group} | {mark} | {num(row.get("plays"))} | {num(row.get("likes"))} | '
                     f'{pct(row.get("completion_rate"))} | {num(row.get("followers_gained"))} | {num(value(row, "followers_per_k"), 2)} |')
    for experiment, rows in comparisons.items():
        lines += ['', f'## A/B 对比：{cell(experiment)}', '', rule if rule.startswith('口径：') else f'口径：{rule}', '']   # rule 自己已经以「口径：」开头，不再叠一个（不然会出「口径：口径：」）
        for r in rows:
            lines.append(f'- {r["group"]} 组：{r["n"]} 条，均值 {num(r["mean"], 1)}，中位数 {num(r["median"], 1)}。' + (r['verdict'] if 'verdict' in r else '这一组是对照（A）。'))
    lines += ['', '## 说明', '', '- 只有满 72 小时的数才进对比和合计；没满的会列出来，但不算数。',
              '- p 值是两组数的秩和检验（正态近似），样本少时只是参考；是否判胜以上面写的口径为准，口径是调用时给的参数，不是平台给的。', '']
    return '\n'.join(lines)


def to_html(markdown):
    """把上面的 Markdown 变成一页能直接打开的 HTML（不连外网，不带脚本）。"""
    body, table = [], []

    def flush():
        if table:
            head, *rest = [[c.strip() for c in row.strip('|').split('|')] for row in table if not set(row) <= set('| -')]
            body.append('<table><thead><tr>' + ''.join(f'<th>{html.escape(c)}</th>' for c in head) + '</tr></thead><tbody>'
                        + ''.join('<tr>' + ''.join(f'<td>{html.escape(c)}</td>' for c in r) + '</tr>' for r in rest) + '</tbody></table>')
            table.clear()
    for line in markdown.split('\n'):
        if line.startswith('|'):
            table.append(line)
            continue
        flush()
        if line.startswith('# '):
            body.append(f'<h1>{html.escape(line[2:])}</h1>')
        elif line.startswith('## '):
            body.append(f'<h2>{html.escape(line[3:])}</h2>')
        elif line.startswith('- '):
            body.append(f'<p>· {html.escape(line[2:])}</p>')
        elif line.strip():
            body.append(f'<p>{html.escape(line)}</p>')
    flush()
    return ('<!doctype html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>数据回收报告</title><style>body{font:15px/1.6 system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#222;background:#fff}'
            'table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:.3rem .6rem;text-align:left}th{background:#f3f3f3}'
            '@media(prefers-color-scheme:dark){body{background:#181818;color:#ddd}td,th{border-color:#444}th{background:#262626}}</style></head><body>'
            + '\n'.join(body) + '</body></html>')
