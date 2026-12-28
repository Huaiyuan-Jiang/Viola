"""feishu：飞书收发。命令：发话、发文件、取附件、读话、云文档。发给真人的动作要确认参数，并且会话要在允许名单里。"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import net
from .net import Bad

USAGE = ('用法：feishu 发话 会话号 "文字" [--file 文字文件] [--long] [--max 最多几字] [--confirm-send]；feishu 发文件 会话号 文件 [--confirm-send]；'
         'feishu 取附件 消息号 [--key 资源编号] [--out 文件夹]；feishu 读话 会话号 [--n 条数]；feishu 云文档 文件 [--name 名字] [--folder 文件夹] [--confirm-send]。'
         '不带 --confirm-send 只预览，不会真发。')
LIMIT = 200              # 去掉链接和空白后最多这么多字
DIRECT_MB = 30           # 飞书发文件消息的上限
IMAGE_MB = 10            # 飞书图片上限
SINGLE_UPLOAD = 20 * 1024 * 1024   # 云空间一次传完的上限，再大走分片
CHUNK = 6000             # 长文按段落切，每条最多这么多字
POLICY = Path('飞书') / '允许名单.json'
RECEIPTS = Path('feishu') / '发话回执.jsonl'   # 在这件活的草稿夹里：交片核对按它重数发了几条、各几字
SAVE_TO = Path('素材') / '飞书'
BJ = timezone(timedelta(hours=8))
CHAT = re.compile(r'(oc|ou|on)_[A-Za-z0-9]+')
URL = re.compile(r'https?://\S+')
IMAGES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'}
FILE_TYPES = {'.pdf': 'pdf', '.doc': 'doc', '.docx': 'doc', '.xls': 'xls', '.xlsx': 'xls', '.ppt': 'ppt', '.pptx': 'ppt'}
ID_TYPES = {'oc': 'chat_id', 'ou': 'open_id', 'on': 'union_id'}
DEVICE = re.compile(r'(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])(\..*)?', re.I)   # Windows 的设备名，带不带扩展名都是：写进去不是写文件
UNREADABLE = (KeyError, TypeError, AttributeError, ValueError, RecursionError)   # 飞书回的内容形状不对


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'不认识这些参数或写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='feishu', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    s = sub.add_parser('发话', add_help=False)
    s.add_argument('chat')
    s.add_argument('text', nargs='?', default='')
    s.add_argument('--file', default='')
    s.add_argument('--long', action='store_true')
    s.add_argument('--max', type=int, default=0)
    s.add_argument('--confirm-send', action='store_true')
    s = sub.add_parser('发文件', add_help=False)
    s.add_argument('chat')
    s.add_argument('path')
    s.add_argument('--confirm-send', action='store_true')
    s = sub.add_parser('取附件', add_help=False)
    s.add_argument('message')
    s.add_argument('--key', default='')
    s.add_argument('--out', default='')
    s = sub.add_parser('读话', add_help=False)
    s.add_argument('chat')
    s.add_argument('--n', type=int, default=20)
    s = sub.add_parser('云文档', add_help=False)
    s.add_argument('path')
    s.add_argument('--name', default='')
    s.add_argument('--folder', default='')
    s.add_argument('--confirm-send', action='store_true')
    return p


def inside(work, raw, what):
    """路径要在项目文件夹里：免得成员把项目外的东西发出去或写到项目外。"""
    path = Path(raw)
    path = (path if path.is_absolute() else work / path).resolve()
    root = work.resolve()
    if root != path and root not in path.parents:
        raise Bad(f'{what}要在项目文件夹里面：{raw}。先把它复制进项目再用。')
    if any(part.startswith('.') for part in path.relative_to(root).parts):
        raise Bad(f'{what}不能放在 .creator 这类点开头的内部文件夹里：{raw}。放进项目的普通文件夹再用。')
    return path


def policy(work, user_dir):
    """允许名单：只读用户文件夹里的那一份。项目里的成员写得进去，认了就等于成员自己给自己放行，所以不认。回 ({会话号: 名字}, 云空间文件夹)。
    格式 {"会话": ["oc_xxx", {"id": "oc_yyy", "name": "某群"}], "云空间文件夹": "文件夹编号"}。"""
    chats, folder = {}, ''
    places = [Path(user_dir) / POLICY] if user_dir else []
    for path in places:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            rows = data.get('会话', [])
            assert isinstance(rows, list)
            for row in rows:
                cid, name = (row, '') if isinstance(row, str) else (row['id'], row.get('name', ''))
                assert isinstance(cid, str) and CHAT.fullmatch(cid)
                chats.setdefault(cid, name)
            if isinstance(data.get('云空间文件夹'), str) and not folder:
                folder = data['云空间文件夹'].strip()
                folder = folder if re.fullmatch(r'[A-Za-z0-9_-]{1,80}', folder) else ''   # not a folder number (empty, the README's placeholder, a path): the cloud commands say there is none, text sending is not touched
        except (ValueError, KeyError, AttributeError, AssertionError, TypeError, RecursionError):
            raise Bad(f'允许名单 {path.name} 读不出来，没有发。要写成 {{"会话": ["oc_群号", {{"id": "oc_另一个群", "name": "备注"}}], "云空间文件夹": "文件夹编号"}}。')
    return chats, folder


def gate(chat, chats, confirm, what):
    """回 (放行?, 话)。不放行时话就是回给成员的整句。"""
    if not CHAT.fullmatch(chat):
        raise Bad('会话号要是 oc_ 开头的群号，或 ou_ 开头的用户号。用 feishu 读话 或让用户给你。')
    if chat not in chats:
        return False, (f'没有发。会话 {chat} 不在允许名单里，名单以外的会话一律不发（就算带了 --confirm-send）。'
                       f'要发给它，请用户在用户文件夹里的 {POLICY.as_posix()} 写好（项目里的那份不认，成员自己写不进去）。预览：{what}')
    if not confirm:
        who = f'「{chats[chat]}」（{chat}）' if chats[chat] else chat
        return False, f'预览，还没发。会发给 {who}：{what}\n确认无误后，原命令加上 --confirm-send 才会真发。'
    return True, ''


def text_len(text):
    return len(re.sub(r'\s+', '', URL.sub('', text)))


def chunks(text):
    out, cur = [], ''
    for para in text.split('\n\n'):
        if cur and len(cur) + len(para) > CHUNK:
            out.append(cur)
            cur = ''
        while len(para) > CHUNK:
            out.append(para[:CHUNK])
            para = para[CHUNK:]
        cur += ('\n\n' if cur else '') + para
    return out + [cur] if cur else out


def post_message(client, chat, kind, content):
    data = client.call('POST', '/im/v1/messages', query={'receive_id_type': ID_TYPES[chat[:2]]},
                       body={'receive_id': chat, 'msg_type': kind, 'content': json.dumps(content, ensure_ascii=False)})
    return data.get('message_id', '')


def receipts(work, scratch):
    """这件活的发话回执放在项目的草稿夹里，解析后必须还在项目里。"""
    root = Path(work).resolve()
    path = (root / (scratch or '.creator/scratch') / RECEIPTS).resolve()
    if not path.is_relative_to(root):
        raise OSError('回执位置不在项目里')
    return path


def counts(text):
    """Every way a member may have counted one message: without links and spaces, as it is, without links only."""
    bare = URL.sub('', text)
    return sorted({text_len(text), len(text), len(text.strip()), len(bare), len(bare.strip()), len(re.sub(r'\s+', '', text))})


def keep(work, scratch, chat, ids, text, job=None):
    """发出去的每一次记一行回执：哪件活、时刻、会话、消息号、几种数法的字数、开头几个字。不记全文。
    交片核对只取同一件活的回执。记不下不影响已经发出的消息。"""
    try:
        path = receipts(work, scratch)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(dict(job=job, t=time.time(), chat=chat, ids=ids, chars=text_len(text), total=len(text), counts=counts(text),
                                    head=text[:12]), ensure_ascii=False) + '\n')
        return ''
    except OSError:
        return '这次的发送回执没记下来，交片时核不了发了几条，回话里照上面的消息号写。'


ASKED = re.compile(r'(?:不超过|不多于|不要超过|别超过|最多|至多|限|控制在|可以到|放宽到|改成|放到)\s*([0-9]{1,4})\s*个?字|([0-9]{1,4})\s*个?字(?:以内|之内|以下|内)')
MESSAGE = re.compile(r'(?:消息|私聊|摘要|一句话|一两句|一条|这条|飞书|发话|通知)$')   # the thing limited is the message itself
ABOUT = re.compile(r'飞书|私聊|发话|消息|摘要|发群|群里')
OTHER = re.compile(r'(?:文案|简介|稿|字幕|标题|封面|每行|一行|文档|正文|文章|脚本|说明|报告|日报|详细版|全文)$')   # a number that limits something else


def asked_limit(words):
    """用户说到飞书消息字数的话，按出现先后读。回 (拿得准的上限, 拿不准的提到)，各是 (几字, 原话) 或 None。
    拿得准：被限的那个名词就是这条消息（「N 字的……摘要」「飞书消息不超过 N 字」，或前一小句以「消息、一句话」收尾）；
    文案、简介、稿子、字幕这类紧挨着的数不算。前后说了两次取后说的。别的说到飞书又带字数的，只算拿不准。"""
    sure = hint = None
    for sentence in re.split(r'[。；;\n]', words or ''):
        parts = re.split(r'[，,]', sentence)
        for i, part in enumerate(parts):
            for m in ASKED.finditer(part):
                value = int(m.group(1) or m.group(2))
                if value <= 0:
                    continue
                before = re.sub(r'\s+', '', part[:m.start()])
                after = re.match(r'\s*的([^加和及、（(]{1,15})', part[m.end():])
                named = MESSAGE.search(re.sub(r'\s+', '', after.group(1))) if after else None
                lead = not before and i and MESSAGE.search(re.sub(r'\s+', '', parts[i - 1])) and ABOUT.search(sentence)
                if named or MESSAGE.search(before) or lead:
                    sure = (value, m.group(0).strip())
                elif ABOUT.search(sentence) and not OTHER.search(before) and not (after and OTHER.search(re.sub(r'\s+', '', after.group(1)))) \
                        and not (not before and i and OTHER.search(re.sub(r'\s+', '', parts[i - 1]))):
                    hint = (value, m.group(0).strip())
    return sure, hint


def say(a, work, user_dir, client, scratch='', heard='', job=None):
    try:
        text = Path(inside(work, a.file, '文字文件')).read_text(encoding='utf-8-sig') if a.file else a.text
    except UnicodeDecodeError:
        raise Bad('文字文件不是 UTF-8 编码（可能是 GBK 或别的编码），读不了，没有发。用「文本编辑」打开它，如果顶部菜单「格式」里有「制作纯文本」就先点一下，再按 UTF-8 编码重新保存后重试。' if sys.platform == 'darwin' else
                  '文字文件不是 UTF-8 的文字（也许是 GBK 或别的编码），读不了，没有发。用记事本打开，另存为 UTF-8 再试。') from None
    text = text.strip()
    if not text:
        raise Bad('没有要发的字。把文字写在命令里，或用 --file 指一个文字文件。')
    n, (asked, aside) = text_len(text), asked_limit(heard)
    bound = min([x for x in (a.max, asked[0] if asked else 0) if x > 0], default=0)   # --max 只能更严，越不过用户说的；--long 也越不过
    both = (f'不算链接和空格 {n} 字（算上链接 {len(text)} 字）' if URL.search(text) else f' {n} 字（不算空格）')   # 链接另算；没有链接只写一个数
    if bound and n > bound:
        why = f'用户说了「{asked[1]}」' if asked and asked[0] == bound else f'--max 写的是 {bound} 字'
        return (f'没有发。这条{both}，{why}，多了 {n - bound} 字。删到不算链接 {bound} 字以内再发：只留结果、链接、要对方定的事，'
                '先数好再发，别发了再改。'), 1
    if n > LIMIT and not a.long:   # 原来的 200 字规矩照旧，读出来的上限只会更严
        return (f'没有发。这条有 {n} 字（不算链接和空白），超过 {LIMIT} 字。飞书里的话要一两句：只写结果、链接或文件、要对方定的事，'
                '清单放云文档或附件（feishu 云文档），消息里只给链接。想过之后确实是逐字稿、说明这类正文，再加 --long 重发。'), 1
    count = (f'这条{both}，上限 {bound} 字（不算链接）。' if bound else
             f'任务里提到过「{aside[1]}」，这条{both}。' if aside else
             f'这条{both}，上限 {LIMIT} 字（不算链接）。' if not a.long else '')
    chats, _ = policy(work, user_dir)
    parts = chunks(text) if a.long else [text]
    shown = text if len(text) <= 60 else text[:60] + '…'
    ok, word = gate(a.chat, chats, a.confirm_send, f'{len(text)} 字的文字「{shown}」' + (f'，分 {len(parts)} 条' if len(parts) > 1 else ''))
    if not ok:
        return word, (0 if a.chat in chats else 1)
    ids = []
    for part in parts:
        try:
            ids.append(post_message(client, a.chat, 'text', {'text': part}))
        except (Bad, *UNREADABLE) as error:
            if not ids:
                raise
            why = str(error) if isinstance(error, Bad) else '飞书回的内容读不懂'
            lost = keep(work, scratch, a.chat, ids, '\n\n'.join(parts[:len(ids)]), job)
            return (f'分 {len(parts)} 条发，已经发出了 {len(ids)} 条（消息号 {"、".join(ids)}），第 {len(ids) + 1} 到第 {len(parts)} 条没有发：{why}'
                    '\n不要整条重发，前面那几条会在群里重复一遍。把没发的那几段单独存成文字文件，用 --file 再发。' + lost), 1
    return f'已发出 {len(ids)} 条文字，消息号 {"、".join(ids)}。{count}' + keep(work, scratch, a.chat, ids, text, job), 0


def classify(path, size):
    """回 (上传类型, 消息类型)。"""
    ext = path.suffix.lower()
    if ext in IMAGES and size <= IMAGE_MB * 1024 * 1024:
        return 'image', 'image'
    if ext == '.mp4':
        return 'mp4', 'media'
    if ext == '.opus':
        return 'opus', 'audio'
    return FILE_TYPES.get(ext, 'stream'), 'file'


def upload_im(client, path, upload, kind):
    data = path.read_bytes()
    if kind == 'image':
        done = client.call('POST', '/im/v1/images', form=net.multipart({'image_type': 'message'}, ('image', path.name, data)))
        return done['image_key']
    done = client.call('POST', '/im/v1/files', form=net.multipart({'file_type': upload, 'file_name': path.name}, ('file', path.name, data)))
    return done['file_key']


def upload_drive(client, path, folder):
    """传进云空间的文件夹，回文件编号。20 MB 以内一次传完，更大的走分片。"""
    size = path.stat().st_size
    if size <= SINGLE_UPLOAD:
        done = client.call('POST', '/drive/v1/files/upload_all', form=net.multipart(
            {'file_name': path.name, 'parent_type': 'explorer', 'parent_node': folder, 'size': size}, ('file', path.name, path.read_bytes())))
        return done['file_token']
    start = client.call('POST', '/drive/v1/files/upload_prepare', body={'file_name': path.name, 'parent_type': 'explorer', 'parent_node': folder, 'size': size})
    block, count = start.get('block_size'), start.get('block_num')
    if (not all(isinstance(n, int) and not isinstance(n, bool) for n in (block, count)) or block <= 0
            or count != -(-size // block)):   # 飞书给的分片办法要和文件大小对得上：0、负数、十亿片这类照着传会卡死或把整个文件读进内存
        raise Bad('飞书给的分片上传办法和文件大小对不上，一片都没传，也没有发进会话。稍后再试。')
    with path.open('rb') as handle:
        for seq in range(start['block_num']):
            block = handle.read(start['block_size'])
            client.call('POST', '/drive/v1/files/upload_part', form=net.multipart(
                {'upload_id': start['upload_id'], 'seq': seq, 'size': len(block)}, ('file', path.name, block)))
    return client.call('POST', '/drive/v1/files/upload_finish', body={'upload_id': start['upload_id'], 'block_num': start['block_num']})['file_token']


def link_of(client, token, kind):
    metas = client.call('POST', '/drive/v1/metas/batch_query', body={'request_docs': [{'doc_token': token, 'doc_type': kind}], 'with_url': True}).get('metas') or []
    return (metas[0].get('url') if metas else '') or ''


def send_file(a, work, user_dir, client):
    path = inside(work, a.path, '要发的文件')
    if not path.is_file():
        raise Bad(f'找不到文件 {a.path}。')
    size = path.stat().st_size
    if not size:
        raise Bad(f'{path.name} 是空文件，飞书不收。')
    chats, folder = policy(work, user_dir)
    mb = size / 1024 / 1024
    big = size > DIRECT_MB * 1024 * 1024
    if big and not folder:
        raise Bad(f'{path.name} 有 {mb:.1f} MB，超过 {DIRECT_MB} MB，要先传到云空间再发链接，但没有云空间文件夹。请用户在 {POLICY.as_posix()} 里写 "云空间文件夹": "文件夹编号"。')
    upload, kind = ('drive', 'link') if big else classify(path, size)
    route = f'超过 {DIRECT_MB} MB，会先传到云空间再把链接发出去' if big else f'直接发，按{ {"image": "图片", "media": "视频", "audio": "语音", "file": "普通文件"}[kind] }发'
    ok, word = gate(a.chat, chats, a.confirm_send, f'文件 {path.name}（{mb:.1f} MB），{route}')
    if not ok:
        return word, (0 if a.chat in chats else 1)
    if big:
        token = upload_drive(client, path, folder)
        url = link_of(client, token, 'file')
        if not url:
            return (f'{path.name} 已传到云空间（文件编号 {token}），但没取到链接，所以没往会话里发。请用户在云空间文件夹里找到它手动分享，或稍后重试。'), 1
        mid = post_message(client, a.chat, 'text', {'text': f'{path.name}：{url}'})
        return f'{path.name} 有 {mb:.1f} MB，走的是云空间这条路：已传到云空间并把链接发进会话，消息号 {mid}。链接 {url}。', 0
    key = upload_im(client, path, upload, kind)
    content = {'image_key': key} if kind == 'image' else {'file_key': key}
    mid = post_message(client, a.chat, kind, content)
    label = {'image': '图片', 'media': '视频', 'audio': '语音', 'file': '普通文件'}[kind]
    return f'{path.name}（{mb:.1f} MB）走的是直接发送这条路，按{label}发出，消息号 {mid}。', 0


def safe_name(name):
    """收到的文件名（发消息的人起的）变成能放进文件夹的名字。Windows 的设备名（CON、NUL、COM1 这些，带扩展名也是）要躲开：往它们写不是写文件。"""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', str(name)).strip(' .') or 'file'
    return '_' + name if DEVICE.fullmatch(name) else name


def free_name(folder, name):
    """folder 里还没有的名字：name 已经有了（文件、文件夹、链接都算）就改成「名字 (2).扩展名」「名字 (3).扩展名」……"""
    target, n = folder / name, 2
    stem, suffix = Path(name).stem, Path(name).suffix
    while os.path.lexists(target):
        target, n = folder / f'{stem} ({n}){suffix}', n + 1
    return target


def resources(msg):
    """一条消息里能下载的东西：[(资源编号, 类型, 文件名)]。"""
    try:
        return resources_of(msg)
    except UNREADABLE:   # 消息里缺字段、字段不是想要的类型：当没有可下载的
        return []


def resources_of(msg):
    kind = msg.get('msg_type')
    try:
        content = json.loads(msg['body']['content'])
    except (KeyError, ValueError, TypeError, RecursionError):
        return []
    if not isinstance(content, dict):
        return []
    if kind == 'image':
        return [(content['image_key'], 'image', content['image_key'] + '.png')]
    if kind in ('file', 'audio', 'media'):
        name = content.get('file_name') or content['file_key'] + ('.opus' if kind == 'audio' else '.mp4' if kind == 'media' else '')
        return [(content['file_key'], 'file', name)]
    found = []
    if kind == 'post':
        post = content if 'content' in content else next(iter(content.values()), {})
        for para in post.get('content', []):
            for el in para:
                if el.get('tag') == 'img':
                    found.append((el['image_key'], 'image', el['image_key'] + '.png'))
                elif el.get('tag') == 'media':
                    found.append((el['file_key'], 'file', el['file_key'] + '.mp4'))
    return found


def fetch(a, work, client):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', a.message):
        raise Bad('消息号只能是字母、数字、下划线和横线（读话 里每条消息后面的那串，om_ 开头）。')
    out = inside(work, a.out or (SAVE_TO / safe_name(a.message)).as_posix(), '存放文件夹')   # the default place too: a link at 素材 or 素材/飞书 that leads out is followed here and refused
    items = (client.call('GET', f'/im/v1/messages/{a.message}').get('items') or [])
    if not items:
        raise Bad(f'没找到消息 {a.message}。核对消息号，并确认机器人在那个会话里。')
    found = resources(items[0])
    if a.key:
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', a.key):
            raise Bad('资源编号只能是字母、数字、下划线和横线（取附件前读话里给的 file_key、image_key）。')
        found = [r for r in found if r[0] == a.key]
    found = [r for r in found if re.fullmatch(r'[A-Za-z0-9_-]{1,80}', str(r[0]))]   # an address is never built from a key with anything else in it
    if not found:
        return f'消息 {a.message} 是 {items[0].get("msg_type")} 类型，里面没有可下载的文件、图片或语音' + (f'（或没有资源编号 {a.key}）' if a.key else '') + '。', 1
    out.mkdir(parents=True, exist_ok=True)
    saved = []
    for key, kind, name in found:
        data = client.call('GET', f'/im/v1/messages/{a.message}/resources/{key}', query={'type': kind})
        if '_raw' not in data:
            raise Bad('飞书没有给出文件内容。可能超过 100 MB（这个插件还不分段下载），请用户直接从飞书里下载。')
        target = free_name(out, safe_name(name))   # 名字是发消息的人起的：和文件夹里已有的同名时另起一个名字，不盖掉项目里原有的文件
        if os.path.islink(target) or getattr(os.path, 'isjunction', lambda p: False)(target) or target.resolve().parent != out.resolve():
            raise Bad(f'{target.name} 是一个指到别处的链接，没有往里写。请用户把它删掉再取。')   # a link a member put there would carry the file out of the project
        with open(target, 'xb') as handle:   # 只新建：刚好有人同时放进同名文件也不盖
            handle.write(data['_raw'])
        saved.append(target.relative_to(work.resolve()).as_posix() if work.resolve() in target.parents else str(target))
    return f'下好了 {len(saved)} 个：' + '、'.join(saved) + '。', 0


def plain(msg):
    """消息里的文字；富文本拼成一段。"""
    try:
        content = json.loads(msg['body']['content'])
    except (KeyError, ValueError, TypeError, RecursionError):
        return ''
    if not isinstance(content, dict):
        return ''
    kind = msg.get('msg_type')
    if kind == 'text':
        return content.get('text', '')
    if kind == 'post':
        post = content if 'content' in content else next(iter(content.values()), {})
        lines = [post['title']] if post.get('title') else []
        lines += [''.join(el.get('text', '') for el in para if el.get('tag') in ('text', 'a')) for para in post.get('content', [])]
        return '\n'.join(lines)
    return ''


def read_chat(a, client):
    if not CHAT.fullmatch(a.chat) or a.chat[:2] != 'oc':
        raise Bad('读话要给 oc_ 开头的会话号。')
    n = max(1, min(a.n, 200))
    got, token, seen = [], '', set()
    for _ in range(n // 10 + 5):   # 飞书一直说「还有」却不给东西、翻页号转圈时，翻几页就停，不一直翻下去
        if len(got) >= n:
            break
        query = {'container_id_type': 'chat', 'container_id': a.chat, 'sort_type': 'ByCreateTimeDesc', 'page_size': min(50, n - len(got))}
        if token:
            query['page_token'] = token
        data = client.call('GET', '/im/v1/messages', query=query)
        items = data.get('items')
        got += [m for m in (items if isinstance(items, list) else []) if isinstance(m, dict) and not m.get('deleted')]
        token = data.get('page_token', '')
        if not data.get('has_more') or not token or not isinstance(token, str) or token in seen:
            break
        seen.add(token)
    if not got:
        return '这个会话里没有读到消息。可能真的没有，也可能机器人没有「读取群里所有消息」的权限（im:message.group_msg）。', 0
    lines = []
    for m in reversed([m for m in got[:n] if isinstance(m, dict)]):
        try:
            when = datetime.fromtimestamp(int(m['create_time']) / 1000, BJ).strftime('%Y-%m-%d %H:%M')
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            when = '时间不明'
        who = m.get('sender') if isinstance(m.get('sender'), dict) else {}
        try:
            body = plain(m).replace('\n', ' / ')
        except UNREADABLE:
            body = ''
        attach = [f'{name}（{kind}）' for _, kind, name in resources(m)]
        tail = ('  附件：' + '、'.join(attach)) if attach else ''
        lines.append(f'{when}（北京时间） {who.get("sender_type", "?")}:{who.get("id", "?")} [{m.get("msg_type")}] 消息号 {m.get("message_id", "?")}  {body}{tail}')
    return f'最近 {len(lines)} 条，旧的在前：\n' + '\n'.join(lines), 0


def cloud_doc(a, work, user_dir, client):
    path = inside(work, a.path, '要传的文件')
    if not path.is_file() or not path.stat().st_size:
        raise Bad(f'找不到文件 {a.path}，或者它是空的。')
    folder = policy(work, user_dir)[1]
    if not folder:
        raise Bad(f'没有云空间文件夹。请用户在用户文件夹的 {POLICY.as_posix()} 里写 "云空间文件夹": "文件夹编号"（传到哪里只由用户定，命令里的 --folder 不能自己指定）。')
    if a.folder and a.folder != folder:
        raise Bad(f'--folder 写的 {a.folder} 不是用户在 {POLICY.as_posix()} 里指定的那个云空间文件夹，不传。传到哪里只由用户定；不写 --folder 就传到用户指定的那个。')
    if not a.confirm_send:
        return f'预览，还没传。会把 {path.name}（{path.stat().st_size / 1048576:.1f} MB）传到飞书云空间文件夹 {folder}。传上去的东西云空间里有权限的人都看得到。确认无误后，原命令加上 --confirm-send 才会真传。', 0
    if path.suffix.lower() == '.md':
        if path.stat().st_size > SINGLE_UPLOAD:
            raise Bad('Markdown 超过 20 MB，转不成云文档。先拆开，或当普通文件传（改个扩展名，例如 .txt）。')
        got = client.call('POST', '/drive/v1/medias/upload_all', form=net.multipart(
            {'file_name': path.name, 'parent_type': 'ccm_import_open', 'parent_node': '', 'size': path.stat().st_size,
             'extra': json.dumps({'obj_type': 'docx', 'file_extension': 'md'})}, ('file', path.name, path.read_bytes())))
        ticket = client.call('POST', '/drive/v1/import_tasks', body={
            'file_extension': 'md', 'file_token': got['file_token'], 'type': 'docx', 'file_name': a.name or path.stem,
            'point': {'mount_type': 1, 'mount_key': folder}})['ticket']
        for _ in range(30):
            result = client.call('GET', f'/drive/v1/import_tasks/{ticket}').get('result') or {}
            if result.get('job_status') == 0:
                return f'云文档建好了：{result.get("url", "")}（没有链接时文档编号是 {result.get("token", "")}）。', 0
            if result.get('job_status') not in (1, 2, None):
                raise Bad(f'飞书转云文档失败（状态 {result.get("job_status")}）：{result.get("job_error_msg", "")}。')
            time.sleep(1)
        raise Bad(f'飞书 30 秒内没转完，任务号 {ticket}，稍后用同一个文件再试，或请用户去云空间看有没有。')
    token = upload_drive(client, path, folder)
    url = link_of(client, token, 'file')
    return (f'已传到云空间：{url}。' if url else f'已传到云空间，文件编号 {token}，但没取到链接，请用户在文件夹里找。'), 0


def run(args, ctx):
    if args and args[0] in ('help', '--help', '-h'):
        return USAGE, 0
    names = ('发话', '发文件', '取附件', '读话', '云文档')
    if not args or args[0] not in names:
        return USAGE, 1
    work, user_dir = Path(ctx['work']), os.environ.get('CREATOR_USER_DIR', '').strip()
    try:
        a = parser().parse_args(args)
        client = net.Client(user_dir)
        if a.cmd == '发话':
            heard = ctx.get('heard')
            return say(a, work, user_dir, client, ctx.get('scratch') or '', '\n'.join(w for w, _ in heard()) if callable(heard) else '', ctx.get('job'))
        if a.cmd == '发文件':
            return send_file(a, work, user_dir, client)
        if a.cmd == '取附件':
            return fetch(a, work, client)
        if a.cmd == '读话':
            return read_chat(a, client)
        return cloud_doc(a, work, user_dir, client)
    except Bad as error:
        return str(error), 1
    except OSError as error:   # 存放位置只读、被别的软件占着、没有权限
        return busy(error, ctx), 1
    except UNREADABLE:   # 飞书回的内容缺字段、形状不对：说一句，不抛调用栈
        return '飞书回的内容读不懂（缺了该有的字段，或不是约好的样子），这次没有做成。稍后再试，或请用户看飞书开放平台的状态。', 1


def busy(error, ctx):
    """读写文件出错时给 AI 和用户的一句话：只写项目里的相对位置（项目外的只写文件名），不带本机的完整路径和原始报错。"""
    where = ''
    if getattr(error, 'filename', None):
        path, work = Path(os.path.abspath(error.filename)), Path(os.path.abspath(ctx.get('work') or '.'))
        where = path.relative_to(work).as_posix() if path.is_relative_to(work) else path.name
    why = '没有权限，或者被别的软件占着' if isinstance(error, PermissionError) else '读写出错'
    return f'{where or "要用的文件"} 打不开（{why}），这次没有做成。请用户关掉占着它的软件、看一下权限后再试。'
