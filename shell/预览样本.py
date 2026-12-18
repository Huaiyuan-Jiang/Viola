"""预览自查用的样本项目：python -B 预览样本.py <检查目录>。用核心的假底座建一个项目「预览练习」，放进每种文件各一个（图、视频、音频、看不了的、很大的日志），
假 AI 回一句话，里面用几种写法提到这些文件（代码样式、紧贴中文、Markdown 链接、带空格括号、盘符开头），还有不该认成文件的字（不存在的、Node.js、网址、项目外的路径），
并写出一份 Markdown 交付说明和一份字幕。写 fixtures.json（最近项目只有这一个）和 预览样本.json（窗口检查要对的答案）。不起真模型、不编码视频。"""
import json
import math
import shutil
import struct
import sys
import wave
from pathlib import Path

from fixtures import make, png

HERE = Path(__file__).resolve().parent


def tone(path, seconds=3, rate=22050):
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b''.join(struct.pack('<h', int(9000 * math.sin(2 * math.pi * 440 * i / rate) * min(1, i / 2000, (seconds * rate - i) / 2000))) for i in range(seconds * rate)))


def main():
    root = Path(sys.argv[1]).resolve()
    folder = root / '预览练习'
    outside = root / '别的地方' / '出片' / '粗剪_v1.mp4'
    outside.parent.mkdir(parents=True, exist_ok=True); outside.write_bytes(b'not ours')
    for d in ['素材', '出片', '声音', '日志']: (folder / d).mkdir(parents=True, exist_ok=True)
    png(folder / '素材' / '封面.png', 640, 360)
    shutil.copyfile(HERE / 'tests' / '看片样片' / '样片.mp4', folder / '出片' / '粗剪_v1.mp4')
    tone(folder / '声音' / '旁白 (试读).wav')
    (folder / '海报.psd').write_bytes(bytes(range(256)) * 16)
    (folder / '快捷方式.lnk').write_bytes(b'L\x00\x00\x00' + bytes(76))   # 快捷方式：打开的是它指着的东西，软件不替你打开
    line = '00:00:01.000 渲染第 {} 帧，用了 16 毫秒，一切正常。\n'
    (folder / '日志' / '渲染日志.log').write_text(''.join(line.format(i) for i in range(40000)), encoding='utf-8')
    cover = folder / '素材' / '封面.png'
    md = '\n'.join([
        '# 交付说明', '', '这一版的**粗剪**已经可以看了，下面是要你确认的几件事。', '',
        '## 文件', '', '- 成片：`../出片/粗剪_v1.mp4`', '- 字幕：[开场字幕](../字幕/开场.srt)', '- 封面：', '', '![封面](../素材/封面.png)', '',
        '## 还要确认', '', '| 项目 | 现在 | 要你定 |', '|---|---|---|', '| 片长 | 4 秒 | 要不要再短一点 |', '| 字幕 | 白字黑边 | 字号合不合适 |', '',
        '> 网上的参考图不自动加载：![参考](https://example.invalid/ref.png)', '', '<script>alert("不会执行")</script>', '',
        '```', 'ffmpeg -i 出片/粗剪_v1.mp4 -f null -', '```', ''])
    srt = '1\n00:00:01,000 --> 00:00:02,500\n大家好，这是开场。\n\n2\n00:00:02,500 --> 00:00:04,000\n今天讲怎么剪口播。\n'
    say = '\n'.join([
        '都整理好了：', '',
        '- 交付说明写在 `文稿/交付说明.md`', '- 字幕已保存为字幕/开场.srt，请查看', '- 粗剪在[这里](出片/粗剪_v1.mp4)，旁白是 声音/旁白 (试读).wav',
        '- 封面：' + str(cover), '- 海报.psd 我没动；片头 出片/不存在.mov 还没做', '- 渲染日志在 日志/渲染日志.log',
        '- 参考的是 Node.js 的写法，见 https://example.com/出片/粗剪_v1.mp4', '- 项目外的 ' + str(outside) + ' 没碰'])
    snap = make(folder, [dict(write={'文稿/交付说明.md': md, '字幕/开场.srt': srt}, say=say)])
    # 像 Windows 记事本那样用 \r\n 换行（标题、列表照样要认得出）
    (folder / '文稿' / '交付说明.md').write_bytes(md.replace('\n', '\r\n').encode('utf-8'))
    (root / 'fixtures.json').write_text(json.dumps(dict(recents=[dict(folder=snap['folder'], name=snap['name'], latest=snap['latest'])]), ensure_ascii=False), encoding='utf-8')
    want = dict(folder=snap['folder'], links={'文稿/交付说明.md': '文稿/交付说明.md', '字幕/开场.srt': '字幕/开场.srt', '这里（出片/粗剪_v1.mp4）': '出片/粗剪_v1.mp4',
                                              '声音/旁白 (试读).wav': '声音/旁白 (试读).wav', str(cover): '素材/封面.png', '海报.psd': '海报.psd', '日志/渲染日志.log': '日志/渲染日志.log'},
                not_links=['出片/不存在.mov', 'Node.js', 'https://example.com/出片/粗剪_v1.mp4', str(outside)])
    (root / '预览样本.json').write_text(json.dumps(want, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(dict(folder=snap['folder']), ensure_ascii=False))


if __name__ == '__main__':
    main()
