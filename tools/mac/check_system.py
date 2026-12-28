"""在苹果电脑上查软件借用的系统自带能力，在这一台上是不是真的能用。一次跑完，不开窗口，不碰用户的东西。

    包里的 python3 -B tools/mac/check_system.py             全部跑一遍
    包里的 python3 -B tools/mac/check_system.py --only 钥匙串   只跑一样

查六样：文字识别（Vision）、中文分词（系统的 ICU）、钥匙串、ffmpeg 编码、字体查找、进程树收拾。
每项打印 过 或 没过 和原因；全过退出码 0，有没过的 1，不是苹果电脑 2。
每一样放在自己的子进程里跑、各有时限：直接调系统框架，写错一处会整个进程崩掉，或者卡在一个看不见的对话框上，不能连累别的几样。
只用标准库和包里已有的 pillow。临时文件都在系统的临时文件夹里，用完就删；钥匙串里只放一条随机名字的假密钥，查完删掉。
"""
import argparse
import difflib
import hashlib
import importlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
MARK = '@@'   # 子进程交结果的行头：别的程序往输出里写了什么都不会混进来
WORDS = '我们喜欢苹果手机游戏'


def tell(title, ok, why=''):
    """子进程交一项结果，当场写出去：后面崩了，前面的还在。"""
    print(MARK + json.dumps([title, bool(ok), str(why)], ensure_ascii=False), flush=True)


def attempt(title, work):
    """跑一项。work 交回要说的话；没过就抛错，错里写原因。"""
    try:
        tell(title, True, work() or '')
    except Exception as e:   # 一项出错不耽误下一项
        tell(title, False, str(e) if isinstance(e, AssertionError) else f'{type(e).__name__}：{e}')


def want(true, why):
    if not true:
        raise AssertionError(why)


# ---- 字体

def writes_chinese(face):
    """这份字体真的写得出中文：两个字的样子不一样，也不是同一个空框。"""
    seen = []
    for c in '小薇':
        mask = face.getmask(c)
        want(mask.getbbox(), f'写「{c}」是空的')
        seen.append((mask.size, bytes(mask)))
    want(seen[0] != seen[1], '两个字写出来一样，多半都是缺字的空框')


def check_fonts():
    from PIL import ImageFont
    empty = tempfile.gettempdir()
    # (哪里用, 模块, 怎么叫)：前几个交回字体文件的位置，后几个直接交回能写字的字体
    places = (('做字幕', 'plugins.captions.common', lambda m: m.font_file(empty, '')), ('字幕粗体', 'plugins.captions.common', lambda m: m.font_file(empty, '', True)),
              ('字卡', 'plugins.gfx.common', lambda m: m.font_file(empty, '')), ('封面', 'plugins.cover.common', lambda m: m.find_font(empty)),
              ('交付文稿', 'plugins.deliver.common', lambda m: m.find_font(empty)), ('站位图', 'plugins.previs.out', lambda m: m.font_path()),
              ('看片示波图', 'plugins.look.scope', lambda m: m.font(24)), ('拉片图', 'plugins.reel.main', lambda m: m.font(24)),
              ('定格图说明', 'plugins.cut.still_sheet', lambda m: m.font()))
    for title, name, call in places:
        def one(name=name, call=call):
            got = call(importlib.import_module(name))
            want(got, '没找到能写中文的字体')
            writes_chinese(ImageFont.truetype(str(got), 40) if isinstance(got, (str, Path)) else got)
            return str(got) if isinstance(got, (str, Path)) else str(getattr(got, 'path', '') or '')
        attempt(f'字体查找 {title}', one)


def any_font():
    """给自查自己画图用：不靠上面那些查找，它们没过时文字识别照样查得了。"""
    folder = Path(os.environ.get('SystemRoot') or '') / 'Fonts'
    names = ('/System/Library/Fonts/Hiragino Sans GB.ttc', '/System/Library/Fonts/STHeiti Medium.ttc', '/System/Library/Fonts/PingFang.ttc',
             '/System/Library/Fonts/Supplemental/Songti.ttc', '/System/Library/Fonts/Supplemental/Arial Unicode.ttf', str(folder / 'msyh.ttc'))
    got = next((n for n in names if Path(n).is_file()), None)
    want(got, '这台电脑上没有找到能画中文的字体，文字识别没法查')
    return got


# ---- 文字识别

