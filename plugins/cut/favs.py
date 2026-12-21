"""cut style fav：转场、入场出场循环、花字、文字模板、画面特效和特效模板的收藏。和 cut fav 是同一份收藏（user_store.py，
跟着人走、换项目还在），这里只是在 cut style 下面也能收、能看；cut style search、cut style list 里收藏的排最前面、带 ★。"""
from . import fav_cmd, fx, looks, user_store

USAGE = ('cut style fav add 名字 [更多名字 …]；cut style fav remove 名字 [更多 …]；cut style fav list。'
         '和 cut fav 是同一份收藏：收藏的在 cut style search、cut style list、cut fx search 里排最前面，前面带 ★。')
KINDS = ('transition', 'style', 'fx')   # 这几类归 cut style 管（user_store.KINDS 里的名字）


class Bad(ValueError):
    pass


def kind_of(name):
    """名字 → (类, 中文名)；不认识回 None。转场、各类预设、画面特效、特效模板都认。"""
    if name in looks.LIB:
        s = looks.LIB[name]
        return s['part'], s['label']
    if name in looks.TRANSITION_DESC:
        return 'transition', looks.TRANSITION_DESC[name][0]
    if name in fx.EFFECT_DESC:
        return 'effect', fx.EFFECT_DESC[name][0]
    if name in fx.TEMPLATE_DESC:
        return 'fx-tpl', fx.TEMPLATE_DESC[name][0]
    return None


def names(work):
    """收藏里归 cut style 管的名字（转场、样式、特效），按收藏的先后。读不了就当没有。"""
    try:
        have = user_store.favs(work)
    except user_store.StoreError:
        return []
    return [n for k in KINDS for n in have.get(k, []) if kind_of(n)]


def command(work, argv):
    if not argv or argv[0] not in ('add', 'remove', 'rm', 'list'):
        raise Bad(f'收藏的写法：{USAGE}')
    rest, i = [], 1
    while i < len(argv):   # --why 为什么：收藏不记理由，略过它和它的值；--kind 照样交给 cut fav
        if argv[i] == '--why':
            i += 2
            continue
        rest.append(argv[i])
        i += 1
    act = {'add': 'add', 'remove': 'rm', 'rm': 'rm', 'list': 'list'}[argv[0]]
    try:
        return fav_cmd.command(work, None, [act, *rest])
    except fav_cmd.Bad as e:
        raise Bad(str(e)) from None
