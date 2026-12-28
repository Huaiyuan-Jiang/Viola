"""复用单条编辑的计划和字表校验，草稿不向历史、现场或磁盘逐行提交。"""
import hashlib
import json
import re
from copy import deepcopy

from . import atomic_rows, ops as o, quiet_film, seam_cover, unmasked

ACTIONS = ('add', 'text', 'set', 'move', 'trim', 'rm', 'swap', 'split', 'motion', 'track')   # motion：anim put 带实拍放好后几层一起推近；track 只在混合编辑里加轨用（track add video …）
EXAMPLE = '例如 [["add","素材/图.png","--dur","3"],["set","@1","x=0.1"]]。'


def parse(raw, original=None):
    """清单是一个数组；别的插件交来的可以写成 {"timeline": 算这张清单时那份时间线文件的 SHA-256, "rows": [...]}，和现在的对不上就整批不存。"""
    handed = False
    try:
        rows = json.loads(raw.decode('utf-8-sig'))
    except json.JSONDecodeError as error:
        raise o.Bad(f'编辑清单第 {error.lineno} 行第 {error.colno} 列读不懂。' + EXAMPLE) from None
    except (UnicodeError, RecursionError, ValueError):
        raise o.Bad('请用 UTF-8 的 JSON 数组，每项写动作和参数。' + EXAMPLE) from None
    if isinstance(rows, dict) and set(rows) == {'timeline', 'rows'}:
        if original is not None and rows['timeline'] != hashlib.sha256(original).hexdigest():
            raise o.Bad('算这张清单以后，这一集被改过，整批没有保存。照现在的时间线再做一次。')
        rows, handed = rows['rows'], True
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise o.Bad('一次写 1 到 500 项编辑。' + EXAMPLE)
    return rows, handed


class Draft:
    def __init__(self, work, name, doc, check=None):
        self.work, self.name, self.check = work, name, check   # check(第几行, 做完这一行的时间线)：不该做的抛 Bad（outside.py 查口播）
        self.doc = deepcopy(doc)
        self.got = dict(sided=set())
        self.refs, self.new, self.lanes = {}, {}, []
        self.staged = 0
        self.whats = []
        self.added = {}   # 第几行加的轨：轨号
        self.failed = set()
        self.dependent = 0
        self.look, self.covers = seam_cover.Look(), []   # 整批合用一份认脸的时间；加转场时上层没跟着淡的那几段（ops.follow_seams 记）

    def source(self, rel):
        if rel not in self.refs:
            self.refs[rel] = self.index, atomic_rows.identity(self.work, rel)

    def stage(self, name, plan):
        if name != self.name:
            raise o.Bad('一张表只能修改一集。')
        change = plan(self.doc)
        for tid in change.get('tracks') or ():
            track = next((t for t in self.doc['tracks'] if t['id'] == tid), None)
            if track is not None:
                o.open_track(track)
            if tid not in self.lanes:
                self.lanes.append(tid)
        if change.get('unchanged'):
            raise o.Bad('这项是预览，不会保存。请单独预览后再提交清单。')
        # swap 的实际 apply 还可把临时素材复制进项目。混合编辑只接受已在项目内的素材。
        self.doc = change.get('simulate', change['apply'])(self.doc) or self.doc
        if change.get('new'):
            self.new[self.index] = change['new']
        elif self.op == 'track':
            self.added[self.index] = change['track']
        self.staged += 1
        self.whats.append(change.get('what') or '')

    def run(self, me, index, row):
        self.index = index
        if not isinstance(row, list) or len(row) < 2 or not all(
                isinstance(x, str) and '\0' not in x and not re.search(r'[\ud800-\udfff]', x) for x in row):
            raise o.Bad('每项都要用字符串数组，数字也加引号。' + EXAMPLE)
        op, *args = row
        if op not in ACTIONS:
            raise o.Bad('动作只支持 ' + '、'.join(ACTIONS) + '。' + EXAMPLE)
        if op == 'track' and (args[:1] != ['add'] or args[1:2] not in (['video'], ['audio'], ['text'])):
            raise o.Bad('清单里轨道只支持加一条：["track","add","video","--name","叠加层"]；锁轨、改名、显隐单独用 cut track。')
        self.op = op
        for i, x in enumerate(args):   # --track @1、--above @1：第 1 行加的那条轨（--above 也可以是那一行放的片段）
            flag, sep, ref = x.partition('=')
            if flag not in ('--track', '--above'):
                continue
            at = i if sep else i + 1
            ref = ref if sep else args[at] if at < len(args) else ''
            if not re.fullmatch('@[0-9]{1,3}', ref) or any(ref in (t.get('id'), t.get('name')) for t in self.doc['tracks']):
                continue
            source = int(ref[1:])
            if source in self.failed:
                self.failed.add(index)
                self.dependent += 1
                return
            target = self.added.get(source) or (self.new.get(source) if flag == '--above' else None)
            if not target:
                raise o.Bad(f'{ref} 不是前面某一行加的轨，请写加轨那一行的行号或已有轨号。')
            args[at] = f'{flag}={target}' if sep else target
        if any(x.partition('=')[0] in ('--rows', '--preview', '--force') for x in args):
            raise o.Bad('一项只写一次实际修改，不要嵌套清单、预览或强制操作。')
        if op not in ('add', 'text', 'track') and re.fullmatch(r'@[0-9]+', args[0]):
            source = int(args[0][1:]) if len(args[0]) <= 4 else None
            if source in self.failed:
                # 引用失败项的操作也不能提供新片段。沿整条引用链只报最初的原因。
                self.failed.add(index)
                self.dependent += 1
                return
            target = self.new.get(source)
            if not target:
                raise o.Bad(f'{args[0]} 没有对应的新片段，请写前面新增片段的行号或已有编号。')
            args[0] = target
        if op == 'motion' and '--clips' in args[:-1]:   # 一起推近只推清单里新放的几段：--clips @1,@2 换成它们的编号
            at = args.index('--clips') + 1
            ids = []
            for ref in args[at].replace('，', ',').split(','):
                ref = ref.strip()
                if re.fullmatch(r'@[0-9]{1,3}', ref):
                    source = int(ref[1:])
                    if source in self.failed:
                        self.failed.add(index)
                        self.dependent += 1
                        return
                    if not self.new.get(source):
                        raise o.Bad(f'{ref} 没有对应的新片段，请写前面新增片段的行号或已有编号。')
                    ref = self.new[source]
                ids.append(ref)
            args[at] = ','.join(ids)
        o.COMMANDS[op](self.work, me, [self.name, *args], batch=self)
        if self.check:
            self.check(index, self.doc)


