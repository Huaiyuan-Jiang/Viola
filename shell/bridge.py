"""Private JSONL RPC entry point for core v2. No core Python imports (本软件自己的核心模块；numpy 这类第三方库不算，见 main 里为什么先载)."""
import json
import math
import queue
import sys
import threading
import time
from process_support import ROOT, FLAGS, load, save, rows, contain_process
import os
from interface_bridge import Bridge, CoreSlow, real_allowed, CORE_FAILED, RAW, people  # noqa: CORE_FAILED、RAW 留给测试和探针照旧从这里拿



# 引导认程序时在 PATH 以外找到的 AI 程序（找程序记录.json 的 dirs，比如 Codex 桌面版带的命令行）：主进程当场加进自己的 PATH，
# 可这个进程早起好了，PATH 还是起它时的那份，核心查成员、开工时 which 找不到，要重开软件才行。查成员、开工之前照同一份记录补上（onboard_programs.path_dirs）
FOUND_FIRST = ('bases', 'setup', 'seat', 'ask', 'tell', 'answer', 'resume', 'open', 'select', 'caps', 'defaults', 'warm')


def put_back(root):
    """上次重装 AI 程序换到一半就退出的，旧的那份还在备份里、正式位置空着：先挪回原处，不用等用户去开「选 AI」那一页。没有备份就只看一眼。"""
    try:
        if any((root / '.staging').glob('*-old-*')):
            from shell.onboard_install import bring_back
            bring_back(root)
    except Exception:   # noqa: BLE001  挪不动的留着，下次再试
        pass


def found_on_path():
    try:
        if str(ROOT) not in sys.path:
            sys.path.append(str(ROOT))
        from shell.onboard_programs import path_dirs, programs_dir
        put_back(programs_dir())
        have = {os.path.normcase(os.path.abspath(d)) for d in os.environ.get('PATH', '').split(os.pathsep) if d}
        add = [d for d in path_dirs() if os.path.normcase(os.path.abspath(d)) not in have]
    except Exception:   # noqa: BLE001  补不上只是要重开软件才找得到
        return []
    if add:
        os.environ['PATH'] = os.pathsep.join([os.environ.get('PATH', ''), *add])
    return add

def told(error):
    """给页面的出错：桥接、核心写给人看的整句原样给；程序报错（英文原文、带中文路径的 [Errno 13]、中文 Windows 的 [WinError 32]、
    只剩一个键的 KeyError）换成 CORE_FAILED 那句普通话，原文接在记号 RAW 后面，页面不显示，只随反馈带走。怎么分只在 interface_bridge.people 一处。"""
    return people(error)


# 请求分四条道：一个慢的请求不能把别的卡住到用户看得出来。
# - 停（cancel）单独一条：按了停，一秒左右就交到核心手里，不排在交话后面。
# - 慢的（发话、建项目、选项目、读模型清单、改成员）一条，彼此照顺序来：同一时间只有一件在改项目。
# - 查旧成片、旧剪辑工程（cutEarlier）一条：要把后期的成片整份读一遍，素材大的项目几十秒。核对完是不是开着的项目就让出锁，也不算正在做的请求（Bridge.aside），停、存时间线、发话、换项目、关窗口都不等它。
# - 其余（读状态、读对话、读文件……）一条。
# 主线程只管把请求分到道上、空下来时 poll，自己不做请求（关窗口的 stop、shutdown 除外）：主线程一做慢的请求，后面来的停就分不出去。
# 四条道共用 Bridge 的一把锁（Bridge.held）；等核心子进程时让出（Bridge.unlocked），所以一条道在等核心时别的道照常走。
STOP_LANE = {'cancel'}
LOOK_LANE = {'cutEarlier'}
# 新项目默认一组、问核心有哪些命令（caps、defaults、defaultsSet、defaultsReset）和 bases 一样要起核心进程、慢电脑上几十秒：放慢的道，不堵首页读最近项目那条读的道
SLOW_LANE = {'ask', 'tell', 'answer', 'resume', 'setup', 'modePlugins', 'seat', 'bases', 'select', 'open', 'presetApply', 'caps', 'defaults', 'defaultsSet', 'defaultsReset', 'rename'}


