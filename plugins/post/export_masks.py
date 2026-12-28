"""导出前复用取图的遮挡判断。输入是展开转场、画中画和倒放后的实际片段。"""
import json
import sys
from pathlib import Path

from . import masked


def check(work, rows):
    for rel, lo, hi in dict.fromkeys(map(tuple, rows)):
        if not rel:
            continue
        rel = (work / rel).resolve().relative_to(work).as_posix()
        name = masked._name(rel)
        if name:
            spec = masked._spec(work, name)
            backgrounds = masked.backgrounds(spec)
            for bg in backgrounds:
                label = f"后期/{name} 的背景 {bg.get('source') or bg['file']}"
                start = float(bg.get('start', 0))
                film, at, names = masked.safe(work, bg['file'], start, float(bg['seconds']), label)
                if film != bg['file'] or at != start or bg.get('sha256') and masked._sha(work / film) != bg['sha256']:
                    return f'{label} 的版本或遮挡已改变（{"、".join(names) or film}），请重新合成后再导出。'
        # 其它后期、母版、并排、截帧也可能含第二份素材。
        film, at, names = masked.safe(work, rel, lo, max(.001, hi - lo), '导出')
        if film.casefold() != rel.casefold() or at != lo:
            return f'{rel} 第 {lo:g} 秒起没有带上 {"、".join(names)}，请换用 {film} 后再导出。'
    return ''


if __name__ == '__main__':
    try:
        print(check(Path(sys.argv[1]).resolve(), json.load(sys.stdin.buffer)))
    except (*masked.BROKEN, OverflowError) as error:
        print(f'导出前无法确认遮挡，请检查后期记录。{error}')
