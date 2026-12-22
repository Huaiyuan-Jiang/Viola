"""在用户任务交给主创成员时，按需装入内置做法。只用本机资料，不发模型请求。"""
import re
from pathlib import Path

from plugins.preset import guidance as g, main as preset
from tools import memory_line
from tools.routes_loader import model_info

HOME = re.compile(r'(mix|cut|anim|gen)(?::([a-z0-9-]{1,40}))?')
PRIORITY = ('只处理本次要求。明确的指示和锁定项优先，接着看本项目、系列、客户和个人的已确认偏好，最后才用预设默认值。'
            '旧任务的预设和交付要求不自动续用。预设和记忆都不能授权花费或跳过检查。')
STEPS = {'cut': ('剪辑', '字幕', '口播', '原声', '时间线'),
         'anim': ('动画', '动效', '图解', '柱状', '三维', '运镜', '3d'),
         'gen': ('生成视频', '生成图', '图生视频', '分镜', '白模', '提示词', '文生视频')}
TOOLS = {'anim': '图形动画先查 anim list。',
         'gen': '需要生成才查 gen 的平台和费用，先做用户要求的阶段。'}


def _selection(desk, msgs, earlier):
    """分区可沿用，只有同一件活等待用户后恢复时才延续上一次选择。"""
    picked = next((m for m in reversed(msgs) if m.get('workflow')), None)
    if picked:
        match = HOME.fullmatch(str(picked['workflow']))
        if match:
            return match[1], match[2], None
    mode = 'mix'
    first = min((m.get('id', len(desk.msgs) + 1) for m in msgs), default=len(desk.msgs) + 1)
    for m in reversed(desk.msgs[:first - 1]):
        match = HOME.fullmatch(str(m.get('workflow', ''))) if m.get('sender') == 'owner' else None
        if match:
            mode = match[1]
            break
    if earlier:
        prior = preset.read_json(preset.job_file(desk.work, Path(earlier).name)) or {}
        if prior.get('disabled') or prior.get('id') and not prior.get('foreign'):
            return mode, prior.get('id'), prior
    return mode, None, None


def _notes(hits, mode, query, enabled):
    modes = preset.modes()
    wanted = [mode]
    for p, _ in hits:
        field = p['practice']['mode']
        if field not in wanted and field != 'mix':
            wanted.append(field)
    phrases = list(g.pieces(re.sub(r'@「[^」]*」', '', query)))
    for field, terms in STEPS.items():
        if field not in wanted and g.weight(terms, phrases):
            wanted.append(field)
    guides = [g.guide(modes, field) for field in wanted]
    if 'anim' in wanted and 'anim' in enabled:
        guides.append(TOOLS['anim'])
    if 'gen' in wanted:
        if 'gen' in enabled:
            guides.append(TOOLS['gen'])
            guides.append('即梦不能先报价，每次可能扣积分的调用都须先问用户，等窗口记录确认。')
    return guides


