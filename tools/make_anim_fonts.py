"""给「图形动画」模板做随软件带的中文字体：Noto Sans SC 可变字体（SIL OFL 1.1）做成常规（400）和粗体（700）两份静态字体，
只留 GB2312 一二级汉字（6763 个）、ASCII 和常用中文标点，再写一份字表（检查时查缺字用）和一份字宽表（每个字的真实步进宽，按字号算，
折行和逐字出来的蒙版按它算）。只在打包的机器上跑，要 fontTools（MIT）：
    python -B tools/make_anim_fonts.py NotoSansSC-VF.ttf
输出到 plugins/anim/vendor/thorvg/：NotoSansSC-Regular.ttf、NotoSansSC-Bold.ttf、NotoSansSC-字表.txt、NotoSansSC-字宽.json。
原字体从 https://github.com/notofonts/noto-cjk 取。"""
import hashlib
import json
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

OUT = Path(__file__).resolve().parents[1] / 'plugins' / 'anim' / 'vendor' / 'thorvg'
PUNCT = '，。、；：？！“”‘’（）《》〈〉【】「」『』—…·～￥％℃°×÷±→←↑↓●○■□▲△★☆①②③④⑤⑥⑦⑧⑨⑩'


def chars():
    out = set(chr(c) for c in range(0x20, 0x7f)) | set(PUNCT)
    for hi in range(0xB0, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                out.add(bytes([hi, lo]).decode('gb2312'))
            except UnicodeDecodeError:
                pass
    return ''.join(sorted(out))


def rename(font, style):
    """静态化以后字体名里的字重还写着可变字体的默认（Regular）：粗体那份改成 Bold。"""
    name = font['name']
    for rec in list(name.names):
        if rec.nameID == 2:
            name.setName(style, 2, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID == 4:
            name.setName(f'Noto Sans SC {style}', 4, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID == 6:
            name.setName(f'NotoSansSC-{style}', 6, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID in (16, 17, 25):
            name.removeNames(nameID=rec.nameID)
    if style == 'Bold':
        font['OS/2'].usWeightClass = 700
        font['OS/2'].fsSelection = (font['OS/2'].fsSelection | 0x20) & ~0x40   # BOLD，不是 REGULAR
        font['head'].macStyle |= 1


def widths(font, text):
    """每个字的步进宽（按字号的几倍算，保留 3 位）。"""
    cmap, hmtx, em = font.getBestCmap(), font['hmtx'], font['head'].unitsPerEm
    return {ch: round(hmtx[cmap[ord(ch)]][0] / em, 3) for ch in text if ord(ch) in cmap}


def main(src):
    text = chars()
    table = {}
    for weight, style in ((400, 'Regular'), (700, 'Bold')):
        font = instancer.instantiateVariableFont(TTFont(src), {'wght': weight})
        opts = subset.Options()
        opts.layout_features = ['*']
        opts.hinting = False
        opts.name_IDs = ['*']   # 留着字体名和版权、许可那几条
        sub = subset.Subsetter(opts)
        sub.populate(text=text)
        sub.subset(font)
        rename(font, style)
        path = OUT / f'NotoSansSC-{style}.ttf'
        font.save(path)
        table[style.lower()] = widths(TTFont(path), text)
        print(path.name, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
    (OUT / 'NotoSansSC-字表.txt').write_text(text, encoding='utf-8')
    (OUT / 'NotoSansSC-字宽.json').write_text(json.dumps(table, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print('字表', len(text), '个字；原字体 sha256', hashlib.sha256(Path(src).read_bytes()).hexdigest())


if __name__ == '__main__':
    main(sys.argv[1])
