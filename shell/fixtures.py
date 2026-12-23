"""Create window-check projects by executing the real core CLI with its fake base."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import struct
import wave
import zlib
from bridge import Bridge, ROOT, FLAGS, save


def make(folder, turns, team=False, ask=True):
    folder.mkdir(parents=True,exist_ok=True)
    script=folder/'.creator'/'shell'/'fixture.json'
    save(script,dict(turns=turns))
    args=[sys.executable,'-B','-m','core','project',str(folder),'--base','fake','--model',str(script)]
    if team:
        teammate=folder/'.creator'/'shell'/'reviewer.json'
        save(teammate,dict(turns=[dict(say='看过了，没有跳轴。')]))
        teamfile=folder/'.creator'/'shell'/'team.json'
        save(teamfile,dict(reviewer=dict(base='fake',model=str(teammate),title='审片')))   # 头衔是核心给人看的名字
        args+=['--team',str(teamfile)]
    subprocess.run(args,cwd=ROOT,stdin=subprocess.DEVNULL,capture_output=True,check=True,creationflags=FLAGS)
    bridge=Bridge(lambda _:None)
    try:
        bridge.select(str(folder),False)
        if not ask:return bridge.snapshot(True)
        bridge.ask('帮我把开场镜头整理一下。')
        deadline=time.monotonic()+600
        while bridge.proc:
            if time.monotonic()>deadline:raise RuntimeError('假底座准备超时。')
            bridge.poll();time.sleep(.03)
        return bridge.snapshot(True)
    finally:
        bridge.stop()
        if bridge.lock:bridge.lock.close()


# 压力项目里 Viola 连着发给用户的四十句。核心不再发「几乎一样」的话，所以每句都要真不一样
SHOTS = ['开场那段江边航拍', '街头采访里戴帽子的叔叔', '产品转盘的近景特写', '厨房切菜和起锅的几个镜头', '城市夜景从黄昏到深夜', '片尾鸣谢名单往上滚的部分', '孩子在地上画画的俯拍', '老街下雨撑伞走过的背影']
DONE = ['亮度提了一点', '剪掉了抖的两秒', '配上了轻的钢琴', '改了三个错字', '换成更近的机位']
TELLS = [f'{a}，{b}。' for i, b in enumerate(DONE) for a in SHOTS[i:] + SHOTS[:i]]


def png(path, w, h, tint=160):
    """A small gradient PNG written directly (no image library, nothing encoded as video)."""
    raw = b''.join(b'\x00' + bytes(c for x in range(w) for c in (x * 255 // w, y * 255 // h, tint)) for y in range(h))
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def add_media(folder):
    """File-panel check: one file of each kind, a video Windows cannot read (stays an icon), and a folder of 120 small images
    (only the rows in view may ask for thumbnails)."""
    png(folder/'封面.png', 160, 90)
    (folder/'坏视频.mp4').write_bytes(b'not a real video ' * 64)
    with wave.open(str(folder/'旁白.wav'), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b'\x00\x00' * 3200)
    pics = folder/'素材'; pics.mkdir(exist_ok=True)
    for i in range(120): png(pics/f'参考{i:03}.png', 24, 16, tint=i * 2)


def pad(folder, have, want):
    """假底座真写 have 个小文件，剩下的由这里补到 want：空文件直接建，干活记录照最后一个文件那两行接着抄。行数和文件数跟真写 want 个一样。"""
    out = folder/'输出'
    for i in range(have, want): (out/f'片段{i:04}.txt').write_bytes(b'')
    logs = sorted((folder/'.creator').rglob('events.jsonl'))
    rows = {f: [json.loads(x) for x in f.read_text(encoding='utf-8').splitlines() if x.strip()] for f in logs}
    job = max(logs, key=lambda f: sum(e.get('kind') == 'tool' and e.get('name') == 'write' for e in rows[f]))
    last = f'输出/片段{have-1:04}.txt'
    at = max(i for i, e in enumerate(rows[job]) if e.get('kind') == 'tool_end' and e.get('id') == last)
    end = rows[job][at]; start = next(e for e in reversed(rows[job][:at]) if e.get('kind') == 'tool' and e.get('id') == last)
    more = 2*(want-have); later = [e['t'] for r in rows.values() for e in r if e.get('seq', 0) > end['seq']]
    step = ((min(later) if later else end['t']+1)-end['t'])/(more+1)
    for r in rows.values():
        for e in r:
            if e.get('seq', 0) > end['seq']: e['seq'] += more
    new = []
    for k in range(want-have):
        name = f'输出/片段{have+k:04}.txt'; s, t = json.loads(json.dumps(start)), dict(end)
        s.update(t=end['t']+step*(2*k+1), seq=end['seq']+2*k+1, id=name, path=name); s['args'] = dict(s['args'], path=name)
        t.update(t=end['t']+step*(2*k+2), seq=end['seq']+2*k+2, id=name); new += [s, t]
    rows[job][at+1:at+1] = new
    for f, r in rows.items(): f.write_bytes(''.join(json.dumps(e, ensure_ascii=False)+'\n' for e in r).encode('utf-8'))
    bridge = Bridge(lambda _: None)
    try:
        bridge.select(str(folder), False); return bridge.snapshot(True)
    finally:
        bridge.stop()
        if bridge.lock: bridge.lock.close()


def main():
    root=Path(sys.argv[1]).resolve()
    first=make(root/'镜头练习',[
        dict(run=[[sys.executable,'.creator/kit/tool.py','ask','reviewer','先帮我看一遍开场的分镜，有没有**跳轴**？'],[sys.executable,'.creator/kit/tool.py','ask','owner','开场这段用近景，还是用全景？']],say='在等你确定**开场景别**。'),
        dict(write={'镜头说明.txt':'根据答复整理开场镜头。'},sleep=8,say='**镜头说明**已经写好，用的是 `镜头说明.txt`，镜头_01_A.mov 和 *.txt 原样。\n\n| 镜头 | A机 | B机 | C机 |\n|---|---|---|---|\n| 1 | A001_C002_0101XY_V02_FINAL.MOV | B001_C002_0101XY_V02_FINAL.MOV | C001_C002_0101XY_V02_FINAL.MOV |\n| 2 | 近景 | 近景 | 近景 |')],team=True)
    add_media(root/'镜头练习')
    # 第二个是刚建好、还没人说过话的空项目。
    second=make(root/'新项目',[dict(say='收到。')],ask=False)
    started=time.perf_counter()
    # 第三个是压力项目：Viola先对你连发 40 条（一屏几十个头像）、对组员说 10 条（默认不显示），再有 5000 个文件（很长的干活记录）：真写 200 个，其余由 pad 补上，慢机器上也只要一两分钟。
    tells=[[sys.executable,'.creator/kit/tool.py','tell','owner',TELLS[i]] for i in range(40)]
    tells+=[[sys.executable,'.creator/kit/tool.py','tell','reviewer',f'第 {i+1} 组片段请你抽查一下。'] for i in range(10)]
    # CREATOR_FIXTURES_NO_STRESS=1：不建压力项目（只看某一页的自查用不到它，机器忙时它要一百多秒，会撞上假底座的时限）
    third=None if os.environ.get('CREATOR_FIXTURES_NO_STRESS')=='1' else make(root/'资料笔记',[dict(run=tells,write={f'输出/片段{i:04}.txt':'' for i in range(200)},say='五千次文件写入已完成。')],team=True)
    if third: third=pad(root/'资料笔记',200,5000)
    manifest=dict(recents=[dict(folder=s['folder'],name=s['name'],latest=s['latest']) for s in (first,second,third) if s],
                  longTimelineCount=len(third['timeline']) if third else 0,longPrepareSeconds=time.perf_counter()-started)
    save(root/'fixtures.json',manifest)
    print(json.dumps(dict(projects=3,longTimelineCount=manifest['longTimelineCount'],longPrepareSeconds=manifest['longPrepareSeconds'])))


if __name__=='__main__':main()