def picture(path, texts, size=(1280, 220), points=56):
    """黑底白字画一张，交回每行字的位置 [(字, 左, 上, 右, 下)]。texts：[(字, 横着的中点, 上边)]"""
    from PIL import Image, ImageDraw, ImageFont
    im, face, out = Image.new('L', size, 0), ImageFont.truetype(any_font(), points), []
    pen = ImageDraw.Draw(im)
    for text, middle, top in texts:
        x = middle - pen.textlength(text, font=face) / 2
        pen.text((x, top), text, font=face, fill=255)
        out.append((text, *pen.textbbox((x, top), text, font=face)))
    im.save(path)
    return out


def alike(got, text):
    from plugins.look import ocr
    return difflib.SequenceMatcher(None, ocr.key(got), ocr.key(text)).ratio()


def check_ocr():
    from plugins.look import media, ocr
    with tempfile.TemporaryDirectory(prefix='xw-check-', ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp).resolve()   # 苹果的临时文件夹隔着一个链接，项目文件夹不会这样
        folder = tmp / '一批 图'   # 用户的文件夹名常有中文和空格
        folder.mkdir()
        lines = [('简体', '今天天气很好我们出去走走'), ('繁体', '這個問題讓我再想一想'), ('英文', 'Hello from the subtitle line')]
        drawn = {}

        def ask(n=0, lang=''):
            shell, result = ocr.reader(), tmp / f'结果{n}.json'
            want(shell and ocr.SCRIPT.is_file(), '找不到系统的 osascript 或认字脚本')
            began = time.monotonic()
            code, _, err = media.run(ocr.reading(shell, folder, result, lang), timeout=120)
            want(result.is_file(), f'没有写出结果（退出码 {code}）：{err.strip()[-400:]}')
            return json.loads(result.read_text(encoding='utf-8-sig')), time.monotonic() - began

        rows = {}

        def batch():
            for k, (_, text) in enumerate(lines, 1):
                drawn[k] = picture(folder / f'{k:06d}.png', [(text, 640, 80)])
            picture(folder / '000004.png', [])
            drawn[5] = picture(folder / '000005.png', [('第一行在上面', 500, 20), ('第二行在下面', 800, 130)])
            drawn[6] = picture(folder / '000006.png', [('你先回去吧', 460, 80), ('我随后就到', 800, 80)])
            data, spent = ask()
            want(not data.get('error'), f'{data.get("error")}：{data.get("detail") or data.get("have")}')
            rows.update({int(r['name'][:6]): r for r in data['rows']})
            want(sorted(rows) == [1, 2, 3, 4, 5, 6], f'六张图只交回 {sorted(rows)}')
            want(all(r['width'] == 1280 for r in rows.values()), f'图宽不对：{[r["width"] for r in rows.values()]}')
            return f'六张图 {spent:.1f} 秒，主语言 {data.get("lang")}'
        attempt('文字识别 一批图一次认完', batch)
        if not rows:
            return

        def said(k):
            return [ocr.tidy(line['text']) for line in rows[k]['lines']]
        for k, (title, text) in enumerate(lines, 1):
            def one(k=k, text=text):
                got = ' / '.join(said(k))
                want(alike(got, text) >= 0.8, f'画的是「{text}」，认成「{got}」')
                return f'认成「{got}」'
            attempt(f'文字识别 {title}', one)

        def blank():
            want(not said(4), f'空白图认出了 {said(4)}')
        attempt('文字识别 空白图', blank)

        def order():
            want([alike(g, t) >= 0.6 for g, t in zip(said(5), ('第一行在上面', '第二行在下面'))] == [True, True], f'两行应该从上到下，认成 {said(5)}')
        attempt('文字识别 从上到下', order)

        def places():
            for (text, left, top, right, bottom), line in zip(drawn[5], rows[5]['lines']):
                want('left' in line, f'「{text}」没有位置')
                off = [abs(line['left'] - left), abs(line['right'] - right)] + ([abs(line['top'] - top), abs(line['bottom'] - bottom)] if 'top' in line else [])
                want(max(off) <= 40, f'「{text}」画在 {[round(v) for v in (left, top, right, bottom)]}，认在 {[line.get(n) for n in ("left", "top", "right", "bottom")]}')
        attempt('文字识别 位置（左上角原点的像素）', places)

        def gap():
            want(alike(' '.join(said(6)), '你先回去吧我随后就到') >= 0.8, f'认成 {said(6)}')
            return f'认成 {said(6)}'
        attempt('文字识别 中间空开的一行', gap)

        def nolang():
            data, _ = ask(1, 'xx')
            want(data.get('error') == 'nolang' and data.get('have'), f'没有的语言应该照实说，交回 {str(data)[:200]}')
            return '这台认得 ' + '、'.join(data['have'])
        attempt('文字识别 没有的语言', nolang)

        def named():
            data, _ = ask(2, 'zh-Hans-CN')
            want(not data.get('error'), f'Windows 的语言名没认出来：{str(data)[:200]}')
        attempt('文字识别 点名 zh-Hans-CN', named)

        def whole():
            from plugins.look import main
            film, ff = tmp / '片.mp4', media.find_tool('ffmpeg')
            for n, text in enumerate(('今天天气很好', '我们出去走走')):
                picture(tmp / f'帧{n}.png', [(text, 640, 610)], (1280, 720))
            made = None
            for encoder in ('h264_videotoolbox', 'libx264') if sys.platform == 'darwin' else ('h264_nvenc', 'h264_qsv'):
                made = subprocess.run([ff, '-v', 'error', '-nostdin', '-y', '-loop', '1', '-t', '2', '-r', '25', '-i', str(tmp / '帧0.png'), '-loop', '1', '-t', '2', '-r', '25',
                                       '-i', str(tmp / '帧1.png'), '-filter_complex', '[0:v][1:v]concat=n=2,format=yuv420p', '-c:v', encoder, '-b:v', '4M', str(film)],
                                      capture_output=True, timeout=60)
                if made.returncode == 0:
                    break
            want(made.returncode == 0, '自查用的小片子没做出来：' + made.stderr.decode('utf-8', 'replace')[-200:])
            text, code = main.run(['ocr', '片.mp4', '--tsv', '认出.tsv'], dict(work=str(tmp), scratch='draft', max_width=320))
            want(code == 0 and (tmp / '认出.tsv').is_file(), str(text)[:400])
            table = [r.split('\t') for r in (tmp / '认出.tsv').read_text(encoding='utf-8').splitlines()[1:]]
            want(len(table) == 2 and alike(table[0][2], '今天天气很好') >= 0.6 and alike(table[1][2], '我们出去走走') >= 0.6, f'字幕表是 {table}')
            return '；'.join(' '.join(r) for r in table)
        attempt('文字识别 look ocr 整条命令', whole)


