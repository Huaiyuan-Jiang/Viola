"""交片时核预设答应交的东西：项目照某个预设做（.creator/预设.json），预设里 deliver 写明的每一样，这一轮项目里都得有。
缺的退回成员：补上，补不了就在回话里写明缺哪样、为什么，不许悄悄少交。回话里已经写明缺什么、为什么的，不再退回，只告诉用户。
只看文件名和类型，不打开文件；不跟着链接走；扫描有上限。"""
import json
import os
import re
import sys
from pathlib import Path

HANDOVER_LABEL = '预设清单核对'

SKIP_TOP = {'.creator', '素材', '时间线'}   # 用户的素材和做到一半的东西不算交出去的
MOST_FILES, MOST_DEPTH = 5000, 6
VIDEO = ('.mp4', '.mov', '.mkv', '.webm')
IMAGE = ('.png', '.jpg', '.jpeg', '.webp')
TEXT = ('.md', '.docx', '.txt', '.pdf', '.html')
TABLE = ('.csv', '.md', '.txt', '.xlsx', '.docx')
SMALL = re.compile(r'480|720|预览|小一号|样片|留档|小样|_small', re.I)
DRAFT_FILES = ('draft_content.json', 'draft_meta_info.json', '剪映草稿说明.txt')
WAIVE = {'clip': ('片段', '视频'), 'artwork': ('封面', '图片'), 'captions': ('字幕',), 'writing': ('文字稿', '文档'), 'draft': ('草稿', '剪映'), 'small': ('480', '预览', '小样'), 'srt': ('字幕',), 'notes': ('说明',), 'list': ('清单',), 'nosub': ('无字幕',),
         'compare': ('对比',), 'feedback': ('反馈记录',), 'prompts': ('提示词',)}   # 用户这件活里说「不要 X」的词
NO = re.compile(r'没|未|不|缺|无法|没能|来不及')
WHY = re.compile(r'因为|由于|原因|所以|无法|没法|不能|来不及|只因|没有[^，。；\n]{0,12}(?:工具|权限|时间|素材|额度|剪映|命令)')


def preset_of(work, job=None):
    """(预设的 JSON, 这件活的参数值)；不是照预设做的项目返回 (None, {})。"""
    try:
        base = Path(work) / '.creator'
        current = base / 'jobs' / str(int(job)) / '预设.json' if job else None
        path = current if current and current.is_file() else base / '预设.json'
        chosen = json.loads(path.read_text(encoding='utf-8-sig'))
        if chosen.get('inherited') or chosen.get('disabled') or job and path != current and not chosen.get('project_wide'):
            return None, {}  # 旧版项目里上一件活留下的记录，不让它给新的局部改动加交付要求
        root = Path(os.environ.get('CREATOR_PRESETS_DIR') or Path(__file__).resolve().parents[2] / 'presets' / '预设')
        for folder in sorted(root.iterdir()):
            if folder.is_dir() and not folder.name.startswith('_') and (folder / '预设.json').is_file():
                spec = json.loads((folder / '预设.json').read_text(encoding='utf-8-sig'))
                if spec.get('id') == chosen.get('id'):
                    if spec.get('retired') and job and path != current:
                        return None, {}
                    return spec, chosen.get('values') if isinstance(chosen.get('values'), dict) else {}
        return mine(chosen)   # 自带的里没有这个编号：看看是不是用户目录里导入的外来预设
    except (OSError, ValueError, AttributeError):
        pass
    return None, {}


def one_line(text, most):
    text = str(text).strip()
    return text[:most] if text and not re.search(r'[\x00-\x1f\x7f]|<!--', text) else ''


def mine(chosen):
    """导入的外来预设（用户目录 外来预设/<id>/预设.json）：只信它的 deliver，文字再洗一遍；外来的预设只能多要东西，不能免掉软件自己的检查。"""
    pid, home = str(chosen.get('id')), os.environ.get('CREATOR_USER_DIR', '').strip()
    file = Path(home) / '外来预设' / pid / '预设.json'
    if not home or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,39}', pid) or not file.is_file() or file.is_symlink():
        return None, {}
    spec = json.loads(file.read_text(encoding='utf-8-sig'))
    items = [dict(label=one_line(x.get('label'), 60), kind=x.get('kind'), how=one_line(x.get('how'), 200), unless={k: str(v) for k, v in (x.get('unless') or {}).items()} if isinstance(x.get('unless'), dict) else {})
             for x in spec.get('deliver') or [] if isinstance(x, dict) and x.get('kind') in (*WAIVE, 'film', 'wav', 'mp3') and one_line(x.get('label'), 60)]
    return dict(name=one_line(spec.get('name'), 30), deliver=items, deliver_when_film=spec.get('deliver_when_film') is True), chosen.get('values') if isinstance(chosen.get('values'), dict) else {}