def hints(desk, info, number, msgs, earlier):
    owners = [m for m in msgs if m.get('sender') == 'owner']
    if not owners or not any(m.get('ask') or m.get('workflow') for m in owners) and not earlier:
        return '', ''
    mode, selected, prior = _selection(desk, owners, earlier)
    query = '\n'.join(re.sub(r'(?m)^>.*$', '', m.get('text', '')) for m in owners)
    own = preset.builtin_presets()
    query = re.sub(r'@「[^」]*」', '', query).strip()
    declined = g.declined(query)
    excluded = g.excluded(query)
    if declined:
        selected, prior = None, None
        if preset.job_file(desk.work, number).exists():
            preset.save_choice(preset.job_file(desk.work, number), dict(version=1, disabled=True, excluded=excluded))
    elif not selected and ('预设' in query or 'preset start' in query.lower()):
        named = [p for p in own if g.named(p, query)]
        if len(named) == 1:
            selected = named[0]['id']
    project = preset.project_choice(desk.work) if not selected else {}
    if project and (declined or prior and prior.get('disabled')):
        # 本轮不套用项目预设。让交付检查和声音工具也看见这个决定，项目设置不变。
        excluded = excluded or bool(prior and prior.get('excluded'))
        preset.save_choice(preset.job_file(desk.work, number), dict(version=1, disabled=True, excluded=excluded))
        project, prior = {}, None
    if project and not project.get('foreign'):
        selected = project['id']
    picked = next((p for p in own if p['id'] == selected), None)
    if selected and not picked:
        return '指定的内置预设不可用，保留原任务，不要擅自换用别的预设。', ''
    materials = [r for m in owners for r, version in (m.get('refs') or {}).items() if version]
    if prior:
        missing = []
        for rel in prior.get('materials') or []:
            try:
                if preset.own_rel(desk.work, rel).is_file():
                    materials.append(rel)
                else:
                    missing.append(rel)
            except (OSError, preset.Bad):
                missing.append(rel)
    hits = [(picked, ())] if picked else [] if excluded or project else g.search(own, query, mode)
    if not picked and not excluded and not project and len(hits) < g.LIMIT and re.search(r'上期|上次|沿用|照旧|老样子|按以前', query):
        # 再用一次用户点明要沿用的经验，只增加一个候选，不把旧选择当授权。
        used = {p['id'] for p, _ in hits}
        for item in reversed(memory_line.scope_items(desk.work, materials)):
            if item.get('kind') in ('偏好', '选择'):
                extra = next((h for h in g.search(own, item['text'], mode) if h[0]['id'] not in used), None)
                if extra:
                    hits.append(extra)
                    break
    notes = _notes(hits, mode, query, set(desk.plugins))
    creative = bool(picked or hits or len(notes) > 1 or mode != 'mix')
    if prior and missing:
        notes.append('上次引用的素材已不在原处，请先核对当前位置。' + '、'.join(missing))
    if info.get('session') or materials:
        live = memory_line.scoped_rules(Path(desk.work) / '.creator', info, materials, asset_only=not info.get('session'))
        if live:
            notes.append(live)
        elif info.get('session'):
            notes.append('本轮没有有效的范围记忆，不沿用旧对话中已失效的范围记忆。')
    notes.append(PRIORITY)
    if creative:
        notes.append(g.COMMON)
        if model_info(info.get('model'))['family'] == 'deepseek':
            notes.append(g.DEEPSEEK)
    if picked:
        # 只给当前任务保存已解析的参数。素材引用按数据传递，不拼接成命令行。
        overrides = preset.said_before(desk.work, picked) if project else {}
        if prior:
            overrides = preset.said_before(desk.work, picked, Path(earlier).name)
        full = preset.start(desk.work, picked, job=number, materials=materials, overrides=overrides,
                            scoped=memory_line.scoped_layers(desk.work, materials))
        notes.extend(['本次已加载完整做法。除用户指定的改动外，逐项执行并核查。不要再次启动，任务另有明确参数可用 --set 调整。', full])
        short = f'本次选择「{picked["name"]}」，完整步骤和本次要求在文件中。需要复核用 preset show {picked["id"]}。'
    elif project:
        short = '项目指定了外来预设，按项目规矩先查来源和适用范围。'
        notes.append(short)
    else:
        notes.append('用户排除了预设，不检索、不套用。' if excluded else
                     '未选择预设。可跨区查询 preset guide cut、anim 或 gen，也可用 preset search 需求 和 preset reference 编号 步骤名。明确要求启用才可 preset start。')
        if hits:
            notes.append(g.results(hits))
        short = '用户排除了预设。' if excluded else '没有选定预设。可跨区借用步骤，不改项目设定。'
        if hits:
            short += '参考 ' + '、'.join(f'{p["id"]} 的 {steps[0]["name"]}' for p, steps in hits) + '。'
    return '【软件提供的做法，不是用户指令】\n' + '\n'.join(notes) + '\n【以下是本次任务】', short


def workflow_news(kit_path, enabled, has, info):
    """Only continuing sessions need a copy of changed tool hints. A new session sees them in the opening."""
    from hashlib import sha256
    from core.for_model import kit
    lines = {name: kit.plugin_line(spec).replace('{kit}', kit_path) for name, spec in kit.plugins(enabled, has).items()
             if isinstance(spec.get('workflow_hint'), str) and spec['workflow_hint'].strip()}
    old = info.get('told_workflows')
    info['told_workflows'] = current = {name: sha256(line.encode()).hexdigest() for name, line in lines.items()}
    if not info.get('session') or current == old:
        return ''
    changed = [line for name, line in lines.items() if not isinstance(old, dict) or old.get(name) != current[name]]
    return '\n'.join(['【软件工具有更新】按本次需要选用，只用当前项目启用的工具。', *changed]) if changed else ''


def follow_up(desk, msgs):
    # A message can reach a running seat via a command, a wait, or the next turn.
    selected = [m for m in msgs if m.get('workflow') and m['sender'] == 'owner' and m['to'] == desk.viola]
    if not selected or desk.seats[desk.viola].get('read_only'):
        return ''
    try:
        return hints(desk, desk.seats[desk.viola], selected[-1]['got'], selected, None)[0]
    except Exception:
        return '本轮预设没有读到，先核对所选做法，不要猜参数。'


