"""原片留底在真苹果机器上演一遍：用装好的 .app 里的那份代码，软件、成员、用户各是各的进程，硬盘是真的。
    python3 check_originals.py 演 <.app 里的 app 文件夹> <输出文件夹>       每一样各自兜住错，结果一行一样，写进 结果.txt
    python3 check_originals.py 软件 <app 文件夹> <项目>                    当一个小薇：开工、留底、报 ready，收到一行字就收工，把说给用户的话交出来"""
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE, TOP = Path(__file__).resolve(), Path('/tmp/xw-keepsafe')


def software(app, work):
    sys.path.insert(0, app)
    from core.gate import originals as o
    began = time.time()
    guard = o.start(work)
    left = guard.pop('left', None)
    o.hold(guard, 'viola:')
    print(json.dumps(dict(ready=True, took=round(time.time() - began, 3), left=left, left_said=o.after_crash(left) if left else '',
                          unheld=[e['rel'] for e in guard['files'].values() if not e['handle']], files=len(guard['files']))), flush=True)
    sys.stdin.readline()
    began = time.time()
    o.unhold(guard, 'viola:')
    said = o.end(guard)
    print(json.dumps(dict(said=said, words=o.for_user(said, '薇拉'), took=round(time.time() - began, 3))), flush=True)


def slowly(whole, to):
    """像从慢的硬盘上拷：一次一兆，中间歇一下。"""
    with open(whole, 'rb') as a, open(to, 'wb') as b:
        while part := a.read(1 << 20):
            b.write(part)
            b.flush()
            time.sleep(.08)