def fresh_files(work, since):
    """[(相对路径, 大小)]：这一轮写的、可能是交出去的文件。不进素材和点开头的文件夹，不跟链接，数量和深度有上限。"""
    root, out, stack = Path(work), [], [(Path(work), 0)]
    while stack and len(out) < MOST_FILES:
        here, depth = stack.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink() or (hasattr(e, 'is_junction') and e.is_junction()):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if (depth == 0 and e.name in SKIP_TOP) or e.name.startswith('.') or depth >= MOST_DEPTH:
                        continue
                    stack.append((Path(e.path), depth + 1))
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    if st.st_mtime >= since:
                        out.append((Path(e.path).relative_to(root).as_posix(), st.st_size))
            except (OSError, ValueError):
                continue
    return out


def has(kind, have):
    names = [(p, p.rsplit('/', 1)[-1], s) for p, s in have]
    plain = [(p, n, s) for p, n, s in names if '剪映' not in p and s > 0]   # 草稿包里自带的说明、字幕不算交付
    videos = [(p, n) for p, n, s in plain if n.lower().endswith(VIDEO) and '试看' not in n]
    if kind == 'clip':
        return bool(videos)
    if kind == 'artwork':
        return any(n.lower().endswith(IMAGE) for _, n, _ in plain)
    if kind == 'captions':
        return bool(videos) or any(n.lower().endswith(('.srt', '.vtt', '.ass')) for _, n, _ in plain)
    if kind == 'writing':
        return any(n.lower().endswith(TEXT) for _, n, _ in plain)
    if kind == 'film':
        return any(not SMALL.search(n) and '无字幕' not in n for _, n in videos)
    if kind == 'small':
        return any(SMALL.search(n) for _, n in videos)
    if kind == 'nosub':
        return any('无字幕' in n for _, n in videos)
    if kind == 'draft':
        return any(n in DRAFT_FILES or ('剪映' in n and n.lower().endswith('.zip')) for _, n, _ in names)
    if kind == 'srt':
        return any(n.lower().endswith('.srt') for _, n, _ in plain)
    if kind in ('wav', 'mp3'):
        return any(n.lower().endswith('.' + kind) for _, n, _ in plain)
    if kind == 'notes':
        return any(n.lower().endswith(TEXT) and '说明' in n for _, n, _ in plain)
    if kind == 'list':
        return any(n.lower().endswith(TABLE) and ('清单' in n or '剪辑点' in n) for _, n, _ in plain)
    if kind == 'compare':
        return any('对比' in n for _, n, _ in plain)
    if kind == 'feedback':
        return any('反馈记录' in n for _, n, _ in plain)
    if kind == 'prompts':
        return any('提示词' in n for _, n, _ in plain)
    return True


def waived(item, task):
    """用户这件活里说了「不要 X」「不用 X」的，不算少交。"""
    words = WAIVE.get(item.get('kind'), ())
    return bool(words) and bool(re.search(r'(?:不要|不用|不需要|不交|别出|免)[^，。；\n]{0,8}(?:' + '|'.join(map(re.escape, words)) + ')', task or ''))


def told(item, reply):
    """回话里已经写明这一样没交、为什么（同一句里有这一样的名字、否定词和原因）。"""
    names = [item['label'].split('（')[0]] + list(WAIVE.get(item.get('kind'), ()))
    for sentence in re.split(r'[。；;\n]', reply or ''):
        if any(n in sentence for n in names) and NO.search(sentence) and WHY.search(sentence):
            return True
    return False


def skipped(item, values):
    return any(isinstance(values.get(k), str) and want in values[k] for k, want in (item.get('unless') or {}).items())


def handover(given):
    spec, values = preset_of(given['work'], given.get('job'))
    if not spec or not isinstance(spec.get('deliver'), list):
        return []
    have = fresh_files(given['work'], float(given['started']) - 1)
    if spec.get('deliver_when_film') and not has('film', have):   # 分阶段交的预设：出了成片才核
        return []
    lacking, said = [], []
    for item in spec['deliver']:
        if not isinstance(item, dict) or skipped(item, values) or waived(item, given.get('task')) or has(item.get('kind'), have):
            continue
        (said if told(item, given.get('reply')) else lacking).append(item)
    out = []
    if lacking:
        what = '；'.join(f'{x["label"]}（{x["how"]}）' if x.get('how') else x['label'] for x in lacking)
        out.append(dict(said=f'预设「{spec.get("name", "")}」答应交的东西里，这一轮没看到：{what}。补上；补不了的，在回话里写明缺哪样、为什么，不要悄悄少交。', fixable=True, sure=True))
    if said:
        out.append(dict(said=f'预设「{spec.get("name", "")}」答应交的这几样这一轮没交，成员在回话里说明了：' + '、'.join(x['label'] for x in said) + '。', fixable=False, kind='disclosed'))
    if given.get('strict') is True:
        return [x['said'] for x in out if x['fixable']] + [x for x in out if not x['fixable']]
    return out


if __name__ == '__main__':
    try:
        answer = handover(json.loads(sys.stdin.buffer.read().decode('utf-8')))
    except (OSError, ValueError, KeyError, TypeError):
        answer = [dict(said='预设清单核对没查完（程序出错）', fixable=False, kind='incomplete', step='预设清单核对')]
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode('utf-8'))
