"""后期活交付时的检查：成片有没有过软件的后期检查，检查以后成片、原片、意图、换成的声音有没有再变。

真正逐帧比画面和声音的是软件里的后期检查（成员用小工具 post check 跑）。它查完把结论记在用户文件夹（CREATOR_USER_DIR）里的
后期验收/ 下，项目里的东西写不到那里；项目里的 检查.json 是给成员看的副本，谁都能改，这里不认。
这里只核对那份记录还算不算数（每个文件现在的指纹都要和记录里的一样），然后把它没过的那几条（哪一帧、哪一处）原样交回去，门槛和算法不在这里。
"""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def record_path(work, job):
    """和后期检查写的位置一样：用户文件夹/后期验收/<项目路径的指纹>/<活>.json。"""
    top = os.environ.get('CREATOR_USER_DIR', '').strip()
    if not top:
        return None
    key = hashlib.sha256(os.path.normcase(str(Path(work).resolve())).encode('utf-8')).hexdigest()[:16]
    return Path(top) / '后期验收' / key / f'{job}.json'


def inside(work, rel):
    """活.json 里写的路径：按真实路径在项目文件夹里才读，不然给 None。"""
    top = Path(work).resolve()
    path = (top / str(rel)).resolve()
    return path if top in path.parents else None


def judge(work, folder):
    """一件活：(没过的原因们, 给用户看的一句话, 对比图)。"""
    name = folder.name
    again = '要重新查一遍才算数'
    try:
        spec_bytes = (folder / '活.json').read_bytes()
        spec = json.loads(spec_bytes.decode('utf-8-sig'))
        src = spec['source']
    except (OSError, ValueError, KeyError, TypeError):
        return [f'后期/{name} 的 活.json 读不出来，可能被手动改坏了：这次后期要从头重新开一次。'], '活.json 读不出来', None
    if spec.get('auto') is True:   # 软件把前面几件打码合在一起、给后面的后期当素材的那份：它自己不算一件后期，用它的那件会照常查
        return [], '软件合的底，不用查', None
    output = folder / '成片.mp4'
    if not output.is_file():
        return [], '还没有成片，这次不查', None
    place = record_path(work, name)
    if place is None:
        return [f'后期/{name}：读不到软件记下的检查结果，这次只能判没过。'], '读不到验收记录', None
    try:
        got = json.loads(place.read_text(encoding='utf-8'))
        if got.get('kind') != 'creator.post.verdict' or got.get('version') != 1 or got.get('job') != name:
            raise ValueError
    except (OSError, ValueError, AttributeError):
        return [f'后期/{name} 的成片还没经过软件的后期检查。'], '没查过', None
    problems = []
    if got.get('output_sha256') != digest(output):
        problems.append(f'后期/{name} 的成片在检查以后又改过，{again}。')
    if got.get('spec_sha256') != hashlib.sha256(spec_bytes).hexdigest():
        problems.append(f'后期/{name} 的 活.json 在检查以后被改过（这份文件记着说好要改哪里）：说好的要求要换，就从头重新开一次后期。')
    source = inside(work, src.get('file', ''))
    now = digest(source) if source and source.is_file() else None
    if not now or now != src.get('sha256') or now != got.get('source_sha256'):
        problems.append(f'后期/{name} 的原片 {src.get("file")} 不在了、在项目外面或被改过：后期只能出新的成片，原片要保持原样。')
    if pair := got.get('layer_pair'):
        layer = inside(folder, pair['name'])
        if not layer or not layer.is_file() or digest(layer) != pair['layer']:
            problems.append(f'后期/{name} 的人物层与预览不配套，请重新抠像。')
    sound = (spec.get('intent') or {}).get('sound') or {}
    if sound.get('mode') == '换成':
        file = inside(work, sound.get('file', ''))
        if not file or not file.is_file() or digest(file) != got.get('sound_sha256') or (sound.get('sha256') and sound['sha256'] != got.get('sound_sha256')):
            problems.append(f'后期/{name} 换成的声音文件 {sound.get("file")} 在检查以后被换过或不在了，{again}。')
    if not problems and not got.get('passed'):
        problems += [f'后期/{name}：{p}' for p in got.get('problems', []) if isinstance(p, str)] or [f'后期/{name} 的后期检查没过。']
    image = folder / '检查' / '对比.jpg'
    shown = image if image.is_file() and got.get('image_sha256') and digest(image) == got['image_sha256'] else None   # 只给这次检查自己出的那张图
    return problems, '过了' if not problems else f'{len(problems)} 处没过', shown


def main():
    with open(os.environ['CHECK_INPUT'], encoding='utf-8-sig') as f:
        given = json.load(f)
    out, work = Path(os.environ['CHECK_OUTPUT']), Path(given['work'])
    home = (work / '后期').resolve()
    folders = []
    for file in given.get('files', []):
        folder = Path(file).resolve().parent
        if folder.parent == home and folder not in folders:
            folders.append(folder)
    problems, evidence = [], []
    for folder in folders:
        mine, said, image = judge(work, folder)
        problems += mine
        evidence.append(dict(label=f'后期/{folder.name}', value=said))
        if mine and image and image.stat().st_size <= 5_000_000 and len(evidence) < 9:
            copy = f'对比_{len(evidence)}.jpg'
            shutil.copyfile(image, out / copy)
            evidence.append(dict(label=f'后期/{folder.name} 的放大对比（每行左边原片、右边成片）', image=copy))
    (out / 'result.json').write_text(json.dumps(dict(passed=not problems, problems=problems[:10], evidence=evidence[:10]), ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    sys.exit(main())