SWITCHED = '项目已切换，消息未发送。'
WAIVE_SWITCHED = '项目已切换，未放行。'
# 新建项目的命名、成员变更：页面带着开始操作时的项目，桥接已经换到别的项目就不做（快速连开两个项目时，后一个不能被前一个的命名或改成员改到）
CHANGE_SWITCHED = '项目已经换了，这次没有改动。'


def cut_levels(bridge, folder, edit):
    """读声音或检测黑边时不占用收发消息的线程。每个窗口只留一次分析，窗口确认后自己提交。"""
    from plugins.cut.ops import even_preview, mix_preview
    if not bridge.same_folder(folder):
        return dict(message=CHANGE_SWITCHED)
    style = edit['style']
    current = getattr(bridge, 'cut_levels', None)
    if 'ticket' in edit:
        if not current or current['ticket'] != edit['ticket'] or current['folder'] != folder or current['style'] != style:
            return dict(message='这次分析已经结束，请重新选择口播。')
        if edit.get('cancel'):
            current['stop'].set()
            bridge.cut_levels = None
            return dict(cancelled=True)
        current['seen'] = time.monotonic()
        if not current['done'].is_set():
            return dict(ticket=current['ticket'])
        bridge.cut_levels = None
        return current['result']
    if current:
        current['stop'].set()
    ticket = getattr(bridge, 'cut_serial', 0) + 1
    bridge.cut_serial = ticket
    job = dict(ticket=ticket, folder=folder, style=style, stop=threading.Event(), done=threading.Event(), seen=time.monotonic())
    bridge.cut_levels = job

    def cancelled():
        return job['stop'].is_set() or time.monotonic() - job['seen'] > 30

    def read_levels():
        job['result'] = dict(message='这次没能量出音量，请核对素材。')
        try:
            if style == 'autoCrop':
                from plugins.cut.ops import crop_preview
                job['result'] = crop_preview(folder, edit, lambda: not cancelled() and folder == str(bridge.folder))
            elif style == 'replaceRows':
                from plugins.cut.atomic_rows import window
                job['result'] = window(folder, edit, lambda: cancelled() or not bridge.same_folder(folder))
            elif style == 'cutStill':
                from plugins.cut.still import window
                job['result'] = window(folder, edit, lambda: cancelled() or not bridge.same_folder(folder))
            elif style == 'seamCheck':
                from plugins.cut.seams import preview
                job['result'] = preview(folder, edit, cancelled)
            elif style == 'mixWindows':
                from plugins.cut.ops import mix_window_preview
                job['result'] = mix_window_preview(folder, edit, cancelled)
            elif style == 'trackMix':
                job['result'] = mix_preview(folder, edit['doc'], edit.get('voice') or [], cancelled)
            else:
                job['result'] = even_preview(folder, edit['doc'], cancelled)
        finally:
            job['done'].set()
    threading.Thread(target=read_levels, daemon=True).start()
    return dict(ticket=ticket)


