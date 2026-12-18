"""Viola能不能直接给项目定时（不用等用户同意）：看用户偏好文件夹里的「不用问.md」有没有明说。只读。"""
import json
import os
import re
from pathlib import Path

from .book import link, user_dir

FILES = ('不用问.md', '不用问的事.md')
DENY = ('不能', '不要', '不许', '禁止', '不可', '不得', '不准', '先问', '除外', '暂不', '严禁', '暂停', '确认', '手动', '勿', '停止', '未经', '等我',
        '先让', '不行', '取消', '关闭', '别',
        # 带条件、范围、前提的话：认不出条件满没满足，认成「一直都可以」就比用户说的宽了，所以一律当作还要问
        '仅限', '只限', '只有', '只能', '除了', '除非', '之外', '但是', '但只', '但要', '但必', '前提', '必须', '需要', '须先', '须经', '得先', '条件', '才能',
        '如果', '要是', '若是', '只要', '假如', '倘若', '万一', '的话',   # 最常说的条件
        '看过', '先看', '看一眼', '看一下')
ALLOW = ('可以直接定', '不用问', '不用再问', '不必问', '允许直接', '可以自己定', '自己定就行')


def prefs_folder():
    """和软件、发布插件同一个算法：用户文件夹里的 偏好文件夹.json 指到哪就是哪，没指就是用户文件夹下的「创作者偏好」。"""
    base = user_dir()
    if base is None:
        return None
    try:
        if link(base / '偏好文件夹.json'):
            raise OSError
        got = json.loads((base / '偏好文件夹.json').read_text(encoding='utf-8-sig'))
        folder = got.get('folder') if isinstance(got, dict) else None
        if isinstance(folder, str) and folder.strip() and Path(folder).is_absolute():
            return Path(folder)
    except (OSError, ValueError):
        pass
    return base / '创作者偏好'


def viola_may(work):
    """（可以吗，原因）。一行里要同时有「Viola」「定时」和一句明确放行的话，没有「不能、先问」这类话；偏好文件夹是链接、
    或在任何一个项目文件夹里面（项目里的人写得到它）就不认。"""
    base = user_dir()
    if base is not None and link(base / '偏好文件夹.json'):
        return False, '用户文件夹里指偏好文件夹位置的那个文件是一个链接，不认。'
    top = prefs_folder()
    if top is None or not top.is_dir():
        return False, '用户的偏好文件夹不在，没有预先同意过Viola自己定时。'
    top = Path(top)
    if link(top) or any(link(p) for p in top.parents if p != Path(p.anchor)) or any((p / '.creator').is_dir() for p in (top, *top.parents)):
        return False, '偏好文件夹是一个链接，或者在项目文件夹里面，项目里的人写得到它，里面的话不认。'
    try:
        names = [top / n for n in FILES if (top / n).is_file() and not link(top / n)]
    except OSError:
        names = []
    for path in names:
        try:
            text = path.read_text(encoding='utf-8-sig')
        except (OSError, ValueError):
            continue
        for raw in text.splitlines():
            line = raw.strip().lstrip('-*+ \t')
            if line and not line.startswith('#') and 'Viola' in line and '定时' in line and any(a in line for a in ALLOW) and not any(d in line for d in DENY):
                return True, line
    return False, '偏好文件夹的「不用问.md」里没有一行同时写着「Viola」「定时」和「可以直接定」这类放行的话。'