# ---- 分词

def check_words():
    for title, name in (('做字幕', 'captions.word_break'), ('剪辑', 'cut.word_break'), ('素材', 'material.word_break'), ('字卡', 'gfx.words')):
        def one(name=name):
            mod = importlib.import_module('plugins.' + name)
            want(mod.library() is not None, '系统的 ICU 没打开')
            got = mod.chinese(WORDS)
            want(got and ''.join(got) == WORDS, f'分出来对不上原文：{got}')
            want(len(got) <= 7 and '苹果' in got, f'没有按词分：{got}')
            return ' '.join(got)
        attempt(f'分词 {title}', one)


# ---- 钥匙串

AGAIN = ('import hashlib, sys; sys.path.insert(0, sys.argv[1]); from core import onmac; v = onmac.keychain_get(sys.argv[2]); '
         'print("none" if v is None else hashlib.sha256(v.encode("utf-8")).hexdigest())')


def check_keychain():
    from core import onmac
    name = 'xiaowei-check/' + secrets.token_hex(8)

    def keep(value):
        began = time.monotonic()
        onmac.keychain_set(name, value)
        want(onmac.keychain_get(name) == value, '取回来的和存进去的不一样')
        want(time.monotonic() - began < 10, '存取花了十秒以上')

    def elsewhere():   # 设置页存、干活的进程取，从来不是同一个进程
        value = secrets.token_hex(16)
        onmac.keychain_set(name, value)
        done = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', AGAIN, str(ROOT), name], capture_output=True, text=True, encoding='utf-8', timeout=20)
        want(done.stdout.strip() == hashlib.sha256(value.encode()).hexdigest(), f'另一个进程没取到：{(done.stdout.strip()[:8] or done.stderr.strip()[-300:])}')

    def gone():
        want(onmac.keychain_delete(name) is True, '删的时候说没有这一条')
        want(onmac.keychain_get(name) is None, '删了还取得到')
        want(onmac.keychain_delete(name) is False, '没有的也说删掉了')
    try:
        attempt('钥匙串 没存过的', lambda: want(onmac.keychain_get(name) is None, '没存过却取到了东西'))
        attempt('钥匙串 存和取', lambda: keep(secrets.token_urlsafe(40)))
        attempt('钥匙串 盖掉旧的', lambda: keep(secrets.token_urlsafe(20)))
        attempt('钥匙串 中文', lambda: keep('这是一条中文的假密钥，带标点和表情 \U0001f511'))
        attempt('钥匙串 长的', lambda: keep('长' + secrets.token_hex(8000)))
        attempt('钥匙串 另一个进程取', elsewhere)
        attempt('钥匙串 删掉', gone)
    finally:
        try:
            onmac.keychain_delete(name)
        except OSError:
            pass