def commit(work, me, a, ctx, name, doc, original, timeline):
    rel, raw = atomic_rows.snapshot(work, a.rows, mixed=True)
    atomic_rows.verify(a, ctx, rel, raw, timeline, original)
    actions, handed = parse(raw, original)
    draft = Draft(work, name, doc, ctx.get('step_check'))
    problems = []
    stopping = ctx.get('stopping')

    def check_stop():
        if stopping and stopping():
            raise o.Bad('已叫停，整批没有保存。')

    for index, row in enumerate(actions, 1):
        check_stop()
        try:
            draft.run(me, index, row)
        except o.Bad as error:
            detail = str(error).replace('在原命令末尾加 --confirm-voice', '在本项参数末尾加 "--confirm-voice"')
        except (OSError, ValueError, OverflowError, TypeError, IndexError, KeyError, RecursionError):
            detail = '未核，请检查素材和参数。' + EXAMPLE
        else:
            continue
        draft.failed.add(index)
        if len(problems) < 5:
            detail = ' '.join(detail.split())
            if len(detail) > 160:
                detail = detail[:100] + '…' + detail[-59:]
            problems.append(f'第 {index} 项。{detail}')
    if problems:
        errors = len(draft.failed) - draft.dependent
        summary = f'{rel} 共 {len(actions)} 项，{errors} 项出错，整批没有保存。'
        if draft.dependent:
            summary += f'另有 {draft.dependent} 项引用了失败的操作，暂时无法核对。'
        if errors > len(problems):
            summary += f'还有 {errors - len(problems)} 处错误未列出。'
        raise o.Bad(summary + '请改好清单再运行原命令，保留版本核对参数。\n' + '\n'.join(problems))
    if draft.staged != len(actions):
        raise o.Bad('有操作未核，整批没有保存。请把各项拆开核对。')

    def apply(_):
        check_stop()
        atomic_rows.check_sources(work, rel, raw, draft.refs, mixed=True)
        o.episode(work, name)
        return draft.doc

    def say(saved):
        notes = [f'已将 {len(actions)} 项修改一起保存为第 {saved["revision"]} 版。']
        if handed and draft.new:   # 交单子的插件拿它认自己放的是哪一段，不去猜
            notes.append('新片段：' + '、'.join(f'@{i} 是 {cid}' for i, cid in sorted(draft.new.items())) + '。')
        if 'rows_producer' not in ctx and a.producer_exit is None:
            notes.append('制表脚本退出码未核。若由脚本生成，请带上 --producer-exit 和本次退出码。')
        if draft.covers:
            notes.append(o.cover_words(name, draft.doc, draft.covers))
        return '\n'.join(notes) + quiet_film.told(name, quiet_film.together(draft.doc, set(draft.new.values())))

    def plan(current):
        atomic_rows.check_log(work, name)
        if current != doc:
            raise o.Bad(f'核对期间时间线变了，整批没有保存。请用 cut show "{name}" 查版本后重试。')
        few = ctx.get('outside') and len(actions) <= 3 and '；'.join(x for x in draft.whats if x)   # 别的 AI 直接改的一两步：改动记录里写清改了什么
        return dict(what=few or f'一起修改了 {len(actions)} 项', tracks=draft.lanes,
                    expected=hashlib.sha256(original).hexdigest(), rows=len(actions), apply=apply, say=say)
    return unmasked.batch(work, doc, draft.doc, o.step(work, me, name, 'add', plan, a.why, a.force))
