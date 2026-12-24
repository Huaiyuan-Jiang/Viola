"""剪辑页「音频」那一栏里的自带音效：列出来、试听、放进项目。合成和存文件用的是成员 sfx get 的同一份（main.made）。
试听只把声音交给页面，不往项目里写；点了放进时间线才写 素材/音效/。"""
import base64

from . import freesound as fs
from . import synth
from .main import made

NO_NUMPY = '自带音效要用的组件不在，这次用不了。重新解压一次安装包就会有。'
GONE = '没有找到这个音效，重新打开这一栏再选。'


def reply(folder, edit):
    """页面的一次请求。edit：action 是 list（全部）、hear（听 id 这一个）、take（把 id 放进项目）。做不成的回 message，一句给用户看的话。"""
    action = edit.get('action')
    if synth.np is None:
        return dict(message=NO_NUMPY)
    if action == 'list':
        return dict(sounds=[{k: row[k] for k in ('id', 'name', 'cat', 'seconds')} for row in map(synth.lookup, synth.IDS)])
    row = synth.lookup(str(edit.get('id') or ''))
    if not row:
        return dict(message=GONE)
    if action == 'hear':
        return dict(wav=base64.b64encode(synth.wav_bytes(synth.render(row['id']))).decode('ascii'))
    if action == 'take':
        try:
            rel, seconds, _loud, volume = made(folder, row)
        except fs.Bad as error:
            return dict(message=f'「{row["name"]}」没放成：{str(error).rstrip("。")}。')
        except OSError:
            return dict(message=f'「{row["name"]}」没放成，项目文件夹写不进去。看看磁盘是不是满了，再点一次。')
        return dict(rel=rel, seconds=seconds, volume=volume, name=row['name'])
    return dict(message=GONE)