# ---- ffmpeg 编码

def check_ffmpeg():
    ff, probe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    attempt('ffmpeg 找得到', lambda: want(ff and probe, f'ffmpeg {ff}，ffprobe {probe}') or ff)
    if not (ff and probe):
        return
    with tempfile.TemporaryDirectory(prefix='xw-check-', ignore_cleanup_errors=True) as tmp:
        for encoder, codec, end, more in (('h264_videotoolbox', 'h264', 'mp4', ['-b:v', '4M', '-pix_fmt', 'yuv420p']), ('hevc_videotoolbox', 'hevc', 'mp4', ['-b:v', '4M', '-pix_fmt', 'yuv420p', '-tag:v', 'hvc1']),
                                          ('libx264', 'h264', 'mp4', ['-preset', 'veryfast', '-pix_fmt', 'yuv420p']), ('prores_ks', 'prores', 'mov', ['-profile:v', '4', '-pix_fmt', 'yuva444p10le'])):
            def one(encoder=encoder, codec=codec, end=end, more=more):
                out, began = Path(tmp) / f'{encoder}.{end}', time.monotonic()
                done = subprocess.run([ff, '-v', 'error', '-nostdin', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=1280x720:r=30:d=1', '-f', 'lavfi', '-i', 'sine=d=1',
                                       '-c:v', encoder, *more, '-c:a', 'aac', '-shortest', str(out)], capture_output=True, timeout=60)
                want(done.returncode == 0, done.stderr.decode('utf-8', 'replace').strip()[-300:] or f'退出码 {done.returncode}')
                spent = time.monotonic() - began
                seen = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,width:format=duration', '-of', 'json', str(out)], capture_output=True, timeout=30)
                info = json.loads(seen.stdout or b'{}')
                stream = (info.get('streams') or [{}])[0]
                want(stream.get('codec_name') == codec and stream.get('width') == 1280 and abs(float(info['format']['duration']) - 1) < 0.2, f'编出来不对：{info}')
                return f'一秒 720p 用了 {spent:.1f} 秒'
            attempt(f'ffmpeg 编码 {encoder}', one)

        def decode():
            src = next((p for p in (Path(tmp) / 'h264_videotoolbox.mp4', Path(tmp) / 'libx264.mp4') if p.is_file()), None)
            want(src, '前面没有编出能拿来解的片子')
            done = subprocess.run([ff, '-v', 'error', '-nostdin', '-hwaccel', 'videotoolbox', '-i', str(src), '-f', 'null', '-'], capture_output=True, timeout=60)
            want(done.returncode == 0 and not done.stderr.strip(), done.stderr.decode('utf-8', 'replace').strip()[-300:] or f'退出码 {done.returncode}')
        attempt('ffmpeg 硬件解码', decode)


# ---- 进程树