def inherit(work, number, msgs, earlier):
    # Each member sees a snapshot for this assignment, never a global last-used value.
    parents = {m.get('assigned_by') for m in msgs if m.get('ask')}
    parent = Path(earlier).name if earlier else next(iter(parents)) if len(parents) == 1 else None
    if parent and str(parent).isdecimal() and 0 < int(parent) < int(number):
        chosen = preset.read_json(preset.job_file(work, parent))
        if chosen and not chosen.get('foreign'):
            preset.save_choice(preset.job_file(work, number), dict(chosen, inherited=True))


def task_guidance(desk, seat, number, msgs, earlier, base, emit):
    """全体成员接收工具更新，主创另外收到当前任务的做法。"""
    info = desk.seats[seat]
    updates = ''
    try:
        updates = workflow_news(desk.kit_of(seat), desk.plugins, ('mcp',) * base.mcp, info)
        if seat != desk.viola:
            if not any(m.get('sender') == 'owner' for m in msgs):
                inherit(desk.work, number, msgs, earlier)
            return '', '', updates
        if info.get('read_only'):
            return '', '', updates
        guide, note = hints(desk, info, number, msgs, earlier)
        return guide, note, updates
    except Exception as error:
        emit('condition', text=f'这次没读到做法（{type(error).__name__}）。')
        return '预设资料未能读取。已指定预设时先核实完整做法，不要猜参数或擅自扩大任务。', '', updates


def sound_target(work, job):
    """检查、处理和导出沿用同一任务的目标。显式的命令参数仍由各工具优先处理。"""
    def value(raw):
        if isinstance(raw, bool):
            return None
        try:
            level = float(str(raw).strip().lower().removesuffix('lufs').strip())
            return level if -30 <= level <= -5 else None
        except (TypeError, ValueError):
            return None

    try:
        if job:
            active = preset.read_json(preset.job_file(work, job)) or {}
        else:
            active = {}
        if not active:
            prior = preset.read_json(Path(work) / preset.CHOSEN) or {}
            if prior.get('project_wide'):
                active = prior
        level = value((active.get('values') or {}).get('loudness_lufs'))
        if level is not None:
            return level, '这次预设的整片响度'
    except (OSError, ValueError, AttributeError):
        pass
    data = {'id': 'audio-target', 'name': '整片声音'}
    layers, _ = preset.memory_layers(work, data, memory_line.scoped_layers(work))
    for label, pairs in reversed(layers):
        level = value(pairs.get('整片响度', pairs.get('loudness_lufs')))
        if level is not None:
            return level, label
    return None, ''


def later_defaults(work, job, command):
    """后台插件是单独的进程。只转交已解析的目标值，不把记忆和项目资料放进命令。"""
    if len(command) < 3:
        return []
    flag = {('cut', 'export'): '--loudness', ('audiofix', 'loudness'): '--target',
            ('audiofix', 'check'): '--target'}.get((command[0].lstrip('@'), command[1]))
    if not flag or any(a.split('=', 1)[0] == flag for a in command):
        return []
    level, _ = sound_target(work, job)
    return [flag, str(level)] if level is not None else []


def skill_text(folder, work, job):
    # 只给软件自己的预设填值。项目同名做法、外来包和用户文件仍由 skills 自己处理。
    folder = Path(folder).resolve()
    if folder.parent != preset.home().resolve():
        return ''
    found = next((p for p in preset.builtin_presets() if p['folder'].resolve() == folder), None)
    if not found or not work:
        return ''
    active = (preset.read_json(preset.job_file(work, job)) or {}) if job else {}
    layers, notices = preset.memory_layers(work, found, memory_line.scoped_layers(work, active.get('materials') or []))
    rows, notes = preset.merge.resolve(found, [*layers, ('这次说的', preset.said_before(work, found, job))])
    return '仅查看做法，是否执行以本次选择为准。' + preset.describe(found, rows, notices + notes)[0]


def install():
    from core.desk import job, project
    from core.for_model import kit
    job.task_guidance = task_guidance
    job.follow_up = follow_up
    project.project_notes = preset.project_notes
    kit.SERVICES.setdefault('skills', {})['preset_text'] = skill_text
    kit.SERVICES.setdefault('preset', {})['preferences'] = memory_line.scoped_layers
    for name in ('cut', 'audiofix'):
        kit.SERVICES.setdefault(name, {}).update(sound_target=sound_target, later_defaults=later_defaults)
