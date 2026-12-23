"""Use text anchors to suggest short source windows, independently of face matches."""

from collections import Counter
import json
import math
import re


def terms(text):
    """Keep Chinese phrases and whole words, including negation and numbers."""
    result = set()
    for chunk in re.findall(r'[\u3400-\u9fff]+|[a-z0-9]+', text.casefold()):
        if chunk.isascii():
            if len(chunk) > 1 or chunk.isdigit():
                result.add(chunk)
        else:
            for n in (2, 3, 4):
                result.update(chunk[i : i + n] for i in range(len(chunk) - n + 1))
    return result


def locate(db, version, rows, paragraph, word, limit, begin, end):
    """Only return clues. Nearby names are possible antecedents, never inferred identities."""
    at = next((i for i, p in enumerate(rows) if p['id'] == paragraph), None)
    if paragraph is not None and at is None:
        raise ValueError('文稿里找不到这段正文。')
    if at is None and not word.strip():
        raise ValueError('用 --paragraph 选文稿段号，或用 --word 给要找的动作。')
    out = []
    if at is not None:
        block = rows[max(0, at - 2) : at + 2]
        for p in block:
            out.append(f"文稿第 {p['id']} 段 " + p['text'][:160])
            for note in p['notes'][:3]:
                out.append('批注 ' + note['text'][:100] + f"（{len(note['pictures'])} 图）")
        out.append('先核对主语，换人、插叙或反应镜头要另找依据。')
    query = word.strip() or rows[at]['text']
    wanted = terms(query[:320])
    scores = []
    # Just the matching features are kept. Repeated generic words count less.
    counts = Counter()
    for i, t, stop, text in db.execute(
        'SELECT id,t,end,words FROM lines WHERE version=? AND t<? AND end>? ORDER BY t', (version, end, begin)
    ):
        found = wanted.intersection(terms(text[:3000]))
        exact = query.casefold() in text.casefold() if query else False
        if found or exact:
            counts.update(found)
            scores.append((i, t, stop, text, found, exact))
    ranked = []
    for idx, (i, t, stop, text, found, exact) in enumerate(scores):
        # Do not count all substrings of a single common noun as independent hits.
        useful = [w for w in found if not any(w != z and w in z for z in found)]
        weight = sum((1 + math.log((len(scores) + 1) / (1 + counts[w]))) * len(w) for w in useful)
        # An uncommon verb or quantity in one caption, the object just before or after.
        near = set()
        for _, u, _, _, other, _ in scores[max(0, idx - 6) : idx + 7]:
            if abs(u - t) <= 12:
                near.update(other - found)
        weight += min(2, len(near)) * 0.6
        ranked.append((-(weight + 50 * exact), i, t, stop, text))
    if not ranked:
        out.append('没有相近的原片台词。可用 --word 换成片中用词，或查角色和画面。')
    else:
        out.append('以下是原片台词线索，需看附近画面。')
        for _, i, t, stop, text in sorted(ranked)[:limit]:
            out.append(f'字幕 {i}  {t:g}~{stop:g} 秒 {text[:140]}')
    return '\n'.join(out)


def roles(db, version, query):
    """Resolve exact labels or unique substrings in project-local, explicit references."""
    labels = [row[0] for row in db.execute('SELECT DISTINCT label FROM roles WHERE version=?', (version,))]
    word = query.strip().casefold()
    if not word:
        return []
    exact = [s for s in labels if s.casefold() == word]
    if exact:
        return exact
    # A local card is stronger than a narrative guess. Never convert a speculative
    # or unsupported alias from a summary into grounds for identifying a face.
    direct = [s for s in labels if word in s.casefold()]
    if direct:
        return direct
    candidates = set()
    for (raw,) in db.execute(
        "SELECT body FROM reports WHERE version=? AND stage LIKE 'events:%'", (version,)
    ):
        for r in json.loads(raw).get('roles', []):
            if r.get('uncertain') is not False or not str(r.get('evidence', '')).strip():
                continue
            variants = {s.strip().casefold() for s in [r['name'], *r.get('aliases', [])] if s.strip()}
            if word not in variants:
                continue
            for alias in variants - {word}:
                exact = [s for s in labels if s.casefold() == alias]
                candidates.update(exact or [s for s in labels if len(alias) >= 2 and alias in s.casefold()])
    return sorted(candidates)


def availability(db, version, start, end):
    """Coverage is independent of whether any face passed the recognition threshold."""
    return (
        db.execute(
            "SELECT 1 FROM windows WHERE mode='faces' AND t<? AND end>? LIMIT 1", (end, start)
        ).fetchone()
        is not None
    )