def check_tree():
    from core import onmac
    kinds = [('软件本体', onmac)]
    try:
        kinds.append(('插件', importlib.import_module('plugins.look.macproc')))
    except ImportError as e:
        tell('进程树 插件', False, f'没有 plugins/look/macproc.py：{e}')

    def gone(pids, wait=3.0):
        end = time.monotonic() + wait
        while time.monotonic() < end and any(onmac.alive(p) for p in pids):
            time.sleep(0.05)
        return [p for p in pids if onmac.alive(p)]

    def start(line):
        return subprocess.Popen(['/bin/sh', '-c', line], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def finish(proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait(5)

    def family(mod):
        proc = start('sleep 300 & /bin/sh -c "sleep 300 & wait" & wait')
        try:
            end = time.monotonic() + 5
            while len(tree := onmac.tree(proc.pid)) < 4 and time.monotonic() < end:
                time.sleep(0.05)
            want(len(tree) >= 4 and tree[0] == proc.pid, f'起了四层，只看到 {len(tree)} 个')
            want(abs((onmac.started(proc.pid) or 0) - time.time()) < 60, f'开始时刻不对：{onmac.started(proc.pid)}')
            want(Path(onmac.exe_of(proc.pid)).name in ('sh', 'bash', 'dash', 'zsh'), f'程序位置不对：{onmac.exe_of(proc.pid)}')
            mod.kill_tree(proc.pid)
            left = gone(tree)
            want(not left, f'还剩 {len(left)} 个没停')
            return f'{len(tree)} 个都停了'
        finally:
            finish(proc)

    def stubborn(mod):   # 不理会「请退出」的，到时限强行停
        proc = start('trap "" TERM; while :; do sleep 1; done')
        try:
            time.sleep(0.4)
            began = time.monotonic()
            mod.kill_tree(proc.pid, 0.5)
            want(not gone([proc.pid]), '还在跑')
            return f'{time.monotonic() - began:.1f} 秒'
        finally:
            finish(proc)

    def orphan():   # 领头的已经走了、留在同一组里的
        proc = start('sleep 300 & echo; exit 0')
        try:
            proc.wait(5)
            time.sleep(0.2)
            mine = [p for p in onmac.pids() if (got := onmac._info(p)) and got[1] == proc.pid]
            want(len(mine) == 1, f'自查没摆好：组里有 {len(mine)} 个')
            onmac.kill_tree(proc.pid)
            want(not gone(mine), '留下的那个还在跑')
        finally:
            finish(proc)
    for title, mod in kinds:
        attempt(f'进程树 {title} 连子孙一起停', lambda mod=mod: family(mod))
        attempt(f'进程树 {title} 不肯退的', lambda mod=mod: stubborn(mod))
    attempt('进程树 领头的走了以后', orphan)
    attempt('进程树 不碰自己', lambda: want(onmac.kill_tree(os.getpid()) is False and onmac.alive(os.getpid()), '把自己也算进去了'))


CHECKS = {'文字识别': (check_ocr, 170), '分词': (check_words, 30), '钥匙串': (check_keychain, 60), 'ffmpeg': (check_ffmpeg, 120), '字体': (check_fonts, 60), '进程树': (check_tree, 60)}


def one_by_one(names, stream):
    """每一样起一个子进程，交回 [(项, 过没过, 原因)]，边跑边打印。"""
    out = []

    def show(title, ok, why):
        out.append((title, ok, why))
        print(('过    ' if ok else '没过  ') + title + (f'：{why}' if why else ''), file=stream, flush=True)
    for name in names:
        limit = CHECKS[name][1]
        with tempfile.TemporaryFile() as said, tempfile.TemporaryFile() as err:   # 写进文件不走管道：它起的程序万一没退干净，管道会让这里一直等
            proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--one', name], stdin=subprocess.DEVNULL, stdout=said, stderr=err)
            try:
                code = proc.wait(limit)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                code = None
            said.seek(0)
            err.seek(0)
            lines = [json.loads(x[len(MARK):]) for x in said.read().decode('utf-8', 'replace').splitlines() if x.startswith(MARK)]
            tail = err.read().decode('utf-8', 'replace').strip()[-600:]
        for title, ok, why in lines:
            show(title, ok, why)
        if code is None:
            show(name, False, f'{limit} 秒还没跑完，停在「{lines[-1][0] if lines else "开头"}」之后')
        elif code:
            show(name, False, f'中途断了（{"信号 " + str(-code) if code < 0 else "退出码 " + str(code)}），停在「{lines[-1][0] if lines else "开头"}」之后：{tail}')
        elif not lines:
            show(name, False, '一项都没查')
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='苹果电脑上的系统能力自查')
    ap.add_argument('--only', choices=CHECKS)
    ap.add_argument('--one', choices=CHECKS, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    front = [str(d) for d in (ROOT / 'runtime' / 'python' / 'bin', ROOT / 'runtime' / 'bin') if d.is_dir()]   # 从终端直接跑时，也先用包里的 ffmpeg
    os.environ['PATH'] = os.pathsep.join(front + [d for d in os.environ.get('PATH', '').split(os.pathsep) if d not in front])
    if a.one:
        CHECKS[a.one][0]()
        return 0
    if sys.platform != 'darwin':
        print('这份自查查的是苹果系统自带的能力，这台不是苹果电脑，没有跑。')
        return 2
    import platform
    print(f'macOS {platform.mac_ver()[0]}，{platform.machine()}，Python {platform.python_version()}，{sys.executable}', flush=True)
    out = one_by_one([a.only] if a.only else list(CHECKS), sys.stdout)
    bad = [t for t, ok, _ in out if not ok]
    print(f'共 {len(out)} 项，过 {len(out) - len(bad)}，没过 {len(bad)}' + ('：' + '、'.join(bad) if bad else '') + '。')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