def call(bridge, request):
    method = request['method']
    # 发话带着页面那时显示的项目：桥接已经换到别的项目（点了别的项目、页面还没换过去时按的发送），不交
    if method in ('ask', 'tell', 'answer') and request.get('folder') is not None and not bridge.same_folder(request['folder']):
        return dict(submitted=False, status='blocked', why=SWITCHED)
    # 放行也一样：页面按的时候显示的是哪个项目，就只放行那个项目的
    if method == 'waive' and not bridge.same_folder(request.get('folder')):
        return dict(status='blocked', why=WAIVE_SWITCHED)
    if method in ('setup', 'modePlugins', 'seat') and request.get('folder') is not None and not bridge.same_folder(request['folder']):
        raise ValueError(CHANGE_SWITCHED)
    if method in FOUND_FIRST:
        found_on_path()
    if method == 'select': result = bridge.select(request['folder'], request.get('rawEvents', True), request.get('name') if isinstance(request.get('name'), str) else None)
    # 选中并取第一份快照是一件事（同在慢的道上、做完才轮到下一次选），打开 A 不会拿回 B 的快照
    elif method == 'open': result = bridge.open_project(request['folder'], request.get('rawEvents', True), request.get('legacy') is not False, request.get('known'))
    elif method == 'ask': result = bridge.ask(request['text'], to=request.get('to','viola'), **{k: request[k] for k in ('shown', 'workflow') if request.get(k)})   # 按钮替用户发的长请求：对话里显示的短话
    elif method == 'tell': result = bridge.tell(request['text'], request.get('to','viola'))
    elif method == 'answer': result = bridge.ask(request['text'], request['question'], to=request.get('to') if isinstance(request.get('to'), str) else None,
                                                **({'listen_pick': request['listenPick']} if 'listenPick' in request else {}))
    elif method == 'cancel': result = bridge.cancel(request.get('seat',''))
    elif method == 'resume': result = bridge.resume()
    elif method == 'waive': result = bridge.waive(request.get('name'), request.get('reason') or '', **({'scope': request['scope']} if 'scope' in request else {}))
    elif method == 'state': result = bridge.state(request.get('folder'))
    elif method == 'recentStates': result = bridge.recent_states(request['folders'])
    elif method == 'rename': result = bridge.rename(request.get('folder'), request.get('name'))
    elif method == 'planPeek': result = bridge.plan_peek(request['folders'])
    elif method == 'timeline': result = bridge.timeline(request.get('after'))
    elif method == 'list': result = bridge.list(request.get('path',''), request.get('offset',0), request.get('limit',1000))
    elif method == 'exists': result = bridge.exists(request.get('path',''))
    elif method == 'setup': result = bridge.setup(request.get('name') if isinstance(request.get('name'), str) else None)
    elif method == 'modePlugins': result = bridge.mode_plugins(request.get('add'))
    elif method == 'bases': result = bridge.bases(request.get('fresh') is True, request.get('folder'))
    elif method == 'caps': result = asked_caps(bridge)
    elif method == 'defaults': result = bridge.defaults()
    elif method == 'defaultsSet': result = bridge.defaults_set(request.get('data'))
    elif method == 'defaultsReset': result = bridge.defaults_reset()
    elif method == 'seat': result = bridge.seat(request.get('op'), request.get('seat'), request.get('base'), request.get('model'), request.get('title'), request.get('stop') is True, request.get('trade'), request.get('about'), request.get('read_only'), request.get('effort'), request.get('stop_job'))
    # 岗位预设、检查工坊、用户偏好、目标卡、素材来历、最近项目摘要
    elif method == 'presets': result = bridge.presets()
    elif method == 'presetApply': result = bridge.preset_apply(request.get('folder'), request.get('role_id'), request.get('base'), request.get('model'))
    # 模板名、偏好编号不叫 id：id 是信封里的请求编号，回话靠它对上
    elif method == 'checksWorkshop': result = bridge.checks_workshop(request.get('op'), request.get('folder'), request.get('templateId'), request.get('enabled'), request.get('title'), request.get('rule'), request.get('version'))
    elif method == 'timers': result = bridge.timers(request.get('op'), request.get('folder'), request.get('timerId'), request.get('version'))
    elif method == 'userProfile': result = bridge.user_profile(request.get('op'), request.get('itemId'), request.get('memory'))
    elif method == 'transcribeMode': result = bridge.transcribe_mode(request.get('mode'))
    elif method == 'goalCard': result = bridge.goal_card(request.get('folder'))
    elif method == 'assetLineage': result = bridge.asset_lineage(request.get('folder'), request.get('rel', ''))
    elif method == 'recentsSummary': result = bridge.recents_summary(request.get('folders'))
    elif method == 'about': result = bridge.about(request.get('path',''))
    elif method == 'refPath': result = bridge.ref_path(request.get('path',''), request.get('index',0))
    elif method == 'unwatch': result = bridge.unwatch(request.get('path',''))
    elif method == 'find': result = bridge.find(request.get('query',''), request.get('limit',40))
    elif method == 'refs': result = bridge.refs(request.get('texts',[]))
    elif method == 'talk': result = bridge.talk(request.get('known'))
    elif method == 'mode': result = dict(real=bridge.real)
    elif method == 'cutWrite':
        folder = request.get('folder')
        if not isinstance(folder, str) or folder != str(bridge.folder) or not bridge.same_folder(folder):
            raise ValueError(CHANGE_SWITCHED)
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from plugins.cut import window_save
        result = window_save.save(folder, request.get('timeline'),
                                  lambda: folder == str(bridge.folder) and bridge.same_folder(folder))
    elif method == 'cutStatus':
        from pathlib import Path
        folder = request.get('folder')
        if not isinstance(folder, str) or folder != str(bridge.folder) or not bridge.same_folder(folder):
            raise ValueError(CHANGE_SWITCHED)
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from plugins.cut.export_status import listing
        result = listing(Path(folder), '.creator/scratch')[0]
        if folder != str(bridge.folder) or not bridge.same_folder(folder):
            raise ValueError(CHANGE_SWITCHED)
    elif method == 'cutReview':
        folder = request.get('folder')
        if not isinstance(folder, str) or bridge.folder is None or folder != str(bridge.folder):
            raise ValueError(CHANGE_SWITCHED)
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from plugins.cut import saved_review
        result = saved_review.reply(folder, request.get('review'), lambda: folder == str(bridge.folder))
    elif method == 'cutHandoff':
        folder = request.get('folder')
        if not isinstance(folder, str) or not bridge.same_folder(folder):
            raise ValueError(CHANGE_SWITCHED)
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from cut_handoff import handoff
        result = handoff(folder, request.get('file'), request.get('hash'), request.get('only'), request.get('swap'))
    elif method == 'cutEarlier':
        folder = request.get('folder')
        if not isinstance(folder, str) or not bridge.same_folder(folder):
            raise ValueError(CHANGE_SWITCHED)
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from plugins.cut import earlier
        with bridge.aside(): result = earlier.asked(folder, request.get('files') or [])
    elif method == 'cutPreset':
        # 按表新建只写请求所属项目。按镜更新和口播分析只读项目，其他预设只计算属性。
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        edit = request['edit']
        if edit.get('style') == 'cardEffects':
            from plugins.cut.card_window import request_cards
            result = request_cards(bridge, request.get('folder'), edit)
        elif edit.get('style') in ('seamCheck', 'mixWindows'):
            folder = request.get('folder')
            if not isinstance(folder, str) or not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
            if os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1':
                return dict(message='这次自查关闭了声音分析。')
            result = cut_levels(bridge, folder, edit)
        elif edit.get('style') in ('trackEven', 'trackMix'):
            if os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1':
                return dict(message='这次自查关闭了声音分析。')
            result = cut_levels(bridge, request.get('folder'), edit)
        elif edit.get('style') == 'autoCrop':
            folder = request.get('folder')
            if (os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1' or not isinstance(folder, str)
                    or folder != str(bridge.folder) or not bridge.same_folder(folder)):
                return dict(failed=True)
            result = cut_levels(bridge, folder, edit)
        elif edit.get('style') in ('wordPreview', 'wordList'):
            folder = request.get('folder')
            if not isinstance(folder, str) or not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
            from plugins.cut.word_preview import reply
            result, bridge.word_pending = reply(folder, edit, getattr(bridge, 'word_pending', None))
        elif edit.get('style') == 'draftPoints':
            folder = request.get('folder')
            if not isinstance(folder, str) or folder != str(bridge.folder) or not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
            from plugins.cut import draft_points
            try:
                from plugins.draftcheck.main import run as draft_run
            except ImportError:
                return dict(message='剪辑点未核。请确认已安装剪映草稿检查。')
            result = draft_points.window(folder, edit, draft_run)
            if folder != str(bridge.folder) or not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
        elif edit.get('style') in ('cutStill', 'replaceRows'):
            if edit.get('style') == 'replaceRows' and os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1':
                return dict(message='当前不能读取素材，未替换。请在能播放素材时重试。')
            folder = request.get('folder')
            if not isinstance(folder, str) or folder != str(bridge.folder) or not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
            result = cut_levels(bridge, folder, edit)
            if not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
        elif edit.get('style') == 'sounds':   # 自带音效：列出来、试听、放进这个项目的 素材/音效/
            folder = request.get('folder')
            if not isinstance(folder, str) or folder != str(bridge.folder) or not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
            from plugins.sfx.window import reply as sounds
            result = sounds(folder, edit)
        elif edit.get('style') == 'keepVersion':
            folder = request.get('folder')
            if not isinstance(folder, str) or folder != str(bridge.folder) or not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
            from plugins.cut.main import Bad, keep_current
            try:
                result = keep_current(folder, edit.get('file'), edit=edit,
                                      current=lambda: folder == str(bridge.folder) and bridge.same_folder(folder))
            except Bad as error:
                return dict(message=str(error))
        elif edit.get('style') == 'newFromTable':
            folder = request.get('folder')
            if not bridge.same_folder(folder):
                return dict(message=CHANGE_SWITCHED)
            from plugins.cut.plans import from_table
            result = from_table(folder, edit, lambda: bridge.same_folder(folder))
        elif edit.get('style') == 'shotRows':
            if not bridge.same_folder(request.get('folder')):
                return dict(message=CHANGE_SWITCHED)
            from plugins.cut.ops import swap_preview
            result = swap_preview(request['folder'], edit)
        elif edit.get('style') in ('trackDuck', 'trackMotion'):
            from plugins.cut.ops import track_preview
            result = track_preview(edit)
        elif edit.get('style') in ('marker', 'visibility', 'selection', 'copyClips', 'removeClips', 'moveClips', 'swapClip', 'voiceTrim', 'freeze', 'singleKey', 'canvas', 'subtitlePreview', 'trackEdit'):
            from plugins.cut.ops import timeline_preview
            if edit['style'] == 'swapClip' and edit.get('start') and (edit.get('info') or {}).get('kind') == 'video':
                folder = request.get('folder')
                if (not isinstance(folder, str) or folder != str(bridge.folder) or not bridge.same_folder(folder)
                        or os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1'):
                    return dict(message=CHANGE_SWITCHED)
                result = timeline_preview(edit, folder)
                if not bridge.same_folder(folder):
                    return dict(message=CHANGE_SWITCHED)
            else:
                result = timeline_preview(edit)
        elif edit.get('style') == 'speedShapes':
            from plugins.cut.ops import SPEED_SHAPES
            result = SPEED_SHAPES
        elif edit.get('style') == 'speedRamp':
            from plugins.cut.ops import speed_preview
            result = speed_preview(edit)
        elif edit.get('style') == 'ripple':
            from plugins.cut.ops import ripple_preview
            result = ripple_preview(edit['doc'], edit['cid'])
        else:
            from plugins.cut.presets import reply
            folder = request.get('folder')   # 粘贴、套预设带来的 LUT 文件要在这个项目里（presets.luts_there）
            result = reply(dict(edit, work=folder) if isinstance(folder, str) and bridge.same_folder(folder) else edit)
    elif method == 'busy': result = bridge.busy([r for r in request['runs'] if isinstance(r, str)]) if isinstance(request.get('runs'), list) else bridge.busy()
    elif method == 'warm': result = dict(ready=bridge.worker.warm())   # 备着的桥接：把读状态进程也先起好
    elif method == 'snapshot': result = bridge.snapshot(request.get('force',False), request.get('known'), request.get('legacy') is not False)   # 窗口带 legacy:false，不要旧格式那两份
    elif method in ('stop','shutdown'): result = bridge.stop()
    else: raise ValueError('不支持这个调用。')
    return result


def asked_caps(bridge):
    """页面问核心有哪些命令：问不到（电脑忙，问核心说明超时）照实报错，不回一份全是「没有」的：旧界面成员栏会把它当成这一版不能改成员记住，整场都不再问"""
    caps = bridge.caps()
    if caps.get('why'): raise CoreSlow('软件 30 秒没反应，电脑可能很忙，稍后再试。')
    return caps


def serve(bridge, inbox, emit, lanes=True, ready=None):
    """从 inbox 一行一行取请求（None 表示没有了）。lanes=False 时全部在一条道上照顺序来（只给测试对照用）。
    ready：几条道都起好、马上开始取请求时调一次（main 在这时才对窗口说 ready）。忙电脑上起这几条道的线程要一到七秒，
    原来先说 ready 再起道，窗口从 ready 起按 15 秒等回执，这几秒白白算了进去。"""
    def answer(request):
        # 开始做这一件了：界面从这时起才按这种请求的期限计时（transport.cjs 的 LIMITS），排在道上等的时间不算
        emit(dict(type='start', id=request.get('id')))
        try:
            with bridge.held(): result = call(bridge, request)
            emit(dict(type='response', id=request['id'], result=result))
        except Exception as error:
            emit(dict(type='response', id=request.get('id'), error=told(error)))
    def worker(q):
        while True:
            request = q.get()
            if request is None: return
            answer(request)
    queues = {}
    if lanes:
        for name in ('stop', 'slow', 'look', 'read'):
            queues[name] = queue.Queue(); threading.Thread(target=worker, args=(queues[name],), daemon=True).start()
    if ready: ready()
    try:
        while True:
            try: line = inbox.get(timeout=.1)
            except queue.Empty:
                try:
                    with bridge.held(): bridge.poll()
                except Exception as error: emit(dict(type='error', message=told(error)))
                continue
            if line is None: break
            try:
                request = json.loads(line)
                if not isinstance(request, dict): raise ValueError('请求必须是 JSON 对象。')
                method = request['method']
            except Exception as error:
                emit(dict(type='response', id=None, error=str(error))); continue
            if queues and method not in ('stop', 'shutdown'):
                emit(dict(type='queued', id=request.get('id')))   # 收到了、排进道里了：界面知道后台活着，不在排队时报没回应
                queues['stop' if method in STOP_LANE else 'slow' if method in SLOW_LANE else 'look' if method in LOOK_LANE else 'read'].put(request); continue
            answer(request)
            if method == 'shutdown': break
    finally:
        for q in queues.values(): q.put(None)
        with bridge.held(): bridge.stop()


def main():
    # numpy 要在读 stdin 的线程起来之前先载进来：Windows 上，别的线程正挂着读管道时，再去载 numpy 的 OpenBLAS（opencv 也带着它）会一直卡到下一行请求进来。
    # 懒到第一次存时间线才载，就卡在那一下，界面 15 秒没回应、那次存盘丢了。装不了就算了（用到它的功能自己会说）。
    # 几条片子同时剪时量过：每个项目一个桥接，numpy 带的 OpenBLAS 按 CPU 核数各留一块缓冲（24 核约 760 MB 已提交内存，真用的只有几十 MB），
    # 四个项目加上不选项目的那个就是近 4 GB。桥接里 numpy 只算预览、波形这类小活，载入时只开一个线程；载完就把环境变量放回去，桥接起的核心、插件不受影响
    had = os.environ.get('OPENBLAS_NUM_THREADS')
    if had is None: os.environ['OPENBLAS_NUM_THREADS'] = '1'
    try: import numpy  # noqa: F401
    except Exception: pass
    finally:
        if had is None: os.environ.pop('OPENBLAS_NUM_THREADS', None)
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stdin.reconfigure(encoding='utf-8')
    guard = contain_process()
    inbox = queue.Queue()
    def read():
        for line in sys.stdin: inbox.put(line)
        inbox.put(None)
    threading.Thread(target=read, daemon=True).start()
    printing = threading.Lock()   # 几条道都会往外说话：一次只让一条写，行不会搅在一起
    def emit(value):
        text = wire(value)
        with printing: print(text, flush=True)
    bridge = Bridge(emit, real=real_allowed(os.environ))
    serve(bridge, inbox, emit, ready=lambda: emit(dict(type='ready', protocol=2)))


def wire(value):
    """一行给窗口的 JSON，页面的 JSON.parse 读得了：成员写的记录里「花费」这类数写成 NaN、Infinity 时 Python 照写，页面那一读抛错，
    这条回话丢了、页面等到超时。不是数的数照 null 写，别的原样。"""
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except ValueError:
        return json.dumps(finite(value), ensure_ascii=False, allow_nan=False)


def finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite(v) for v in value]
    return value


if __name__ == '__main__': main()