class Soft:
    def __init__(self, app, work):
        self.proc = subprocess.Popen([sys.executable, '-B', str(HERE), '软件', app, str(work)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.first = json.loads(self.proc.stdout.readline())

    def done(self):
        self.proc.stdin.write('\n')
        self.proc.stdin.flush()
        got = json.loads(self.proc.stdout.readline())
        self.proc.wait(20)
        return got

    def kill(self):
        os.kill(self.proc.pid, signal.SIGKILL)
        self.proc.wait(20)


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def sh(line, cwd, **env):
    done = subprocess.run(['/bin/sh', '-c', line], cwd=cwd, capture_output=True, text=True, env=dict(os.environ, **env), timeout=60)
    return done.returncode


def project(name, top=TOP):
    work = top / name
    shutil.rmtree(work, ignore_errors=True)
    (work / '素材/拍的').mkdir(parents=True)
    (work / '.creator').mkdir()
    return work


def tree(work):
    return sorted(p.relative_to(work).as_posix() for p in work.rglob('*') if p.is_file() and not p.name.startswith('.'))


def clip(path, seconds, size='320x180'):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc=s={size}:d={seconds}', '-pix_fmt', 'yuv420p', str(path)], check=True, timeout=40)


def aged(work):
    """放了一小时的样子：不是刚拷进来的。"""
    for p in (work / '素材').rglob('*'):
        if p.is_file():
            os.utime(p, (time.time() - 3600,) * 2)


def one_turn(app, say):
    """成员删一个、用 ffmpeg -y 盖一个；用户改一个（像编辑器那样换掉整个文件）、改名一个、只碰了时间一个；还有锁定的、名字拆开写的。"""
    w = project('一轮')
    clip(w / '素材/拍的/要删.mp4', 2)
    clip(w / '素材/拍的/要盖.mp4', 2)
    clip(w / '别的.mp4', 1)
    clip(w / '素材/改名.mp4', 3)
    clip(w / '素材/碰过.mp4', 1, '160x90')
    (w / '素材/文稿.txt').write_text('旧的文稿', encoding='utf-8')
    (w / '素材/Cafe\u0301.txt').write_text('拆开写的名字', encoding='utf-8')
    (w / '素材/锁定.txt').write_text('访达里锁定的', encoding='utf-8')
    aged(w)
    os.chflags(w / '素材/锁定.txt', 2)
    was = {p.relative_to(w).as_posix(): md5(p) for p in (w / '素材').rglob('*') if p.is_file()}
    s = Soft(app, w)
    say('都留成底了', not s.first['unheld'], s.first)
    say('成员删原片，系统没拦（苹果就是这样）', sh('rm 素材/拍的/要删.mp4', w) == 0)
    say('成员用 ffmpeg -y 盖原片', sh('ffmpeg -v error -y -i 别的.mp4 -c copy 素材/拍的/要盖.mp4', w) == 0)
    covered = md5(w / '素材/拍的/要盖.mp4')
    sh('printf 用户刚改好的新文稿 > /tmp/xw-keepsafe/新.txt; mv /tmp/xw-keepsafe/新.txt 素材/文稿.txt; mv 素材/改名.mp4 素材/新名.mp4; touch 素材/碰过.mp4; rm 素材/Café.txt', w)
    got = s.done()
    said = got['said']
    say('删掉的放回来，一个字节不差', md5(w / '素材/拍的/要删.mp4') == was['素材/拍的/要删.mp4'])
    say('名字拆开写的，用合着的写法删掉，也放回来', sorted(said['back']) == sorted(['素材/拍的/要删.mp4', '素材/Cafe\u0301.txt']), said['back'])
    say('盖掉的不动现在这份', md5(w / '素材/拍的/要盖.mp4') == covered)
    say('用户刚改的文稿还是新的', (w / '素材/文稿.txt').read_text(encoding='utf-8') == '用户刚改好的新文稿')
    at = dict(said['aside'])
    say('变了的两个，原来那份都在「原片备份」里', sorted(at) == ['素材/拍的/要盖.mp4', '素材/文稿.txt'] and all(md5(w / x) == was[r] for r, x in at.items()), at)
    say('用户改名的跟过去，没有放回旧名字', not (w / '素材/改名.mp4').exists() and (w / '素材/新名.mp4').exists())
    say('没有别的说法', not (said['gone'] or said['changed'] or said['unreachable']), said)
    say('隐藏的留底文件夹收干净了', not any(p.is_file() for p in (w / '.creator/原片留底').rglob('*')))
    print('   给用户的话：', got['words'], '\n   收工用了', got['took'], '秒', flush=True)
    s = Soft(app, w)
    got = s.done()
    say('再开一轮什么都不用说', not any(got['said'].values()) and not s.first['left'], got['said'])
    seen = subprocess.run([sys.executable, '-B', '-c', 'import sys, json; sys.path.insert(0, sys.argv[1])\nfrom core.gate import facts\nfrom plugins.assets import proxy\n'
                           'print(json.dumps([sorted(facts.walk(sys.argv[2])[0]), sorted(map(str, proxy.videos_in(sys.argv[2])))]))', app, str(w)], capture_output=True, text=True, timeout=30)
    say('成员写了哪些文件、要做小副本的视频，都不算「原片备份」里的', seen.returncode == 0 and '原片备份' not in str(json.loads(seen.stdout)), seen.stdout[-300:] + seen.stderr[-300:])
    node = ("const s=require(process.argv[1]+'/shell/cut/media.cjs'),t=require(process.argv[1]+'/shell/cut/store.cjs'),i=require(process.argv[1]+'/shell/inside.cjs'),fs=require('fs');"
            "const ls=(f,r)=>r?i.list(f,r):fs.readdirSync(f,{withFileTypes:true}).map(d=>({name:d.name,dir:d.isDirectory(),file:d.isFile()}));"
            "console.log(JSON.stringify([s.list(process.argv[2],ls),t.scan(process.argv[2])]))")
    seen = subprocess.run(['node', '-e', node, app, str(w)], capture_output=True, text=True, timeout=30)
    say('素材栏里有素材，没有「原片备份」', '要盖.mp4' in seen.stdout and '原片备份' not in seen.stdout, seen.stdout[-200:] + seen.stderr[-300:])


def copying(app, say):
    """成员开工时用户正往素材里拷一个大文件；和一个 400 MB 的留底占不占地方。"""
    w = project('正在拷')
    whole = TOP / '大片.bin'
    with open(whole, 'wb') as f:
        for n in range(60):
            f.write(os.urandom(1 << 20))
    want = md5(whole)
    slow = subprocess.Popen([sys.executable, '-B', str(HERE), '慢慢拷', str(whole), str(w / '素材/大片.bin')])
    time.sleep(1.5)
    s = Soft(app, w)
    half = (w / '素材/大片.bin').stat().st_size
    slow.wait(30)
    got = s.done()
    say(f'开工时拷了 {half >> 20} MB，收工时是完整的 60 MB', md5(w / '素材/大片.bin') == want)
    say('没说它变了，也没收半截的那份', not any(got['said'].values()) and not (w / '原片备份').exists(), got)
    with open(w / '素材/四百兆.bin', 'wb') as f:
        for n in range(400):
            f.write(os.urandom(1 << 20))
    subprocess.run(['sync'])
    aged(w)
    free = lambda: os.statvfs(w).f_bavail * os.statvfs(w).f_frsize >> 20   # noqa: E731
    before = free()
    s = Soft(app, w)
    say(f'留 460 MB 的底：用了 {s.first["took"]} 秒，盘少了 {before - free()} MB', before - free() < 100)
    with open(w / '素材/四百兆.bin', 'r+b') as f:   # 大小不变，中间改一个字节
        f.seek(200 << 20)
        f.write(b'x')
    got = s.done()
    say(f'只改了中间一个字节也认得出来（比了 {got["took"]} 秒）', [r for r, _ in got['said']['aside']] == ['素材/四百兆.bin'], got['said'])


def cut_off(app, say):
    """软件被强制结束以后再开；连着两次；另一个还开着的小薇的底不许动。"""
    w = project('强制结束')
    for name in ('删.txt', '改.txt', '没动.txt'):
        (w / '素材' / name).write_text('第一版 ' + name, encoding='utf-8')
    aged(w)
    s = Soft(app, w)
    s.kill()
    sh('rm 素材/删.txt; printf 第二版 > 素材/改.txt', w)
    s = Soft(app, w)
    left = s.first['left'] or {}
    say('强制结束后再开：删掉的放回来', left.get('back') == ['素材/删.txt'] and (w / '素材/删.txt').read_text(encoding='utf-8') == '第一版 删.txt', left)
    say('变了的不动，原来那份收着', [r for r, _ in left.get('aside', [])] == ['素材/改.txt'] and (w / '素材/改.txt').read_text(encoding='utf-8') == '第二版')
    print('   给用户的话：', s.first['left_said'], flush=True)
    s.kill()
    sh('printf 第三版 > 素材/改.txt', w)
    other = Soft(app, w)
    say('连着第二次：第一版、第二版都还在', sorted(p.read_text(encoding='utf-8') for p in (w / '原片备份').rglob('改.txt')) == ['第一版 改.txt', '第二版'], tree(w))
    s = Soft(app, w)   # other 还开着
    say('另一个小薇还开着：没有当成上次剩下的', not s.first['left'], s.first)
    sh('rm 素材/没动.txt', w)
    s.kill()
    got = other.done()
    say('它收工时自己放回来', got['said']['back'] == ['素材/没动.txt'], got['said'])
    s = Soft(app, w)
    say('被强制结束的那个剩下的底收掉了，不再说', not s.first['left'], s.first)
    s.done()
    # 号被别的程序用上：把一份底改成记着 1 号进程（系统的，一直在）从很早就开始
    old = w / '.creator/原片留底/1-1000-1/素材'
    old.mkdir(parents=True)
    (old / '只有这一份.txt').write_text('只有这一份', encoding='utf-8')
    s = Soft(app, w)
    say('进程号被别的程序用上了，也放回来', (w / '素材/只有这一份.txt').exists(), s.first)
    s.done()


def reopened(app, say):
    """上次没关好，这次只是打开项目、没有派活：删掉的也放回来，锁着的底收得干净。"""
    w = project('打开就放回')
    clip(w / '素材/拍的/要删.mp4', 2)
    aged(w)
    was = md5(w / '素材/拍的/要删.mp4')
    s = Soft(app, w)
    kept = [p for p in (w / '.creator/原片留底').rglob('*') if p.is_file()]
    say('留的底加了系统的「已锁定」', kept and all(os.lstat(p).st_flags & 2 for p in kept), [(p.name, os.lstat(p).st_flags) for p in kept])
    s.kill()
    say('原片删得掉（底是另一份）', sh('rm -f 素材/拍的/要删.mp4', w) == 0 and not (w / '素材/拍的/要删.mp4').exists())
    code = 'import json, sys; sys.path.insert(0, sys.argv[1])\nfrom core.gate import originals\nprint(json.dumps(originals.recover(sys.argv[2])))'
    seen = subprocess.run([sys.executable, '-B', '-c', code, app, str(w)], capture_output=True, text=True, timeout=30)
    back = w / '素材/拍的/要删.mp4'
    say('打开项目就放回来，一个字节不差', back.is_file() and md5(back) == was, seen.stdout[-300:] + seen.stderr[-500:])
    say('放回来的没有锁着，用户自己删得掉', back.is_file() and not os.lstat(back).st_flags & 2, back.is_file() and os.lstat(back).st_flags)
    say('留底的文件夹收干净了', not any(p.is_file() for p in (w / '.creator/原片留底').rglob('*')), tree(w / '.creator'))


def disk(app, say, kind, fs):
    """留不了底的盘：照实说没守住；不能硬链接的盘上，交成片不会留半截、不会盖掉同名的。"""
    image, at = TOP / f'{kind}.dmg', TOP / f'盘_{kind}'
    at.mkdir()
    subprocess.run(['hdiutil', 'create', '-quiet', '-size', '60m', '-fs', fs, '-volname', 'XW' + kind, str(image)], check=True, timeout=40)
    subprocess.run(['hdiutil', 'attach', '-quiet', '-nobrowse', '-mountpoint', str(at), str(image)], check=True, timeout=40)
    try:
        w = project('项目', at)
        (w / '素材/a.txt').write_text('原来的', encoding='utf-8')
        aged(w)
        s = Soft(app, w)
        say(f'{fs}：照实说没能留底', s.first['unheld'] == ['素材/a.txt'], s.first)
        sh('printf 改了 > 素材/a.txt', w)
        got = s.done()
        say(f'{fs}：改了会说出来', got['said']['changed'] == ['素材/a.txt'] and '没能留底' in got['words'], got)
        print('   给用户的话：', got['words'], flush=True)
        code = '''import os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from plugins.look import new_files
from plugins.cut import ops, drafts
from plugins.shotpack import main as shotpack
w = Path(sys.argv[2])
link = 'yes'
try:
    os.link(w / '素材/a.txt', w / 'x.txt')
except OSError as e:
    link = 'no %s' % e.errno
out = []
for n in range(2):
    tmp = w / 'part.tmp'; tmp.write_bytes(b'%d' % n * (12 << 20)); began = time.time()
    out.append([new_files.publish(tmp, w / '成片.mp4').name, tmp.exists(), round(time.time() - began, 3)])
(w / 'one.json').write_text('1'); (w / 'two.json').write_text('2')
try:
    drafts.move_exclusive(w / 'one.json', w / 'two.json'); hit = 'over'
except FileExistsError:
    hit = 'kept'
drafts.move_exclusive(w / 'one.json', w / 'three.json')
(w / 's.jpg').write_bytes(b's'); (w / '图').mkdir(); shotpack.place(w / 's.jpg', w / '图/s.jpg', None)
print(link, out, hit, (w / 'two.json').read_text(), (w / 'three.json').read_text(), (w / 'one.json').exists(), (w / '图/s.jpg').exists())
'''
        done = subprocess.run([sys.executable, '-B', '-c', code, app, str(w)], capture_output=True, text=True, timeout=40)
        sizes = [p.stat().st_size >> 20 for p in sorted(w.glob('成片*.mp4'))]
        say(f'{fs}：交两次同名的成片，两份都完整，没盖掉；改名不盖掉别的，也没弄丢', done.returncode == 0 and sizes == [12, 12] and done.stdout.strip().endswith('kept 2 1 False True'), [done.stdout, sizes, done.stderr[-500:]])
        say(f'{fs}：盘上没有剩下的临时文件', not [x for x in tree(w) if x.endswith('.tmp')], tree(w))
    finally:
        subprocess.run(['hdiutil', 'detach', '-quiet', '-force', str(at)], timeout=40)


def pipe(app, say):
    """浏览器插件给窗口递话：套接字一次收不下的长话也要递完（1 MB）。"""
    code = '''import json, os, socket, sys, threading, time
sys.path.insert(0, sys.argv[1])
from plugins.browser import main
place = '/tmp/xw-keepsafe/s.sock'
box = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); box.bind(place); box.listen(1)
got = {}
def serve():
    one, _ = box.accept(); buf = b''
    while not buf.endswith(b'\\n'):
        time.sleep(.001); buf += one.recv(65536)
    got['size'] = len(json.loads(buf)['body']); one.sendall(b'{"ok": true}\\n'); one.close()
threading.Thread(target=serve, daemon=True).start()
print(main.ask(place + '|k', dict(text='长' * 400000), timeout=20), got)
'''
    done = subprocess.run([sys.executable, '-B', '-c', code, app], capture_output=True, text=True, timeout=40)
    say('一兆多的长话递得完', done.returncode == 0 and "'ok': True" in done.stdout and 'size' in done.stdout, done.stdout[-300:] + done.stderr[-500:])


def act(app, out):
    TOP.mkdir(parents=True, exist_ok=True)
    rows = []

    def say(what, ok, more=''):
        rows.append(('对' if ok else '不对') + '  ' + what + ('' if ok else f'\n      {str(more)[:900]}'))
        print(rows[-1], flush=True)
        (Path(out) / '结果.txt').write_text('\n'.join(rows) + '\n', encoding='utf-8')

    only = sys.argv[4:]   # 只演其中几样：把名字接在后面
    for name, do in (('一轮', lambda: one_turn(app, say)), ('打开项目', lambda: reopened(app, say)), ('强制结束', lambda: cut_off(app, say)), ('正在拷', lambda: copying(app, say)),
                     ('exFAT', lambda: disk(app, say, 'EX', 'ExFAT')), ('HFS', lambda: disk(app, say, 'HFS', 'HFS+')), ('长话', lambda: pipe(app, say))):
        if only and name not in only:
            continue
        began = time.time()
        print('==', name, flush=True)
        try:
            do()
        except Exception:   # noqa: BLE001  一样坏了不连累别的
            say(f'{name} 没演完', False, traceback.format_exc()[-900:])
        print(f'   用了 {time.time() - began:.1f} 秒', flush=True)
    print('不对的', sum(r.startswith('不对') for r in rows), '条，一共', len(rows))
    return any(r.startswith('不对') for r in rows)


if __name__ == '__main__':
    sys.exit({'软件': software, '慢慢拷': slowly, '演': act}[sys.argv[1]](*sys.argv[2:4]))
