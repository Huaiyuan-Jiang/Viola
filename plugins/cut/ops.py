"""cut 改时间线的那一半：AI 一条命令改 时间线/<集名>.json 的一处，几位成员同时改也不会互相盖掉。

每条改动命令：拿这一集的锁，读文件，查（编号在不在、会不会和同轨的片段重叠、素材在不在项目里、这条轨是不是别人正在用），
登记谁在剪，记一行「要去改这里了」，隔一小会儿，改，revision 加 1，原子写回，记一行「改完了」，放锁。查不过就照实说，
文件一个字不动。锁、现场记录、谁在剪见 live.py；命令的写法见 USAGE。
"""
import argparse
from bisect import bisect_right
from copy import deepcopy
import difflib
import filecmp
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import live, wrap, presets, word_break, voice_guard, voice_sync
from . import picture_facts
from . import reply_measure
from . import quiet_film
from . import unmasked
from .new_files import publish, save_text
from .main import DIR, FORMAT, HIDE, Bad, hear_from, inside, junction_or_link, read

# 给用户看的句子：改时间线每一步的那一句（成员动态、光标牌、现场记录和时间线文件 changes 里的 what）都从这张表里取，用 fill 填变量。
# 这张表里的句子原样给用户看，改字只改这里。
# 变量填进去的样子：【素材】带《》；【字】带「」；【起】【止】【秒】【原长】【新长】是秒数，最多一位小数；【第几句】是整数；
# 【轨道】【片段】【种类】【种类轨】【改了哪些】先用这张表里的 lane.*、clip.*、cut.kind_*、cut.track_kind_*、lane.kind_*、attr.* 填好再填进来。
WORDS = {
    'cut.new': '新建一集，画布 【画布】',
    'cut.canvas': '【宽】×【高】，每秒 【帧率】 帧',
    'cut.add': '往【轨道】放【种类】【素材】，从 【起】 秒起用 【秒】 秒',
    'cut.text': '往【轨道】放文字【字】',
    'cut.subs': '放第 【第几句】 句字幕【字】',
    'cut.set': '改【片段】的【改了哪些】',
    'cut.move': '把【片段】从 【起】 秒挪到 【秒】 秒',
    'cut.move_track': '把【片段】从 【起】 秒挪到【轨道】第 【秒】 秒',
    'cut.shorten': '把【片段】从 【原长】 秒剪短到 【新长】 秒',
    'cut.lengthen': '把【片段】从 【原长】 秒拉长到 【新长】 秒',
    'cut.remove': '删掉【轨道】第 【起】 到 【止】 秒的【片段】',
    'cut.split': '在 【秒】 秒切开【片段】',
    'cut.track_add': '新加【种类】「【轨名】」',
    'cut.track_add_plain': '新加一条【种类】',
    'cut.track_rename': '把【轨道】改名为「【轨名】」',
    'cut.kind_video': '画面片段', 'cut.kind_audio': '声音片段', 'cut.kind_image': '图片片段',
    'cut.track_kind_video': '画面轨', 'cut.track_kind_audio': '声音轨', 'cut.track_kind_text': '文字轨',
    'op.canvas': '改画布设置', 'op.new': '新建一集', 'op.add': '往轨道放素材', 'op.text': '往文字轨放文字', 'op.subs': '往时间线放字幕', 'op.set': '改片段设置',
    'op.move': '挪动片段', 'op.trim': '改片段长短', 'op.rm': '删掉片段', 'op.split': '切开片段', 'op.track': '新加或改名轨道',
    'lane.main': '主画面轨',
    'lane.named': '【种类轨】「【轨名】」',
    'lane.plain': '【种类轨】',
    'lane.kind_video': '画面轨', 'lane.kind_audio': '声音轨', 'lane.kind_text': '文字轨',
    'clip.text': '文字【字】',
    'clip.solid': '纯色画面',
    'clip.media': '【素材】第 【起】 秒那段',
    'attr.in': '素材起点', 'attr.speed': '变速', 'attr.volume': '音量',
    'attr.fade_in': '声音淡入', 'attr.fade_out': '声音淡出', 'attr.fade_in_from': '声音淡入起点', 'attr.fade_out_to': '声音淡出终点',
    'attr.x': '左右位置', 'attr.y': '上下位置', 'attr.scale': '缩放', 'attr.rotation': '旋转', 'attr.opacity': '不透明度',
    'attr.alpha_in': '画面淡入', 'attr.alpha_out': '画面淡出', 'attr.alpha_in_from': '画面淡入起点', 'attr.alpha_out_to': '画面淡出终点',
    'attr.fade_in_curve': '声音淡入曲线', 'attr.fade_out_curve': '声音淡出曲线', 'attr.alpha_in_curve': '画面淡入曲线', 'attr.alpha_out_curve': '画面淡出曲线',
    'attr.keys': '关键帧', 'attr.flip_h': '左右翻转', 'attr.flip_v': '上下翻转', 'attr.crop': '裁剪', 'attr.mask': '蒙版',
    'attr.brightness': '亮度', 'attr.contrast': '对比度', 'attr.saturation': '饱和度',
    'attr.shot': '镜名', 'attr.transition': '转场', 'attr.reverse': '倒放', 'attr.freeze': '定格', 'attr.hidden': '隐藏', 'attr.group': '组合',
    'attr.text': '文字内容', 'attr.size': '字号', 'attr.font': '字体', 'attr.color': '字体颜色',
    'attr.bold': '加粗', 'attr.italic': '斜体', 'attr.align': '对齐方式',
    'attr.stroke_color': '描边颜色', 'attr.stroke_width': '描边粗细', 'attr.bg_color': '背景颜色', 'attr.bg_alpha': '背景不透明度',
    'attr.shadow': '阴影', 'attr.line_width': '换行宽度',
}

WORDS['attr.blend'] = '混合模式'


def fill(key, values=None):
    """WORDS 里 key 那一句，把【变量名】换成 values 里的值；模板里有、values 里没给的变量换成空串。表里没有这个键时回 〔键名〕。"""
    template = WORDS.get(key)
    if template is None:
        return f'〔{key}〕'
    values = values or {}
    return re.sub(r'【([^【】]*)】', lambda m: str(values.get(m[1], '')), template)


NAMES = ('new', 'canvas', 'show', 'add', 'text', 'subs', 'set', 'move', 'trim', 'rm', 'split', 'track', 'duck', 'motion', 'note')
EPS = 1e-6
KEY_SLACK = 0.01   # 关键帧写到片段最后时，比片段长度多出这么一点点算取整，当成最后那一刻
KIND = {'video': '画面', 'audio': '音频', 'text': '文字'}
VIDEO = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.mts', '.ts', '.flv', '.wmv'}
AUDIO = {'.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma'}
IMAGE = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
ABOUT = ('小薇的时间线文件。时间单位是秒；start 是片段在时间线上的开始，duration 是在时间线上占多长，in 是从素材的第几秒开始用，'
         'speed 是变速倍数。改的时候用 cut 命令，一次改一处；直接改这个文件时 revision 加 1、updated_by 写你的名字、changes 里加一句改了什么。')
USAGE = {
    'list': 'cut list [--page 页码]（列出本项目已保存的集名、时长和片段数，每页 50 集）',
    'canvas': 'cut canvas 集名 [--ratio 比例 或 --size 宽x高] [--fps 帧率] [--background "#底色"]（改已有画布，保留剪点）',
    'new': 'cut new 集名 [--from 素材] [--fps 帧率] [--size 宽x高] [--name 显示名] [--plan 剪辑表.csv、.tsv或.json]',
    'show': 'cut show 不带集名时列出现有的集。cut show 集名 [轨号或轨名,…]（只看这几条轨）；cut show 集名 片段编号（这一段的全部字段：关键帧、位置、样式、音量）',
    'add': 'cut add 集名 素材 [--track 轨 | --above 轨或片段] [--in 秒|第几帧f] [--dur 秒|几帧f] [--at 秒|end] [键=值 …] [--why 为什么]（--above：放到那条画面轨或那个片段所在画面轨紧挨着的上面一条，那条这几秒被占着、锁着、藏着或关了声音就在两条之间新加一条；写片段编号又没写 --at 就从那个片段开头放）；混合编辑一次保存用 cut add 集名 --rows 编辑.json。照单子一行放一段：cut add 集名 --rows 单子.tsv或.csv [--track 轨] [--replace] [--packed] [--fit] [--expect-version 版号] [--expect-sha256 清单摘要] [--producer-exit 制表退出码] [键=值 …] [--why 为什么]',
    'freeze': 'cut freeze 集名 片段 --at 时间线上的秒 [--dur 定格秒数] [--linked] [--why 为什么]',
    'split': 'cut split 集名 片段 --at 时间线上的秒|素材第几帧f [--why 为什么]',
    'trim': 'cut trim 集名 片段 [--pair 后条编号 分界秒 前条新字 后条新字] [--dur 秒|几帧f] [--head 秒|几帧f] [--tail 秒|几帧f] [--ripple 或 --sync] [--preview] [--why 为什么]（--sync 只带动本句画面和字幕，--preview 只看刀口，确认改短口播加 --confirm-voice）',
    'move': 'cut move 集名 片段 [更多片段 …] [--at 秒|end] [--track 轨] [--magnet] [--linked] [--auto-track] [--why 为什么]（第一段移到指定位置。--magnet 主轨磁吸，--linked 联动字幕和声音。重叠时想自动换轨，加 --auto-track）',
    'rm': 'cut rm 集名 片段 [更多编号 …] [--magnet [--linked] 或 --ripple] [--why 为什么]（默认留空隙。--magnet 合拢主轨，--linked 同时删除挂在这些画面上的片段。--ripple 只接收一个片段）',
    'text': 'cut text 集名 "字" [--dur 秒] [--track 轨] [--at 秒|end] [键=值 …] [--why 为什么]（要点卡、金句卡要照那几秒讲的话出字、带弹出动画，用 anim make 名字 要点 --says 集名@起-止 --overlay --place 下。要字、贴纸跟着画面里的人走，不用自己逐帧打关键帧：放好以后 post 跟住 集名 画面片段 --face 左 --put 字片段@右）',
    'subs': 'cut subs 集名 字幕.srt [--chars 每行字数] [--track 轨 | --new-track] [--offset 秒] [--first 从第几句起] [--last 到第几句止] [--replace] [键=值 …] [--why 为什么]',
    'set': 'cut set 集名 片段或轨 键=值 … [--why 为什么]（蒙版用 mask=ellipse、rect、linear（线性）或 mirror（镜面），加 angle=30 斜着，可写 mask=ellipse,x=0.5,y=0.5,w=0.8,h=0.8,feather=0.1,invert=false，去掉用 mask=none。crop=auto 自己量黑边、裁净后按画幅铺满；裁剪写 crop=t0.1,b0.06，左 l 上 t 右 r 下 b 各裁几成，不写 JSON 大括号：PowerShell 里会报语法错。文字模板、花字是渐变字的，color 改上半截，gradient=#rrggbb 改下半截，gradient=none 去掉渐变）',
    'track': 'cut track 集名 add video|audio|text [--name 名] [--why 为什么]；cut track 集名 rename 轨 名 [--why 为什么]；cut track 集名 mute|unmute 轨 [--why 为什么]（整条轨的声音关掉或开回来，画面轨就是关原声）；cut track 集名 hide|show 轨（整条画面或文字轨隐藏或显示，原声不变）',
    'copy': 'cut copy 集名 片段编号 [更多编号 …] --at 全片秒数或end [--magnet] [--linked] [--cut]（完整复制。加 --cut 改为剪切再粘贴，--at 是剪切后的位置。默认不推后别的片段，放不下就换同类轨。--magnet 插到主轨剪点，--linked 同时联动）',
    'detach': 'cut detach 集名 画面片段编号 [更多编号 …]（分离音频。保留原音量、关键帧和淡入淡出，画面片段不再出声）',
    'group': 'cut group 集名 片段编号 片段编号 [更多编号 …]（分组：把几段组合成一组，用户在剪辑页点其中一段会整组选中、一起拖；cut move 不会带上同组的段，要挪整组就把几段的编号都写上。已在组内的片段会带上同组成员）',
    'ungroup': 'cut ungroup 集名 片段编号 [更多编号 …]（解组：取消这些片段所在的分组，各段又能单独挪）',
    'mark': 'cut mark 集名 add|rename|remove --at 全片秒数 [--label 标记名]（cut show 集名 看已有标记，改名时必填 --label）',
    'transition': 'cut transition 集名 种类|none [--track 画面轨] [--dur 秒] [--replace]（整轨加转场，默认保留已有的；种类有叠化、闪黑、擦除、圆形展开、覆盖、甩镜头等 35 种，cut style list transition 看全部名字和每种适合什么）',
    'play': 'cut play 集名 [--clip 片段编号 | --from 起点秒 --to 终点秒] [--rate 速度] [--loop]（在剪辑页放一个回看入口）',
    'preset': 'cut preset 集名 效果 片段编号 [更多编号 …] [--replace] [--why 原因]（慢推、弹入、字幕样式、声音淡化、关键帧曲线，也可用 save、list、apply、remove 管理本集预设）',
    'paste': 'cut paste 集名 来源编号 (目标编号 [更多目标 …] | --same-track) --groups 属性组 [--why 原因]（只粘贴指定属性）',
    'find': 'cut find 集名 要找的字 [--with 换成的字] [--ids 片段编号 …]（查找或批量替换文字）',
    'ramp': 'cut ramp 集名 片段编号 accelerate|decelerate|valley|montage|hero|bullet|jump|flash_in|flash_out|custom [--points 0.5 0.8 1 1.2 1.5]（等时长曲线变速）',
    'curve': 'cut curve 集名 片段编号 [更多编号 …] --prop 属性 --at 全片秒数 --handles 起点高度 终点高度（各填 0 到 1，改变所在区间的快慢）',
    'key': 'cut key 集名 片段编号 [更多编号 …] --prop 属性 --at 全片秒数 [--value 数值 | --remove] [--why 原因]（要字、贴纸跟着画面里的人走，不用自己逐帧打关键帧：放好以后 post 跟住 集名 画面片段 --face 左 --put 字片段@右）',
    'keymove': 'cut keymove 集名 片段编号 --from 原位置秒 --to 新位置秒 [--why 原因]（从全片开头算）',
    'keys': 'cut keys 集名 prev|next 秒 片段编号 [更多编号 …]（查上一颗或下一颗关键帧）',
    'seams': 'cut seams 集名 [--track 口播轨] [--target 目标停顿秒] [--long 空白秒] [--quiet 分贝] [--listen] [--snap] 剪完口播查咬字和空白，加 --listen 存试听，加 --snap 只挪安全的刀口。',
    'words': 'cut words 集名 [--track 口播轨] [--retime] [--snap] [--lines 1|2] [--chars 每行字数] [--srt 存成.srt] [--list 清单.tsv 或 清单.csv] [--put [--to 字幕轨] [--replace]] [--why 为什么]',
    'swap': 'cut swap 集名 片段 素材 [--in 秒|第几帧f] [--sync [--dur 秒]] [--preview] [--why 为什么]（只换一段）或 cut swap 集名 --rows 四列表.csv [--why 为什么]（按镜号更新画面，保留剪点）',
    'motion': 'cut motion 集名 [--track 画面轨] [--style alternate|push|pull|pan] [--zoom 1.06] [--keep top|bottom] [--all] [--replace] [--why 为什么]；几层一起推：cut motion 集名 --from 秒 --to 秒 [--zoom 1.06] [--style push|pull] [--center x,y] [--track 轨,轨 | --clips 编号,编号] [--replace]（这几秒里实拍和叠在上面的三维、动画层当一整幅画面推，不错位）',
    'duck': 'cut duck 集名 [要压的轨[,轨…]] [--under 口播轨[,轨…]] [--db -16] [--ramp 0.4] [--lead 0.2] [--hold 0.6] [--replace] [--why 为什么]',
    'note': 'cut note 集名 "在做什么" [--step 当前步/总步数] [--why 为什么] [--at 秒] [--track 轨] [--clip 片段]',
    'mix': 'cut mix 集名 [--voice 口播轨[,轨…]]（出片前查每 10 秒调音前后的响度、峰值、静音和口播配乐比例）',
    'even': 'cut even 集名 [--voice 口播轨[,轨…]] [--why 为什么]（口播各段说话时忽大忽小：量每段的响度，调各段音量拉到一样，一步一版）',
}
# 子命令敲错时回话里给的例子（能照抄，把集名、片段编号换成自己的）
EXAMPLE = {
    'copy': 'cut copy 第1集 c_ab12 c_ab13 --at 8',
    'detach': 'cut detach 第1集 c_ab12',
    'group': 'cut group 第1集 c_ab12 c_ab13',
    'ungroup': 'cut ungroup 第1集 c_ab12',
    'mark': 'cut mark 第1集 add --at 2 --label 开场',
    'transition': 'cut transition 第1集 dissolve --track v1 --dur 0.5',
    'list': 'cut list',
    'play': 'cut play 第1集 --from 2 --to 6 --loop',
    'preset': 'cut preset 第1集 push c_ab12 c_ab13',
    'paste': 'cut paste 第1集 c_ab12 c_ab13 --groups transform',
    'find': 'cut find 第1集 字母 --with 字幕',
    'ramp': 'cut ramp 第1集 c_ab12 valley',
    'curve': 'cut curve 第1集 c_ab12 --prop scale --at 2 --handles 0.1 0.9',
    'key': 'cut key 第1集 c_ab12 --prop scale --at 2 --value 1.2',
    'keymove': 'cut keymove 第1集 c_ab12 --from 2 --to 2.5',
    'keys': 'cut keys 第1集 next 0 c_ab12',
    'canvas': 'cut canvas 第1集 --ratio 9:16 --fps 30',
    'new': 'cut new 第1集 --from 素材/口播.mp4', 'show': 'cut show 第1集', 'add': 'cut add 第1集 素材/风景.mp4 --track v1 --in 3 --dur 5',
    'text': 'cut text 第1集 "标题" --dur 2 --at 0', 'subs': 'cut subs 第1集 素材/字幕.srt', 'seams': 'cut seams 第1集 --track a3', 'words': 'cut words 第1集 --put', 'set': 'cut set 第1集 c_ab12 volume=0.5',
    'move': 'cut move 第1集 c_ab12 --at 12', 'trim': 'cut trim 第1集 c_ab12 --tail 0.5', 'rm': 'cut rm 第1集 c_ab12',
    'freeze': 'cut freeze 第1集 c_ab12 --at 1.5 --linked',
    'split': 'cut split 第1集 c_ab12 --at 7.5', 'track': 'cut track 第1集 add audio --name 配乐', 'duck': 'cut duck 第1集',
    'motion': 'cut motion 第1集 --track v1',
    'swap': 'cut swap 第1集 c_ab12 素材/另一段.mp4 --in 12',
    'note': 'cut note 第1集 "在看开头 10 秒" --why "找能当开头的一句"', 'mix': 'cut mix 第1集', 'even': 'cut even 第1集',
    'export': 'cut export 第1集 --name 成片', 'wait': 'cut wait 编号', 'keep': 'cut keep 第1集', 'format': 'cut format',
}
# 常见的错叫法 → 该用的子命令
ALIAS = {
    'delete': 'rm', 'remove': 'rm', 'del': 'rm', 'erase': 'rm', 'drop': 'rm', 'clear': 'rm', 'cut': 'split', 'slice': 'split', 'razor': 'split', 'cut_at': 'split',
    'insert': 'add', 'place': 'add', 'append': 'add', 'put': 'add', 'import': 'add', 'clip': 'add', 'addclip': 'add', 'add_clip': 'add', 'video': 'add', 'audio': 'add',
    'subtitle': 'subs', 'subtitles': 'subs', 'caption': 'subs', 'captions': 'subs', 'srt': 'subs', 'title': 'text', 'caption_text': 'text', 'label': 'text',
    'ls': 'list', 'episodes': 'list', 'status': 'show', 'info': 'show', 'view': 'show', 'get': 'show', 'cat': 'show', 'read': 'show', 'inspect': 'show',
    'edit': 'set', 'update': 'set', 'modify': 'set', 'change': 'set', 'volume': 'set', 'fade': 'set', 'keyframe': 'set', 'keyframes': 'set', 'style': 'set', 'opacity': 'set',
    'speed': 'set', 'mute': 'set', 'crop': 'set', 'scale': 'set',
    'shorten': 'trim', 'lengthen': 'trim', 'resize': 'trim', 'cutoff': 'trim', 'head': 'trim', 'tail': 'trim',
    'mv': 'move', 'shift': 'move', 'reorder': 'move', 'relocate': 'move', 'exchange': 'swap', 'replace_media': 'swap', 'relink': 'swap',
    'lane': 'track', 'tracks': 'track', 'layer': 'track', 'addtrack': 'track', 'add_track': 'track', 'newtrack': 'track',
    'zoom': 'motion', 'pan': 'motion', 'kenburns': 'motion', 'ken_burns': 'motion', 'push': 'motion', 'push_in': 'motion', 'animate': 'motion',
    'ducking': 'duck', 'lower': 'duck', 'sidechain': 'duck', 'duck_audio': 'duck', 'bgm': 'duck', 'balance': 'mix', 'levels': 'mix', 'loudness': 'mix', 'level': 'even', 'normalize': 'even', 'equalize': 'even',
    'create': 'new', 'init': 'new', 'open': 'new', 'make': 'new', 'plan': 'new',
    'render': 'export', 'output': 'export', 'save': 'export', 'finish': 'export', 'deliver': 'export', 'publish': 'export',
    'log': 'note', 'comment': 'note', 'memo': 'note',
}

# 能用 cut set（和 add、text 后面的 键=值）改的属性，照 shell/cut/时间线格式.md；取值范围照 shell/cut/model.js
BOOL, TEXT, COLOR, KEYS, CROP, TRANS, ALIGN, CURVE = 'bool', 'text', 'color', 'keys', 'crop', 'transition', 'align', 'curve'
COMMON = {'hidden': BOOL, 'group': TEXT}
SOUND = {'in': (0, 1e6), 'speed': (0.1, 10), 'volume': (0, 4), 'fade_in': (0, 600), 'fade_out': (0, 600), 'fade_in_from': (0, 1), 'fade_out_to': (0, 1), 'fade_in_curve': CURVE, 'fade_out_curve': CURVE, 'freeze': BOOL}
PLACE = {'x': (-50, 50), 'y': (-50, 50), 'scale': (0.01, 20), 'rotation': (-36000, 36000), 'opacity': (0, 1),
         'alpha_in': (0, 600), 'alpha_out': (0, 600), 'alpha_in_from': (0, 1), 'alpha_out_to': (0, 1), 'alpha_in_curve': CURVE, 'alpha_out_curve': CURVE, 'keys': KEYS}
PICTURE = {'shot': TEXT, 'flip_h': BOOL, 'flip_v': BOOL, 'crop': CROP, 'mask': 'mask', 'brightness': (-1, 1), 'contrast': (-1, 1), 'saturation': (-1, 1), 'transition': TRANS, 'reverse': BOOL}
PICTURE.update(blend='blend')   # 混合模式，名字和中文叫法见 BLEND_NAMES
LETTERS = {'text': TEXT, 'size': (1, 200), 'font': TEXT, 'color': COLOR, 'bold': BOOL, 'italic': BOOL, 'align': ALIGN, 'stroke_color': COLOR,
           'stroke_width': (0, 1), 'bg_color': COLOR, 'bg_alpha': (0, 1), 'shadow': (0, 1), 'line_width': (0.1, 1)}
ALLOWED = {'video': {**COMMON, **SOUND, **PLACE, **PICTURE}, 'audio': {**COMMON, **SOUND, 'keys': KEYS}, 'text': {**COMMON, **PLACE, **LETTERS}}
# 下划线、竖排、字间距、行间距（都按字号的几倍算）、阴影颜色、角度（0 向右、90 向下，顺时针）、距离、模糊
ALLOWED['text'].update(underline=BOOL, vertical=BOOL, letter_spacing=(-0.2, 2), line_spacing=(-0.5, 3), shadow_color=COLOR,
                       shadow_angle=(-360, 360), shadow_distance=(0, 1), shadow_blur=(0, 1))
ALLOWED['text']['bg_radius'] = (0, 0.5)   #背景圆角：占背景框高的几成，0.5 两头全圆；不写是字号的四分之一
WORDS['attr.bg_radius'] = '背景圆角'
WORDS['attr.gradient'] = '渐变下半截颜色'
for _kind in ('video', 'audio'):
    ALLOWED[_kind]['keep_pitch'] = BOOL   # 变速时声音变不变调，默认 true（不变调）
    ALLOWED[_kind]['pitch'] = (-12, 12)   # 单独升降几个半音，不改快慢（只在导出里，剪辑页试听不变调）
for _kind in ALLOWED:
    ALLOWED[_kind]['label'] = 'label'   # 片段颜色标签（red、红…），只在时间线上显示，不进成片
ANY_KEY = set().union(*ALLOWED.values())
ANY_KEY.add('gradient')   # 文字渐变下半截的颜色，存在 fx.fill2（见 apply_sets）
KEYABLE = {'video': {'x', 'y', 'scale', 'rotation', 'opacity', 'volume'}, 'audio': {'volume'}, 'text': {'x', 'y', 'scale', 'rotation', 'opacity'}}
KEYRANGE = {'x': (-50, 50), 'y': (-50, 50), 'scale': (0.01, 20), 'rotation': (-36000, 36000), 'opacity': (0, 1), 'volume': (0, 4)}
# 蒙版也能打关键帧：和 model.js 的 MASK_KEYS 一样
MASK_KEYS = {'mask.x': (0, 1), 'mask.y': (0, 1), 'mask.w': (0.01, 1), 'mask.h': (0.01, 1), 'mask.feather': (0, 1), 'mask.angle': (-360, 360)}
KEYABLE['video'] |= set(MASK_KEYS)
KEYRANGE.update(MASK_KEYS)


def plain_value(clip, prop):
    """没打关键帧时这个属性的值；蒙版的几样从 mask 里取。"""
    if prop in MASK_KEYS:
        return (clip.get('mask') or {}).get(prop[5:], 0)
    return clip.get(prop, 1 if prop in ('scale', 'opacity', 'volume', 'lut_mix') else 0)


def set_plain(clip, prop, value):
    if prop in MASK_KEYS:
        clip['mask'] = dict(clip['mask'], **{prop[5:]: value})
        if prop == 'mask.angle' and not value:
            clip['mask'].pop('angle')
    else:
        clip[prop] = value


from . import grade   # noqa: E402  调色：色温、HSL、曲线、色轮、LUT 等字段和调色参数关键帧
PICTURE.update(grade.FIELDS); ALLOWED['video'].update(grade.FIELDS); ANY_KEY |= set(grade.FIELDS)
KEYABLE['video'] |= set(grade.KEYS); KEYRANGE.update(grade.KEYRANGE); WORDS.update(grade.WORDS)


class Noted(Bad):
    """没改成，并且现场记录里已经记了 fail。"""


ARG_WORDS = dict(episode='集名', media='素材', words='字', file='字幕文件', clip='片段编号', action='add 或 rename', what='轨的种类或编号')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """argparse 的英文报错翻成一句人话，后面给写法；翻不了的只给写法，不把英文原文给 AI。"""
        op = self.prog.split()[-1]
        how = USAGE.get(op, self.prog) + (f'。例：{EXAMPLE[op]}' if op in EXAMPLE else '')
        m = re.search(r'the following arguments are required: (.*)', message)
        if m:
            names = [ARG_WORDS.get(x.strip().lstrip('-'), x.strip()) for x in m[1].split(',')]
            raise Bad(f'少写了{"、".join(names)}。写法：{how}')
        m = re.search(r'unrecognized arguments: (.*)', message)
        if m:
            raise Bad(f'不认识 {m[1].strip()}。字或者理由以 - 开头时写成 --why=-…；写法：{how}')
        m = re.search(r'argument (\S+): expected one argument', message)
        if m:
            raise Bad(f'{m[1].split("/")[0]} 后面要跟一个值（以 - 开头的值写成 {m[1].split("/")[0]}=-…）。写法：{how}')
        m = re.search(r'argument (\S+): invalid choice', message)
        if m:
            raise Bad(f'{ARG_WORDS.get(m[1], m[1])} 写的不是能用的那几种。写法：{how}')
        raise Bad(f'参数写法不对。写法：{how}')


# 用法后面多给的说明（cut 不带子命令、cut 子命令 -h 时一起给）
HOW = {
    'new': '先用 cut list 看已有的集。cut new 集名 --plan 剪辑表.csv 按顺序把画面放上主轨。前三列是素材、从第几秒、用几秒。'
           '可选第四列「为什么」写镜号和镜名，带英文逗号的值要用双引号包起来。用 cut show 集名 查镜名和片段编号。'
           '画布：--from 一段视频时大小、帧率照它；从音频或不写 --from 时是 1920×1080、每秒 30 帧。--fps 写帧率（23.976、24000/1001、25、60 都行），'
           '--size 写画布大小（1920x1080、1080x1920），写了就照写的，盖过 --from。成片的帧率也可以出片时定：cut export 集名 --fps 帧率。',
    'frames': '带 f 的数是素材自己的第几帧，从 0 数，按素材自己的帧率算（23.976 帧的片子按 24000/1001 算）：--in 120f 从第 120 帧开头起，'
              '--dur 12f 放完 12 个素材帧（按变速换成时间线秒数），trim 的 --head、--tail、--dur 同理，split --at 120f 切在素材第 120 帧开头，set 的 in=120f 同理。'
              '逐帧的入点、长度、切点用它最准；用秒写的入点离某一帧开头不到 2 毫秒时，也自动对齐到那一帧开头。只对视频素材，帧率不固定的片子用不了。',
}
HOW['duck'] = ('压原声：口播有声的地方把别的声音压低再抬回，不用一段段打音量。口播轨名字里带「口播」「旁白」「配音」时，cut duck 集名 一条就把除口播以外所有有声的轨'
               '（配乐、音效、画面片段的原声）垫在口播下面压低 16 分贝；口播在别的轨就写 --under 轨号，只压某几条轨就把轨号写在集名后面，例：cut duck 第1集 a1,v1 --under a2 --db -12。'
               '口播开口前 --lead 秒已压到底，--ramp 秒的斜坡，口播停后 --lead 秒起抬回；空档不到 --hold 秒（以及比两头斜坡加起来还短的）的不抬回。结果写成片段的音量关键帧，剪辑页能看能改；'
               '片段上已经有音量关键帧的不盖，加 --replace 才盖。')
HOW['ripple'] = ('--ripple（波纹）：剪短、删掉一段以后，后面的跟着挪，空当自己合上，例：cut rm 第1集 c_ab12 --ripple；cut trim 第1集 c_ab12 --tail 0.5 --ripple。'
                 '被拿掉的那几秒在所有轨上一起去掉：后面的画面、声音、字幕一起往前挪，跨在边上的剪短，整段落在那几秒里的删掉，只算一版；--head 剪掉的是开头那几秒，这一段剩下的挪回原来的开始处。'
                 '拉长（--tail 负数）时在原来的结尾插进空当，后面的一起往后挪。不加 --ripple 只动点名的那一段，留下的空当不会自己合上；要合上就加 --ripple，不用一段段 move。'
                 '删画面会连口播一起剪掉时会拒绝，只换画面用 cut swap，真要同步删就点名口播片段。点名的是字幕（文字轨上的片段）时不收 --ripple：那样会把这几秒的口播和画面一起剪掉；只删字幕不加 --ripple，要连这句口播一起删就点名口播那一段加 --ripple。')
HOW['rows'] = ('多种改动一次保存用 cut add 集名 --rows 编辑.json。每行写动作和参数，不写集名。'
               '例如 [["add","素材/图.png","--dur","3"],["set","@1","x=0.1"]]。@1 指第 1 行新片段。'
               '支持 add、text、set、move、trim、rm、swap、split。错一行整批不写。\n'
               '照单子放（--rows）：先把一条轨要放的段写成一张 .tsv 或 .csv 单子，每行一段，再一条命令放完，例：cut add 第1集 --rows .creator/scratch/口播单子.tsv --track a3 --why "照口播稿排"。'
               '每行写 素材、从第几秒、用几秒、放在第几秒、为什么（没有表头时就按这个顺序；有表头时认 素材、从第几秒、用几秒、放在第几秒、轨、为什么，英文 media、in、dur、at、track、why）。'
               '放在第几秒空着就接在这条轨上一段的后面；行里没写轨就照 --track。表头加「对着」一列写这张图配的那句话里连着的几个字（或口播表的句号），放在第几秒和用几秒都空着，软件照口播的逐词时间排到下一张图开始。从第几秒、用几秒和单条 add 的 --in、--dur 一样，视频素材可以写 120f 这样的素材帧号。'
               '命令先查整张单子，有一行不对就一段都不放，回话说第几行错在哪。'
               '加 --replace 从 0 秒重排单子用到的轨，整表只存一版。脚本制表后用 --producer-exit 传上一步退出码，非零不放。用 --expect-version 核对版号，--expect-sha256 核对脚本输出的文件摘要。'
               '加 --packed 不管放在第几秒那一列，每条轨上一段紧接着上一段排，不用自己算位置。'
               '图片那一行用几秒空着、放在第几秒写了，就一直放到同一条轨下一行开始的地方（最后一行放到口播结束），给口播配图时只要抄每句字幕的开始秒数。'
               '命令后面写的 键=值（比如 volume=0 关掉画面原声）套到这张单子放的每一段。'
               '素材那一格写「空」的一行什么都不放，只在这条轨上空出用几秒那么长（比如跳脸前留 0.5 秒静默），后面的接着往后排。')
HOW['subs'] = ('稿件已经配好时间时，加 --chars 14 把超长的一行折成两行，原文件不动。'
               '字幕太长会自己拆：一句会折成三行以上，或者超过 6 秒，就在句号、逗号这类标点处拆成几条（没有标点按词拆），每条不超过两行，时间按字数分，字不删不改；中文一行、英文一行的双语字幕整条不拆，上下两行一起出；'
               '两行以内、6 秒以内的原样放。--replace 先清掉这条轨上原来的全部片段再放，整件事算一版。'
               '普通口播字幕就用这条；要逐字高亮用 captions words；上下两行双语用 cut bilingual（两份字幕放成两条文字轨，一句句能改；captions bilingual 出的是烧好的一整条透明视频，改不了字），两样别叠两层。')
HOW['words'] = ('口播排好以后出字幕（words）：照口播轨上每一段用的是哪段录音的第几秒，把 material 转写的逐词时间换成时间线上的秒数，'
                '一句一句断成字幕（每条两行以内、6 秒以内，在标点处断；客户要单行字幕就加 --lines 1），存成 .srt；加 --put 直接放上字幕轨（已有字幕要换掉再加 --replace）。'
                '顺手查剪开的地方有没有切进词里、同一段录音有没有用了两次、口播之间有没有长空当（加 --snap 先把切进词里的刀口照逐词时间挪回词缝，口播轨后面的段跟着挪）；--list 另存一份保留段和删掉段的清单（写成 .csv 就是 Excel 直接能开的表，多一列删掉的原因，要交 CSV 就交它，不自己转）。'
                '例：cut words 第1集 --put --why "照口播铺上字幕"。字是本机转写的，人名、外文词先照听写或文稿改好那份 .srt，再用 cut subs 放。'
                '普通口播字幕就用这条；要逐字高亮用 captions words；上下两行双语用 cut bilingual（两份字幕放成两条文字轨，一句句能改；captions bilingual 出的是烧好的一整条透明视频，改不了字），两样别叠两层。')
HOW['motion'] = ('静止画面慢推慢拉（motion）：给一条画面轨上每段静止图片一次打好缓入缓出的关键帧，不用一段段 cut set keys。'
                 '--style alternate（默认，慢推、慢拉一段一段交替）、push（都慢推）、pull（都慢拉）、pan（放大后左右来回慢移）；--zoom 推到多大，默认 1.06，可写 1.01 到 1.5。'
                 '--keep top 推拉时上边不动、往下放大（人头靠上的老照片不切头顶），--keep bottom 下边不动。'
                 '会动的视频不加，要加写 --all；已经有大小、位置关键帧的段不动，要盖掉写 --replace。整条轨算一版。'
                 '关键帧照现在的长度打：以后改了哪段的长短，再运行一次 cut motion 集名 --replace。例：cut motion 第1集 --track v1 --why "每格慢推慢拉"。'
                 '实拍上叠了三维、动画、贴图，要整幅画面一起推近：cut motion 集名 --from 0 --to 6 --zoom 1.08，这几秒里所有画面轨（文字轨除外）绕同一点一起放大，叠加层跟着实拍走、不错位，跟踪写进来的位置关键帧照留；--style pull 慢拉，--center x,y 推向画面上哪一点（默认正中，负数写 --center=-0.3,0.2）；'
                 '--track v1,v2 或 --clips 编号,编号 只推这几条轨或这几段（贯穿全片的角标、水印别跟着推）。也能写进 cut add --rows 的编辑清单，--clips 写 @行号。')
HOW['preset'] = ('先用 cut show 集名 查片段编号。例：cut preset 第1集 push c_ab12 c_ab13。效果名任选一个。'
                 + '、'.join(f'{k} 是{v}' for k, v in presets.LABELS.items())
                 + '。短淡化在两头各做 0.01 秒，音乐收尾最多 1.5 秒。曲线作用于选中片段的全部关键帧。'
                   '已有同一属性的动画时默认不覆盖，确认替换才加 --replace。\n'
                   '保存本集常用属性用 cut preset 第1集 save 暖色 c_ab12 --groups color,transform。'
                   '组名用英文逗号分开。' + '、'.join(f'{k} 是{v}' for k, v in presets.GROUPS.items()) +
                   '。用 cut preset 第1集 list 查看。用 cut preset 第1集 apply 暖色 c_ab13 c_ab14 套用。'
                   '套用会覆盖所存属性及对应关键帧，关键帧按目标片长缩放。'
                   '用 cut preset 第1集 remove 暖色 删除预设，已经套用的片段不变。')
HOW['paste'] = ('先用 cut show 集名 查编号。例：cut paste 第1集 c_ab12 c_ab13 c_ab14 --groups transform,color。'
                '统一这一轨的字幕样式用 cut paste 第1集 c_ab12 --same-track --groups text。只改来源所在轨上的其他片段。'
                '覆盖所选属性和它们的关键帧，关键帧按每个目标的片长缩放。保留素材和文字内容。组名用英文逗号分开。'
                + '、'.join(f'{k} 是{v}' for k, v in presets.GROUPS.items()) + '。')
HOW['keys'] = '例如 cut keys 第1集 next 2.5 c_ab12。秒数从全片开头算，不含当前位置。只查不改，返回时间、编号、属性和值。'
HOW['keymove'] = '例：cut keymove 第1集 c_ab12 --from 2 --to 2.5。同一时刻的属性一起挪，不改数值和曲线。先用 cut keys 第1集 next 0 c_ab12 查位置。'
HOW['find'] = '先用 cut find 第1集 字母 查看匹配的片段、时间和原文。确认后用 cut find 第1集 字母 --with 字幕。默认查所有文字轨，--ids c_ab12 c_ab13 只查改指定片段。只匹配原字，区分大小写。'
HOW['shot'] = '视频片段的镜名用 shot 改，例子是 cut set 第1集 c_ab12 "shot=01 推门"。清除用 shot=。镜名不显示在成片里。'
HOW['play'] = ('用 cut show 集名 查片段编号。例子是 cut play 第1集 --clip c_ab12 --loop。'
               '也可以用 --from 和 --to 指定全片上的秒数，省略起点或终点时用片头或片尾。'
               '速度可选 1、2、4，负数倒着看且静音。人点播放器旁的「回看」才会播放，不改时间线。')
HOW['transition'] = ('例子是 cut transition 第1集 dissolve --dur 0.5。默认主轨。dissolve 叠化，black 闪黑，white 闪白，wipe-left 向左擦除，iris-open 圆形展开，whip-left 向左甩，全部种类和适合什么用 cut style list transition 看。'
                     '转场只在两段之间；片头第一段要用入场动画（cut style 集名 in-fade 片段）或 cut fx 集名 blur-in 片段。'
                     '只给首尾相接的可见画面加转场，不填空隙。加 --replace 可替换已有的。none 清除这条轨所有转场。'
                     '只改一个切点时，用 cut set 第1集 c_ab12 transition=dissolve:0.5，编号写左边片段。')
HOW['swap'] = ('例如 cut swap 第1集 --rows 白模/出图/开场/预演_v2.csv。用同一场景新出的预演片，每一版的剪辑表和小片同名。表里依次写素材、从第几秒、用几秒、为什么。'
               '第四列要带镜号，例如「镜2 推门」。只更新同一来源文件夹里的整组镜头，保留剪过的入点、时长、位置、音轨和字幕。'
               '有镜号对不上、原入点不明或镜头不够长，这一批都不改。先用 cut show 集名 核对，单独换一段用 cut swap 集名 片段 素材 --in 秒。')
HOW['curve'] = ('例：cut curve 第1集 c_ab12 --prop scale --at 2 --handles 0.1 0.9。'
                '先用 cut show 第1集 c_ab12 查相邻关键帧，全片时间等于片段开始时间加关键帧时间。'
                '只改包住第 2 秒的这一段，正好在关键帧上就改它后面那段。可选 x、y、scale、rotation、opacity、volume。')
HOW['ramp'] = ('例：cut ramp 第1集 c_ab12 valley。accelerate 先慢后快，decelerate 先快后慢，valley 两头快中间慢。'
               '自定义用 cut ramp 第1集 c_ab12 custom --points 1.5 1 0.5 1 1.5。五个数是等距位置的相对速度，范围 0.25 到 4。'
               '会把原片段拆成多段并编组，按原时长和素材范围自动折算实际倍速。首尾帧和两端转场区保持原速，其他轨道不变。再次指定组内任意一段会重调这条曲线，不重复拆段。请先用 cut show 确认有速度曲线记录。')
HOW['ramp'] += ('另有六种现成的：montage 蒙太奇（快慢交替）、hero 英雄时刻（中间那一下几乎停住）、bullet 子弹时间（中间一大段极慢）、'
                'jump 跳接（慢快交替）、flash_in 闪进、flash_out 闪出；中文名也能直接写，例：cut ramp 第1集 c_ab12 子弹时间。')
HOW['freeze'] = '定格默认停三秒，没有声音，当前画面轨的后段顺延。加 --linked 时挂在主轨后段的字幕、画面和声音跟着走。先用 cut show 查编号和起止时间。例：cut freeze 第1集 c_ab12 --at 1.5 --linked。'
HOW['canvas'] = ('例：cut canvas 第1集 --ratio 9:16 --fps 30 --background "#233044"。'
                 '比例可选 16:9、9:16、1:1、4:3、3:4、21:9，保留长边。也可以直接指定 --size 1080x1920。'
                 '宽高各 16 到 8192，帧率 1 到 120，支持 24000/1001。只改指定的项目，原剪点保留。')
HOW['canvas'] += picture_facts.FILL_HOW
USAGE['canvas'] = USAGE['canvas'].replace(' [--background "#底色"]', ' [--background "#底色"] [--fill blur|素材/背景.png|none]')
HOW['key'] = ('一条命令只改指定时间的一个属性。属性选 x、y、scale、rotation、opacity、volume。坐标、缩放、透明度和音量按比例，旋转按度。'
              '例：cut key 第1集 c_ab12 --prop scale --at 2 --value 1.2 在全片第 2 秒放大到 120%。已有点只改值。'
              '不写 --value 就按原曲线补点，改成 --remove 只删这个点。移动同一刻的所有点用 cut keymove，查看相邻位置用 cut keys。')
HOW_OF = {'canvas':'canvas', 'key':'key', 'freeze':'freeze', 'ramp':'ramp', 'curve': 'curve', 'swap': 'swap', 'transition':'transition','play':'play','find':'find', 'keymove':'keymove', 'preset':'preset', 'paste':'paste', 'keys':'keys', 'motion': 'motion', 'duck': 'duck', 'new': 'new', 'add': ('frames', 'rows'), 'trim': ('frames', 'ripple'), 'rm': 'ripple', 'split': 'frames', 'set': ('frames', 'shot'), 'subs': 'subs', 'words': 'words'}
HOW['grade'] = grade.HOW; HOW_OF['set'] += ('grade',); HOW_OF['key'] = (HOW_OF['key'], 'grade')   # 调色
USAGE['adjust'] = grade.USAGE; EXAMPLE['adjust'] = grade.EXAMPLE; HOW['adjust'] = grade.HOW_ADJUST; HOW_OF['adjust'] = ('adjust', 'grade')


def parser(op):
    p = Parser(prog=f'cut {op}', add_help=False, allow_abbrev=False)
    p.add_argument('episode')
    if op not in ('show', 'note', 'new', 'keys', 'play'):
        p.add_argument('--why', default='')
    if op not in ('show', 'note', 'keys', 'play'):
        p.add_argument('--force', action='store_true')
    return p


SWITCHES = ('--sync', '--preview', '--confirm-voice', '--cut', '--remove', '--linked', '--magnet', '--auto-track', '--new-track', '--same-track', '--loop', '--force', '--replace', '--ripple', '--packed', '--fit', '--retime', '--snap', '--put', '--listen', '--all')   # 不带值的开关：后面紧跟的 键=值 不是它的值（--packed volume=0 被当成一个选项的值）


LOOSE_BOOL = {'bold', 'italic', 'hidden', 'reverse', 'flip_h', 'flip_v', 'shadow'}
LOOSE_BOOL |= {'underline', 'vertical'}


def loosen(argv, skip=()):
    """--fade-in 1.5、--y=-0.85 这种把属性写成选项的，换成 fade_in=1.5、y=-0.85。只换属性名（cut format 里那些），命令自己的选项（skip）不动。"""
    out, k = [], 0
    while k < len(argv):
        token = argv[k]
        m = re.match(r'^--([A-Za-z][A-Za-z_-]*)(?:=(.*))?$', token, re.S)
        key = m[1].replace('-', '_').lower() if m else ''
        if m and key in ANY_KEY and key not in skip:
            if m[2] is not None:
                out.append(f'{key}={m[2]}')
                k += 1
                continue
            if k + 1 < len(argv) and not argv[k + 1].startswith('--'):
                out.append(f'{key}={argv[k + 1]}')
                k += 2
                continue
            if key in LOOSE_BOOL:
                out.append(f'{key}=true')
                k += 1
                continue
        out.append(token)
        k += 1
    return out


def split_sets(argv, every=False):
    """(其余参数, [(键, 原样的值)])：写成 键=值 的属性挑出来（every 为假时只挑认得的属性名，免得把一句带等号的字当成属性）。
    紧跟在 --why 这类选项后面的那个是选项的值，不当属性。"""
    rest, sets, after_option = [], [], False
    for token in argv:
        m = re.match(r'^([A-Za-z_]+)=(.*)$', token, re.S)
        if not after_option and m and (every or m[1] in ANY_KEY | {'start', 'duration', 'media', 'id', 'solid'}):
            sets.append((m[1], m[2]))
        else:
            rest.append(token)
        after_option = token.startswith('--') and '=' not in token and token not in SWITCHES
    return rest, sets


def r6(v):
    return round(float(v), 6)


def s1(v):
    """给人看的秒数：最多一位小数。"""
    return ('%.1f' % v).rstrip('0').rstrip('.') if v is not None else '?'


def book(rel):
    """填进【素材】的样子：文件名带扩展名，加书名号。"""
    named = Path(str(rel or '')).name
    return f'《{named}》' if named else ''


def lane(t):
    """填进【轨道】的那条轨的叫法（表里 lane.*），不说编号。"""
    title = t.get('name') or ''
    if t.get('main'):
        return fill('lane.main')
    kind = fill(f'lane.kind_{t.get("kind")}')
    return fill('lane.named', {'种类轨': kind, '轨名': title}) if title else fill('lane.plain', {'种类轨': kind})


def piece_name(t, c):
    """填进【片段】的那一段的叫法（表里 clip.*）：字就给字的开头，画面声音给素材名和从第几秒起。"""
    if t.get('kind') == 'text':
        words = str(c.get('text') or '').replace(chr(10), ' ').strip()
        return fill('clip.text', {'字': f'「{words[:12]}{"…" if len(words) > 12 else ""}」'})
    if c.get('solid'):
        return fill('clip.solid')
    if c.get('adjust'):
        return grade.shown(c)
    return fill('clip.media', {'素材': book(c.get('media')), '起': s1(c.get('in', 0))})


def sec(v):
    return ('%.3f' % v).rstrip('0').rstrip('.') if v is not None else '?'


LONGEST = 1e6   # 秒：时间线上、素材里的时间都不会超过它（和 in 的上限一样）


def number(text, what):
    if frame_count(text) is not None:
        raise Bad(f'{what} 在这里只认秒，你写的 {text} 是帧号。时间线上的位置、片段长度按秒写（帧号 ÷ 帧率，24 帧每秒的第 120 帧是 5 秒）；'
                  f'只有视频素材的 --in、--dur、--head、--tail 和 split 的 --at 能写 120f 这样的素材帧号。')
    try:
        v = float(text)
    except (TypeError, ValueError):
        raise Bad(f'{what} 要写一个数（秒），你写的是 {json.dumps(text, ensure_ascii=False)}。')
    if v != v or not -LONGEST <= v <= LONGEST:
        raise Bad(f'{what} 要写 {sec(-LONGEST)} 到 {sec(LONGEST)} 之间的一个数（秒），你写的是 {json.dumps(text, ensure_ascii=False)}。')
    return v


def canvas_fps(text):
    """--fps：23.976、24000/1001、25、60 这类，1 到 120。存成三位小数（导出照 23.976、29.97 认回 24000/1001、30000/1001）。"""
    m = re.fullmatch(r'\s*(\d+)\s*/\s*(\d+)\s*', str(text))
    try:
        v = int(m[1]) / int(m[2]) if m and int(m[2]) else float(text)
    except (TypeError, ValueError):
        v = None
    if v is None or v != v or not 1 <= v <= 120:
        raise Bad(f'--fps 写每秒几帧，1 到 120，比如 23.976、24000/1001、25、60；你写的是 {json.dumps(str(text), ensure_ascii=False)}。')
    return round(v, 3)


def canvas_size(text):
    """--size：宽x高（x、×、* 都认），16 到 8192。"""
    m = re.fullmatch(r'\s*(\d+)\s*[xX×*]\s*(\d+)\s*', str(text))
    if not m or not all(16 <= int(v) <= 8192 for v in (m[1], m[2])):
        raise Bad(f'--size 写成 宽x高，各在 16 到 8192 之间，比如 1920x1080、1080x1920；你写的是 {json.dumps(str(text), ensure_ascii=False)}。')
    return int(m[1]), int(m[2])


# ---------- 文件、轨道、片段 ----------

def project_entry(work, rel):
    """只走项目内逐层核过的普通目录，拒绝中途跳出又绕回来的链接。"""
    parent = Path(work)
    for part in Path(rel).parts:
        if part in ('.', '..') or Path(part).anchor:
            raise Bad('请使用项目文件夹内的相对路径。')
        parent /= part
        if junction_or_link(parent):
            raise Bad(f'{rel} 经过链接。请使用项目文件夹里的普通文件。')
    return inside(work, rel)


def episode(work, given, must=True):
    """(集名, 相对路径, 绝对路径)。集名就是 时间线/ 里的文件名，不带 .json；写成 时间线/集名.json 也认。"""
    name = str(given).replace('\\', '/').strip().strip('/')
    name = name[len(DIR) + 1:] if name.startswith(DIR + '/') else name
    name = name[:-5] if name.lower().endswith('.json') else name
    if not name or '/' in name or name.startswith('.') or re.search(r'[:*?"<>|\x00-\x1f]', name) or name.endswith(('.live', '.busy', '.lock')) or len(name) > 80:
        raise Bad(f'集名写错了：{given!r}。集名就是 {DIR}/ 里的文件名，不带 .json、不带 / ，比如 第1集。')
    if re.fullmatch(r'(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])', name.split('.')[0].rstrip(' ')) or name != name.rstrip('. '):
        raise Bad(f'集名 {name!r} 不能用：CON、PRN、AUX、NUL、COM1 到 COM9、LPT1 到 LPT9 是 Windows 的保留名字（带不带扩展名都是），名字末尾也不能是点或空格，建出来的文件会打不开、删不掉。换一个，比如 第1集。')
    rel = f'{DIR}/{name}.json'
    path = project_entry(work, rel)
    if not live.plain_file(path):
        raise Bad(f'{rel} 不是项目里独立的时间线文件。')
    if must and not path.is_file():
        have = sorted(p.stem for p in path.parent.glob('*.json')) if path.parent.is_dir() else []
        raise Bad(f'没有 {rel}。用 cut list 查集名，或者用 cut new {name} --from 素材 建这一集' + (f'；现有的集：{"、".join(have[:12])}。' if have else '。'))
    return name, rel, path


def track_of(doc, tid):
    for t in doc['tracks']:
        if isinstance(t, dict) and t.get('id') == tid:
            return t
    named = [t for t in doc['tracks'] if isinstance(t, dict) and tid and t.get('name') == tid]
    if len(named) == 1:   # 写轨道名字也认（cut add --track 口播）
        return named[0]
    if len(named) > 1:
        raise Bad(f'有 {len(named)} 条轨都叫「{tid}」：{"、".join(label(t) for t in named)}。改写编号，比如 {named[0]["id"]}。')
    have = '、'.join(label(t) for t in doc['tracks'] if isinstance(t, dict)) or '没有轨'
    raise Bad(f'没有编号 {tid} 的轨。现有的轨：{have}。用 cut show 看编号。')


def clip_of(doc, cid):
    for t in doc['tracks']:
        for c in t.get('clips') or []:
            if isinstance(c, dict) and c.get('id') == cid:
                return t, c
    lane_hit = next((t for t in doc['tracks'] if isinstance(t, dict) and cid in (t.get('id'), t.get('name'))), None)
    if lane_hit is not None:   # cut rm 集名 v2
        raise Bad(f'{cid} 是一条轨（{label(lane_hit)}），这里要写片段编号（c_ 开头）。看这条轨上有哪些片段：cut show 集名 {lane_hit["id"]}；'
                  '整条轨照单子换掉用 cut add 集名 --rows 单子 --replace。')
    raise Bad(f'没有编号 {cid} 的片段。用 cut show 看这一集现在有哪些片段、编号是什么。')


def label(t):
    return f'{t.get("id")}「{t.get("name") or KIND.get(t.get("kind"), "")}」'


def first(doc, kind, main=False):
    for t in doc['tracks']:
        if t.get('kind') == kind and (not main or t.get('main')):
            return t
    return first(doc, kind) if main else None


def tail(track, skip=None):
    return max([c['start'] + c['duration'] for c in track['clips'] if c.get('id') != skip] or [0])


SNAP = 0.002   # 写的秒数离某一段的结尾不到 2 毫秒：当成接在那个结尾上


def snapped(v, ends):
    """写的秒数离某一段的结尾不到 SNAP 时，就照那个结尾放。回话和 cut show 把秒数写成三位小数，按帧取整的片段真的结尾常多出万分之一秒，
    照显示的数写 --at 就差这一点被当成重叠。"""
    near = min(ends, key=lambda e: abs(e - v), default=None)
    return near if near is not None and abs(near - v) <= SNAP else v


def where(track, at, skip=None):
    """--at 写的秒数，或 end（接在这条轨最后一段后面）。"""
    if at in (None, '', 'end', '尾', '最后'):
        return r6(tail(track, skip))
    v = number(at, '--at')
    if v < 0:
        raise Bad('--at 不能是负数：时间线从 0 秒开始。')
    return r6(snapped(v, [c['start'] + c['duration'] for c in track['clips'] if c.get('id') != skip]))


def free(track, start, dur, skip=None, hint='at'):
    """同一条轨上不能重叠：重叠了照实说和谁重叠、这条轨哪里空着，下一步照命令说（hint：at 是能写 --at 的命令，trim、subs 各有说法）。"""
    end = start + dur
    if not 0 <= start <= LONGEST or not 0 < end <= LONGEST:
        raise Bad(f'时间要在 0 到 {sec(LONGEST)} 秒之间，这一步算出来是 {sec(start)} 到 {sec(end)} 秒，没有改。')
    for c in track['clips']:
        if c.get('id') == skip:
            continue
        if start < c['start'] + c['duration'] - EPS and c['start'] < end - EPS:
            nxt = {'at': f'可以 --at end 接在后面，或者先挪开、剪短 {c["id"]}。', 'trim': f'少拉长一点，或者先挪开、剪短 {c["id"]}' + ('。' if track.get('kind') == 'text' else '；要后面的一起往后挪就加 --ripple。'),
                   'subs': f'用 --offset 把字幕整体挪开，或者先挪开、删掉 {c["id"]}。'}.get(hint, '')
            raise Bad(f'{label(track)} 上 {sec(start)} 到 {sec(end)} 秒和 {c["id"]}（{sec(c["start"])} 到 {sec(c["start"] + c["duration"])} 秒）重叠，没有改。'
                      f'这条轨最后一段在 {sec(tail(track, skip))} 秒结束，{nxt}')


def lock_words(*tracks):
    """锁着的轨是谁锁的：成员用 cut track lock 锁的记了 locked_by，剪辑页上点锁的没有。"""
    who = list(dict.fromkeys(t.get('locked_by') for t in tracks))
    if who == [None] or not who:
        return '被用户在剪辑页上锁住了'
    if None in who:
        return '锁住了（有的是用户在剪辑页上锁的，有的是成员用 cut track lock 锁的）'
    return f'被{"、".join(f"「{x}」" for x in who)}用 cut track lock 锁住了'


def open_track(track):
    if track.get('locked'):
        raise Bad(f'{label(track)} {lock_words(track)}，没有改。要改请先问用户。')


def new_id(doc, prefix='c_'):
    used = {c.get('id') for t in doc['tracks'] for c in t.get('clips') or []} | {t.get('id') for t in doc['tracks']}
    for n in range(200):
        cid = prefix + secrets.token_hex(2 if n < 100 else 3)
        if cid not in used:
            return cid
    raise Bad('编号用完了，这不该发生。')


def above_of(doc, ref, at, at_given=True):
    """cut add --above：(先试的轨, dict(base=参照轨号, at=放在第几秒, fresh=要新加时用的空轨))。
    ref 写轨号、轨名或片段编号（片段就看它在哪条轨）；先试的是参照轨在数组里往后第一条画面轨（画面轨按数组先后从下往上画），没有就是新加的那条。
    写片段编号又没写 --at 时从那个片段开头放；写轨时一定要写 --at 秒。"""
    ref = str(ref or '').strip()
    clip = None
    # 片段编号不只 c_ 开头（剪辑页建的、切出来的是 v 开头一串）：时间线里真有这个片段就按片段，否则按轨号、轨名
    if any(isinstance(c, dict) and c.get('id') == ref for t in doc['tracks'] if isinstance(t, dict) for c in t.get('clips') or []):
        base, clip = clip_of(doc, ref)
    else:
        base = track_of(doc, ref)
    if base.get('kind') != 'video':
        raise Bad(f'--above 要写一条画面轨或画面轨上的片段，{label(base)} 不是画面轨。用 cut show 看编号。')
    if at in (None, '', 'end', '尾', '最后'):
        if at_given:
            raise Bad(f'--above 放在第几秒要写秒数（--at 12.5）；不写 --at 就从 {ref} 那个片段开头放。--at end 在这里不认。')
        if clip is None:
            raise Bad(f'--above {ref} 写的是一条轨，要用 --at 秒说放在第几秒；或者 --above 写那段实拍的片段编号，就从它开头放。')
        start = r6(clip['start'])
    else:
        start = number(at, '--at')
        if start < 0:
            raise Bad('--at 不能是负数：时间线从 0 秒开始。')
        start = r6(start)
    tracks = doc['tracks']
    i = next(k for k, x in enumerate(tracks) if x is base)
    up = next((x for x in tracks[i + 1:] if isinstance(x, dict) and x.get('kind') == 'video'), None)
    n = 1
    while any(x.get('id') == f'v{n}' for x in tracks if isinstance(x, dict)):
        n += 1
    fresh = dict(id=f'v{n}', kind='video', name='', muted=False, hidden=False, locked=False, clips=[])
    return (up or fresh), dict(base=base['id'], at=start, fresh=fresh)


def usable_above(track, start, dur):
    """--above 先试的那条轨能不能直接放：没锁、没藏、没关声音（关了声音的画面轨，放上去的那段原声会听不到），这几秒空着。"""
    if track.get('locked') or track.get('hidden') or track.get('muted'):
        return False
    return all(c['start'] + c['duration'] <= start + EPS or start + dur <= c['start'] + EPS for c in track.get('clips') or [])


def place(track, clip):
    track['clips'].append(clip)
    track['clips'].sort(key=lambda c: c['start'])


# ---------- 素材 ----------

def media_kind(rel):
    """按扩展名猜：image、audio、video；不认识的扩展名回 None。"""
    ext = Path(rel).suffix.lower()
    return 'image' if ext in IMAGE else 'audio' if ext in AUDIO else 'video' if ext in VIDEO else None


def media_path(work, given, *, independent=False):
    """(规整以后的相对路径, 绝对路径)。去掉 ./ 和空段；.. 、盘符、末尾带点或空格的段（Windows 打开时会去掉，扩展名就对不上了）都拒绝。"""
    raw = str(given).replace('\\', '/').strip()
    parts = [x for x in raw.split('/') if x not in ('', '.')]
    if (not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts
            or any(x != x.rstrip('. ') or ':' in x or re.search(r'[\x00-\x1f*?"<>|]', x) for x in parts)):
        outside = raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts
        raise Bad(f'素材要写项目文件夹里的相对路径，用 / 分隔，比如 素材/开头.mp4。你写的是 {json.dumps(str(given), ensure_ascii=False)}；'
                  '项目外面的文件要先放进项目文件夹，名字末尾不要带点或空格。'
                  + ('片源很大（比如整部电影）时别整份复制，用 sources add "片源文件夹完整路径" 把它的文件夹接进项目，同一个盘上不复制。' if outside else ''))
    rel = '/'.join(parts)
    path = project_entry(work, rel) if independent else inside(work, rel)
    if independent and not live.plain_file(path):
        raise Bad(f'{rel} 请换成项目内独立的普通文件。')
    inner = path.relative_to(Path(os.path.realpath(work))).parts if path != Path(os.path.realpath(work)) else ()
    if inner and inner[0].lower() == '.creator' and not (len(inner) > 1 and inner[1].lower() == 'scratch'):
        raise Bad(f'{rel} 在 .creator 里，是软件自己的内部文件，不读（.creator/scratch 除外；放上时间线的素材还要先挪到 {PROCESSED}/）。')
    if not path.is_file():
        raise Bad(f'项目里没有 {rel}。确认路径（相对项目文件夹）写对了，项目外面的文件要先放进项目文件夹。')
    return rel, path


PROCESSED = f'{DIR}/处理过的素材'   # 自己做的图、处理过的片段放这里再放进时间线（时间线本身表达不了的效果先做成素材再放）


SCRATCH = '.creator/scratch/'


def placeable(rel, scratch_ok=False):
    """放上时间线的素材不能在点开头的文件夹里（.creator/scratch 这类草稿区）：剪辑页和导出都不读点开头的路径（shell/inside.cjs），
    放上去当时不报错，到导出才被拒。在放的时候就拒，并说该挪到哪。scratch_ok：草稿区里的由 bring_in 替它复制出来再放，不拒。"""
    if scratch_ok and rel.lower().startswith(SCRATCH):
        return
    hidden = next((x for x in rel.split('/')[:-1] if x.startswith('.')), None)
    if hidden:
        raise Bad(f'{rel} 在点开头的文件夹 {hidden}/ 里（草稿区），剪辑页和导出都读不到，放上去也出不了片，没有放。'
                  f'先把它复制到项目里的 {PROCESSED}/（比如 {PROCESSED}/{Path(rel).name}），再 cut add 那一份。')


def bring_in(work, mrel, mpath):
    """草稿区（.creator/scratch）里做好的素材，剪辑页和导出读不到：替它复制进 时间线/处理过的素材/ 再放。那里已经有一模一样的就直接用；同名不同内容的另存 _2。
    回 (相对路径, 绝对路径, 给回话的一句)；不在草稿区的原样交回。"""
    if not mrel.lower().startswith(SCRATCH):
        return mrel, mpath, ''
    folder = project_entry(work, PROCESSED)
    if not folder.resolve().is_relative_to(Path(os.path.realpath(work))):
        raise Bad(f'{PROCESSED}/ 的真实位置在项目外面（路上有链接或目录联接），不往里面复制。请用户把它换成普通文件夹。')
    folder.mkdir(parents=True, exist_ok=True)
    stem, ext, n = Path(mrel).stem, Path(mrel).suffix, 1
    while True:
        dest = folder / f'{stem}{"" if n == 1 else "_" + str(n)}{ext}'
        if junction_or_link(dest) or not live.plain_file(dest):
            raise Bad(f'{PROCESSED}/{dest.name} 不是独立文件。请换个文件名。')
        if not dest.exists():
            from .temp_folder import TempFolder
            with TempFolder(dir=folder) as stage:
                tmp = Path(stage) / dest.name
                shutil.copyfile(mpath, tmp)
                dest = publish(tmp, folder / Path(mrel).name)
            break
        if dest.is_file() and dest.stat().st_size == Path(mpath).stat().st_size and filecmp.cmp(dest, mpath, shallow=False):
            break
        n += 1
    rel = f'{PROCESSED}/{dest.name}'
    return rel, dest, f'{mrel} 在草稿区，剪辑页和导出读不到，已经复制到 {rel}，放的是那一份。'


def sideways(path, kind):
    """苹果上用：手机竖着拍的片子、照片，存的是横躺的画面加一个方向标记，ffprobe 报的宽高没转过来，照它建的画布就是横的。回真表示看的时候宽高要对调。"""
    what = 'frame_side_data=rotation' if kind == 'image' else 'stream_side_data=rotation'
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-read_intervals', '%+#1', '-show_entries', what, '-of', 'json', str(path)],
                              capture_output=True, timeout=20, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        data = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
        turns = [side.get('rotation') for one in [*(data.get('streams') or []), *(data.get('frames') or [])] for side in one.get('side_data_list') or []]
        return any(abs(round(float(turn))) % 180 == 90 for turn in turns if turn is not None)
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
        return False


def probe(path):
    """{kind, width, height, duration, has_audio, fps}，读不出来回 None。"""
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,width,height,avg_frame_rate:format=duration', '-of', 'json', str(path)],
                              capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
        data = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    streams = data.get('streams') or []
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    audio = any(s.get('codec_type') == 'audio' for s in streams)
    if not video and not audio:
        return None
    kind = media_kind(str(path))
    kind = 'audio' if not video else 'image' if kind == 'image' else 'video'
    if video and sys.platform == 'darwin' and sideways(path, kind):
        video['width'], video['height'] = video.get('height'), video.get('width')
    try:
        duration = float((data.get('format') or {}).get('duration') or 0)
    except ValueError:
        duration = 0.0
    fps = 30.0
    if video and re.fullmatch(r'\d+/\d+', str(video.get('avg_frame_rate') or '')):
        a, b = map(int, video['avg_frame_rate'].split('/'))
        fps = round(a / b, 3) if a and b else 30.0
    return dict(kind=kind, width=int((video or {}).get('width') or 0), height=int((video or {}).get('height') or 0),
                duration=0.0 if kind == 'image' else round(duration, 3), has_audio=audio, fps=fps)


# ---------- 按帧号 ----------
# 写成 120f（或 120帧）的是素材自己的第几帧，从 0 数，按素材自己的帧率（24000/1001 这种分数）算。
# 时间线里素材的秒数从容器的起点算（导出用 ffmpeg -ss，它也从容器起点算）：第 N 帧开始于 （画面起点 − 容器起点）+ N × den/num。
# 入点落在那一帧开始后 FRAME_PAD 秒：mkv 这类容器的帧时刻只到毫秒，比算出来的最多晚半毫秒。导出取「时刻不晚于入点的最后一帧」原来只容差 2 微秒，
# 入点正好写在算出来的时刻上，约一半的帧会取到前一帧；现在导出按素材时刻的精度多容差半个时间单位（mkv 半毫秒，shell/cut/export.cjs 的 SLACK），不垫也取得对，
# 垫着照旧（剪辑页预览用的浏览器 video 元素按什么容差取帧没核过）。不落在帧中间：落在中间的话 1/4 速慢放时第一帧只放一半，片尾还多漏进半帧。
FRAME_PAD = 0.002
FRAMES = re.compile(r'^\s*([+-]?\d+)\s*(?:[fF]|帧)\s*$')
GRIDS = {}   # (路径, 大小, 修改时间) → 量到的帧


def frame_count(text):
    """写的是 120f、-3f、120帧 这种就回整数，不是回 None。"""
    m = FRAMES.match(str(text if text is not None else ''))
    return int(m[1]) if m else None


def grid(path):
    """素材画面的帧：{num, den, offset, vfr}，offset 是第 0 帧在时间线秒数里的位置（画面起点 − 容器起点）。没有画面、读不出回 None。"""
    try:
        st = path.stat()
    except OSError:
        return None
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key in GRIDS:
        return GRIDS[key]
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe', '-format_whitelist',
                               'mov,matroska,webm,avi,flv,mpeg,mpegts,asf,hevc,h264,mxf,ogg,gif,apng',
                               '-select_streams', 'v:0', '-show_entries', 'stream=r_frame_rate,avg_frame_rate,start_time:format=start_time',
                               '-of', 'json', str(path)], capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
        data = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    stream = next(iter(data.get('streams') or []), None)
    if not isinstance(stream, dict):
        return None

    def rate(text):
        m = re.fullmatch(r'(\d+)/(\d+)', str(text or ''))
        return (int(m[1]), int(m[2])) if m and int(m[1]) and int(m[2]) and 1 <= int(m[1]) / int(m[2]) <= 240 else None

    def seconds(v, default):
        try:
            v = float(v)
            return v if v == v and abs(v) < LONGEST else default
        except (TypeError, ValueError):
            return default
    nominal, average = rate(stream.get('r_frame_rate')), rate(stream.get('avg_frame_rate'))
    if not nominal and not average:
        return None
    num, den = nominal or average
    vfr = bool(nominal and average and abs(average[0] / average[1] - num / den) > 0.005 * num / den)   # 标称和平均差半成以上：帧率不固定
    start = seconds(stream.get('start_time'), 0.0)
    out = dict(num=num, den=den, offset=start - seconds((data.get('format') or {}).get('start_time'), start), vfr=vfr)
    if len(GRIDS) > 64:
        GRIDS.clear()
    GRIDS[key] = out
    return out


def frame_at(g, n):
    """第 n 帧开始的时刻（时间线里素材的秒数）。"""
    return g['offset'] + n * g['den'] / g['num']


def frame_of(g, t):
    """素材第 t 秒落在第几帧里（从 0 数）。"""
    return max(0, int((t - g['offset']) * g['num'] / g['den'] + 1e-6) if t >= g['offset'] else 0)


def frames_ok(work, rel, kind, given, what):
    """要按帧号算：这段素材得是视频、读得出固定的帧率。回量到的帧；不行就照实说改写秒。"""
    if kind == 'audio':
        raise Bad(f'{rel} 是声音文件，声音没有帧号，{what} {given} 要改写成秒（帧号 ÷ 帧率就是秒，24 帧每秒的第 120 帧是 5 秒）。'
                  f'声音的入点、长度都按秒写，例：cut add 集名 {rel} --track a1 --in 5 --dur 3 --at 0（从声音的第 5 秒起用 3 秒，放在时间线 0 秒处）。')
    if kind != 'video':
        raise Bad(f'{rel} 是{"图片" if kind == "image" else "文字或纯色"}，没有帧号，{what} {given} 改写成秒。图片放多久写 --dur 3（秒）。')
    g = grid(inside(work, rel))
    if not g:
        raise Bad(f'读不出 {rel} 的帧率，按帧号算不了，{what} {given} 改写成秒。')
    if g['vfr']:
        raise Bad(f'{rel} 的帧率不固定（标称每秒 {sec(g["num"] / g["den"])} 帧，平均不是这个数），按帧号算不准，{what} {given} 改写成秒。')
    return g


def in_point(g, given, what):
    """入点：Nf 是第 N 帧开始后 FRAME_PAD 秒（第 0 帧前面没有帧，就是它的起点）。写秒的，离第 1 帧以后某一帧开头前后不到 FRAME_PAD 秒，
    也挪到那一帧开始后 FRAME_PAD 秒（AI 按 N×1001/24000 算、或照 ffprobe 抄的毫秒时刻，都会落在帧开头上）；离得远的照写的用。g 为 None 时只认秒。"""
    n = frame_count(given)
    if n is not None:
        if n < 0:
            raise Bad(f'{what} 的帧号从 0 数，不能是负数。')
        return r6(frame_at(g, n) + (FRAME_PAD if n else 0))
    v = number(given, what)
    if g and not g['vfr']:
        k = round((v - g['offset']) * g['num'] / g['den'])
        start = frame_at(g, k)
        if k >= 1 and start - FRAME_PAD <= v < start + FRAME_PAD:
            return r6(start + FRAME_PAD)
    return v


def media_grid(work, rel, kind):
    """视频素材量一下帧（给写秒的入点对齐帧开头用）；不是视频、读不出都回 None，不报错。"""
    return grid(inside(work, rel)) if kind == 'video' and rel else None


def span(g, given, speed, what):
    """长度：Kf 是放完 K 个素材帧要的时间线秒数（按片段的变速换算）；不是帧号回 None。"""
    n = frame_count(given)
    if n is None:
        return None
    return n * g['den'] / g['num'] / (speed or 1)


def known(doc, rel):
    m = (doc.get('media') or {}).get(rel)
    return m if isinstance(m, dict) else None


def remember(doc, rel, info):
    if info and not known(doc, rel):
        doc.setdefault('media', {})[rel] = {k: info[k] for k in ('kind', 'width', 'height', 'duration', 'has_audio') if k in info}


def peek(path, rel):
    """不拿锁读一眼（文件总是整份换上的）：看素材的长度记过没有，没记过的在拿锁之前先量好。"""
    try:
        return load_doc(path, rel)
    except (Bad, OSError):   # 量不到就留到锁里再读
        return None


def read_bytes(path):
    """读整份文件。别人（另一位成员、剪辑页）正好在换名换上新的一份时，Windows 上会一时打不开：等一下再读，最多一秒。"""
    for n in range(40):
        try:
            return path.read_bytes()
        except PermissionError:
            if n == 39:
                raise
            time.sleep(0.025)


def mark(path):
    """文件现在的样子（修改时间、大小）：一步里读完到写回之间，用它看剪辑页有没有存过。"""
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


NUMERIC = {k for kind in ALLOWED.values() for k, v in kind.items() if isinstance(v, tuple)}


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) <= LONGEST


def load_doc(path, rel, *, raw=None):
    """读时间线并查一遍结构：轨要有 kind 和 clips 列表，片段要有数字的 start、duration，数值属性要是数、keys 要是表。
    不对的照实说是哪一条、怎么办，不抛 Python 的错。手写的片段没有编号的，按轨和位置补一个每次都一样的编号（剪辑页读的时候也会补）。"""
    try:
        doc = json.loads((read_bytes(path) if raw is None else raw).decode('utf-8-sig'))
    except UnicodeDecodeError:
        raise Bad(f'{rel} 不是 UTF-8 的文字文件，读不了。先看 {DIR}/备份/ 里有没有好的一份，或者告诉用户这一集的文件坏了。')
    except ValueError as error:
        at = f'（第 {error.lineno} 行第 {error.colno} 个字附近断了）' if hasattr(error, 'lineno') else ''
        raise Bad(f'{rel} 不是完整的 JSON{at}，没有改。先看 {DIR}/备份/ 里有没有好的一份，或者告诉用户这一集的文件坏了。')
    if not isinstance(doc, dict) or doc.get('format') != FORMAT or not isinstance(doc.get('tracks'), list):
        raise Bad(f'{rel} 不是时间线文件：顶层要有 "format": "{FORMAT}" 和 tracks（格式用 cut format 看）。')
    if not isinstance(doc.get('revision'), int) or isinstance(doc.get('revision'), bool) or doc['revision'] < 0:
        doc['revision'] = 0
    for key, empty in (('changes', list), ('markers', list), ('post_off', list), ('canvas', dict), ('media', dict)):
        if not isinstance(doc.get(key), empty):
            doc[key] = empty()
    wrong = []
    fps = doc['canvas'].get('fps')
    if fps is not None and (isinstance(fps, bool) or not isinstance(fps, (int, float)) or not 1 <= fps <= 120):
        if isinstance(fps, str):
            try:
                how = canvas_fps(fps)
            except Bad:
                how = None
            hint = f'写成数 {how}（"24000/1001" 就是 23.976，"30000/1001" 是 29.97）' if how else '写成每秒几帧的数，比如 23.976、25、30'
            raise Bad(f'{rel} 的 canvas.fps 写成了字符串 {json.dumps(fps, ensure_ascii=False)}，剪辑页会当成每秒 30 帧。改成{hint}，别带引号；'
                      f'或者用 cut new 重建时写 --fps。没有改。')
        raise Bad(f'{rel} 的 canvas.fps 是 {json.dumps(fps, ensure_ascii=False)}，要写成每秒几帧的数（1 到 120），比如 23.976、25、30，别带引号。没有改。')
    for n, t in enumerate(doc['tracks'], 1):
        if not isinstance(t, dict) or t.get('kind') not in KIND or not isinstance(t.get('clips'), list):
            wrong.append(f'第 {n} 条轨（{t.get("id") if isinstance(t, dict) else t!r}）要有 kind（video、audio、text 之一）和 clips 列表')
            continue
        if not isinstance(t.get('id'), str) or not t['id']:
            t['id'] = f'{t["kind"][0]}{n}x'
        for m, c in enumerate(t['clips'], 1):
            if not isinstance(c, dict) or not all(finite(c.get(k)) for k in ('start', 'duration')):
                wrong.append(f'{t["id"]} 轨第 {m} 个片段要有数字的 start 和 duration（秒）')
                continue
            bad = [k for k in NUMERIC if k in c and c[k] is not None and not finite(c[k])]
            bad += [k for k in ('keys', 'crop', 'transition', 'mask') if k in c and c[k] is not None and not isinstance(c[k], dict)]
            bad += [k for k in ('media', 'text') if k in c and c[k] is not None and not isinstance(c[k], str)]
            if bad:
                wrong.append(f'{t["id"]} 轨第 {m} 个片段的 {"、".join(sorted(bad))} 写的不是对的类型')
    if wrong:
        raise Bad(f'{rel} 里有地方不是时间线的写法，没有改：' + '；'.join(wrong[:6]) + '。'
                  '照 cut format 的格式把这几处改对；改不了就告诉用户，等没人在剪时请用户在「剪辑」里打开这一集，软件会整理好。')
    used = {c.get('id') for t in doc['tracks'] for c in t['clips']} | {t.get('id') for t in doc['tracks']}
    for t in doc['tracks']:
        for m, c in enumerate(t['clips'], 1):
            if not isinstance(c.get('id'), str) or not c['id']:
                seed = hashlib.sha1(f'{t["id"]}|{m}|{c["start"]}|{c["duration"]}'.encode('utf-8')).hexdigest()
                n = 4
                while f'c_{seed[:n]}' in used:
                    n += 1
                c['id'] = f'c_{seed[:n]}'
                used.add(c['id'])
    return doc


class SourceTooShort(Bad):
    pass


def fits(clip, info):
    """素材够不够长：用掉 in + duration × speed 不能超过素材长度；定格片段只查入点在素材里。图片不算。"""
    if not info or not info.get('duration') or info.get('kind') == 'image':
        return
    if clip.get('freeze'):
        if clip.get('in', 0) > info['duration'] + 0.05:
            raise Bad(f'{clip["media"]} 只有 {sec(info["duration"])} 秒，定格的入点第 {sec(clip.get("in", 0))} 秒超出了。')
        return
    used = clip.get('in', 0) + clip['duration'] * clip.get('speed', 1)
    if used > info['duration'] + 0.05:
        raise SourceTooShort(f'{clip["media"]} 只有 {sec(info["duration"])} 秒，从第 {sec(clip.get("in", 0))} 秒起按 {sec(clip.get("speed", 1))} 倍用 {sec(clip["duration"])} 秒，'
                  f'要用到第 {sec(used)} 秒，超出了。剪短一点，或者把入点往前挪。')


# ---------- 属性 ----------

def loose_crop(text):
    """crop 的简写：t0.25,b0.19、t=0.25 b=0.19、{t:0.25,b:0.19}（引号被 PowerShell 吃掉的 JSON）或四个数（左、上、右、下）。认不出回原样，交给后面报错。"""
    s = re.sub(r'["\'{}\s]', '', text)
    nums = s.split(',')
    if len(nums) == 4 and all(re.fullmatch(r'\d*\.?\d+', x) for x in nums):
        return dict(zip('ltrb', (float(x) for x in nums)))
    parts = re.findall(r'([ltrb])[:=]?(\d*\.?\d+)', s)
    if parts and re.fullmatch(r'(?:[ltrb][:=]?\d*\.?\d+,?)+', s):
        return {k: float(x) for k, x in parts}
    return text


def value_of(key, raw, kind):
    spec = ALLOWED[kind][key]
    if spec in (TEXT, COLOR, ALIGN, CURVE, 'label'):
        try:
            parsed = json.loads(raw)
            raw = parsed if isinstance(parsed, str) else raw
        except ValueError:
            pass
    else:
        try:
            raw = json.loads(raw)
        except ValueError:
            if spec in (TRANS, CROP, 'mask', 'blend', grade.SPEC):   # crop=t0.25,b0.19 这种不用 JSON 的写法，到 check 里再认
                pass
            else:
                raise Bad(f'{key}={raw} 的值读不出来：{"写 true 或 false" if spec == BOOL else "写一个数" if isinstance(spec, tuple) else "写 JSON"}。')
    return raw


MASK_SHAPES = ('ellipse', 'rect', 'linear', 'mirror')
# 混合模式：英文名（时间线里写的）和剪映的中文叫法都认
BLEND_NAMES = {'multiply': '正片叠底', 'screen': '滤色', 'overlay': '叠加', 'soft_light': '柔光', 'hard_light': '强光', 'lighten': '变亮', 'darken': '变暗',
               'color_burn': '颜色加深', 'color_dodge': '颜色减淡', 'linear_burn': '线性加深'}


def blend_value(v):
    name = str(v).strip().lower().replace('-', '_') if isinstance(v, str) else v
    name = {zh: en for en, zh in BLEND_NAMES.items()}.get(name, name)
    name = {'softlight': 'soft_light', 'hardlight': 'hard_light', 'burn': 'color_burn', 'dodge': 'color_dodge', 'linearburn': 'linear_burn', '正常': 'normal'}.get(name, name)
    if name != 'normal' and name not in BLEND_NAMES:
        raise Bad('blend 写这几种之一：' + '、'.join(f'{en}（{zh}）' for en, zh in BLEND_NAMES.items()) + '；中文名也认，比如 blend=正片叠底。恢复正常叠上去写 blend=none。')
    return name




def mask_value(value):
    """窗口和命令统一使用裁剪后的相对位置。简写省略的字段只取默认值。"""
    if isinstance(value, str):
        shape, *fields = value.split(',')
        value = {'shape': shape.strip()}
        for part in fields:
            field, sep, raw = part.strip().partition('=')
            if not sep or field in value or field not in ('x', 'y', 'w', 'h', 'feather', 'invert', 'angle'):
                raise Bad('蒙版参数请按这个例子写，每项只写一次。mask=ellipse,x=0.5,y=0.5,w=0.8,h=0.8,feather=0.1,invert=false,angle=30（angle 是蒙版自己转几度，顺时针为正）')
            try:
                value[field] = json.loads(raw)
            except (ValueError, RecursionError):
                raise Bad(f'蒙版的 {field} 写法不对。反选用 invert=true 或 invert=false，其他参数用 0 到 1 的小数。') from None
    if not isinstance(value, dict) or value.get('shape') not in MASK_SHAPES:
        raise Bad('椭圆用 mask=ellipse，矩形用 mask=rect，线性（一条线分两半，留上面）用 mask=linear，镜面（一条横带，带宽写 h）用 mask=mirror，'
                  '要斜着就加 angle=度数；取消蒙版用 mask=none。')
    result = dict(shape=value['shape'], x=0.5, y=0.5, w=0.8, h=0.8, feather=0, invert=False)
    if value['shape'] in ('linear', 'mirror'):   # 线性不看 w、h；镜面只看 h（带宽）
        result.update(w=1, h=1 if value['shape'] == 'linear' else 0.3)
    if set(value) - set(result) - {'angle'} or not isinstance(value.get('invert', False), bool):
        raise Bad('请只写形状 shape、中心 x 和 y、大小 w 和 h、羽化 feather、反选 invert、转角 angle。反选用 true 或 false。')
    result.update(value)
    if 'angle' in result:
        if not finite(result['angle']) or not -360 <= result['angle'] <= 360:
            raise Bad('蒙版的 angle 写 -360 到 360 之间的度数（顺时针为正），没有改。')
        result['angle'] = r6(result['angle'])
        if not result['angle']:
            del result['angle']
    for key in ('x', 'y', 'w', 'h', 'feather'):
        low = 0.01 if key in ('w', 'h') else 0
        if not finite(result[key]) or not low <= result[key] <= 1:
            raise Bad(f'蒙版的 {key} 要写 {low} 到 1 之间的数字，没有改。')
        result[key] = r6(result[key])
    return result


def check(kind, key, v, clip):
    spec = ALLOWED[kind][key]
    if isinstance(spec, tuple):
        lo, hi = spec
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            raise Bad(f'{key} 要写一个数，你写的是 {v!r}。')
        if not lo <= v <= hi:
            shown = sec(v) if abs(v) < 1e15 else f'{str(v)[:12]}…（{len(str(abs(v)))} 位）'   # 几百位的整数 JSON 读得出来，换成小数会溢出：照原样截一段给人看
            raise Bad(f'{key} 只能在 {sec(lo)} 到 {sec(hi)} 之间，你写的是 {shown}，没有改。')
        return r6(v)
    if spec == BOOL:
        if not isinstance(v, bool):
            raise Bad(f'{key} 写 true 或 false，你写的是 {v!r}。')
        return v
    if spec == TEXT:
        if not isinstance(v, str):
            raise Bad(f'{key} 要写字。')
        if key == 'text' and not v.strip():
            raise Bad('字不能是空的；不要这句就用 cut rm 删掉。')
        if key == 'shot':
            return shot_name(v)
        if key == 'font':
            return more_ops.font_name(v)   # 本机没有的字体拒绝并给最像的
        if key == 'group' and len(v) > 40:
            raise Bad(f'group 最多 40 个字，你写了 {len(v)} 个。')
        return v
    if spec == COLOR:
        if isinstance(v, str) and re.fullmatch(r'[0-9a-fA-F]{6}', v.strip()):   # 不带 # 也认：PowerShell 里空格后面的 # 是注释（gfx 已经这样）
            v = '#' + v.strip()
        if not isinstance(v, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', v):
            raise Bad(f'{key} 写成 ffffff 或 #ffffff 这样的颜色，你写的是 {v!r}。')
        return v.lower()
    if spec == CURVE:
        if v not in CURVES:
            raise Bad(f'{key} 写的是 {json.dumps(v, ensure_ascii=False)}，只有 {"、".join(CURVES)} 这几种走法（不写就是匀速）。')
        return v
    if spec == ALIGN:
        if v not in ('left', 'center', 'right'):
            raise Bad(f'align 写 left、center、right 之一，你写的是 {v!r}。')
        return v
    if spec == 'label':
        return more_ops.label_value(v)
    if spec == 'mask':
        return mask_value(v)
    if spec == 'blend':
        return blend_value(v)
    if spec == grade.SPEC:
        return grade.check(key, v)
    if spec == CROP:
        if isinstance(v, str) and v.strip().lower() == 'auto':
            raise Bad('crop=auto 要用在已经放上时间线的片段上：cut set 集名 片段编号 crop=auto（量这一段素材的黑边，裁净后按这一集的画幅铺满）。')
        if isinstance(v, str):   # PowerShell 里不加引号的大括号直接报语法错：认 t0.25,b0.19、t=0.25,b=0.19 和 0,0.25,0,0.19（左、上、右、下）
            v = loose_crop(v)
        if not isinstance(v, dict) or set(v) - {'l', 't', 'r', 'b'}:
            raise Bad('crop 写成 crop=t0.25,b0.19（左 l、上 t、右 r、下 b 各裁掉几成，不写的边是 0），也可以写 crop=0,0.25,0,0.19（左、上、右、下）或 JSON {"l":0.1,"t":0,"r":0.1,"b":0}。')
        box = {k: v.get(k, 0) for k in ('l', 't', 'r', 'b')}
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 0.95 for x in box.values()) or box['l'] + box['r'] > 0.95 or box['t'] + box['b'] > 0.95:
            raise Bad('crop 每一边 0 到 0.95，左右加起来、上下加起来都不能超过 0.95。')
        return {k: r6(x) for k, x in box.items()}
    if spec == TRANS:
        if isinstance(v, str):
            m = re.fullmatch(r'([^:：]+)(?:[:：](\d+(?:\.\d+)?|\.\d+))?', v.strip())
            kind = presets.transition_kind(m[1]) if m else None
            if not kind or kind == 'none':
                raise Bad('transition 写 dissolve:0.5 或 叠化:0.5（叠化半秒）、闪黑:0.4、向左擦除:0.5，中文名、英文名都行，全部种类：'
                          + presets.transition_names() + '。去掉写 none。')
            v = dict(kind=kind, duration=float(m[2] or 0.5))
        if isinstance(v, dict) and isinstance(v.get('kind'), str):   # JSON 里写中文名也认
            v = dict(v, kind=presets.transition_kind(v['kind']) or v['kind'])
        if not isinstance(v, dict) or v.get('kind') not in set(presets.TRANSITIONS) - {'none'} or not isinstance(v.get('duration', 0.5), (int, float)) or not 0.1 <= v.get('duration', 0.5) <= 5:
            raise Bad('transition 的种类是 ' + presets.transition_names() + ' 之一（中文名、英文名都行），长度 0.1 到 5 秒。')
        return dict(kind=v['kind'], duration=r6(v.get('duration', 0.5)))
    if spec == KEYS:
        if not isinstance(v, dict):
            raise Bad('keys 写成 {"scale":[[0,1],[2,1.2]]}：属性对应 [片段里的第几秒, 值] 的列表。')
        out = {}
        for prop, points in v.items():
            if prop not in KEYABLE[kind]:
                raise Bad(f'{KIND[kind]}片段上能打关键帧的只有 {"、".join(sorted(KEYABLE[kind]))}，没有 {prop}。')
            lo, hi = KEYRANGE[prop]
            if not isinstance(points, list) or not points or not all(isinstance(p, list) for p in points):
                raise Bad(f'keys 里 {prop} 要写成 [[秒, 值], …]；要缓动写成 [秒, 值, "in_out"]，意思是从这个关键帧走到下一个关键帧用这条曲线。')
            for n, p in enumerate(points, 1):
                if len(p) not in (2, 3, 5) or any(isinstance(x, bool) or not isinstance(x, (int, float)) or x != x for x in p[:2]):
                    raise Bad(f'keys 里 {prop} 第 {n} 个关键帧写错了：要写成 [秒, 值] 或 [秒, 值, "in_out"]，秒和值是数（曲线名写在第三个）。')
                if len(p) > 2 and p[2] not in CURVES and not presets.handles(p[2]):
                    raise Bad(f'keys 里 {prop} 第 {n} 个关键帧的曲线 {p[2]!r} 不认识，可用 {"、".join(CURVES)} 或 bezier:0.1:0.9（不写就是匀速）。')
                if len(p) == 5 and not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in p[3:]) or len(p) == 5 and not 0 <= p[3] < p[4] <= 1:
                    raise Bad(f'keys 里 {prop} 第 {n} 个关键帧的 p0、p1 要是 0 ≤ p0 < p1 ≤ 1 的两个数（一般不用写，软件切开时才写）。')
                if clip['duration'] < p[0] <= clip['duration'] + KEY_SLACK:
                    p[0] = clip['duration']   # 写到片段最后那一刻，只差取整的一点点
                if not 0 <= p[0] <= clip['duration'] + EPS or not lo <= p[1] <= hi:
                    start = clip.get('start')
                    hint = ''
                    if isinstance(start, (int, float)) and start > 0 and all(isinstance(q, list) and q and isinstance(q[0], (int, float)) and start - KEY_SLACK <= q[0] <= start + clip['duration'] + KEY_SLACK for q in points):
                        hint = (f'像是写成了时间线上的秒：这一段从时间线第 {sec(start)} 秒开始，关键帧的秒从这一段开头算，'
                                f'{sec(p[0])} 秒要写成 {sec(r6(p[0] - start))}。')   # 关键帧的秒照时间线写了
                    raise Bad(f'keys 里 {prop} 的 [{sec(p[0])}, {sec(p[1])}] 不对：秒要在 0 到片段长度 {sec(clip["duration"])} 之间，值在 {sec(lo)} 到 {sec(hi)} 之间。' + hint)
            ordered = sorted(points, key=lambda p: p[0])
            if len(ordered[-1]) > 2:
                raise Bad(f'keys 里 {prop} 最后一个关键帧不用写曲线（曲线写在一段开头的那个关键帧上，管它到下一个关键帧这一段），去掉第三个。')
            out[prop] = [kl(*kt(p)) for p in ordered]
        return out
    raise Bad(f'{key} 改不了。')


def gradient_left(kind, sets, clips):
    """渐变字（模板、花字带 fx.fill2）只改了 color、没写 gradient 时，提醒下半截没变；不是这种情况回空。"""
    if kind != 'text' or not any(k == 'color' for k, _ in sets) or any(k == 'gradient' for k, _ in sets):
        return ''
    left = sorted({(c.get('fx') or {}).get('fill2') for c in clips} - {None})
    if not left:
        return ''
    n = sum(1 for c in clips if (c.get('fx') or {}).get('fill2'))
    who = '这段' if len(clips) == 1 else f'其中 {n} 段'
    return f'{who}是渐变字（模板或花字带的），color 只换了上半截，下半截还是 {"、".join(left)}；整段一个颜色就再写 gradient=同一个色，或 gradient=none 去掉渐变。'


def apply_sets(kind, clip, sets):
    """照 键=值 改一个片段（改的是副本）。不认识的键、这类片段没有的键、超出范围的值都照实拒绝，不悄悄截。"""
    out = dict(clip)
    for key, raw in sets:
        if key in ('start', 'duration'):
            raise Bad(f'{key} 不用 set 改：挪位置用 cut move，改长短用 cut trim。')
        if key in ('media', 'id', 'solid'):
            raise Bad(f'{key} 改不了：换素材就 cut rm 再 cut add。')
        part = re.fullmatch(r'(fade|alpha)_(in|out)_part', key)
        if part:
            raise Bad(f'{key} 是软件切开片段时自己写的（让切开前后渐变的走法接得上），不用设。要换走法改 {part[1]}_{part[2]}_curve，要改长短改 {part[1]}_{part[2]}。')
        if kind == 'text' and key == 'gradient':   # 渐变字下半截的颜色（模板、花字写在 fx 里，只改 color 只换上半截）；none 去掉渐变
            fx = dict(out.get('fx') or {})
            if raw.strip() in ('', 'null', 'none'):
                fx.pop('fill2', None)
            else:
                try:
                    fx['fill2'] = check(kind, 'color', value_of('color', raw, kind), out)
                except Bad as e:
                    raise Bad(str(e).replace('color', 'gradient', 1)) from None
            out['fx'] = fx
            if not fx:
                out.pop('fx')
            continue
        if key not in ALLOWED[kind]:
            raise Bad(f'{KIND[kind]}片段没有 {key} 这一项。能改的：{"、".join(sorted({*ALLOWED[kind], *(("gradient",) if kind == "text" else ())}))}（意思见 cut format）。')
        if key != 'text' and (not raw.strip() or key != 'shot' and raw.strip() in ('null', 'none')):
            out.pop(key, None)
            if key == 'transition':
                continue
            continue
        out[key] = check(kind, key, value_of(key, raw, kind), out)
        if ALLOWED[kind][key] == CURVE and out[key] == 'linear':
            out.pop(key)   # 匀速是不写的样子
        if key == 'blend' and out[key] == 'normal':
            out.pop(key)   # 正常叠上去是不写的样子
    return out


# ---------- 截一段（切开、剪短都用它） ----------

CURVES = ('linear', 'in', 'out', 'in_out', 'power_up', 'power_down')
DB_CURVES = ('in', 'out', 'in_out')   # 音量关键帧里这三种曲线按分贝走，别的按倍数走


def curve_e(name, p):
    """曲线 E(p)：p 从 0 到 1，回 0 到 1。"""
    if name == 'in':
        return p ** 3
    if name == 'out':
        return 1 - (1 - p) ** 3
    if name == 'in_out':
        return 4 * p ** 3 if p < 0.5 else 1 - 4 * (1 - p) ** 3
    if name == 'power_up':
        return math.sin(math.pi * p / 2)
    if name == 'power_down':
        return 1 - math.cos(math.pi * p / 2)
    controls = presets.handles(name)
    if controls:
        a, b = controls
        return p * (3 * (1 - p) * ((1 - p) * a + p * b) + p * p)
    return p


def curve_part(name, p0, p1, s):
    """曲线从 p0 到 p1 那一截，重新拉满成 0 到 1。"""
    if name == 'linear' or p1 - p0 < 1e-12:
        return s
    e0 = curve_e(name, p0)
    span = curve_e(name, p1) - e0
    return (curve_e(name, p0 + (p1 - p0) * s) - e0) / span if span > 1e-12 else s


def kt(p):
    """一个关键帧补全成 (秒, 值, 曲线, p0, p1)。"""
    return (p[0], p[1], p[2] if len(p) > 2 else 'linear', p[3] if len(p) > 4 else 0.0, p[4] if len(p) > 4 else 1.0)


def kl(t, v, c='linear', p0=0.0, p1=1.0):
    """存的样子：linear 不写曲线名，整条曲线（p0=0、p1=1）不写 p0、p1。"""
    t, v = r6(t), r6(v)
    if c == 'linear':
        return [t, v]
    if p0 <= EPS and p1 >= 1 - EPS:
        return [t, v, c]
    return [t, v, c, r6(p0), r6(p1)]


def seg_value(prop, k0, v1, s):
    """从关键帧 k0 到下一个值 v1 之间，走到 s（0 到 1）时的值。"""
    _, v0, c, p0, p1 = k0
    if s <= 0:
        return v0
    if s >= 1:
        return v1
    share = curve_part(c, p0, p1, s)
    if prop == 'volume' and c in DB_CURVES:
        l0, l1 = (20 * math.log10(max(x, 0.001)) for x in (v0, v1))
        return 10 ** ((l0 + (l1 - l0) * share) / 20)
    return v0 + (v1 - v0) * share


def ramp(into, length, start, curve='linear', p0=0.0):
    """淡入的倍数：离片段开头 into 秒，淡入长 length，从 start 起。"""
    if length > 0 and into < length:
        return start + (1 - start) * curve_part(curve, p0, 1.0, max(0.0, into / length))
    return 1.0


def ramp_out(left, length, end, curve='linear', p1=1.0):
    """淡出的倍数：离片段结尾 left 秒，淡出长 length，落到 end。"""
    if length > 0 and left < length:
        return 1 - (1 - end) * curve_part(curve, 0.0, p1, max(0.0, 1 - left / length))
    return 1.0


def interp(points, u, prop=''):
    ks = [kt(p) for p in points]
    if u <= ks[0][0]:
        return ks[0][1]
    if u >= ks[-1][0]:
        return ks[-1][1]
    for k0, k1 in zip(ks, ks[1:]):
        if k0[0] <= u <= k1[0]:
            return k1[1] if k1[0] - k0[0] < EPS else seg_value(prop, k0, k1[1], (u - k0[0]) / (k1[0] - k0[0]))
    return ks[-1][1]


def keys_after(points, a, prop=''):
    """从秒 a 起往后的关键帧，时间从 a 算起（切点落在一段中间时，这一段分成两截，后一截从 pm 走到 p1）。"""
    ks = [kt(p) for p in points]
    for i, (k0, k1) in enumerate(zip(ks, ks[1:])):
        if k0[0] + EPS < a < k1[0] - EPS:
            s = (a - k0[0]) / (k1[0] - k0[0])
            return [kl(0, seg_value(prop, k0, k1[1], s), k0[2], k0[3] + (k0[4] - k0[3]) * s, k0[4])] + [kl(t - a, v, c, q0, q1) for t, v, c, q0, q1 in ks[i + 1:]]
    keep = [k for k in ks if k[0] >= a - EPS]
    if not keep:
        return [kl(0, ks[-1][1])]
    return [kl(max(0.0, t - a), v, c, q0, q1) for t, v, c, q0, q1 in keep]


def keys_before(points, b, prop=''):
    """到秒 b 为止的关键帧（切点落在一段中间时，前一截从 p0 走到 pm）。"""
    ks = [kt(p) for p in points]
    for i, (k0, k1) in enumerate(zip(ks, ks[1:])):
        if k0[0] + EPS < b < k1[0] - EPS:
            s = (b - k0[0]) / (k1[0] - k0[0])
            return [kl(*k) for k in ks[:i]] + [kl(k0[0], k0[1], k0[2], k0[3], k0[3] + (k0[4] - k0[3]) * s), kl(b, seg_value(prop, k0, k1[1], s))]
    out = [kl(*k) for k in ks if k[0] < b - EPS]
    on = next((k for k in ks if abs(k[0] - b) <= EPS), None)
    if on:
        out.append(kl(b, on[1]))
    return out or [kl(b, ks[0][1])]


def piece(clip, a, b, keep_transition):
    """片段里 [a, b] 这一截（从片段开头算的秒，0 ≤ a < b ≤ 长度）做成一个新片段：入点、淡入淡出、渐显渐隐、关键帧都接得上，
    切开前后每一刻的样子和声音都不变（和剪辑页上分割同一个意思）。带曲线的淡入淡出、关键帧也照样分成两截。"""
    dur, out = clip['duration'], dict(clip)
    out['start'], out['duration'] = r6(clip['start'] + a), r6(b - a)
    if 'text' not in clip and not clip.get('freeze'):   # 画面、音频片段（文字片段没有入点）
        out['in'] = r6(clip.get('in', 0) + ((dur - b) if clip.get('reverse') else a) * clip.get('speed', 1))
    for pre in ('fade', 'alpha'):
        into, start_key, curve_in, part_in = (f'{pre}_in{x}' for x in ('', '_from', '_curve', '_part'))
        outro, end_key, curve_out, part_out = (f'{pre}_out{x}' for x in ('', '_to', '_curve', '_part'))
        length, level = clip.get(into, 0) or 0, clip.get(start_key, 0) or 0
        name = clip[curve_in] if clip.get(curve_in) in CURVES else 'linear'
        p0 = clip[part_in] if finite(clip.get(part_in)) and 0 <= clip[part_in] < 1 else 0.0
        for key in (into, start_key, curve_in, part_in):
            out.pop(key, None)
        if length > a + EPS:
            out[into] = r6(length - a)
            at = ramp(a, length, level, name, p0)
            if at > EPS:
                out[start_key] = r6(at)
            if name != 'linear':
                out[curve_in] = name
                if p0 + (1 - p0) * a / length > EPS:
                    out[part_in] = r6(p0 + (1 - p0) * a / length)
        length, level, left = clip.get(outro, 0) or 0, clip.get(end_key, 0) or 0, dur - b
        name = clip[curve_out] if clip.get(curve_out) in CURVES else 'linear'
        p1 = clip[part_out] if finite(clip.get(part_out)) and 0 < clip[part_out] <= 1 else 1.0
        for key in (outro, end_key, curve_out, part_out):
            out.pop(key, None)
        if length > left + EPS:
            out[outro] = r6(length - left)
            at = ramp_out(left, length, level, name, p1)
            if at > EPS:
                out[end_key] = r6(at)
            if name != 'linear':
                out[curve_out] = name
                if p1 * (length - left) / length < 1 - EPS:
                    out[part_out] = r6(p1 * (length - left) / length)
    if clip.get('keys'):
        keys = {}
        for prop, points in clip['keys'].items():
            if not isinstance(points, list) or not points:
                continue
            got = keys_before(keys_after(points, a, prop), b - a, prop)
            if got[0][0] > EPS:
                got.insert(0, [0.0, got[0][1]])
            if got[-1][0] < b - a - EPS:
                got.append([r6(b - a), got[-1][1]])
            keys[prop] = got
        out['keys'] = keys
    if isinstance(clip.get('effects'), list):
        fx = cut_effects(clip['effects'], dur, a, b, clip.get('id'))
        if fx:
            out['effects'] = fx
        else:
            out.pop('effects', None)
    if not keep_transition:
        out.pop('transition', None)
    return out


BURST = {'zoom-punch': 0.5, 'flash': 0.45, 'blur-in': 0.9}   # 一下子的那几种默认多长，和 shell/cut/fx.js 的 BURST 一样
RANDOM = ('shake', 'glitch', 'film', 'vhs')   # 照 seed 出随机数的那几种，和 shell/cut/fx.js 的 RANDOM 一样


def cut_effects(effects, dur, a, b, cid=None):
    """画面特效跟着截（和 shell/cut/model.js 的 cutEffects 一样）：from、len 换成从这一截开头算；整个落在这一截外面的删掉
    （分割后开头那一下闪光在切点又闪一次）；跨过这一截开头或结尾的，len 记成原来实际播的那段，from 写成负数接着原来的进度走；
    跨过结尾的记 whole，照原来的长度展开、不压进这一截。"""
    out = []
    for i, e in enumerate(effects):
        if not isinstance(e, dict):
            continue
        f, length = e.get('from') or 0, e.get('len') or BURST.get(e.get('kind'), 0)
        grow = -a if a < -EPS and f <= EPS and (not length or e.get('whole')) else 0   # 往左拉长：从片段开头起、到结尾或更后的还从新的开头起
        stop = (f + length if e.get('whole') else min(dur, f + length)) if length else dur
        f -= grow
        if stop <= a + EPS or f >= b - EPS:
            continue
        n, nf = dict(e), r6(f - a)
        n.pop('from', None)
        n.pop('whole', None)
        if not n.get('seed') and cid and e.get('kind') in RANDOM:   # 随机的那几种照 seed 出随机数：记下原片段的（没记的就是「编号|第几个|种类」），切开换了编号也一样
            n['seed'] = f'{cid}|{i}|{e.get("kind")}'
        if abs(nf) > EPS:
            n['from'] = nf
        if length and (nf < -EPS or grow) or stop > b + EPS:   # 没写 len 的照旧播到这一截结尾，之后再往外拉长也都有
            n['len'] = r6(stop - f)
        if stop > b + EPS:   # 跨过这一截结尾的：照原来的长度展开，不压进这一截
            n['whole'] = True
        out.append(n)
    return out


def stretch(clip, head, tail_s):
    """往前拉长 head 秒、往后拉长 tail_s 秒（都 ≥ 0）：素材往两头多用，关键帧跟着片段开头走（曲线不动）。"""
    out, speed = dict(clip), clip.get('speed', 1)
    out['start'] = r6(clip['start'] - head)
    out['duration'] = r6(clip['duration'] + head + tail_s)
    if 'text' not in clip and not clip.get('freeze'):
        out['in'] = r6(clip.get('in', 0) - (tail_s if clip.get('reverse') else head) * speed)
    if clip.get('keys') and head:
        out['keys'] = {p: [[r6(k[0] + head)] + list(k[1:]) for k in pts] for p, pts in clip['keys'].items() if isinstance(pts, list) and pts}
    return out


# ---------- 一步 ----------

def pause(seconds=None):
    s = live.pace_s() if seconds is None else seconds
    if s > 0:
        time.sleep(s)


def stamp(doc, me, what):
    now = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    doc['revision'] = int(doc.get('revision') or 0) + 1 if isinstance(doc.get('revision'), (int, float)) else 1
    doc['updated_at'], doc['updated_by'] = now, me['title']
    doc['changes'] = ([c for c in doc.get('changes') or [] if isinstance(c, dict)] + [dict(at=now, by=me['title'], what=what[:300])])[-50:]


def write(path, doc, *, expected=None):
    try:
        data = json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False).encode('utf-8')
    except ValueError:
        raise Bad('这一步算出来的数不是有限的数，没有写进文件。检查写的秒数和属性值。')
    # 在已有的集锁内让时间线和历史一起保存。旧版本只在尚无历史模块时沿用原写法。
    try:
        from .history import save as save_timeline
    except ModuleNotFoundError as error:
        if error.name != f'{__package__}.history':
            raise Bad('剪辑历史缺少依赖，时间线没有写入。请检查安装是否完整。') from error
        save_timeline = live.save
    except ImportError as error:
        raise Bad('剪辑历史未能加载，时间线没有写入。请检查安装是否完整。') from error
    if expected is not None:
        if save_timeline is live.save:
            raise Bad('历史模块缺失，无法核对原版。请检查安装是否完整。')
        save_timeline(path, data, expected=expected)
    else:
        save_timeline(path, data)


def guard(work, name, me, tracks, force):
    """别的成员这一轮活还在跑、又动过的轨，你不能改。Viola可以 --force 越过一次（回这些轨：不登记成Viola的）。
    用户自己发的（seat 是 owner）：有成员还在剪这一集就不让改，和剪辑页上锁是同一个意思。没有身份的命令不管这一条。"""
    if me['seat'] == 'owner':
        seats = (live.load(live.folder(work) / f'{name}.busy.json') or {}).get('seats') or {}
        busy = [i.get('title') or s for s, i in seats.items() if isinstance(i, dict) and live.running(work, i.get('job'), s)]
        if busy:
            raise Bad(f'「{"、".join(busy)}」正在剪这一集，这会儿只能看，没有改。要改先让它停下，或者等它做完。')
        return set()
    if not me['seat'] or not tracks:
        return set()
    taken = live.owners(work, name, me, tracks)
    if not taken:
        return set()
    if force and me['seat'] == 'viola':
        return set(taken)   # 越过这一次，轨还是原来那位的
    tid, info = next(iter(taken.items()))
    raise Bad(f'{tid} 这条轨现在是「{info.get("title") or info["seat"]}」在用，它这一轮的活还在跑，没有改。'
              f'你别动它：要改就用 tell 跟它（{info["seat"]}）说清改哪里，或者等它做完。' + ('只有Viola能用 --force 越过。' if force else ''))


def first_sentence(text):
    """给用户看的原因只留第一句（「哪里不对」）；下一步怎么办是写给 AI 的，只在回话里。"""
    text = str(text).strip()
    cut = text.find('。')
    return text[:cut + 1] if 0 <= cut < 200 else text[:200]


def spot(doc, near):
    """没改成的那一步原本要去哪：near 里写了片段就找它的轨和秒数，没写就照 near 里的轨和秒。"""
    near = dict(near or {})
    if doc and near.get('clip'):
        try:
            t, c = clip_of(doc, near['clip'])
            return dict(track=t['id'], clip=c['id'], at=c['start'], dur=c['duration'])
        except Bad:
            pass
    at = near.get('at')
    try:
        at = float(at) if at not in (None, '', 'end') else None
    except (TypeError, ValueError):
        at = None
    return dict(track=near.get('track') or None, clip=near.get('clip') or None, at=at if at is None or 0 <= at <= LONGEST else None, dur=None)


def step(work, me, name, op, plan, why='', force=False, create=False, gap=None, near=None, *, batch=None):
    """拿锁做一步。plan(doc) 查好要改什么，回 dict：what、track、clip、at、dur、tracks（动到的轨）、apply(doc)、new（新片段编号）、say(doc)。
    near：没改成时 fail 行写的位置（轨、片段、秒）。"""
    if batch is not None:
        return batch.stage(name, plan)
    _, rel, path = episode(work, name, must=False)
    try:
        lock = live.Lock(work, name)
        lock.__enter__()
    except live.Busy:   # 没拿到锁就不写现场记录（会和拿着锁的那位写的行搅在一起），只回话
        raise Noted(f'等了 {sec(live.wait_s())} 秒，这一集一直有别人在改，没改成。过一会儿再试一次。')
    doc, seen = None, None
    try:
        try:
            if create:
                if path.exists():
                    raise Bad(f'{rel} 已经有了。用 cut show {name} 看现在的样子，接着改；要另起一集换个集名。')
                doc = None
            else:
                if not path.is_file():
                    raise Bad(f'没有 {rel}。先用 cut new {name} --from 素材 建这一集。')
                doc = load_doc(path, rel)
            seen = mark(path)
            before = live.snapshot(doc, me)
            c = plan(doc)
            for tid in c.get('tracks') or ():
                t = next((t for t in (doc or c.get('doc') or {}).get('tracks', []) if t.get('id') == tid), None)
                t and open_track(t)
            forced = guard(work, name, me, c.get('tracks') or (), force)
            if c.get('unchanged'):
                return c['say'](doc)
        except Bad as problem:
            live.note(work, name, me, 'fail', op, what=fill(f'op.{OP_WORDS.get(op, op)}'), why='', detail=first_sentence(problem), **spot(doc, near))   # 没改成的原因是写给 AI 的话，不给用户看（放 detail，页面不显示）
            raise Noted(str(problem))
        live.register(work, name, me, [t for t in c.get('tracks') or () if t not in forced])
        live.note(work, name, me, 'aim', op, track=c.get('track'), clip=c.get('clip'), at=c.get('at'), dur=c.get('dur'), what=c['what'], why=why)
        try:
            if not create and mark(path) != seen:   # 剪辑页不拿这把锁：它在这一下存过的，不拿旧的那份盖掉
                raise Bad(f'剪辑页刚存过这一集，这一步没改成，免得盖掉用户刚改的。先 cut show {name} 看一眼现在的样子，再做一次。')
            if doc and gap is None and ('expected' not in c or c.get('rows') == 1):   # 回话末尾接软件自己量的核对量（和改之前的样子比）；逐行落段、整批保存（--rows）不量，只有一行的照量（anim put 走这条）
                c['say'] = reply_measure.saying(work, op, reply_measure.snapshot(doc), c['say'], name)
            doc = c['apply'](doc) or doc
            if op == 'add' and gap is None and 'expected' not in c and c.get('new') and (both := quiet_film.together(doc, {c['new']})):
                c['say'] = lambda d, say=c['say']: say(d) + quiet_film.told(name, both)
            stamp(doc, me, c['what'])
            changes = live.clip_changes(before, doc)
            path.parent.mkdir(parents=True, exist_ok=True)
            if 'expected' in c:
                write(path, doc, expected=c['expected'])
            else:
                write(path, doc)
        except (Bad, OSError) as problem:   # 已经记了 aim：补一行 fail，页面上的光标不会一直停在那里
            live.note(work, name, me, 'fail', op, track=c.get('track'), clip=c.get('clip'), at=c.get('at'), dur=c.get('dur'), what=c['what'],
                      why='', detail='存文件没成功' if isinstance(problem, OSError) else first_sentence(problem))
            raise Noted(str(problem) if isinstance(problem, Bad) else f'存 {rel} 没成功（{plain_os(problem)}），这一步没改成。确认文件没被别的程序占着，再试一次。')
        live.note(work, name, me, 'done', op, track=c.get('track'), clip=c.get('new') or c.get('clip'), at=c.get('at'), dur=c.get('dur'), what=c['what'], why=why, rev=doc['revision'],
                  **c.get('log_fields', {}), **changes)
    finally:
        lock.__exit__(None, None, None)
    # 先让其他成员接着写。逐行落段的调用方已在两段之间留出展示时间。
    if gap is None:
        pause()
    return c['say'](doc)


def plain_os(error):
    """读写文件出错的原因说成人话：被占着、找不到；别的只说读写出错。"""
    code = getattr(error, 'winerror', None) or getattr(error, 'errno', None)
    if isinstance(error, PermissionError) or code in (5, 13, 32, 33):
        return '文件被别的程序占着，或者没有权限'
    if isinstance(error, FileNotFoundError) or code in (2, 3):
        return '找不到这个文件或文件夹'
    if code in (28, 112):
        return '磁盘满了'
    return '读写文件出错'



def rev(doc):
    return f'现在是第 {doc["revision"]} 版。'


# ---------- 命令 ----------

PLAN_SAY = ('下一条命令先做这件事，再往时间线上放东西：这件活还没跟用户说分几步的话（能问用户时），用 tell owner 说一声分几步、每步做什么'
            '（大白话，三到六步），末尾带一句「做的时候点对话上方的「剪辑」按钮，能看着片子一段段排上去」；之后每做完一步再说一声做到第几步了。'
            '说过了就跳过这条。\n')   # 原来等了很久也看不出还剩几步。只写在说明里、或接在建集回话末尾，很少照做；
# 放在开头、写成下一条命令先做，基本都照做


def cmd_new(work, me, argv):
    p = parser('new')
    p.add_argument('--from', dest='source', default='')
    p.add_argument('--name', default='')
    p.add_argument('--why', default='')
    p.add_argument('--plan', default='')
    p.add_argument('--fps', default='')
    p.add_argument('--size', default='')
    a = p.parse_args(argv)
    name, rows, plan = prepare_new(work, a)
    return place_new(work, me, name, rows, plan, a.why)


def prepare_new(work, a, sheet=None):
    name, rel, _ = episode(work, a.episode, must=False)
    given_fps = canvas_fps(a.fps) if a.fps else None
    given_size = canvas_size(a.size) if a.size else None
    rows, measured = sheet if sheet is not None else (table(work, a.plan) if a.plan else ([], {}))
    info, mrel = None, ''
    source = a.source or (rows[0][0] if rows and media_kind(rows[0][0]) != 'audio' else '')   # 没写 --from 时画布照表里第一段
    if source:
        mrel, mpath = media_path(work, source)
        info = probe(mpath)
        if not info or (not info.get('width') and info.get('kind') != 'audio'):
            raise Bad(f'读不出 {mrel} 的画面大小（文件坏了，或者不是画面和声音文件）。--from 写一段视频或图片；不写 --from 就是 1920×1080。')
    look = info if info and info.get('width') else None   # 从音频建：画布不照它
    width, height = given_size or ((look['width'], look['height']) if look else (1920, 1080))
    fps = 30
    if look and look['kind'] == 'video':
        g = grid(mpath)
        fps = round(g['num'] / g['den'], 3) if g and not g['vfr'] else (look.get('fps') or 30)
    fps = given_fps or fps
    guessed = '' if given_fps or (look and look['kind'] == 'video') else (f'{mrel} 是声音文件，没有帧率' if info and info.get('kind') == 'audio' else '没有照着视频建')

    def plan(_):
        doc = dict(format=FORMAT, version=1, about=ABOUT, name=a.name or name, revision=0, updated_at='', updated_by='',
                   canvas=dict(width=max(16, min(8192, width)), height=max(16, min(8192, height)), fps=max(1, min(120, fps)), background='#000000'),
                   source=None, media={}, tracks=[dict(id='v1', kind='video', name='主轨', main=True, muted=False, hidden=False, locked=False, clips=[]),
                                                  dict(id='t1', kind='text', name='字幕', muted=False, hidden=False, locked=False, clips=[]),
                                                  dict(id='a1', kind='audio', name='音乐', muted=False, hidden=False, locked=False, clips=[]),
                                                  dict(id='a2', kind='audio', name='音效', muted=False, hidden=False, locked=False, clips=[])],
                   markers=[], changes=[], post_off=[])
        remember(doc, mrel, info)
        for path_rel, measured_info in measured.items():   # 表里量过的素材记下，下面一段段放时不用再量
            remember(doc, path_rel, measured_info)
        size = f'{doc["canvas"]["width"]}×{doc["canvas"]["height"]}，{sec(doc["canvas"]["fps"])} 帧/秒'   # 给 AI 看的回话用
        canvas = fill('cut.canvas', {'宽': doc['canvas']['width'], '高': doc['canvas']['height'], '帧率': sec(doc['canvas']['fps'])})
        return dict(what=fill('cut.new', {'画布': canvas}), doc=doc, apply=lambda _: doc, tracks=['v1'] if rows else [],
                    say=lambda d: ('' if rows else PLAN_SAY) + f'建好了 {rel}：画布 {size}' + (f'（照 {mrel}）' if look and not (given_size and given_fps) else '') + ('。' if rows else '，四条空轨：v1 主轨、t1 字幕、a1 音乐、a2 音效。')
                    + (f'画布帧率是默认的每秒 30 帧（{guessed}）。成片要照片源的帧率（比如 23.976）或频道惯例（比如 60），'
                       f'先定下来：另起一集时写 cut new 集名 --fps 帧率，或者出片时写 cut export {name} --fps 帧率。' if guessed else '')
                    + ('' if rows else '接着用 cut add 一段一段往 v1 上放。' + rev(d)))
    return name, rows, plan


def place_new(work, me, name, rows, plan, why):
    said = step(work, me, name, 'new', plan, why, create=True)
    if not rows:
        return said
    gap, ids, at, t0, last = min(live.pace_s(), 40.0 / len(rows)), [], 0.0, time.monotonic(), None
    for n, (media, inn, dur, shot) in enumerate(rows, 1):
        if ids and time.monotonic() - t0 > 95:   # 插件约定：一次调用两分钟内返回
            return (said + f'\n照表放了 {len(ids)} 段（第 1 到 {n - 1} 行，{ids[0]} 到 {ids[-1]}），快到两分钟了先停下。'
                    f'剩下的从第 {n} 行起用 cut add {name} 素材 --in 秒 --dur 秒 --at end 接着放。' + (f'现在是第 {last[1]} 版。' if last else '')), 0
        pause(gap)
        try:   # 每段接在上一段结尾：中间有别人插进来就会因为重叠被拒，顺序不会悄悄乱掉
            text = plan_row(work, me, name, media, inn, dur, shot, at, why, gap)
        except (Bad, OSError) as hit:
            why = hit if isinstance(hit, Bad) else f'读写文件出错（{plain_os(hit)}）。'
            return (said + f'\n表里放了 {len(ids)} 段以后，第 {n} 行没放成：{why} 第 {n} 行和后面的 {len(rows) - n} 行都没放。'
                    + (f'放好的是 {ids[0]} 到 {ids[-1]}。' if ids else '')), 1
        ids.append(re.search(r'c_[0-9a-f]+', text)[0])
        at = r6(at + dur)
        last = re.search(r'现在是第 (\d+) 版', text)
    named = sum(bool(row[3]) for row in rows)
    names = f'其中 {named} 段保留了镜名。' if named else ''
    return said + f'\n照表一段一段放好了 {len(ids)} 段，编号从 {ids[0]} 到 {ids[-1]}。{names}用 cut show {name} 看。' + (f'现在是第 {last[1]} 版。' if last else '')


BIGGEST = 5 * 1024 * 1024   # 剪辑表、字幕文件最多这么大


def small_text(work, given, exts, what):
    """(相对路径, 文字)：项目里一份不太大的文字文件（剪辑表、字幕），扩展名要对。"""
    rel, path = media_path(work, given)
    if project_entry(work, rel) != path or not live.plain_file(path):
        raise Bad(f'{rel} 不是项目里独立的{what}文件。')
    if Path(rel).suffix.lower() not in exts:
        raise Bad(f'{what}要是 {"、".join(sorted(exts))} 文件，{rel} 不是。')
    if path.stat().st_size > BIGGEST:
        raise Bad(f'{rel} 太大了（超过 5 MB），不像{what}。')
    raw = path.read_bytes()
    try:
        return rel, raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return rel, raw.decode('gbk', 'replace')


def shot_name(value):
    if not isinstance(value, str):
        raise Bad('镜名要写文字。')
    value = ' '.join(value.splitlines()).strip()
    if len(value) > 200 or any(ord(c) < 32 for c in value):
        raise Bad('镜名最多 200 个字，不能带控制字符。')
    return value


def table(work, given):
    """一张剪辑表：.json 是 [{"media", "in", "dur"}, …]；.csv 每行 素材,从第几秒,用几秒,为什么。第四列镜名可不写。回 [(素材, 入点, 长度, 镜名)]。
    动手前整张查完：素材在项目里、是画面（不是音频）、从第几秒起用几秒不超出素材；有一行不对就一段都不放、集也不建。"""
    rel, text = small_text(work, given, {'.csv', '.tsv', '.json'}, '剪辑表')
    return checked_rows(work, rel, text)


def checked_rows(work, rel, text, *, updating=False, standalone=False):
    """table 的后一半：把表一行行查完，回 ([(素材, 入点, 长度, 镜名)], {素材: 量到的样子})。"""
    rows, how = [], '.json 写 [{"media": "素材/a.mp4", "in": 3, "dur": 2.5}, …]；.csv 每行 素材,从第几秒,用几秒。'
    if rel.lower().endswith('.json'):
        try:
            listed = json.loads(text)
        except ValueError:
            raise Bad(f'{rel} 不是完整的 JSON。{how}')
        listed = listed if isinstance(listed, list) else [listed]
        lines = [(n, row.get('media'), row.get('in', 0), row.get('dur'), row.get('shot', row.get('why', row.get('为什么', '')))) if isinstance(row, dict) else (n, None, None, None, '') for n, row in enumerate(listed, 1)]
    else:
        import csv
        try:
            lines, fourth = [], True
            separator = '\t' if rel.lower().endswith('.tsv') else ','
            for n, row in enumerate(csv.reader(text.splitlines(keepends=True), delimiter=separator, strict=True), 1):
                if updating and any(x.strip() for x in row):
                    if len(row) != 4 or not all(x.strip() for x in row):
                        raise Bad(f'{rel} 第 {n} 行要写全素材、从第几秒、用几秒和镜号这四列。镜名里有逗号要用双引号括起来。')
                    if row[0].strip() in ('素材', 'media') and (lines or n != 1):
                        raise Bad(f'{rel} 第 {n} 行多了一行表头。')
                if not row or not row[0].strip():
                    continue
                if row[0].strip() in ('素材', 'media'):
                    fourth = len(row) > 3 and row[3].strip().lower() in ('为什么', '镜名', '镜头名', 'why', 'shot')
                    continue
                row += [''] * max(0, 4 - len(row))
                lines.append((n, row[0].strip(), row[1].strip() or 0, row[2].strip(), ','.join(row[3:]) if fourth else ''))
        except csv.Error:
            raise Bad(f'{rel} 不是能读的 .csv。{how}')
    seen = {}
    for n, media, inn, dur, shot in lines:
        try:
            shot = shot_name(shot)
        except Bad as hit:
            raise Bad(f'{rel} 第 {n} 行不对。{hit}') from hit
        try:
            inn, dur = float(inn), float(dur)
        except (TypeError, ValueError, OverflowError):
            raise Bad(f'{rel} 第 {n} 行读不出来：要有素材、从第几秒、用几秒三样，后两样是数。{how}')
        if not media or not isinstance(media, str):
            raise Bad(f'{rel} 第 {n} 行没写素材。{how}')
        if not (0 <= inn <= LONGEST and 0 < dur <= LONGEST):
            raise Bad(f'{rel} 第 {n} 行不对：从第几秒不能是负数，用几秒要大于 0。')
        try:
            mrel, mpath = media_path(work, media)
            project_entry(work, mrel)
            if standalone and not live.plain_file(mpath):
                raise Bad('请使用项目文件夹里的独立素材。')
            if updating and (not live.plain_file(mpath) or (seen and mrel not in seen)):
                raise Bad('请用同一份新版预演视频生成四列表，素材须是项目里的独立文件。')
            placeable(mrel)
        except Bad as hit:
            raise Bad(f'{rel} 第 {n} 行：{hit}')
        if mrel not in seen:
            seen[mrel] = probe(mpath)
            try:
                must_read(mrel, mpath, seen[mrel])
            except Bad as hit:
                raise Bad(f'{rel} 第 {n} 行：{hit}')
        info, kind = seen[mrel], (seen[mrel] or {}).get('kind') or media_kind(mrel)
        if kind in ('audio', None):
            raise Bad(f'{rel} 第 {n} 行的 {mrel} 不是画面（表里的段都接到主轨上），一段都没放。声音另外用 cut add 放到音频轨上。')
        if info and info.get('duration') and kind != 'image' and inn + dur > info['duration'] + 0.05:
            raise Bad(f'{rel} 第 {n} 行：{mrel} 只有 {sec(info["duration"])} 秒，从第 {sec(inn)} 秒起用 {sec(dur)} 秒超出了，一段都没放。')
        rows.append((mrel, inn, dur, shot))
    if not rows:
        raise Bad(f'{rel} 里一行都没有。')
    return rows, {k: v for k, v in seen.items() if v}


def shown_tracks(doc, wanted):
    """cut show 集名 a3（或 --track a3,v1）：只列这几条轨。轨号、轨名都认，
    不用整份列出来再自己过滤。"""
    if not wanted:
        return None
    keep = set()
    for w in (x.strip() for x in wanted.split(',') if x.strip()):
        hit = [t for t in doc['tracks'] if isinstance(t, dict) and w in (t.get('id'), t.get('name'))]
        if not hit:
            have = '、'.join(label(t) for t in doc['tracks'] if isinstance(t, dict)) or '没有轨'
            raise Bad(f'没有叫 {w} 的轨。现有的轨：{have}。')
        keep.update(id(t) for t in hit)
    return keep


def cmd_list(work, me, argv):
    p = Parser(prog='cut list', add_help=False, allow_abbrev=False)
    p.add_argument('--page', default='1')
    p.add_argument('--sort', default='name')   # --sort time 按最近修改排（drafts.py）
    a = p.parse_args(argv)
    by_time = a.sort in ('time', '时间', 'mtime', 'recent')
    if not by_time and a.sort not in ('name', '名字'):
        raise Bad(f'--sort 只认 time（按最近修改，新的在前）和 name（按集名，默认）。这次写的是 {a.sort!r}。')
    if not re.fullmatch(r'[1-9][0-9]{0,5}', a.page):
        raise Bad('页码从 1 开始。用 cut list 看第一页。')
    page = int(a.page)
    folder = project_entry(work, DIR)
    entries, skipped = [], 0
    if folder.is_dir():
        for entry in folder.iterdir():
            if entry.suffix.lower() != '.json' or entry.name.startswith('.'):
                continue
            try:
                name, rel, path = episode(work, entry.name)
                if path != entry or path.stat().st_size > 32 * 1024 * 1024:
                    skipped += 1
                    continue
                doc = load_doc(path, rel)
                length = max((tail(t) for t in doc['tracks']), default=0)
                count = sum(len(t['clips']) for t in doc['tracks'])
                entries.append((name, f'{name}    {sec(length)} 秒，{count} 个片段', drafts.changed_at(path, doc)))
            except (Bad, OSError, ValueError, RecursionError):
                skipped += 1
    entries.sort(key=lambda row: [int(s) if s.isdecimal() else s.casefold() for s in re.split(r'(\d+)', row[0])])
    if by_time:
        entries = [(n, f'{t}，{drafts.when(at)} 改过', at) for n, t, at in sorted(entries, key=lambda row: -row[2])]
    total, start = len(entries), (page - 1) * 50
    lines = [f'本项目有 {total} 集。'] if total else ['本项目还没有保存的时间线。查看素材不用建集，确定要剪这一集时再用 cut new 集名。']
    if skipped:
        lines.append(f'另有 {skipped} 项无法安全读取、格式不对或超过 32 MB，未列入。')
    if total and start >= total:
        raise Bad(f'只有 {(total+49)//50} 页。用 cut list 看第一页。')
    lines.extend(text for _, text, _ in entries[start:start+50])
    if total:
        name = entries[start][0]
        lines.append(f'看片段和镜名用 cut show "{name}"。')
    if start + 50 < total:
        lines.append(f'下一页用 cut list --page {page+1}' + (' --sort time' if by_time else '') + '。')
    return '\n'.join(lines), 0


def show_video_in(doc, track, clip):
    # 旧时间线没有记录用户原来写的入点。只说明取帧规则，不猜原值，也不重读素材。
    value = clip.get('in')
    return (track.get('kind') == 'video' and finite(value) and value > 0 and isinstance(clip.get('media'), str)
            and (known(doc, clip['media']) or {}).get('kind') == 'video')


FRAME_NOTE = (f'素材入点显示实际读取位置。对齐帧头时会往目标帧内取 {FRAME_PAD * 1000:g} 毫秒，'
              '避免取到上一帧。时间线上的切点不变。')


def cmd_show(work, me, argv):
    if not argv:
        return cmd_list(work, me, [])
    p = parser('show')
    p.add_argument('only', nargs='?', default='')   # cut show 集名 a3
    p.add_argument('--track', default='')           # cut show 集名 --track a3,v1
    a = p.parse_args(argv)
    name, rel, path = episode(work, a.episode)
    doc = load_doc(path, rel)
    want = ','.join(x for x in (a.only, a.track) if x)
    hit = next(((t, c) for t in doc['tracks'] if isinstance(t, dict) for c in t.get('clips') or [] if isinstance(c, dict) and c.get('id') == want), None)
    if hit:   # cut show 集名 c_xxxx：这一段的全部字段，不用自己读时间线文件
        t, c = hit
        note = FRAME_NOTE if show_video_in(doc, t, c) else ''
        if isinstance(c.get('speed_curve'), dict):
            note += f'这是速度曲线中的一段。用 cut ramp "{name}" {want} 加上模式重调整条曲线。'
        return (f'{c["id"]} 在 {label(t)} 的 {sec(c.get("start", 0))} 到 {sec(c.get("start", 0) + c.get("duration", 0))} 秒。{note}时间线文件里这一段的全部字段：\n'
                + json.dumps(c, ensure_ascii=False, indent=1)), 0
    only = shown_tracks(doc, want)
    cv = doc.get('canvas') or {}
    length = max([c.get('start', 0) + c.get('duration', 0) for t in doc['tracks'] for c in t.get('clips') or []] or [0])
    size = f'{sec(cv["width"])}×{sec(cv["height"])}' if finite(cv.get('width')) and finite(cv.get('height')) else '画布大小没写（剪辑页会按 1920×1080 看，用 cut canvas 集名 --size 1920x1080 设置）'
    lines = [f'{name}（{rel}）第 {doc.get("revision", 0)} 版，{size}，{sec(cv.get("fps") or 30)} 帧/秒，总长 {sec(length)} 秒'
             + (f'，最后是「{doc["updated_by"]}」改的。' if doc.get('updated_by') else '。')]
    if re.fullmatch('#[0-9A-Fa-f]{6}', str(cv.get('background', ''))) and cv['background'] != '#000000':
        lines.append('画布底色 ' + cv['background'] + '。')
    if isinstance(cv.get('fill'), dict):   # 背景填充
        f = cv['fill']
        lines.append('背景填充：' + (f'图片 {f.get("media")}' if f.get('kind') == 'image' else f'主轨画面放大模糊（半径 {f.get("amount")} × 画布高）') + '，垫在没铺满画布的地方。')
    if only is None and doc.get('markers'):
        markers = [m for m in doc['markers'] if isinstance(m, dict) and finite(m.get('t'))]
        if markers:
            lines.append('标记：' + '、'.join(f'{r6(m["t"])} 秒「{str(m.get("label") or "未命名")[:80]}」'
                                         for m in sorted(markers, key=lambda m: m['t'])))
    explain_in = False
    for t in doc['tracks']:
        if only is not None and id(t) not in only:
            continue
        clips = t.get('clips') or []
        flags = '·主轨' if t.get('main') else ''
        flags += ('·用户锁了' if not t.get('locked_by') else f'·{t["locked_by"]}锁了') if t.get('locked') else ''
        flags += '·已隐藏' if t.get('hidden') else ''
        flags += '·已静音' if t.get('muted') else ''
        ends = max((c.get('start', 0) + c.get('duration', 0) for c in clips if isinstance(c, dict)), default=0)   # 每条轨排到第几秒，对齐尾巴不用自己读文件
        lines.append(f'{t.get("id")} {KIND.get(t.get("kind"), t.get("kind"))}{flags}「{t.get("name") or ""}」' + (f'{len(clips)} 段，排到 {sec(ends)} 秒' if clips else '空'))
        for c in sorted(clips, key=lambda c: c.get('start', 0)):
            span = f'{sec(c.get("start", 0))}-{sec(c.get("start", 0) + c.get("duration", 0))}'
            if t.get('kind') == 'text':
                words = str(c.get('text') or '').replace('\n', ' ')
                what = f'「{words[:16]}{"…" if len(words) > 16 else ""}」'
            elif c.get('solid'):
                what = f'纯色 {c["solid"]}'
            elif c.get('adjust'):
                what = grade.shown(c)   # 调节片段
            else:
                what = f'{c.get("media")} 从 {sec(c.get("in", 0))} 秒起' + (f'，{sec(c["speed"])} 倍速' if c.get('speed', 1) != 1 else '')
            if t.get('kind') == 'video' and isinstance(c.get('shot'), str) and c['shot']:
                what = '「' + ' '.join(c['shot'][:200].splitlines()) + '」  ' + what
            explain_in = explain_in or show_video_in(doc, t, c)
            extra = '，隐藏' if c.get('hidden') else ''
            if c.get('group'):
                extra += f'，组合 {c["group"]}'
            curve = c.get('speed_curve')
            if isinstance(curve, dict) and isinstance(curve.get('points'), list) and (curve.get('index') == 0 or len(clips) == 1):
                extra += '，速度曲线 ' + ' '.join(sec(v) for v in curve['points'][:5] if finite(v))
            tr = c.get('transition')
            if isinstance(tr, dict) and tr.get('kind') in presets.TRANSITIONS and tr.get('kind') != 'none' and finite(tr.get('duration')):
                extra += f'，片尾设了{presets.TRANSITIONS[tr["kind"]]} {sec(tr["duration"])} 秒' + ('' if tr['kind'] in ('dissolve', 'white', 'black') else f'（{tr["kind"]}）')
            fxs = c.get('effects')
            if isinstance(fxs, list) and fxs:   # 画面特效
                from .fx import EFFECT_DESC
                extra += '，特效 ' + '、'.join(f'{e.get("kind")} {EFFECT_DESC.get(e.get("kind"), ("?",))[0]}' for e in fxs if isinstance(e, dict))
            keys = c.get('keys')
            if isinstance(keys, dict):
                props = [f'{fill("attr." + key)} {len(keys[key])}' for key in ('x', 'y', 'scale', 'rotation', 'opacity', 'volume')
                         if isinstance(keys.get(key), list) and keys[key]]
                if props:
                    extra += '，关键帧（' + '、'.join(props) + '）'
            lines.append(f'  {c.get("id")}  {span}  {what}{extra}')
    if explain_in:
        lines[0] += FRAME_NOTE
    me_seat = me['seat']
    others = (live.load(live.folder(work) / f'{name}.busy.json') or {}).get('seats') or {}
    busy = [f'「{i.get("title") or s}」用着 {"、".join(i.get("tracks") or []) or "（还没动轨）"}' for s, i in others.items()
            if s != me_seat and isinstance(i, dict) and live.running(work, i.get('job'), s)]
    if busy:
        lines.append('正在剪这一集的同伴：' + '；'.join(busy) + '。别人用着的轨不要动。')
    return '\n'.join(lines), 0


def used_span(c, how):
    """变速片段用了素材哪一段（speed 不会多用素材）：时间线上播几秒是 duration，素材用 duration×speed。"""
    inn, rate = float(c.get('in', 0) or 0), float(c.get('speed', 1) or 1)
    return (f'这段 {sec(rate)} 倍速，用的是素材 {sec(inn)}–{sec(inn + c["duration"] * rate)} 秒，时间线上播 {sec(c["duration"])} 秒；'
            f'要用素材里更长或更短的一段，用 {how} 定时间线上播几秒，素材跟着用 秒×{sec(rate)}（比如前 3 秒慢放成 6 秒：--dur 6 speed=0.5）。')


def placed(doc, cid, extra=''):
    t, c = clip_of(doc, cid)
    return f'{cid} 在 {t["id"]} 的 {sec(c["start"])} 到 {sec(c["start"] + c["duration"])} 秒{extra}。'


FADE = 0.03   # 声音片段头尾默认的淡入淡出（秒）。头尾不在波形零点上时，剪开处会咔哒一声
SHORT_FADE = 0.1   # 比这短的淡入淡出当成防咔哒的，剪短头尾以后接着带在新的头尾上


def default_fade(clip, kind, info, given):
    """画面（有声音的）和声音片段落轨时默认带 30 毫秒的声音淡入淡出；写了 fade_in、fade_out 的（写 0 也算）照写的，画面的淡入淡出（alpha_*）不加。
    图片、定格、纯色、没有声音的画面不加。回加了哪几项。"""
    if kind == 'image' or clip.get('freeze') or clip.get('solid') or (info or {}).get('has_audio') is False:
        return []
    length = r6(min(FADE, clip['duration'] / 4))
    added = [k for k in ('fade_in', 'fade_out') if k not in given and k not in clip and not at_file_edge(clip, info, k)]
    for k in added:
        clip[k] = length
    return added


def at_file_edge(clip, info, which):
    """这一头就是素材文件本来的头（或尾）：那里没有剪开，不会咔哒，不加防咔哒的淡入淡出。贴着文件开头的第一个字被 30 毫秒淡入吃掉字头
    。"""
    if clip.get('reverse'):
        return False
    inn = float(clip.get('in', 0) or 0)
    if which == 'fade_in':
        return inn <= 0.001
    full = (info or {}).get('duration')
    return bool(full) and inn + clip['duration'] * float(clip.get('speed', 1) or 1) >= float(full) - 0.001


def refade(old, fresh, head, tail):
    """剪短头（head）或尾（tail）以后：原来那一头带着防咔哒的短淡入淡出，新的头尾也带上同样长的，免得剪出来的新头尾咔哒。"""
    for cut, into, extra in ((head, 'fade_in', ('fade_in_from', 'fade_in_curve', 'fade_in_part')), (tail, 'fade_out', ('fade_out_to', 'fade_out_curve', 'fade_out_part'))):
        length = old.get(into)
        if cut and finite(length) and 0 < length <= SHORT_FADE:
            fresh[into] = r6(min(length, fresh['duration'] / 4))
            for k in extra:
                fresh.pop(k, None)
    return fresh


def ffprobe_here():
    return shutil.which('ffprobe') is not None


def must_read(mrel, mpath, info):
    """量不出画面也量不出声音的素材不放上轨：0 字节的空文件不用量就知道；装了 ffprobe 而读不出的是坏的。没装 ffprobe 时读不出不说明什么，放行。
    量得出的结果记进时间线的 media（known），之后每次 add 不再量。"""
    if info:
        return
    try:
        size = mpath.stat().st_size
    except OSError:
        size = None
    if size == 0:
        raise Bad(f'{mrel} 是 0 字节的空文件，放不上轨（可能没下载完、没拷完整）。换一份完整的素材再放。')
    if ffprobe_here():
        raise Bad(f'{mrel} 读不出画面，也读不出声音（文件损坏，或者不是真的视频、音频、图片），没有放上轨。换一份能打开的素材，或者告诉用户这一份坏了。')


def side_levels(mpath, start):
    """立体声文件从 start 秒起 10 秒里左、右声道各自的最大音量（分贝）；不是立体声、量不出回 None。"""
    exe = shutil.which('ffmpeg')
    if not exe:
        return None
    seek, cut = hear_from(mpath, start, 10)
    try:
        done = subprocess.run([exe, '-v', 'info', '-nostdin', '-dts_delta_threshold', '1000000', *seek, '-i', str(mpath), '-filter_complex',
                               f'[0:a:0]{cut},channelsplit=channel_layout=stereo[l][r];[l]volumedetect[a];[r]volumedetect[b]', '-map', '[a]', '-f', 'null', '-', '-map', '[b]', '-f', 'null', '-'],
                              capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    found = sorted((int(n), x) for n, x in re.findall(r'Parsed_volumedetect_(\d+) @ [0-9a-fA-F]+\] max_volume: (-?\d+(?:\.\d+)?|-inf) dB', done.stderr.decode('utf-8', 'replace')))   # 先建的是左声道
    return [float(x) if x != '-inf' else -91.0 for _, x in found] if done.returncode == 0 and len(found) == 2 else None


def one_sided(mrel, mpath, start):
    """双声道的录音只有一边有声：回一句提醒（成片会只有一只耳朵有声），不是这种情况回空串。"""
    levels = side_levels(mpath, start)
    if not levels or max(levels) < -60 or min(levels) >= -60:
        return ''
    quiet = '左' if levels[0] < levels[1] else '右'
    loud = '右' if quiet == '左' else '左'
    return (f'注意：{mrel} 只有{loud}声道有声（{quiet}声道几乎是静音），成片会只有一边出声。要两边都有声，先把它转成单声道再复制到两边，'
            f'例：ffmpeg -i {mrel} -af "pan=stereo|c0=c{0 if loud == "左" else 1}|c1=c{0 if loud == "左" else 1}" 素材/{Path(mrel).stem}_双边.wav，再放新的这一份。')


def cmd_add(work, me, argv, gap=None, got=None, planned=False, ctx=None, *, batch=None):
    """放一段素材。got 是照单子放（add_rows）时给的：放好以后把编号、加没加默认淡入淡出、单边声道的提醒记进去，回话由 add_rows 一起说；
    got['sided'] 里的素材已经量过左右声道，不再量。"""
    if any(x == '--rows' or x.startswith('--rows=') for x in argv):
        return add_rows(work, me, argv, ctx)
    rest, sets = split_sets(loosen(argv, skip=('in',)))
    p = parser('add')
    p.add_argument('media')
    p.add_argument('--track', default='')
    p.add_argument('--above', default='')
    p.add_argument('--in', dest='inn', default='0')
    p.add_argument('--dur', default='')
    p.add_argument('--at', default='end')
    a = p.parse_args(rest)
    a.at_given = any(x == '--at' or x.startswith('--at=') for x in rest)
    if a.above and a.track:
        raise Bad('--above 和 --track 只写一个：--above 是放到那条轨（或那个片段所在的轨）上面一条，--track 是直接放到这条轨。')
    if more_ops.solid_color(a.media):   # 纯色:#颜色
        if a.above:
            raise Bad('纯色块还不认 --above，用 --track 写放哪条轨。')
        return more_ops.add_solid(work, me, a, sets, batch)
    if batch is not None:
        return add_one(work, me, a, sets, gap, batch.got, True, batch.doc, batch=batch)
    return add_one(work, me, a, sets, gap, got, planned)


def plan_row(work, me, name, media, inn, dur, shot, at, why='', gap=None, draft=None):
    # 表里的素材和镜名始终是数据。不能把以连字符开头的文件名当成命令选项。
    a = argparse.Namespace(episode=name, media=media, track='v1', inn=repr(inn), dur=repr(dur),
                           at=repr(at), why=shot or why, force=False)
    return add_one(work, me, a, [('shot', shot)] if shot else [], gap, None, True, draft)


def add_one(work, me, a, sets, gap, got, planned, draft=None, *, batch=None):
    name, rel, path = episode(work, a.episode, must=draft is None)
    mrel, mpath = media_path(work, a.media, independent=got is not None)
    placeable(mrel, scratch_ok=draft is None)
    if draft is None:
        mrel, mpath, brought = bring_in(work, mrel, mpath)
        seen = peek(path, rel)
    else:
        if project_entry(work, mrel) != mpath or not live.plain_file(mpath):
            raise Bad('请使用项目文件夹里的独立素材。')
        if batch is not None:
            batch.source(mrel)
        seen = draft
    info = (known(seen, mrel) if seen else None) or probe(mpath)
    must_read(mrel, mpath, info)
    kind = (info or {}).get('kind') or media_kind(mrel)
    if kind is None:
        raise Bad(f'{mrel} 不是画面或声音文件，放不上轨。字幕文件用 cut subs 放，字用 cut text 放。')
    framed = next(((w, v) for w, v in [('--in', a.inn), ('--dur', a.dur)] + [('in=', v) for k, v in sets if k == 'in'] if frame_count(v) is not None), None)
    if framed:
        g = frames_ok(work, mrel, kind, framed[1], framed[0])
    else:   # 写秒的入点也对齐帧开头（入点是 0、没写 in= 的不用量）
        g = media_grid(work, mrel, kind) if a.inn.strip() not in ('0', '0.0', '') or any(k == 'in' for k, _ in sets) else None
    inn = in_point(g, a.inn, '--in')
    if inn < 0:
        raise Bad('--in 不能是负数：它是从素材第几秒开始用。')
    side = one_sided(mrel, mpath, inn) if kind == 'audio' and mrel not in (got or {}).get('sided', ()) else ''
    sets = [(k, repr(in_point(g, v, 'in')) if k == 'in' and v.strip().lower() not in ('null', 'none', '') else v) for k, v in sets]
    used = {}

    def plan(doc):
        above = None
        if getattr(a, 'above', ''):
            t, above = above_of(doc, a.above, a.at, getattr(a, 'at_given', True))
        elif a.track:
            t = track_of(doc, a.track)
        else:
            t = first(doc, 'audio' if kind == 'audio' else 'video', main=kind != 'audio')
            if t is None:
                raise Bad(f'这一集没有{"音频" if kind == "audio" else "画面"}轨。先用 cut track {name} add {"audio" if kind == "audio" else "video"} 加一条。')
        if t['kind'] == 'text':
            raise Bad(f'{label(t)} 是文字轨，放不了素材。放字用 cut text。')
        if kind == 'audio' and t['kind'] == 'video':
            raise Bad(f'{mrel} 是音频文件，放不了画面轨 {label(t)}。放到音频轨上（cut show 看编号，比如 a1）。')
        if t['kind'] == 'audio' and (kind == 'image' or info and info.get('has_audio') is False):
            raise Bad(f'{mrel} 没有声音，放到音频轨 {label(t)} 上听不到。画面放画面轨。')
        m = known(doc, mrel) or info
        start = above['at'] if above else where(t, a.at)
        cid = new_id(doc)
        clip = dict(id=cid, start=start, duration=1.0, media=mrel, **{'in': r6(inn)})
        if kind == 'image':
            clip['freeze'] = True
        clip = apply_sets(t['kind'], clip, [kv for kv in sets if kv[0] != 'keys'])   # 先认入点、变速，再定长度
        if a.dur and frame_count(a.dur) is not None:
            if clip.get('freeze'):
                raise Bad(f'定格片段只停在一帧上，没有素材帧可数，--dur {a.dur} 改写成秒。')
            dur = span(g, a.dur, clip.get('speed', 1), '--dur')
        elif a.dur:
            dur = number(a.dur, '--dur')
        elif kind == 'image' or clip.get('freeze'):
            dur = 3.0
        elif m and m.get('duration'):
            dur = (m['duration'] - clip.get('in', 0)) / clip.get('speed', 1)
        else:
            raise Bad(f'读不出 {mrel} 有多长，请用 --dur 写这一段用几秒。')
        if dur <= EPS:
            raise Bad(f'用的长度要大于 0 秒（{mrel} 从第 {sec(clip.get("in", 0))} 秒起已经没有可用的了）。' if not a.dur else '--dur 要大于 0。')
        clip['duration'] = r6(dur)
        clip = apply_sets(t['kind'], clip, [kv for kv in sets if kv[0] == 'keys'])
        if planned and kind == 'video' and shot_number(clip.get('shot')):
            clip['shot_source'] = {k: clip[k] for k in ('media', 'shot', 'in', 'duration')}
        fits(clip, m)
        if t['kind'] == 'video':   # 只放声音的，画面没用上
            used.update(clip)
        if above and not usable_above(t, start, clip['duration']):
            t = above['fresh']
        free(t, start, clip['duration'])
        faded = default_fade(clip, kind, m, {k for k, _ in sets}) if t['kind'] != 'text' else []
        what = fill('cut.add', {'轨道': lane(t), '种类': fill('cut.kind_image' if kind == 'image' else 'cut.kind_audio' if t['kind'] == 'audio' else 'cut.kind_video'),
                                '素材': book(mrel), '起': s1(clip.get('in', 0)), '秒': s1(clip['duration'])})

        def apply(d):
            remember(d, mrel, info)
            if above and t is above['fresh']:   # 新加的那条夹在参照轨和它原来上面那条之间
                d['tracks'].insert(next(i for i, x in enumerate(d['tracks']) if x.get('id') == above['base']) + 1, dict(t, clips=[]))
            place(track_of(d, t['id']), clip)
        frames = ''
        if g and not g['vfr'] and kind == 'video':   # 量过帧的，回话里说用的是第几帧，AI 好核对
            first_frame = frame_of(g, clip.get('in', 0))
            frames = f'第 {first_frame} 帧' if clip.get('freeze') else f'第 {first_frame} 到第 {max(first_frame, frame_of(g, clip.get("in", 0) + clip["duration"] * clip.get("speed", 1) - 2 * FRAME_PAD))} 帧'
            frames = f'，素材{frames}'
        soft = f'声音头尾已默认各带 {int(FADE * 1000)} 毫秒淡入淡出（防剪开处咔哒；不要就 cut set {cid} fade_in=0 fade_out=0）。' if faded else ''

        if draft is not None and got is not None:
            got.update(soft=bool(faded), side=side)
            if kind == 'audio':
                got['sided'].add(mrel)

        def say(d):
            if got is not None:
                got.update(cid=cid, soft=bool(faded), side=side, rev=d['revision'])
                if kind == 'audio':
                    got.setdefault('sided', set()).add(mrel)
            hint = ''
            if got is None and not planned:
                from .add_hint import third
                hint = third(work, name, me, t['id'], d['revision'])
            stack = ''
            if above:
                stack = (f'放在 {above["base"]} 上面新加的一条画面轨 {t["id"]}（原来上面那条这几秒被占着、锁着、藏着或关了声音，或者上面没有画面轨）。' if t is above['fresh']
                         else f'放在 {above["base"]} 紧挨着的上面一条画面轨 {t["id"]}。')
            put = clip_of(d, cid)[1]
            where_on = picture_facts.place_note(d, put, known(d, mrel)) if t['kind'] == 'video' and {'crop', 'scale', 'x', 'y'} & {k for k, _ in sets} else ''   # how big the picture now is and where
            where_on += used_span(put, '--dur 秒') if abs(float(put.get('speed', 1) or 1) - 1) > EPS and not put.get('freeze') else ''
            return '放好了：' + placed(d, cid, f'（{mrel} 从第 {sec(clip.get("in", 0))} 秒起{frames}）') + stack + where_on + soft + rev(d) + side + music + hint
        music = voice_on_music(work, name, t, [mrel]) if got is None and kind == 'audio' else ''   # 照单子放的由 add_rows 一起说一次
        if got is None and kind == 'audio' and not music and MUSIC.search(str(t.get('name') or '')):   # 常要画面踩着拍子切：指到找拍点那条，不用自己写脚本量
            music = f'要画面踩着这首的拍子切，用 look beats {quoted(mrel)} --near 秒 看离那一秒最近的一拍，再照它放片段。'
        return dict(what=what, track=t['id'], at=start, dur=clip['duration'], tracks=[t['id']], new=cid,
                    log_fields={'single': got is None and not planned}, apply=apply, say=say)
    if batch is not None:
        return batch.stage(name, plan)
    if draft is not None:
        change = plan(draft)
        change['apply'](draft)
        return change['new']
    said = unmasked.first(work, mrel, used if got is None else {}, step(work, me, name, 'add', plan, a.why, a.force, gap=gap, near=dict(track=a.track, at=a.at)), float((info or {}).get('fps') or 0))   # 照单子放的由 add_rows 一起说一次
    return (brought + '\n' + said) if brought and isinstance(said, str) else said


# 单子（cut add 集名 --rows）：表头认的写法，和没有表头时一列一列的先后
ROW_HEADS = {'media': ('素材', 'media', '文件', 'file'), 'in': ('从第几秒', 'in', '入点'), 'dur': ('用几秒', 'dur', 'duration', '长度', '时长'),
             'at': ('放在第几秒', 'at', 'start', '位置'), 'track': ('轨', 'track', '轨道'), 'why': ('为什么', 'why', '理由'),
             'cue': ('对着', '对着哪句', 'cue'), 'origin': ('原行号',)}
HEAD_OF = {word.lower(): key for key, words in ROW_HEADS.items() for word in words}
ROW_ORDER = ('media', 'in', 'dur', 'at', 'why')
ROWS_HOW = ('每行一段，依次写 素材、从第几秒、用几秒、放在第几秒、为什么（.tsv 用 Tab 隔开，.csv 用逗号）；第一行可以写表头：素材、从第几秒、用几秒、放在第几秒、轨、为什么'
            '（英文 media、in、dur、at、track、why）。放在第几秒空着就接在这条轨上一段的后面。'
            '画面行可以不写秒数，加一列「对着」写这张图配的那句话里连着的几个字，软件照口播排。')


def read_rows(work, given, *, source=None):
    """(单子的相对路径, [{media, in, dur, at, track, why, line}])：.tsv 或 .csv，第一行是表头也行，空行、# 开头的行和后面又出现的同一行表头不算。
    line 是在文件里的第几行。"""
    import csv
    import io
    from .atomic_rows import snapshot
    rel, raw = source if source is not None else snapshot(work, given)
    if b'\x00' in raw or raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        raise Bad(f'{rel} 可能是 UTF-16，请存成 UTF-8 再放。')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            text = raw.decode('gbk')
        except UnicodeDecodeError:
            raise Bad(f'{rel} 编码不完整，请另存为 UTF-8 后重试。') from None
    sep = '\t' if '\t' in text else ','
    # Tab 隔开的不认引号（引号照原样是字）；逗号隔开的照 csv 认引号，引号用错了就报错，不把后面的行吞进一格
    reader = csv.reader(io.StringIO(text), delimiter='\t', quoting=csv.QUOTE_NONE) if sep == '\t' else csv.reader(io.StringIO(text), delimiter=',', strict=True)
    quotes = ('一格以英文双引号开头，就要整格用一对英文双引号括起来，中间的字不能再带英文双引号；不需要引号就去掉它。'
              f'格子里不能换行。也可以改用 .tsv（Tab 隔开，引号照原样是字）写单子。{ROWS_HOW}')
    cols, rows, before = None, [], 0
    try:
        for row in reader:
            at, before = before + 1, reader.line_num   # 这一行从文件第 at 行开始
            if any('\n' in x or '\r' in x for x in row):
                raise Bad(f'{rel} 第 {at} 行有一格里带了换行，多半是英文双引号没配对，把后面的行读进了这一格，一段都没放。{quotes}')
            cells = [x.strip() for x in row]
            if not any(cells) or cells[0].startswith('#'):
                continue
            if cols is not None and [HEAD_OF.get(x.lower()) for x in cells] == cols:
                continue   # 几份单子接成一份时中间又出现的同一行表头（比如几段录音各自的口播单子草稿.tsv 接在一起）
            if cols is None:
                heads = [HEAD_OF.get(x.lower()) for x in cells]
                if any(heads):
                    odd = [x for x, h in zip(cells, heads) if x and not h]
                    if odd or 'media' not in heads:
                        raise Bad(f'{rel} 第 {reader.line_num} 行是表头，' + (f'{"、".join(odd)} 不认识' if odd else '少了素材那一列') + f'。{ROWS_HOW}')
                    if len(set(filter(None, heads))) != sum(bool(h) for h in heads):
                        raise Bad(f'{rel} 第 {at} 行表头重复，请每列只写一次。{ROWS_HOW}')
                    cols = heads
                    continue
                cols = list(ROW_ORDER)
            if len(cells) > len(cols) and cols[-1] == 'why':   # 为什么里带了逗号（.csv 没加引号）：后面几格照原样接回为什么
                cells = cells[:len(cols) - 1] + [sep.join(row[len(cols) - 1:]).strip()]
            if any(cells[len(cols):]):
                raise Bad(f'{rel} 第 {at} 行超出表头的 {len(cols)} 列，请补全表头或删掉多余的值。{ROWS_HOW}')
            rows.append(dict({k: v for k, v in zip(cols, cells) if k}, line=reader.line_num))
    except csv.Error:
        raise Bad(f'{rel} 第 {before + 1} 行的英文双引号用得不对（没配对，或者引号后面紧跟着别的字），读不出来，一段都没放。{quotes}')
    if not rows:
        raise Bad(f'{rel} 里一行都没有。{ROWS_HOW}')
    return rel, rows


def apart(s1_, e1, s2, e2):
    """两段时间不重叠（首尾相接不算重叠）。"""
    return e1 <= s2 + EPS or e2 <= s1_ + EPS


def fill_stills(doc, rows, track_given, packed):
    """--rows 里图片那一行用几秒空着、放在第几秒写了：放到同一条轨下一行开始的地方；后面没有了就放到口播结束（没有口播轨就到这一集最长那条轨的结尾）。
    下一行没写放在第几秒的，照旧放 3 秒。rows 里那一格就地填上，回 {行号: 算出来的秒数}。"""
    if packed:
        return {}

    def lane_of(r):
        return str(r.get('track') or track_given or '').strip()

    def at_of(r):
        try:
            v = float(str(r.get('at') or '').strip())
        except ValueError:
            return None
        return v if math.isfinite(v) else None

    def ext(r):
        return Path(str(r.get('media') or '').strip()).suffix.lower()
    clips = [(t, c) for t in doc.get('tracks') or [] if isinstance(t, dict) for c in t.get('clips') or [] if isinstance(c, dict)]
    voice = [c['start'] + c['duration'] for t, c in clips if t.get('kind') == 'audio' and VOICE.search(str(t.get('name') or ''))]
    last = max(voice or [c['start'] + c['duration'] for _, c in clips] or [0.0])
    got = {}
    for k, r in enumerate(rows):
        start = at_of(r)
        if r.get('dur') or ext(r) not in IMAGE or start is None:
            continue
        nxt = next((x for x in rows[k + 1:] if lane_of(x) == lane_of(r) and (lane_of(r) or ext(x) not in AUDIO)), None)   # 没写轨的图片放主画面轨：声音那几行不算
        end = at_of(nxt) if nxt is not None else last
        if end is not None and end - start > EPS:
            r['dur'] = repr(r6(end - start))
            got[r['line']] = r6(end - start)
    return got


ANCHOR_OFF = 1.0   # 写了放在第几秒、又写了对着哪句，两个差这么多秒以上就提
ANCHOR_HEAD = 0.5  # 对着的话在这么多秒以内开口，图从 0 秒放，片头不留黑


def voice_units(work, doc):
    """时间线上说的话，[(起, 止, 字, 句号)]：口播转写过用逐词时间，句号是转写（口播表）的句号；没转写过用字幕轨，句号是第几条字幕。
    回 (单位, 说明用的「口播」或「字幕」)。"""
    clips = [c for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'audio' and VOICE.search(str(t.get('name') or ''))
             for c in t['clips'] if isinstance(c, dict) and c.get('media')]
    try:
        table = word_table(work, clips)[0] if clips else {}
    except (Bad, OSError, ValueError):
        table = {}
    words = spoken(doc, table, sentences=True) if table else []
    if words:
        return words, '口播'
    subs = sorted((c['start'], c['start'] + c['duration'], str(c.get('text') or '')) for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'text'
                  and SUB_TRACK.search(str(t.get('name') or '')) for c in t['clips'] if isinstance(c, dict) and str(c.get('text') or '').strip())
    return [(a, b, w, k) for k, (a, b, w) in enumerate(subs, 1)], '字幕'


def anchor_rows(work, doc, rel, rows, track_given, packed):
    """单子里写了「对着」的行（这张图配的那句话里连着的几个字，或口播表的句号），放在第几秒照口播的逐词时间算（没转写过照字幕）
    用几秒空着就排到同一条轨下一张对着的图开始，最后一张排到口播结束。行里另写了放在第几秒的照写的放，差一秒以上记一句。
    回 {行号: 「对着的话」, 'notes': [差得多的行]}；没有对着的行回 {}。找不到、对上好几处的行一起报，一段都不放。"""
    from .proof import flat
    tied = [r for r in rows if str(r.get('cue') or '').strip()]
    if not tied:
        return {}
    if packed:
        raise Bad('加了 --packed 就一段接一段排，不看「对着」那一列。照口播排就去掉 --packed。')
    units, where = voice_units(work, doc)
    if not units:
        raise Bad(f'{rel} 有「对着」那一列，可这一集的口播没有逐词时间、也没有字幕，没法照着排。先 material 转写口播录音（或先放字幕），再放这张单子。')
    full, owner = '', []
    for k, u in enumerate(units):
        piece = flat(u[2])
        full += piece
        owner += [k] * len(piece)
    said_end = sound_end(doc)[0] or units[-1][1]
    wrong, got, notes = {}, {}, []
    starts = {}
    for r in tied:
        cue = str(r['cue']).strip()
        number = re.fullmatch(r'(?:第\s*)?(\d+)\s*(?:句|条)?', cue)
        k, hits = None, []
        if number:
            hits = [i for i, u in enumerate(units) if u[3] == int(number.group(1))] if where == '口播' else ([int(number.group(1)) - 1] if 0 < int(number.group(1)) <= len(units) else [])
            if not hits and not re.search(re.escape(flat(cue)), full):   # 「2024」「10」这样的数，口播里说过就按字找
                wrong.setdefault(f'{where}里没有第 {number.group(1)} {"句" if where == "口播" else "条"}', []).append(r['line'])
                continue
            k = hits[0] if hits else None
        if k is None:
            key = flat(cue)
            spots = [m.start() for m in re.finditer(re.escape(key), full)] if key else []
            if not spots and len(key) >= 4:
                m = difflib.SequenceMatcher(None, key, full, autojunk=False).find_longest_match(0, len(key), 0, len(full))
                spots = [m.b - m.a] if m.size >= 0.8 * len(key) and m.b >= m.a else []
            if not spots:
                wrong.setdefault(f'{where}里找不到「{cue[:20]}」，对着要写这张图配的那句话里连着的几个字（照 cut words 出的字幕抄）', []).append(r['line'])
                continue
            if len(spots) > 1:
                at_s = '、'.join(sec(round(units[owner[i]][0], 2)) for i in spots[:4])
                wrong.setdefault(f'「{cue[:20]}」在{where}里出现了 {len(spots)} 次（第 {at_s} 秒），多写几个字让它只对上一处', []).append(r['line'])
                continue
            k = owner[spots[0]]
        start = units[k][0]
        if start < ANCHOR_HEAD and k == 0:
            start = 0.0
        got[r['line']] = f'「{cue[:16]}」'
        starts[r['line']] = start
        try:
            given = float(str(r.get('at') or '').strip())
        except ValueError:
            given = None   # 空着、end、尾 这些都当没写，照对着排（写 end 原来整条命令抛 ValueError）
        if given is not None and math.isfinite(given):
            if abs(given - start) > ANCHOR_OFF:
                notes.append(f'第 {r["line"]} 行写第 {sec(given)} 秒，对着的「{cue[:12]}」在第 {sec(round(start, 2))} 秒说')
        else:
            r['at'] = repr(r6(start))
    if wrong:
        raise Bad(f'{rel} 里有 {sum(map(len, wrong.values()))} 行「对着」对不上，一段都没放：\n'
                  + '\n'.join(f'第 {"、".join(map(str, ns))} 行：{why}。' for why, ns in wrong.items())
                  + f'\n改好单子再放一次。')
    def at_of(r):
        try:
            v = float(str(r.get('at') or '').strip())
        except ValueError:
            return None
        return v if math.isfinite(v) else None
    lanes = {}
    for r in rows:   # 用几秒空着的对着行，排到同一条轨上下一行（不管写没写对着）开始的地方
        if at_of(r) is not None and str(r.get('media') or '').strip() not in GAP_WORDS:
            lanes.setdefault(str(r.get('track') or track_given or ''), []).append(r)
    filled = []
    for lane in lanes.values():
        lane.sort(key=at_of)
        for r, nxt in zip(lane, lane[1:] + [None]):
            if r['line'] in starts and not str(r.get('dur') or '').strip():
                end = at_of(nxt) if nxt is not None else said_end
                if end - at_of(r) > EPS:
                    r['dur'] = repr(r6(end - at_of(r)))
                    filled.append(r['line'])
    got['notes'] = notes
    got['filled'] = filled
    return got


def check_rows(work, doc, name, rel, rows, track_given, why_given, replacing=False, packed=False, refs=None, cancelled=None, speed=1):
    """动手前把整张单子查一遍：素材在不在项目里、能不能放上那条轨、从第几秒起用几秒有没有超出素材、和轨上已有的片段或单子里别的行重不重叠。
    都对回 [{line, media, in, dur, at, track, why}]（位置都算好）；有一行不对就 Bad，列出每一行错在哪、怎么改。"""
    wrong, out, cursor, laid, seen, clash, stacked = {}, [], {}, {}, {}, False, False
    filled = fill_stills(doc, rows, track_given, packed)   # 照原来的时间线找口播结尾：--replace 清空的是要放的那几条轨
    if replacing:   # --replace：单子要放的轨会先清空，按空轨来查（轨上原来的片段不算重叠，空着的放在第几秒从 0 秒排起）
        doc = dict(doc, tracks=[dict(t, clips=[]) if isinstance(t, dict) else t for t in doc['tracks']])
    lane = None   # 上一行放在哪条轨：「空」的一行没写轨时空在这条轨上
    for row in rows:
        if cancelled and cancelled():
            raise Bad('已停止核对。')
        n = row['line']
        try:
            if str(row.get('media') or '').strip() in GAP_WORDS:   # 「空」的一行：这条轨上空出用几秒那么长，什么都不放
                want = row.get('track') or track_given or lane
                if not want:
                    raise Bad('「空」的一行要知道空在哪条轨：轨那一格写轨号，或者命令加 --track。')
                t = track_of(doc, want)
                length = number(row.get('dur') or '', '用几秒') if row.get('dur') else 0.0
                if length <= EPS:
                    raise Bad('「空」的一行用几秒那一格写空出多少秒，比如 0.5。')
                gap_at = '' if packed else (row.get('at') or '')
                start = cursor.get(t['id'], tail(t)) if gap_at.lower() in ('', 'end', '尾', '最后') else number(gap_at, '放在第几秒')
                if start < 0 or start + length > LONGEST:
                    raise Bad(f'留空范围要在 0 到 {sec(LONGEST)} 秒内。')
                cursor[t['id']], lane = start + length, t['id']
                out.append(dict(line=n, gap=True, at=start, dur=length, track=t['id']))
                continue
            if not row.get('media'):
                raise Bad('没写素材。')
            mrel, mpath = media_path(work, row['media'], independent=True)
            if refs is not None and mrel not in refs:
                from .atomic_rows import identity
                refs[mrel] = (n, identity(work, mrel))
            placeable(mrel, scratch_ok=True)   # 草稿区的放的时候由 cmd_add 替它复制出来
            if mrel not in seen:
                found = known(doc, mrel) or probe(mpath)
                must_read(mrel, mpath, found)
                seen[mrel] = found
            info = seen[mrel]
            kind = (info or {}).get('kind') or media_kind(mrel)
            if kind is None:
                raise Bad(f'{mrel} 不是画面或声音文件，放不上轨。字幕用 cut subs 放，字用 cut text 放。')
            want = row.get('track') or track_given
            if want:
                t = next((x for x in doc['tracks'] if x.get('id') == want), None)
                named = [x for x in doc['tracks'] if x.get('name') == want]
                if t is None and len(named) > 1:
                    raise Bad(f'有 {len(named)} 条轨叫 {want}（{"、".join(x["id"] for x in named)}），{"轨那一格" if row.get("track") else "--track "}写编号。')
                t = t or (named[0] if len(named) == 1 else None)
                if t is None:
                    raise Bad(f'没有 {want} 这条轨。现有的轨：{"、".join(label(x) for x in doc["tracks"])}；轨写编号，比如 a1。')
            else:
                t = first(doc, 'audio' if kind == 'audio' else 'video', main=kind != 'audio')
                if t is None:
                    raise Bad(f'这一集没有{"音频" if kind == "audio" else "画面"}轨。先用 cut track {name} add {"audio" if kind == "audio" else "video"} 加一条。')
            if t['kind'] == 'text':
                raise Bad(f'{label(t)} 是文字轨，放不了素材。字幕用 cut subs 放。')
            if kind == 'audio' and t['kind'] == 'video':
                raise Bad(f'{mrel} 是声音文件，放不了画面轨 {label(t)}。轨那一格（或者 --track）写音频轨，比如 a1。')
            if t['kind'] == 'audio' and (kind == 'image' or (info or {}).get('has_audio') is False):
                raise Bad(f'{mrel} 没有声音，放到音频轨 {label(t)} 上听不到。画面放画面轨。')
            if t.get('locked'):
                raise Bad(f'{label(t)} {lock_words(t)}，放不了。要放先问用户。')
            given_in, given_dur = row.get('in') or '0', row.get('dur') or ''
            framed = next(((w, v) for w, v in (('从第几秒', given_in), ('用几秒', given_dur)) if frame_count(v) is not None), None)
            g = frames_ok(work, mrel, kind, framed[1], framed[0]) if framed else None   # 帧号照单条 add 的换算（frames_ok、in_point、span）换成秒
            inn = in_point(g, given_in, '从第几秒')
            if inn < 0:
                raise Bad('从第几秒不能是负数：它是从素材的第几秒开始用。')
            full = (info or {}).get('duration') if kind != 'image' else None
            if given_dur:
                length = span(g, given_dur, speed, '用几秒') if frame_count(given_dur) is not None else number(given_dur, '用几秒')
            else:
                length = 3.0 if kind == 'image' else (full - inn) / speed if full else None
                if length is None:
                    raise Bad(f'读不出 {mrel} 有多长，用几秒那一格要写。')
            if length <= EPS:
                raise Bad('用几秒要大于 0。' if row.get('dur') else f'{mrel} 从第 {sec(inn)} 秒起已经没有可用的了。')
            if full and inn + length * speed > full + 0.05:
                raise Bad(f'{mrel} 只有 {sec(full)} 秒，从第 {sec(inn)} 秒起用 {sec(length)} 秒超出了。用几秒改成不超过 {sec(max(0.0, (full - inn) / speed))}，或者把从第几秒往前挪。')
            at = '' if packed else (row.get('at') or '')   # --packed：放在第几秒那一列不管，一段接一段
            start = cursor.get(t['id'], tail(t)) if at.lower() in ('', 'end', '尾', '最后') else snapped(
                number(at, '放在第几秒'), [c['start'] + c['duration'] for c in t['clips']] + [x[1] for x in laid.get(t['id'], [])])
            if start < 0:
                raise Bad('放在第几秒不能是负数：时间线从 0 秒开始。')
            end = start + length
            if end > LONGEST:
                raise Bad(f'放在第 {sec(start)} 秒用 {sec(length)} 秒会超出时间线最长的 {sec(LONGEST)} 秒。')
            cursor[t['id']] = end
            near = next((c for c in t['clips'] if not apart(start, end, c['start'], c['start'] + c['duration'])), None)
            if near:
                clash = True
                raise Bad(f'{sec(start)} 到 {sec(end)} 秒和 {t["id"]} 上已有的 {near["id"]}（{sec(near["start"])} 到 {sec(near["start"] + near["duration"])} 秒）重叠。'
                          f'放在第几秒改到 {sec(tail(t))} 以后，或者先挪开、删掉 {near["id"]}。')
            other = next((x for x in laid.get(t['id'], []) if not apart(start, end, x[0], x[1])), None)
            if other:
                stacked = True
                raise Bad(f'{sec(start)} 到 {sec(end)} 秒和第 {other[2]} 行（{sec(other[0])} 到 {sec(other[1])} 秒）重叠。'
                          f'放在第几秒改到 {sec(other[1])} 以后，或者空着接在上一段后面。')
            laid.setdefault(t['id'], []).append((start, end, n))
            lane = t['id']
            out.append(dict(line=n, media=mrel, inn=inn, dur=length, at=start, track=t['id'], why=row.get('why') or why_given,
                            inn_arg=given_in if frame_count(given_in) is not None else repr(inn), dur_arg=given_dur if frame_count(given_dur) is not None else repr(length)))   # 帧号原样交给 cmd_add，换算和单条 add 同一套
        except Bad as hit:
            wrong.setdefault(str(hit), []).append(n)   # 同一句错（比如轨写错了）的几行并成一句说
    for r in out:
        if r['line'] in filled:
            r['filled'] = filled[r['line']]
    if wrong:
        originals = {r['line']: ' | '.join(str(v) for k, v in r.items() if k != 'line')[:180] for r in rows}
        said = [f'第 {"、".join(map(str, ns))} 行：{why}（{"；".join(originals[n] for n in ns)}）' for why, ns in wrong.items()]
        raise Bad(f'{rel} 里有 {sum(map(len, wrong.values()))} 行不对，一段都没放：\n' + '\n'.join(said)
                  + f'\n改好单子再放一次：cut add {name} --rows {rel}。'
                  + (f'\n这几条轨上原来的片段不要了，就加 --replace 先清空单子要放的轨再照单子放：cut add {name} --rows {rel}'
                     f'{" --track " + track_given if track_given else ""} --replace。' if clash else '')
                  + (f'\n单子里的段本来就是一段接一段的，就加 --packed，不管放在第几秒那一列、软件一段接一段排：cut add {name} --rows {rel}'
                     f'{" --track " + track_given if track_given else ""} --packed。' if stacked else ''))
    return out


def guarded_rows(argv, ctx):
    for i, arg in enumerate(argv):
        key, sep, value = arg.partition('=')
        if key == '--rows':
            if not sep and i + 1 < len(argv):
                value = argv[i + 1]
            if value.strip().lower().endswith('.json'):
                return True
    return ('rows_producer' in ctx or any(x.split('=', 1)[0] in ('--replace', '--fit', '--expect-version', '--expect-sha256', '--producer-exit')
                                          for x in argv))


def add_rows(work, me, argv, ctx=None):
    """cut add 集名 --rows 单子：先查整张单子，有一行不对一段都不放；替换、指定前置条件或超过 100 行时只交一版，短单子追加保留逐行进度。"""
    rest, sets = split_sets(loosen(argv, skip=('in',)))
    p = parser('add')
    p.add_argument('media', nargs='?', default='')
    ctx = ctx or {}
    for flag in ('--rows', '--expect-version', '--expect-sha256', '--producer-exit'):
        if sum(x.split('=', 1)[0] == flag for x in rest) > 1:
            raise Bad(f'{flag} 只能写一次，请删掉重复的参数。')
        p.add_argument(flag, required=flag == '--rows')
    p.add_argument('--track', default='')
    p.add_argument('--replace', action='store_true')
    p.add_argument('--packed', action='store_true')
    p.add_argument('--fit', action='store_true')
    for flag in ('--in', '--dur', '--at'):
        p.add_argument(flag, default=None)
    a = p.parse_args(rest)
    if a.media or any(v is not None for v in (getattr(a, 'in'), a.dur, a.at)):
        raise Bad(f'照单子放时，素材、从第几秒、用几秒、放在第几秒都写在单子每一行里，命令里只写 --track、--why 和套到每一段的 键=值。'
                  '写法：cut add 集名 --rows 单子.tsv [--track 轨] [--replace] [--packed] [--fit] [--expect-version 版号] [--expect-sha256 清单摘要] [键=值 …] [--why 为什么]。')
    name, rel, path = episode(work, a.episode)
    from . import atomic_rows
    atomic_rows.check_log(work, name)
    original = read_bytes(path)
    doc = load_doc(path, rel, raw=original)
    if a.rows.lower().strip().endswith('.json'):
        from . import mixed_rows
        if a.track or a.replace or a.packed or a.fit or sets:
            raise Bad('混合编辑的轨道和属性要写在对应行里，不接受整轨替换或自动排布。')
        return mixed_rows.commit(work, me, a, ctx, name, doc, original, rel)
    rrel, raw = atomic_rows.snapshot(work, a.rows)
    rates = [(k, v) for k, v in sets if k == 'speed']
    speed = apply_sets('video', dict(id='x', start=0, duration=1, media='x'), rates).get('speed', 1)
    atomic = guarded_rows(argv, ctx) or bool(rates)
    if atomic:
        atomic_rows.verify(a, ctx, rrel, raw, rel, original)
    _, rows = read_rows(work, a.rows, source=(rrel, raw))
    atomic = atomic or len(rows) > 100   # 逐段放一段存一版，长单子两分钟放不完，剩一半在轨上，接着放又容易放重：长单子一次放完
    refs = {} if atomic else None
    anchored = anchor_rows(work, doc, rrel, rows, a.track, a.packed)
    try:
        todo = check_rows(work, doc, name, rrel, rows, a.track, a.why, a.replace, a.packed, refs, speed=speed)
    except Bad as hit:
        if not (anchored or {}).get('filled'):
            raise
        raise Bad(f'{hit}\n（第 {"、".join(map(str, anchored["filled"][:12]))} 行的用几秒单子里没写，是软件照「对着」排到同一条轨下一行开始算的；视频不够长就在这几行写上用几秒。）') from None
    if atomic:
        atomic_rows.same_lanes(work, a, rrel, name, doc, todo)
    if a.fit:
        todo = fit_rows(work, doc, name, rrel, rows, todo, a, refs, set(anchored) - {'notes', 'filled'}, speed)
    if anchored:
        for r in todo:
            r['anchor'] = anchored.get(r['line'])
        todo[0]['anchor_notes'] = anchored.get('notes', [])
    gaps, todo = [r for r in todo if r.get('gap')], [r for r in todo if not r.get('gap')]
    if not todo:
        raise Bad(f'{rrel} 里只有「空」的行，没有要放的段。')
    for kind in dict.fromkeys(track_of(doc, r['track'])['kind'] for r in todo) if sets else ():   # 键=值 套到每一段：放之前先查一遍，写错了一段都不放
        try:
            apply_sets(kind, dict(id='c_0', start=0.0, duration=1.0, media='x'), [kv for kv in sets if kv[0] != 'keys'])
        except Bad as hit:
            raise Bad(f'命令后面的 键=值 套不到这张单子的段上，一段都没放：{hit}') from None
    sheet = dict(rel=rrel, sha=hashlib.sha256(raw).hexdigest(), track=a.track, packed=a.packed, fitted=a.fit, anchored=bool(anchored), sets=sets, why=a.why)
    if atomic:
        return atomic_rows.commit(work, me, a, ctx, sets, name, doc, original, rrel, raw, todo, gaps, refs, sheet)
    each_set = [f'{k}={v}' for k, v in sets]   # --rows 要收 volume=0 这类键值
    lanes_used = list(dict.fromkeys(r['track'] for r in todo))
    guard(work, name, me, lanes_used, a.force)
    gap, got, ids, t0 = min(live.pace_s(), 0.1, 40.0 / len(todo)), dict(sided=set()), [], time.monotonic()
    soft, sides, lanes = False, [], {}
    again = f'cut add {name} --rows {rrel}' + (f' --track {a.track}' if a.track else '') + (' --packed' if a.packed else '')   # 接着放的命令：带上原来的 --track，剩下的行才放回同一条轨
    for k, row in enumerate(todo):
        if ids and time.monotonic() - t0 > 95:   # 插件约定：一次调用两分钟内返回
            return unmasked.batch(work, doc, load_doc(path, rel), f'照单子放了 {len(ids)} 段（第 {todo[0]["line"]} 到第 {todo[k - 1]["line"]} 行），快到两分钟了先停下。现在是第 {got["rev"]} 版。'
                                  f'剩下的从第 {row["line"]} 行起：把单子里放好的这几行删掉，再 {again} 接着放，放在第几秒空着的会接在放好的后面。'), 0
        if ids:
            pause(gap)
        argv = [name, './' + row['media'], '--track', row['track'], '--in', row['inn_arg'], '--dur', row['dur_arg'], '--at', repr(row['at']), f'--why={row["why"]}', *each_set]
        try:
            cmd_add(work, me, argv + (['--force'] if a.force else []), gap=gap, got=got)
        except (Bad, OSError) as hit:
            why = hit if isinstance(hit, Bad) else f'读写文件出错（{plain_os(hit)}）。'
            if ids:
                then = (f'放好的是 {ids[0]} 到 {ids[-1]}，现在是第 {got["rev"]} 版。接着放：把单子里放好的那 {len(ids)} 行（第 {todo[0]["line"]} 到第 {todo[k - 1]["line"]} 行）删掉，'
                        f'改好第 {row["line"]} 行，再 {again}；放在第几秒空着的会接在放好的后面。')
            else:
                then = f'改好第 {row["line"]} 行再放一次：{again}。'
            return unmasked.batch(work, doc, load_doc(path, rel), f'照单子放了 {len(ids)} 段以后，第 {row["line"]} 行没放成：{why} 第 {row["line"]} 行和后面的 {len(todo) - k - 1} 行都没放。' + then), 1
        ids.append(got['cid'])
        soft = soft or got['soft']
        if got['side'] and got['side'] not in sides:
            sides.append(got['side'])
        span = lanes.setdefault(row['track'], [0, row['at'], row['at'] + row['dur']])
        span[0], span[1], span[2] = span[0] + 1, min(span[1], row['at']), max(span[2], row['at'] + row['dur'])
    now = load_doc(path, rel)
    return unmasked.batch(work, doc, now, rows_summary(work, name, now, todo, gaps, ids, lanes, sides, soft, '', got['rev'], sheet) + quiet_film.told(name, quiet_film.together(now, set(ids))))


def sound_end(doc):
    """(秒, '口播' 或 '配乐')：口播轨最后一段的结尾；没有口播轨看名字像配乐的轨，再没有就看别的声音轨。都没有回 (None, '')。"""
    def ends(match):
        return [c['start'] + c['duration'] for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'audio' and not t.get('muted') and match(t)
                for c in t['clips'] if isinstance(c, dict) and not c.get('hidden')]
    voice = ends(lambda t: VOICE.search(str(t.get('name') or '')))
    if voice:
        return max(voice), '口播'
    music = ends(lambda t: MUSIC.search(str(t.get('name') or ''))) or ends(lambda t: True)
    return (max(music), '配乐') if music else (None, '')


def heard_end(doc):
    """最后一处还可能出声的秒数：所有没静音、音量不为零的声音轨片段（口播、配乐、音效都算）的结尾。没有回 None。
    口播说完了配乐还在响，那几秒就不算无声（原来口播一完就说片尾没声音，还给收短命令）。"""
    def loud(x):
        v = x.get('volume', 1)
        return not (type(v) in (int, float) and v <= 0)
    ends = [c['start'] + c['duration'] for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'audio' and not t.get('muted') and loud(t)
            for c in t['clips'] if isinstance(c, dict) and not c.get('hidden') and not c.get('muted') and loud(c)]
    return max(ends) if ends else None


def main_video(doc):
    """主画面轨：标了 main 的画面轨，没有就是第一条画面轨。"""
    video = [t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'video']
    return next((t for t in video if t.get('main')), video[0] if video else None)


def fit_rows(work, doc, name, rel, rows, todo, a, refs, tied=(), speed=1):
    """--fit：单子里放到主画面轨、没写「对着」的行按同一个比例收放（放在第几秒和用几秒一起），从第一行排到声音结尾（口播、配乐里最晚完的那个）。
    叠加轨上的行、照「对着」排好的行不动（原来对着排好的起点被再乘一遍，叠加的小标也被拉到口播结尾）。
    总长对齐这一步交给软件算。收放后整张单子照常再查一遍。"""
    said = heard_end(doc)
    if said is None:
        raise Bad('--fit 按口播和配乐的结尾收放画面，这一集的声音轨上还没有片段。先放口播，或者去掉 --fit。')
    voice_end, what = sound_end(doc)
    what = what if said <= voice_end + EPS else '声音'
    main = main_video(doc)
    rs = [r for r in todo if main is not None and r['track'] == main['id'] and r['line'] not in tied]
    if not rs:
        raise Bad('--fit 只收放主画面轨上没写「对着」的行，这张单子没有这样的行。去掉 --fit 再放。')
    by_line, notes = {r['line']: r for r in rows}, []
    lo, hi = min(r['at'] for r in rs), max(r['at'] + r['dur'] for r in rs)
    if said - lo <= EPS:
        raise Bad(f'单子放到 {main["id"]} 的行从第 {sec(lo)} 秒排起，{what}在第 {sec(said)} 秒就完了，收放不了。放在第几秒要写时间线上的秒数，不是原录音里的秒数。')
    k = (said - lo) / (hi - lo)
    for r in rs:
        row = by_line[r['line']]
        row['at'], row['dur'] = repr(r6(lo + (r['at'] - lo) * k)), repr(r6(r['dur'] * k))
    notes.append(f'{main["id"]} 上 {len(rs)} 行的放在第几秒和用几秒都乘了 {k:.3f}，从第 {sec(lo)} 秒排到{what}结尾第 {sec(said)} 秒')
    try:
        out = check_rows(work, doc, name, rel, rows, a.track, a.why, a.replace, a.packed, refs, speed=speed)
    except Bad as hit:
        raise Bad(f'按 --fit 收放以后（{"；".join(notes)}）：{hit}') from None
    for r in out:
        r.pop('filled', None)
    if out:
        out[0]['fit'] = '按 --fit ' + '；'.join(notes) + '。'
    return out


def rows_summary(work, name, doc, todo, gaps, ids, lanes, sides, soft, cleared, revision, sheet=None):
    tracks = {t['id']: t for t in doc['tracks']}
    each = [f'{label(tracks[tid])}{"" if len(lanes) == 1 else f" {n} 段"}，从 {sec(s)} 秒排到 {sec(e)} 秒' for tid, (n, s, e) in lanes.items()]
    stills = [r for r in todo if r.get('filled')]
    if gaps:
        each[-1] += '，' + '、'.join(f'第 {sec(g["at"])} 到 {sec(g["at"] + g["dur"])} 秒空着（第 {g["line"]} 行）' for g in gaps[:8]) + (' 等' if len(gaps) > 8 else '')
    text = cleared + (f'照单子放了 {len(ids)} 段到 {each[0]}' if len(lanes) == 1 else f'照单子放了 {len(ids)} 段：' + '；'.join(each)) + f'，编号从 {ids[0]} 到 {ids[-1]}。现在是第 {revision} 版。'
    if stills:
        text += ('图片那几行用几秒空着，放到了同一条轨下一行开始的地方（最后一行到口播结束）：'
                 + '、'.join(f'第 {r["line"]} 行 {sec(r["filled"])} 秒' for r in stills[:12]) + (' 等' if len(stills) > 12 else '') + '。')
    text += next((r['fit'] for r in todo if r.get('fit')), '')
    tied = [r for r in todo if r.get('anchor')]
    if tied:
        text += ('照「对着」排的：' + '；'.join(f'第 {r["line"]} 行对着{r["anchor"]}，从第 {sec(round(r["at"], 3))} 秒排到 {sec(round(r["at"] + r["dur"], 3))} 秒'
                                          for r in tied[:12]) + (f' 等 {len(tied)} 行' if len(tied) > 12 else '') + '。')
    notes = next((r['anchor_notes'] for r in todo if r.get('anchor_notes')), [])
    # --replace 会清空表里涉及的整条轨。只在轨上恰好全是本次放入的段时建议重排。
    if sheet:
        all_ids = {c['id'] for tid in lanes for c in tracks[tid]['clips']}
        sheet = dict(sheet, revision=revision) if all_ids == set(ids) else None
    if notes:
        text += ('这几行写的放在第几秒和它对着的那句话差一秒以上，照写的秒数放了：' + '；'.join(notes[:8]) + (f' 等 {len(notes)} 行' if len(notes) > 8 else '')
                 + ('。要照口播排，把这几行的放在第几秒和用几秒清空，加 --replace 再放一次。' if sheet else '。'))
    if soft:
        text += f'声音头尾已默认各带 {int(FADE * 1000)} 毫秒淡入淡出（防剪开处咔哒；哪段不要就 cut set 片段 fade_in=0 fade_out=0）。'
    music = next((m for m in (voice_on_music(work, name, tracks[tid], [r['media'] for r in todo if r['track'] == tid]) for tid in lanes) if m), '')
    from . import slip_rows
    return text + ''.join(sides) + music + past_voice(doc, lanes, todo, name, sheet, set(ids), work) + slip_rows.note(work, doc, set(ids))


PAST_VOICE = 10   # 画面排到的结尾比口播结尾晚这么多秒以上，回话里点出来


PAST_MUSIC = 2.0   # 没有口播、照配乐排画面时，画面比配乐长出这么多秒就提
SHORT_TAIL = 0.5   # 画面比口播或配乐早完这么多秒以上，提一句结尾是黑的
LONG_TAIL = 2.0    # 画面比声音长出这么多秒以内只说一句、给收短最后一段的命令；再长才列单子哪几行、给按比例收的命令


def quoted(x):
    return f'"{x}"' if re.search(r'\s', str(x)) else str(x)


def fit_again(name, sheet, t, placed, doc=None):
    """照抄就能把主画面轨按比例收放到声音结尾的命令。轨上还有别的片段（不是这张单子放的）时 --replace 会一起清掉，不给；
    单子里有「对着」的行、不是主画面轨的，也不给（--fit 不动它们）。"""
    if (not sheet or sheet.get('fitted') or sheet.get('anchored') or len([c for c in t['clips'] if isinstance(c, dict)]) != placed
            or (doc is not None and (main_video(doc) or {}).get('id') != t.get('id'))):
        return ''
    args = [f'{k}={v}' for k, v in sheet['sets']]
    if sheet['why']:
        args.append('--why=' + sheet['why'])
    if any(re.search(r'["\r\n]', arg) for arg in args):
        return ''
    return (f'cut add {quoted(name)} --rows {quoted(sheet["rel"])}' + (f' --track {quoted(sheet["track"])}' if sheet.get('track') else '')
            + (' --packed' if sheet.get('packed') else '') + f' --replace --fit --expect-sha256 {sheet["sha"]} --expect-version {sheet["revision"]}'
            + ''.join(' ' + quoted(arg) for arg in args))


def placed_by(work, name, cid):
    """现场记录里放这一段的是谁（成员的称呼）；查不到回空串。"""
    from . import word_files
    who = ''
    for suffix in ('.live.1.jsonl', '.live.jsonl'):
        try:
            text = word_files.text(work, f'.creator/cut/{name}{suffix}') if work else ''
        except (Bad, OSError, ValueError):
            continue
        for line in text.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get('phase') == 'done' and row.get('clip') == cid:
                who = str(row.get('title') or row.get('seat') or '')
    return who


def trim_to(name, t, end, own=None, work=None):
    """把这条轨收到 end 秒：(命令, 别人放的那几段怎么说)。命令只点这张单子自己放的片段（own），跨过 end 的 cut trim、整段在 end 以后的 cut rm，
    名字和编号都写好；不是这张单子放的只说是谁放的哪一段，不给命令（照抄会删掉别人手放在片尾的那段）。"""
    clips = sorted((c for c in t['clips'] if isinstance(c, dict) and not c.get('hidden') and c['start'] + c['duration'] > end + EPS), key=lambda c: c['start'])
    mine = [c for c in clips if own is None or c['id'] in own]
    cross = [c for c in mine if c['start'] < end - EPS]
    after = [c['id'] for c in mine if c['start'] >= end - EPS]
    out = [f'cut trim {quoted(name)} {c["id"]} --dur {sec(round(end - c["start"], 3))}' for c in cross]
    if after:
        out.append(f'cut rm {quoted(name)} ' + ' '.join(after))
    others = []
    for c in clips:
        if c in mine:
            continue
        who = placed_by(work, name, c['id'])
        others.append(f'{c["id"]}（第 {sec(round(c["start"], 2))} 到 {sec(round(c["start"] + c["duration"], 2))} 秒，'
                      + (f'{who}放的' if who else '不是这张单子放的') + '）')
    tell = ('、'.join(others) + '排到了声音结束以后，不是这张单子放的，要不要收短问放它的人，这里不给命令。') if others else ''
    return '；'.join(out), tell


def past_voice(doc, lanes, todo=(), name='集名', sheet=None, own=None, work=None):
    """照单子往画面轨放完，画面排到的结尾比口播结尾晚 PAST_VOICE 秒以上：多半是放在第几秒写成了原录音里的秒数。回一句提醒，没有就回空串。
    没有口播轨时照配乐轨比（名字像配乐的，没有就是别的声音轨）：画面比配乐长出 PAST_MUSIC 秒，多半是单子写超了；画面比口播或配乐早完 SHORT_TAIL 秒以上
    照现在出片结尾是黑的。
    画面比所有声音都长出 SHORT_TAIL 秒以上（不到上面两档）也当场说最后几秒没声音。不到 LONG_TAIL 秒只给收短最后一段的命令；再长才列哪几行、
    另给 --fit 按比例收的命令。口播完了配乐还在响的不算无声。"""
    said, what = sound_end(doc)
    if said is None:
        return ''
    loud = heard_end(doc) or said
    voice = what == '口播'
    for tid, (placed, _, end) in lanes.items():
        t = next((x for x in doc['tracks'] if isinstance(x, dict) and x.get('id') == tid), None)
        if not t or t.get('kind') != 'video':
            continue
        if voice and end > loud + PAST_VOICE:
            return (f'注意：{label(t)} 排到了第 {sec(round(end, 1))} 秒，口播在第 {sec(round(said, 1))} 秒就完了。放在第几秒要写时间线上的秒数，不是原录音里的秒数；'
                    + ('不对就改好单子，加 --replace 重放这条轨。' if sheet else '请先核对轨上原有的片段。'))
        if not voice and end > said + PAST_MUSIC:
            return (f'注意：{label(t)} 排到了第 {sec(round(end, 1))} 秒，配乐在第 {sec(round(said, 1))} 秒就完了，多半是单子写超了（几段加起来比配乐长）。'
                    + ('改好单子，加 --replace 重放这条轨；别反过来往配乐后面接别的音乐凑长度。' if sheet else '请先核对轨上原有的片段。'))
        whole = max([c['start'] + c['duration'] for c in t['clips'] if isinstance(c, dict) and not c.get('hidden')] or [end])
        again = fit_again(name, sheet, t, placed, doc) if len(lanes) == 1 else ''
        if whole > loud + SHORT_TAIL:
            sound = what if loud <= said + EPS else '声音'
            over = sec(round(whole - loud, 3))
            head = f'注意：{label(t)} 排到第 {sec(round(whole, 3))} 秒，{sound}到第 {sec(round(loud, 3))} 秒就完了，照现在出片最后 {over} 秒只有画面没有声音。'
            cut_back, tell = trim_to(name, t, loud, own, work)
            if whole - loud < LONG_TAIL:
                return head + (f'收短最后一段就行：{cut_back}。' if cut_back else '') + tell + '片尾有意多留画面就不用改。'
            mine = [r for r in todo if r.get('track') == tid and not r.get('gap')]
            after = [r['line'] for r in mine if r['at'] >= loud - EPS]
            cross = [r['line'] for r in mine if r['at'] < loud - EPS and r['at'] + r['dur'] > loud + EPS]
            where = ''
            if after:
                where += f'单子第 {"、".join(map(str, after[:12]))}{" 等" if len(after) > 12 else ""} 行整行排在{sound}结束以后'
            if cross:
                where += ('，' if where else '单子') + f'第 {cross[0]} 行跨过{sound}结尾'
            fix = (f'前面各张都对好了、只多出最后几段，就照抄：{cut_back}。' if cut_back else '') + tell
            if again:
                fix += f'前面各张一起偏长（越往后离它配的话越远），就照抄这条按同一个比例收到{sound}结尾：{again}。'
            return head + (where + '。' if where else '') + fix + '片尾有意多留画面就不用改。'
        if whole < said - SHORT_TAIL:
            return (f'注意：{label(t)} 现在排到第 {sec(round(whole, 1))} 秒，{what}到第 {sec(round(said, 1))} 秒才完，照现在出片最后 {sec(round(said - whole, 1))} 秒画面是黑的。'
                    '后面还要接着放就不用管；放完了就补一段画面' + ('，或者把配乐剪到画面结束的地方（cut trim）' if what == '配乐' else '')
                    + (f'，或者照抄这条把这条轨按比例拉长到{what}结尾：{again}。' if again else '。'))
    return ''


FACE_SHARE = 0.15   # 字和一张脸重叠的面积占两者里小的那个这么多，就算压到了（小字压在大脸的眼睛上也算）
FACE_MODELS = {}   # 模型文件路径对载好的模型（载不进来是 None）


def load_cascade(cv2, xml):
    """载 OpenCV 的级联模型文件，载不进来回 None。软件装在带中文的目录里时 OpenCV 按路径打不开模型文件
    （载出来是空的，一用就抛 cv2.error），所以先按字节读出来从内存里载，老版本不认内存再按路径载。"""
    try:
        with open(xml, 'rb') as f:
            store = cv2.FileStorage(f.read().decode('utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        model = cv2.CascadeClassifier()
        if model.read(store.getFirstTopLevelNode()) and not model.empty():
            return model
    except (cv2.error, AttributeError, OSError, UnicodeDecodeError, SystemError):   # 坏模型文件抛的是 SystemError
        pass
    try:
        model = cv2.CascadeClassifier(xml)
    except (cv2.error, SystemError):
        return None
    return None if model.empty() else model


def face_model(cv2):
    """OpenCV 自带的正脸模型，一次命令只载一次；载不进来回 None，这时当作认不出脸。"""
    try:
        xml = os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml')
    except AttributeError:   # 有的 OpenCV 不带模型文件
        return None
    if xml not in FACE_MODELS:
        FACE_MODELS[xml] = load_cascade(cv2, xml)
    return FACE_MODELS[xml]


def face_boxes(path, at, image, timeout=30):
    """素材第 at 秒那一格里的正脸，回 (格宽, 格高, [(左, 上, 宽, 高)…])，看不了、取这一格超过 timeout 秒回 None。处理器解码、只解一格、缩到 480 宽。"""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    exe = shutil.which('ffmpeg')
    if not exe:
        return None
    try:
        done = subprocess.run([exe, '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', *([] if image else ['-ss', f'{max(0.0, at):.3f}']), '-i', str(path), '-frames:v', '1',
                               '-vf', 'scale=480:-2', '-f', 'image2pipe', '-vcodec', 'png', '-'],
                              capture_output=True, timeout=timeout, creationflags=HIDE, stdin=subprocess.DEVNULL)
        frame = cv2.imdecode(np.frombuffer(done.stdout, np.uint8), cv2.IMREAD_COLOR) if done.returncode == 0 and done.stdout else None
        if frame is None:
            return None
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        side = max(16, frame.shape[0] // 20)
        model = face_model(cv2)
        if model is None:
            return None
        found = model.detectMultiScale(gray, 1.1, 5, minSize=(side, side))
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, cv2.error):
        return None
    return frame.shape[1], frame.shape[0], [tuple(int(v) for v in f) for f in found]


def text_rect(doc, c):
    """一段字在画布上大致占的范围（左, 上, 右, 下，像素），照 wrap 的断行估。"""
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    W, H = wrap.num(cv.get('width'), 1920) or 1920, wrap.num(cv.get('height'), 1080) or 1080
    px = wrap.num(c.get('size'), 8.0) * 7.5 * min(W, H) / 1080
    rows = wrap.wrap_lines(c.get('text') or '', px, (wrap.num(c.get('line_width'), 0.82) or 0.82) * W)
    k = wrap.num(c.get('scale'), 1.0) or 1.0
    w = max([sum(wrap.glyph_width(ch) for ch in r) * px for r in rows] or [0]) * k + px * 0.4
    h = len(rows) * px * 1.3 * k + px * 0.4
    cx, cy = W / 2 + wrap.num(c.get('x')) * W / 2, H / 2 - wrap.num(c.get('y')) * H / 2
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def pic_rect(W, H, pic, mw, mh):
    """一段画面在画布上占的范围（左, 上, 右, 下，像素）：裁剪以后整个放进画布，再乘 scale，中心挪 x、y（1 等于半个画布）。mw、mh 是素材的宽高。"""
    crop = pic.get('crop') if isinstance(pic.get('crop'), dict) else {}
    l, t, r, b = (wrap.num(crop.get(k)) for k in ('l', 't', 'r', 'b'))
    pw, ph = max(1.0, mw * (1 - l - r)), max(1.0, mh * (1 - t - b))
    s = min(W / pw, H / ph) * (wrap.num(pic.get('scale'), 1.0) or 1.0)
    cx, cy = W / 2 + wrap.num(pic.get('x')) * W / 2, H / 2 - wrap.num(pic.get('y')) * H / 2
    return cx - pw * s / 2, cy - ph * s / 2, cx + pw * s / 2, cy + ph * s / 2


def faces_at(work, doc, mid, x0, y0, look=None):
    """第 mid 秒，画布 (x0, y0) 这一点上看得见的那段画面里的正脸：(那段画面, [(左, 上, 右, 下)]，画布像素)。没有画面、看不了回 None。软件自己渲的透明动画（处理过的素材/动画）不算画面。
    look 给了就用它认脸（seam_cover.Look，有总时限）。
    画面怎么摆照时间线格式：裁剪以后整个放进画布，再乘 scale，中心挪 x、y（1 等于半个画布）。"""
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    W, H = wrap.num(cv.get('width'), 1920) or 1920, wrap.num(cv.get('height'), 1080) or 1080
    under = [(t, x) for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'video' and not t.get('hidden')
             for x in t.get('clips') or [] if isinstance(x, dict) and x.get('media') and not x.get('hidden') and not x.get('solid')
             and float(x['start']) <= mid < float(x['start']) + float(x['duration'])
             and not ('处理过的素材/动画/' in str(x['media']) and str(x['media']).lower().endswith('.mov'))]
    if not under:
        return None
    pic = under[-1][1]   # 后面的轨盖在前面的上面；这一点落在哪段画面的范围里就看哪段（上面一层是画中画小窗时看下面那段）
    for _, x in reversed(under):
        info = known(doc, x['media']) or {}
        mw, mh = wrap.num(info.get('width')), wrap.num(info.get('height'))
        if not mw or not mh:
            pic = x
            break
        box = pic_rect(W, H, x, mw, mh)
        if box[0] <= x0 <= box[2] and box[1] <= y0 <= box[3]:
            pic = x
            break
    try:
        _, path = media_path(work, pic['media'])
    except Bad:
        return None
    image = media_kind(pic['media']) == 'image'
    seen = (look or face_boxes)(path, float(pic.get('in', 0) or 0) + (mid - float(pic['start'])) * float(pic.get('speed', 1) or 1), image)
    if not seen:
        return None
    fw, fh, faces = seen
    crop = pic.get('crop') if isinstance(pic.get('crop'), dict) else {}
    l, tp = wrap.num(crop.get('l')), wrap.num(crop.get('t'))
    left, top0, right, _ = pic_rect(W, H, pic, fw, fh)
    s = (right - left) / max(1.0, fw * (1 - l - wrap.num(crop.get('r'))))
    return pic, [(left + (fx - fw * l) * s, top0 + (fy - fh * tp) * s, left + (fx + w - fw * l) * s, top0 + (fy + h - fh * tp) * s) for fx, fy, w, h in faces]


def faces_between(work, doc, start, end):
    """成片这几秒里脸待过的地方：[[左, 上, 右, 下]]，都是占画面的几成。取开头、中间、末尾三刻；一刻都看不了回 None。"""
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    W, H = wrap.num(cv.get('width'), 1920) or 1920, wrap.num(cv.get('height'), 1080) or 1080
    got = [faces_at(work, doc, start + (end - start) * k, W / 2, H * 0.55) for k in (0.1, 0.5, 0.9)]
    return None if not any(got) else [[round(f[0] / W, 4), round(f[1] / H, 4), round(f[2] / W, 4), round(f[3] / H, 4)] for x in got if x for f in x[1]]


def face_covered(work, doc, c, times=None, look=None):
    """盖在画面上的这一段（图片、纯色块、表情）底下有没有正脸被它盖住一半以上：看开头、中间、末尾三刻，times 给了就看那几秒，look 见 faces_at。有回 True，没有回 False，一刻都看不了回 None。"""
    at = next((i for i, t in enumerate(doc['tracks']) if any(x is c or x.get('id') == c.get('id') for x in t.get('clips') or [])), len(doc['tracks']))
    below, seen = dict(doc, tracks=[t for t in doc['tracks'][:at] if t.get('kind') == 'video']), None
    for t in times or [float(c['start']) + float(c['duration']) * k for k in (0.1, 0.5, 0.9)]:
        if 'text' in c:
            x1, y1, x2, y2 = reply_measure.text_box(doc, c, t)[0]
            on = lambda X, Y: x1 <= X <= x2 and y1 <= Y <= y2   # noqa: E731, B023
            mid = ((x1 + x2) / 2, (y1 + y2) / 2)
        else:
            L, m = reply_measure.layout(doc, c, t), reply_measure.mask_of(c)
            if not L:
                continue
            on = lambda X, Y: reply_measure.shows(c, L, m, X, Y)   # noqa: E731, B023
            mid = reply_measure.to_canvas(L, m['x'] if m else .5, m['y'] if m else .5)
        got = faces_at(work, below, t, *mid, look)
        if got is None:
            continue
        seen = False
        for l, tp, r, b in got[1]:
            if sum(on(l + (r - l) * (i + .5) / 5, tp + (b - tp) * (j + .5) / 5) for i in range(5) for j in range(5)) >= 12.5:
                return True
    return seen


def faces_under(work, doc, c, name):
    """cut text 放好以后看一眼：字中间那一刻，下面最上面那段画面里有没有正脸被这段字压住。压到了回一句话和能照抄的 y，没压到或看不了回空串。"""
    if not isinstance(c, dict) or not str(c.get('text') or '').strip():
        return ''
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    H = wrap.num(cv.get('height'), 1080) or 1080
    L, T, Rt, B = text_rect(doc, c)
    seen = faces_at(work, doc, float(c['start']) + float(c['duration']) / 2, (L + Rt) / 2, (T + B) / 2)
    if not seen or not seen[1]:
        return ''
    pic, on = seen
    hit = [f for f in on if max(0, min(Rt, f[2]) - max(L, f[0])) * max(0, min(B, f[3]) - max(T, f[1])) >= FACE_SHARE * min((f[2] - f[0]) * (f[3] - f[1]), (Rt - L) * (B - T))]
    if not hit:
        return ''
    top, bottom = min(f[1] for f in hit), max(f[3] for f in hit)
    half = (B - T) / 2
    spots = [y for y in (top - half - H * 0.02, bottom + half + H * 0.02) if H * 0.05 + half <= y <= H * 0.95 - half]
    move = (f'挪开：cut set {name} {c["id"]} y={round(1 - 2 * min(spots, key=lambda y: abs(y - (T + B) / 2)) / H, 2):g}（挪到脸的'
            + ('上面' if min(spots, key=lambda y: abs(y - (T + B) / 2)) < top else '下面') + '），') if spots else '脸的上下都放不下这段字：'
    return (f'\n注意：这段字压在画面里的人脸上（{pic["id"]} 用的 {pic["media"]}，字中间那一刻，脸在画面高度 {round(top / H * 100)}% 到 {round(bottom / H * 100)}%）。'
            + move + '或者把字改小（size=）、放到别的画面上。只认正脸，侧脸、画的脸看不出来，放字的地方抽一格看一眼。')


def cmd_text(work, me, argv, *, batch=None):
    rest, sets = split_sets(loosen(argv))
    p = parser('text')
    p.add_argument('words')
    p.add_argument('--dur', default='2')
    p.add_argument('--track', default='')
    p.add_argument('--at', default='end')
    a = p.parse_args(rest)
    name, _, _ = episode(work, a.episode)
    if not a.words.strip():
        raise Bad('字不能是空的。')
    dur = number(a.dur, '--dur')
    if dur <= EPS:
        raise Bad('--dur 要大于 0。')

    made = []

    def plan(doc):
        t = track_of(doc, a.track) if a.track else first(doc, 'text')
        if t is None:
            raise Bad(f'这一集没有文字轨。先用 cut track {name} add text 加一条。')
        if t['kind'] != 'text':
            raise Bad(f'{label(t)} 不是文字轨，字要放在文字轨上（cut show 看编号，比如 t1）。')
        start = where(t, a.at)
        cid = new_id(doc)
        clip = apply_sets('text', dict(id=cid, start=start, duration=r6(dur), text=a.words), subs_look(sets, doc) if '字幕' in str(t.get('name') or '') else sets)
        free(t, start, clip['duration'])
        made.append(cid)
        short = a.words.replace('\n', ' ')[:20]
        return dict(what=fill('cut.text', {'轨道': lane(t), '字': f'「{short}」'}), track=t['id'], at=start, dur=clip['duration'], tracks=[t['id']], new=cid,
                    apply=lambda d: place(track_of(d, t['id']), clip), say=lambda d: '放好了：' + placed(d, cid) + rev(d))
    out = step(work, me, name, 'text', plan, a.why, a.force, batch=batch, near=dict(track=a.track or 't1', at=a.at))
    if batch is None and made:   # 放好以后看一眼压没压到人脸
        try:
            _, rel, path = episode(work, a.episode)
            doc = load_doc(path, rel)
            found = clip_of(doc, made[-1])
            note = faces_under(work, doc, found[1], name) if found and found[1] else ''
            if found and found[1]:   # 字卡（不是字幕）：把那几秒讲的原话列出来
                from .said import card_note
                note += card_note(work, doc, name, found[0], found[1])
        except (Bad, OSError, ValueError, KeyError, TypeError):
            note = ''
        if note:
            return (out[0] + note, *out[1:]) if isinstance(out, tuple) else out + note
    return out


def cues(text):
    """.srt 或 .vtt 里的句子：[(开始秒, 结束秒, 字)]。"""
    stamp_re = r'(?:(\d{1,4}):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})'
    br = re.compile(r'</?br\s*/?>', re.I)
    tags = re.compile(r'</?(?:b|i|u|s|strong|em|span|ruby|rt|font|c|v|lang)(?:\.[\w-]+)*(?:\s+[^<>]*)?>'
                      r'|<(?:\d+:)?\d{2}:\d{2}\.\d{3}>', re.I)
    out = []
    for block in re.split(r'\n\s*\n', text.replace('\r\n', '\n').replace('\r', '\n')):
        lines = [x for x in block.strip().split('\n') if x.strip()]
        for i, line in enumerate(lines):
            m = re.match(rf'\s*{stamp_re}\s*-->\s*{stamp_re}', line)
            if m:
                g = m.groups()
                at = lambda h, mi, s, ms: int(h or 0) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, '0')) / 1000   # noqa: E731
                rows = br.sub('\n', '\n'.join(lines[i + 1:])).split('\n')
                words = '\n'.join(x for x in (tags.sub('', x).strip() for x in rows) if x)
                if words:
                    out.append((at(*g[:4]), at(*g[4:]), words))
                break
    return out


# 字幕默认样式：白字、黑色粗描边，再垫一条半透明的深色底条，浅色的宣纸、白底和深色画面上都看得清（只靠细黑边，浅色画面上看不见）
SUB_LOOK = (('color', '#ffffff'), ('stroke_color', '#000000'), ('stroke_width', '0.35'), ('bg_color', '#000000'), ('bg_alpha', '0.5'))


SUB_DEFAULT_NOTE = '没写样式的项用了默认：白字、黑色粗描边、半透明深色底条（浅色、深色画面上都看得清）；要改样式写 键=值，比如 bg_alpha=0 去掉底条。'


def subs_look_note(sets):
    """回给成员的话照实际做的写：成员写了 bg_alpha=0，就不能再说「用了半透明底条」。一项都没写时是原来那句。"""
    given = dict(sets)
    if not given.keys() & {'color', 'stroke_color', 'stroke_width', 'bg_color', 'bg_alpha'}:
        return SUB_DEFAULT_NOTE
    used = []
    if 'color' not in given:
        used.append('白字')
    if not given.keys() & {'stroke_color', 'stroke_width'}:
        used.append('黑色粗描边')
    try:
        bar = float(given['bg_alpha']) if 'bg_alpha' in given else None
    except (TypeError, ValueError):
        bar = None
    if 'bg_alpha' not in given:
        used.append('半透明深色底条')
    said = f'没写样式的项用了默认：{"、".join(used)}。' if used else '样式项都是你写的，没有用默认。'
    if bar == 0:
        said += '没有底条（bg_alpha=0）。'
    elif bar is not None:
        said += f'底条不透明度 {given["bg_alpha"]}' + ('，颜色用了默认的黑色。' if 'bg_color' not in given else '。')
    return said


SUB_Y_PORTRAIT = '-0.42'   # 竖屏画布上字幕默认的高度：下沿离底边 500 像素以上，抖音这类平台底部的账号名、文案盖不到，又不往上挤
SUB_WIDE_TALL = '0.67'    # 9:16 这种高画布上字幕一行最多占画面宽几成：默认字号一行 12 个字，底框右边到 1080 里的 915，停在平台点赞、评论那一列（官方示意图上从 920 起）左边。别的画幅照旧 0.82


def portrait(doc):
    cv = doc.get('canvas') if isinstance(doc, dict) and isinstance(doc.get('canvas'), dict) else {}
    try:
        return float(cv.get('height') or 0) > float(cv.get('width') or 0) > 0
    except (TypeError, ValueError):
        return False


def very_tall(doc):
    """9:16 这种发手机的画布：高是宽的 1.5 倍以上。3:4、4:5 不算。"""
    return portrait(doc) and float(doc['canvas']['height']) >= float(doc['canvas']['width']) * 1.5


def subs_look(sets, doc=None):
    """成员没写的样式项补上默认；成员写了的（写 bg_alpha=0 去掉底条也算）照成员的。竖屏画布上没写 y 的字幕放在 SUB_Y_PORTRAIT，
    9:16 的没写换行宽度、也没左右挪过的，一行收到 SUB_WIDE_TALL。宽度写在新放的那几条里：以前放的没写，照旧是 0.82，重出不变样。"""
    given = {k for k, _ in sets}
    low = [('y', SUB_Y_PORTRAIT)] if portrait(doc) and 'y' not in given else []
    low += [('line_width', SUB_WIDE_TALL)] if very_tall(doc) and not given & {'line_width', 'x'} else []
    return [kv for kv in SUB_LOOK if kv[0] not in given] + low + list(sets)


SUB_LONGEST = 6.0   # 一条字幕最多几秒；最多几行是 wrap.MOST（两行）
SUB_STOPS = set('。！？…；：，、,.?!;:')   # 能在它后面拆开的标点（英文的只在词尾）
SUB_CLOSE = set('”’」』）)】》〉"')   # 收尾的引号、括号：拆在它后面，不把它拆到下一条开头
SUB_OPEN = set('“‘「『（(【《〈')   # 开头的引号、括号：不拆在它后面，不把它留在上一条的结尾
SUB_MARKS = SUB_STOPS | SUB_CLOSE | set('—～~·')   # 不放在一条字幕开头的标点：连写的（……、？！、——、。”）不拆开
SUB_TOKEN = re.compile(r"[A-Za-z0-9'’\-.,!?;:]+\s*|\s+|.")   # 和 wrap.wrap_lines 断行一样：中文一个字一段，英文一个词一段


SUB_CJK = re.compile(r'[㐀-鿿]')


def bilingual(text):
    """中文一行、外文一行的双语字幕（「中文」换行「English」）：上下两行是同一句话，一起出才是一套。"""
    rows = [r.strip() for r in str(text).split('\n') if r.strip()]
    return len(rows) >= 2 and any(SUB_CJK.search(r) for r in rows) and any(not SUB_CJK.search(r) and re.search(r'[A-Za-z]{2}', r) for r in rows)


def sub_pieces(text, dur, lines_of):
    """一句字幕会折成三行以上（lines_of 照这条字幕的样式算几行），或者长过 6 秒，就拆成几条：先在句号、逗号这类标点处拆，
    每条不超过两行、不超过 6 秒，尽量拆得一样长；一截里实在没有标点就按词拆。不删字、不改字，只去掉拆开处的空格和换行。
    拆开处的下一条不以标点、收尾的引号开头（连写的标点不拆开），上一条不以开头的引号结尾；放得下的最长一截正好停在一串标点前，
    就把这串标点并进这一条（时长可以略超）。回 ([字, …], 按词拆过没有)；不用拆、拆不开的回 ([text], False)。"""
    most = wrap.MOST
    if lines_of(text) <= most and dur <= SUB_LONGEST + EPS:
        return [text], False
    if bilingual(text):   # 双语那一条不拆：原来在换行处拆开，中文、英文各自成条轮流出，看着像两套字幕
        return [text], False
    toks = SUB_TOKEN.findall(text)
    weight = lambda s: len(re.sub(r'\s', '', s))   # noqa: E731
    total, n = weight(text), len(toks)
    if total == 0 or n < 2:
        return [text], False
    join = lambda i, j: ''.join(toks[i:j]).strip()   # noqa: E731
    ends = lambda tok: '\n' in tok or tok.rstrip()[-1:] in SUB_STOPS   # noqa: E731
    words = [x.strip() for x in toks]
    lead, last = [''] * (n + 1), [''] * (n + 1)   # 第 k 段起第一个字、第 k 段以前最后一个字（跳过空格和换行）
    for k in range(n - 1, -1, -1):
        lead[k] = words[k][:1] or lead[k + 1]
    for k in range(1, n + 1):
        last[k] = words[k - 1][-1:] or last[k - 1]
    ok = [0 < k < n and lead[k] not in SUB_MARKS and last[k] not in SUB_OPEN for k in range(n + 1)]   # ok[k]：能拆在第 k 段前面
    stop = [False] * (n + 1)   # stop[k]：能拆在第 k 段前面，而且前面是句号、逗号这类标点（隔着收尾的引号、括号也算）
    for k in range(1, n):
        x = k - 1
        while x > 0 and words[x] in SUB_CLOSE:
            x -= 1
        stop[k] = ok[k] and ends(toks[x])

    def fits(i, j):
        bit = join(i, j)
        return lines_of(bit) <= most and dur * weight(bit) / total <= SUB_LONGEST + EPS
    out, worded, i = [], False, 0
    while i < n:
        rest = join(i, n)
        if not rest:
            break
        if fits(i, n):
            out.append(rest)
            break
        j, lo, hi = i + 1, i + 2, n - 1   # 从 i 起最长放得下的一截 [i, j)
        while lo <= hi:
            mid = (lo + hi) // 2
            if fits(i, mid):
                j, lo = mid, mid + 1
            else:
                hi = mid - 1
        need = max(2, math.ceil(lines_of(rest) / most), math.ceil(dur * weight(rest) / total / SUB_LONGEST))
        aim = weight(rest) / need   # 剩下的平分成 need 条，每条大约这么多字
        marks = [k for k in range(i + 1, j + 1) if stop[k]]
        if not marks:   # 放得下的最长一截正好停在一串标点前：这串标点并进这一条，在它后面拆
            k = j
            while k < n and words[k][:1] in SUB_MARKS:
                k += 1
            if k > j and (k == n or ok[k]) and lines_of(join(i, k)) <= most:
                marks, worded = [k], worded or not (k == n or stop[k])
        if not marks:
            if lines_of(rest) <= most and sum(1 for x in toks[i:] if x.strip()) < 4:
                out.append(rest)   # 只是长过 6 秒、又只有两三个字：按词拆开没意思，留着
                break
            marks, worded = [k for k in range(i + 1, j + 1) if ok[k]], True
            if not marks:   # 这一截里处处挨着标点：拆在后面第一个拆得开的地方（略超也不把标点拆到下一条开头）
                marks = [next((k for k in range(j + 1, n) if ok[k]), n)]
        cut = min(marks, key=lambda k: (abs(weight(join(i, k)) - aim), -k))
        out.append(join(i, cut))
        i = cut
    out = [x for x in out if x]
    return (out, worded) if len(out) > 1 else ([text], False)


def fold_subtitle(text, limit, fits=None):
    """不重排原有换行，不在英文词、数字或成对书名号内硬切。fits：两边各自还要放得进一行（按真的宽度，不按字数）。"""
    if len(text) > 2 * limit + 1 or len(text.splitlines()) != 1:
        return None
    tokens = SUB_TOKEN.findall(text)
    positions = [0]
    for token in tokens:
        positions.append(positions[-1] + len(token))
    choices = []
    for _, j, _ in word_break.groups(tokens):
        k = positions[j]
        left, right = text[:k].rstrip(), text[k:].lstrip()
        if not left or not right or max(len(left), len(right)) > limit or fits and not (fits(left) and fits(right)):
            continue
        if left[-1] in SUB_OPEN or right[0] in SUB_MARKS or left.count('《') > left.count('》'):
            continue
        if left[-1] + right[0] in NOSPLIT:
            continue
        cost = (0 if fits and left[-1] in SUB_STOPS else break_cost(text, k)) + abs(len(left) - len(right)) / 12   # 有逗号就断在逗号后面
        choices.append((cost, k, left + '\n' + right))
    return min(choices)[2] if choices else None


def check_subtitle_request(heard, lines, cut_up, begin, frel, *, chars=None, argv=()):
    """只检查用户明确写给字幕的要求。按实际将要放入的分句和手动换行计数。"""
    messages = [said for said, _ in heard() if isinstance(said, str)] if callable(heard) else []
    clauses = [part for said in messages for part in re.split(r'[。；\n]', said) if '字幕' in part]
    limit = next((int(m[1]) for part in reversed(clauses)
                  if (m := re.search(r'每行\s*(?:不超过|最多|至多|不多于|≤)\s*([1-9]\d{0,2})\s*(?:个)?字', part))), None)
    request = next((part for part in reversed(clauses) if '书名号' in part), '')
    titles = (re.search(r'(?:作品|片名|书名|保留|加上|使用|带上|加)\s*书名号', request)
              and not re.search(r'(?:去掉|不用|不要|不加|不带|取消|删除|无需|不保留).{0,8}书名号', request))
    if chars is not None:
        if not re.fullmatch(r'[1-9]|[1-5][0-9]|60', chars):
            raise Bad('--chars 写 1 到 60 的整数，比如 cut subs 集名 字幕.srt --chars 14。')
        limit = min(limit or 60, int(chars))
    if not limit and not titles:
        return 0
    problems, words, folded, over = [], [], 0, 0
    missing = []
    can_fold = bool(limit and limit <= 60) and not any(
        re.search(r'只[能用要留显示]*一行|每条一行|单行字幕|字幕.{0,8}单行|不(?:能|要|许|可)?换行', part) for part in clauses)
    for n, cue in enumerate(lines, 1):
        if n < begin:
            continue
        for i, (s, e, text) in enumerate(cut_up.get(n, [cue])):
            words.append(text)
            size = max((len(line.strip()) for line in text.splitlines()), default=0)
            if not limit or size <= limit:
                continue
            result = fold_subtitle(text, limit) if can_fold else None
            if result and chars is not None:
                if n in cut_up:
                    cut_up[n][i] = (s, e, result)
                else:
                    lines[n-1] = (s, e, result)
                folded += 1
                continue
            if not result:
                can_fold = False
            over += 1
            if over <= 5:
                sample = ' '.join(text[:36].splitlines())
                problems.append(f'第 {n} 条有一行 {size} 字，要求最多 {limit} 字（「{sample}」）')
    if over > 5:
        problems.append(f'共 {over} 条超限，还有 {over - 5} 条未列出')
    if titles:
        names = []
        for said in messages:
            names.extend(re.findall(r'《([^《》\n]{2,80})》', said))
            for group in re.findall(r'(?:代表作|作品名|片名)[（(]([^）)\n]{1,300})[）)]', said):
                names.extend(re.split(r'[/、，]', group.removesuffix('等')))
        body = '\n'.join(words)
        unmarked = re.sub(r'《[^《》\n]+》', '', body)
        for name in names:
            title = name.strip(' 《》')
            if len(title) < 2 or title not in unmarked:
                continue
            if title.isascii() and not re.search(r'(?<![a-zA-Z0-9])' + re.escape(title) + r'(?![a-zA-Z0-9])', unmarked):
                continue
            missing.append(title)
            if len(missing) == 5:
                break
        if missing:
            problems.append('作品名没加书名号（' + '、'.join(dict.fromkeys(missing)) + '）')
    if problems:
        reason = '字幕轨没动，' + '，'.join(problems) + '。'
        if can_fold and chars is None and argv and not missing and all('\n' not in x and '\r' not in x for x in argv):
            from .main import command_target
            command = ' '.join(command_target(arg) for arg in argv)
            raise Bad(f'cut subs {command} --chars {limit}\n'
                      '用上面这条命令给超长字幕换行，保留原文和时间。' + reason)
        fix = ''
        if limit and limit <= 60 and not missing:
            from .main import command_target
            target = command_target(argv[0]) if argv and not argv[0].startswith('-') else '集名'
            fix = f'。如果只有逐词时间，可先用 cut words {target} --lines 1 --chars {limit} 生成转写字幕，再核对原稿'
        raise Bad(reason + f'请改好 {frel} 再放字幕，保留完整的词{fix}。')
    return folded


def split_subtitles(doc, lines, sets, begin=1):
    try:   # 照这条字幕放上去的样式算会折成几行；样式写错了就不拆，放第一句时照旧说哪里不对
        look = apply_sets('text', dict(id='c_0', start=0.0, duration=1.0, text='字'), subs_look(sets, doc))
    except Bad:
        look = None
    cut_up, worded, still = {}, 0, 0
    for n, (s, e, w) in enumerate(lines, 1):
        if n < begin or look is None:
            continue
        lines_of = lambda words: wrap.line_count(doc, dict(look, text=words))   # noqa: E731
        bits, by_word = sub_pieces(w, e - s, lines_of)
        if len(bits) > 1:   # 时间按字数比例分，首尾相接
            marks = [0]
            for bit in bits:
                marks.append(marks[-1] + len(re.sub(r'\s', '', bit)))
            at = [r6(s + (e - s) * m / marks[-1]) for m in marks[:-1]] + [e]
            cut_up[n] = [(at[k], at[k + 1], bit) for k, bit in enumerate(bits)]
            worded += by_word
            still += sum(1 for bit in bits if lines_of(bit) > wrap.MOST)
    return cut_up, worded, still


def laid_subtitle(d, words, sets, **where):
    """一条新放的字幕。9:16 的一行收窄以后，多出一两个字的会掉成第二行孤零零的「标，」：照默认宽度折成两行的，在词和标点处断匀，字不动。
    成员写了宽度、左右挪过的都照原样。自己定了每行几个字的（--chars 14、字幕文件里换过行）也照他的：收窄以后他的一行又掉下
    一两个字的，这一条不收窄。"""
    clip = apply_sets('text', dict(where, text=words), subs_look(sets, d))
    if not very_tall(d) or {k for k, _ in sets} & {'line_width', 'x'}:
        return clip
    own, rows = len(words.splitlines()), wrap.line_count(d, clip)
    if own == 1 and rows == 2:
        clip['text'] = fold_subtitle(words, len(words), lambda bit: wrap.line_count(d, dict(clip, text=bit)) == 1) or words
    elif 1 < own < rows:
        wide = {k: v for k, v in clip.items() if k != 'line_width'}
        return wide if wrap.line_count(d, wide) < rows else clip
    return clip


def subtitle_clips(d, lines, cut_up, sets, begin=1):
    fresh, allocate = [], reserve_ids(d)
    for n, (s, e, w) in enumerate(lines, 1):
        if n < begin:
            continue
        for ps, pe, pw in cut_up.get(n, [(s, e, w)]):
            cid = allocate('c_')
            fresh.append(laid_subtitle(d, pw, sets, id=cid, start=ps, duration=r6(pe - ps)))
    fresh.sort(key=lambda c: c['start'])
    return fresh


def subtitle_range(text, frel, offset, begin, last):
    # 句号按原文件计。只检查选中范围，提前出现时未选的片头可以落在零秒前。
    offset = number(offset, '--offset')
    begin = number(begin, '--first')
    lines = [(r6(s + offset), r6(e + offset), w) for s, e, w in cues(text)]
    if lines and not (begin == int(begin) and 1 <= begin <= len(lines)):
        raise Bad(f'--first 写从第几句放起，1 到 {len(lines)} 之间的整数。')
    if not lines:
        raise Bad(f'{frel} 里没读到字幕句子。要 .srt（或 .vtt）格式：序号、「00:00:01,000 --> 00:00:02,500」、字，句与句之间空一行。')
    total = len(lines)
    begin = int(begin)
    if last is not None:
        last = number(last, '--last')
        if last != int(last) or not begin <= last <= total:
            raise Bad(f'结束句序号要在 {begin} 和 {total} 之间。')
        lines = lines[:int(last)]
    wrong = [f'第 {n} 句（{sec(s)} 到 {sec(e)} 秒）' for n, (s, e, _) in enumerate(lines, 1) if n >= begin and (s < 0 or e - s <= EPS or e > LONGEST)]
    if wrong:
        raise Bad('这几句的时间不对（开始在 0 秒前，或者结束不晚于开始），一句都没放：' + '、'.join(wrong[:6]) + '。')
    order = sorted(range(begin - 1, len(lines)), key=lambda i: lines[i][0])
    clash = [f'第 {i + 1} 句和第 {j + 1} 句' for i, j in zip(order, order[1:]) if lines[j][0] < lines[i][1] - EPS]
    if clash:
        raise Bad('字幕文件里有句子互相重叠，一句都没放：' + '、'.join(clash[:6]) + '。先把字幕文件的时间改好。')
    return lines, begin, offset, total


def prepare_subs(doc, t, lines, begin, replacing, sets):
    if t['kind'] != 'text':
        raise Bad('请选择文字轨。')
    open_track(t)
    stuck = []
    for n, (s, e, _) in enumerate(lines, 1):
        if n < begin or replacing:   # --replace：原来的片段会先清掉，不算重叠
            continue
        try:
            free(t, s, e - s, hint='subs')
        except Bad as hit:
            stuck.append(f'第 {n} 句（{sec(s)} 到 {sec(e)} 秒）')
            first_hit = first_hit if len(stuck) > 1 else hit
    if stuck:
        raise Bad(f'这几句和 {label(t)} 上已有的片段重叠，一句都没放：' + '、'.join(stuck[:6]) + (f' 等 {len(stuck)} 句' if len(stuck) > 6 else '') + f'。第一处：{first_hit}')
    return split_subtitles(doc, lines, sets, begin)


def subtitle_preview(edit):
    doc, text, track, replacing = edit['doc'], edit['text'], edit['track'], edit['replace']
    if (not isinstance(text, str) or len(text) > BIGGEST or not isinstance(track, str)
            or type(replacing) is not bool or (not track and replacing)):
        raise Bad('请选择字幕文件和目标文字轨。')
    t = track_of(doc, track) if track else track_edit(doc, 'add', 'text', '字幕')
    lines, begin, _, total = subtitle_range(text, '字幕文件', edit['offset'], edit['first'], edit['last'])
    pieces, _, _ = prepare_subs(doc, t, lines, begin, replacing, [])
    clips = subtitle_clips(doc, lines, pieces, [], begin)
    return dict(clips=clips, track=t['id'], total=total, count=len(lines) + 1 - begin, old=len(t['clips']))


def cmd_subs(work, me, argv, heard=None):
    rest, sets = split_sets(loosen(argv))
    p = parser('subs')
    p.add_argument('file')
    p.add_argument('--chars')
    p.add_argument('--track', default='')
    p.add_argument('--offset', default='0')
    p.add_argument('--first', default='1')
    p.add_argument('--last')
    p.add_argument('--new-track', action='store_true')
    p.add_argument('--replace', action='store_true')
    a = p.parse_args(rest)
    name, rel, path = episode(work, a.episode)
    frel, text = small_text(work, a.file, {'.srt', '.vtt'}, '字幕文件')
    if a.new_track and (a.track or a.replace):
        raise Bad('新建字幕轨用 --new-track，不要同时指定已有轨道或替换原字幕。')
    lines, begin, offset, _ = subtitle_range(text, frel, a.offset, a.first, a.last)
    doc = load_doc(path, rel)
    t = track_edit(doc, 'add', 'text', '字幕') if a.new_track else (track_of(doc, a.track) if a.track else first(doc, 'text'))
    if t is None or t['kind'] != 'text':
        raise Bad(f'字幕要放在文字轨上。{"这一集没有文字轨，先 cut track " + name + " add text 加一条" if t is None else label(t) + " 不是文字轨"}。')
    if a.replace and begin != 1 and a.last is None:
        raise Bad(f'--replace 是把 {label(t)} 整条换成这份字幕，不和 --first 一起用。要从第 {begin} 句接着放就去掉 --replace。')
    cut_up, worded, still = prepare_subs(doc, t, lines, begin, a.replace, sets)
    folded = check_subtitle_request(heard, lines, cut_up, begin, frel, chars=a.chars, argv=argv)
    sizes = sorted(len(v) for v in cut_up.values())
    split_note = ((f'有 {len(cut_up)} 句太长（会折成三行以上或超过 6 秒），已经在标点处各拆成 {sizes[0]}' + (f' 到 {sizes[-1]}' if sizes[-1] != sizes[0] else '') + ' 条，字没动。'
                   + (f'其中 {worded} 句里没有合适的标点，是按词拆的。' if worded else '')
                   + (f'还有 {still} 条一个词就折成三行以上，拆不开，用 cut set 片段 size=更小的数 把字改小。' if still else '')) if cut_up else '')
    if folded:
        split_note += f'已给 {folded} 条超长字幕换行，没有改原文件。'
    look_note = subs_look_note(sets)
    todo = sum(len(cut_up.get(n, ((s, e, w),))) for n, (s, e, w) in enumerate(lines, 1) if n >= begin)
    # 短字幕仍逐句显示进度。长字幕把校验过的整批作为一次操作，避免写出半条轨。
    if a.new_track or a.replace or todo >= 32:
        return replace_subs(work, me, name, a, t, lines, cut_up, sets, split_note, look_note, begin)
    gap = min(live.pace_s(), 40.0 / todo)   # 每句隔两次：等的时间总共不超过 80 秒
    ids, done, t0 = [], None, time.monotonic()
    more = (f' --track {quoted(a.track)}' if a.track else '') + (f' --offset {a.offset}' if offset else '')   # 接着放的命令带上原来的轨和整体挪的秒数
    if a.chars:
        more += f' --chars {a.chars}'
    if a.last is not None:
        more += f' --last {a.last}'
    more += ''.join(' ' + quoted(f'{k}={v}') for k, v in sets)
    if a.why:
        more += ' ' + quoted('--why=' + a.why)
    again = f'cut subs {quoted(name)} {quoted(frel)}'
    for n, (s, e, w) in enumerate(lines, 1):
        if n < begin:
            continue
        if ids and time.monotonic() - t0 > 95:   # 插件约定：一次调用两分钟内返回
            return (f'放了 {n - begin} 句字幕（第 {begin} 到 {n - 1} 句，' + (f'拆开后是 {len(ids)} 条，' if len(ids) != n - begin else '') + f'{ids[0]} 到 {ids[-1]}），'
                    f'快到两分钟了先停下。现在是第 {done} 版。剩下的接着放：{again} --first {n}{more}。'), 1
        group = cut_up.get(n, [(s, e, w)])
        for k, (s, e, w) in enumerate(group):
            def plan(d, s=s, e=e, w=w, n=n):
                tt = track_of(d, t['id'])
                cid = new_id(d)
                clip = laid_subtitle(d, w, sets, id=cid, start=s, duration=r6(e - s))
                free(tt, s, clip['duration'])
                return dict(what=fill('cut.subs', {'第几句': n, '字': f'「{w.replace(chr(10), " ")[:20]}」'}), track=t['id'], at=s, dur=clip['duration'], tracks=[t['id']], new=cid,
                            apply=lambda d2: place(track_of(d2, t['id']), clip), say=lambda d2: (cid, d2['revision']))
            try:
                cid, done = step(work, me, name, 'subs', plan, a.why, a.force, gap=gap, near=dict(track=t['id'], at=s))
            except Bad as hit:
                if not ids:
                    raise
                earlier, mine = ids[:len(ids) - k], ids[len(ids) - k:]   # 前面几句放好的、这一句已经放上的（一句拆成几条，中途没放成时）
                head = (f'放了 {n - begin} 句（' + (f'拆开后是 {len(earlier)} 条，' if len(earlier) != n - begin else '') + f'{earlier[0]} 到 {earlier[-1]}）以后') if earlier else ''
                if mine:   # 照旧只说 --first n 会和已经放上的这几条重叠，整份被拒：先说删掉它们
                    raise Noted(f'{head}第 {n} 句没放全：{hit}这一句拆成了 {len(group)} 条，已经放上了前 {k} 条（{"、".join(mine)}），剩下的 {len(group) - k} 条'
                                + (f'和后面的 {len(lines) - n} 句' if n < len(lines) else '') + '都没放。'
                                f'接着放要先删掉这一句已经放上的那 {k} 条（{"；".join(f"cut rm {quoted(name)} {c}" for c in mine)}），再 {again} --first {n}{more}。')
                raise Noted(f'{head}第 {n} 句没放成：{hit}第 {n} 句和后面的 {len(lines) - n} 句都没放，'
                            f'改好以后用 {again} --first {n}{more} 接着放。')
            ids.append(cid)
            if n < len(lines) or k < len(group) - 1:
                pause(gap)
    count = f'{len(ids)} 句字幕' if not cut_up else f'{len(ids)} 条字幕（字幕文件里是 {len(lines) - begin + 1} 句）'
    return (f'放好了 {count}，在 {label(t)} 的 {sec(lines[begin - 1][0])} 到 {sec(lines[-1][1])} 秒，编号从 {ids[0]} 到 {ids[-1]}。{split_note}现在是第 {done} 版。'
            + look_note), 0


def replace_subs(work, me, name, a, t, lines, cut_up, sets, split_note, look_note, begin):
    """新建、替换或批量追加字幕，整件事一步、一版。"""
    def plan(d):
        tt = track_edit(d, 'add', 'text', '字幕') if a.new_track else track_of(d, t['id'])
        if tt != t:
            raise Bad('目标字幕轨已变，请核对后再导入。')
        fresh = subtitle_clips(d, lines, cut_up, sets, begin)
        old = len(tt['clips'])
        first_at, last_at = fresh[0]['start'], fresh[-1]['start'] + fresh[-1]['duration']

        def apply(d2):
            if a.new_track:
                d2['tracks'].append(tt)
            dest = track_of(d2, t['id'])
            dest['clips'] = fresh if a.replace or a.new_track else sorted(tt['clips'] + fresh, key=lambda c: c['start'])
        return dict(what=fill('op.subs'), track=t['id'], at=first_at, dur=r6(last_at - first_at), tracks=[t['id']], new=fresh[0]['id'], apply=apply,
                    say=lambda d2: (old, [c['id'] for c in fresh], first_at, last_at, d2['revision']))
    old, ids, first_at, last_at, done = step(work, me, name, 'subs', plan, a.why, a.force, near=dict(track=t['id'], at=lines[begin - 1][0]))
    head = f'清掉了 {label(t)} 上原来的 {old} 段，换成这份字幕：' if old else f'{label(t)} 上原来没有片段，'
    if a.new_track:
        head = f'新建了{label(t)}，'
    elif not a.replace and old:
        head = f'{label(t)} 原来的 {old} 段都保留了，'
    return (head + f'放好了 {len(ids)} 句，在 {sec(first_at)} 到 {sec(last_at)} 秒，编号从 {ids[0]} 到 {ids[-1]}，整件事算一版。{split_note}'
            f'现在是第 {done} 版。{look_note}'), 0


def clip_args(op, argv, sets_allowed=False):
    rest, sets = split_sets(loosen(argv), every=True) if sets_allowed else (argv, [])
    p = parser(op)
    p.add_argument('clip')
    if op in ('set', 'rm', 'trim', 'swap'):
        p.add_argument('--confirm-voice', action='store_true')
    if op == 'trim' and '--pair' in rest and ('--preview' in rest or '--sync' in rest):
        raise Bad('这次没有修改字幕。--pair 只改相邻两句字幕，不能同时用 --preview 或 --sync。请先用 cut show 核对两句，确认后再单用 --pair。')
    if op in ('trim', 'swap'):
        p.add_argument('--sync', action='store_true')
        p.add_argument('--preview', action='store_true')
    return p, rest, sets


def cmd_set(work, me, argv, *, batch=None):
    p, rest, sets = clip_args('set', argv, True)
    a = p.parse_args(rest)
    name, rel, path = episode(work, a.episode)
    if not sets:
        raise Bad(f'后面要写改什么，比如 cut set {name} {a.clip} volume=0.5。键名照时间线格式（cut format 看）。')

    def plan(doc):
        whole = None if any(isinstance(c, dict) and c.get('id') == a.clip for x in doc['tracks'] for c in x.get('clips') or []) else \
            next((x for x in doc['tracks'] if isinstance(x, dict) and x.get('id') == a.clip), None) or next((x for x in doc['tracks'] if isinstance(x, dict) and x.get('name') == a.clip), None)
        if whole is not None:
            return set_track(doc, whole, sets, work)
        t, c = clip_of(doc, a.clip)
        given = with_auto(work, doc, c, sets)   # crop=auto：量这一段素材的黑边
        if t['kind'] != 'text' and c.get('media') and any(k == 'in' for k, _ in sets):   # in=120f 按帧号；写秒的也对齐帧开头
            mkind = (known(doc, c['media']) or {}).get('kind') or media_kind(c['media'])
            if mkind == 'video':
                from . import word_files
                word_files.checked(work, c['media'])
            framed = next((v for k, v in sets if k == 'in' and frame_count(v) is not None), None)
            g = frames_ok(work, c['media'], mkind, framed, 'in=') if framed is not None else media_grid(work, c['media'], mkind)
            given = [(k, repr(in_point(g, v, 'in')) if k == 'in' and v.strip().lower() not in ('null', 'none', '') else v) for k, v in given]
        fresh = apply_sets(t['kind'], c, given)
        old, new = c.get('speed', 1), fresh.get('speed', 1)
        if t['kind'] != 'text' and abs(old - new) > EPS:   # 变速：和剪辑页一样，用到的那段素材不变，时间线上的长度跟着变，关键帧按同样比例拉长缩短
            k = old / new
            fresh['duration'] = r6(c['duration'] * k)
            if isinstance(fresh.get('keys'), dict):
                fresh['keys'] = {pp: [[r6(q[0] * k)] + list(q[1:]) for q in pts] for pp, pts in fresh['keys'].items() if isinstance(pts, list)}
            free(t, c['start'], fresh['duration'], skip=a.clip, hint='trim')
        if t['kind'] != 'text' and not c.get('solid'):
            fits(fresh, known(doc, c.get('media')))
        keys = '、'.join(fill(f'attr.{k}') for k, _ in sets)
        facts = picture_facts.after_set(doc, t, fresh, [k for k, _ in sets], known(doc, fresh.get('media')))
        if t['kind'] == 'video' and fresh.get('lut') and fresh.get('lut') != c.get('lut'):
            grade.read_cube(work, fresh['lut'])
        graded = grade.measure(work, doc, fresh) if t['kind'] == 'video' and grade.touched(k for k, _ in sets) else ''

        seen = dict(fresh, gradient=(fresh.get('fx') or {}).get('fill2', '没有渐变'))   # 渐变下半截存在 fx.fill2
        facts += gradient_left(t['kind'], sets, [fresh])
        if t['kind'] != 'text' and abs(old - new) > EPS and not fresh.get('freeze'):   # a slowed clip uses less footage than it plays: say which part
            facts += used_span(fresh, f'cut trim 集名 {a.clip} --dur 秒')

        rows, more, followed = [], [], ''
        if t['kind'] == 'video' and any(k == 'transition' for k, _ in sets) and (fresh.get('transition') or {}).get('kind') not in (None, 'none'):
            ahead = deepcopy(doc)   # 上层在这个切点收尾、开头的叠层跟着淡
            ta, ca = clip_of(ahead, a.clip)
            ta['clips'][ta['clips'].index(ca)] = deepcopy(fresh)
            rows, more, followed = follow_seams(work, name, me, ahead, t['id'], [a.clip], batch=batch)

        def apply(d):
            tt, cc = clip_of(d, a.clip)
            tt['clips'][tt['clips'].index(cc)] = fresh
            put_follow(d, rows)
        return dict(what=fill('cut.set', {'片段': piece_name(t, c), '改了哪些': keys}), track=t['id'], clip=a.clip, at=c['start'], dur=fresh['duration'], tracks=[t['id'], *more], apply=apply,
                    say=lambda d: f'改好了 {a.clip}：' + '，'.join(f'{k}={json.dumps(seen.get(k), ensure_ascii=False) if k in seen else "默认"}' for k, _ in sets) + '。' + facts + followed + graded + rev(d))
    return step(work, me, name, 'set', voice_guard.guarded(plan, a, name), a.why, a.force, batch=batch, near=dict(clip=a.clip))


AUTO_CROP_SECONDS = 20   # crop=auto 最多看这一段素材的前几秒
BLACK_LIMIT = 24          # cropdetect 认作黑边的亮度上限（0 到 255）


def saved_timeline(work, file, digest):
    from . import word_files
    if (not isinstance(file, str) or not re.fullmatch(r'时间线/[^./\\:*?"<>|\x00-\x1f][^/\\:*?"<>|\x00-\x1f]*\.json', file, re.I)
            or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{40}', digest)):
        raise Bad('请先保存这一集。')
    word_files.checked(work, file)
    _, rel, _ = episode(work, file)
    if rel != file:
        raise Bad('时间线变了，请重新预览。')
    raw = word_files.read(work, file, 64 << 20)
    if hashlib.sha1(raw).hexdigest() != digest:
        raise Bad('时间线变了，请重新预览。')
    doc = load_doc(work / file, file, raw=raw)
    tracks = doc['tracks']
    if len({t['id'] for t in tracks}) != len(tracks):
        raise Bad('时间线变了，请重新预览。')
    return doc


def crop_preview(work, edit, current):
    """只检测已经保存的素材。页面传入片段编号，不能自行指定媒体路径。"""
    from . import word_files
    work = Path(work)
    try:
        if set(edit) != {'style', 'file', 'hash', 'revision', 'ids'} or not current():
            return dict(failed=True)
        ids = edit['ids']
        if (not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids)
                or len(ids) != len(set(ids)) or type(edit['revision']) is not int):
            return dict(failed=True)
        doc = saved_timeline(work, edit['file'], edit['hash'])
        if doc['revision'] != edit['revision']:
            return dict(failed=True)
        clips, versions, crops = [], {}, {}
        for cid in ids:
            track, clip = clip_of(doc, cid)
            if track.get('locked') or track['kind'] != 'video' or not clip.get('media') or clip.get('solid'):
                return dict(failed=True)
            media = clip['media']
            if media not in versions:
                versions[media] = word_files.checked(work, media)[1]
            clips.append(clip)
        for c in clips:
            if not current():
                return dict(failed=True)
            sets = with_auto(work, doc, c, [('crop', 'auto')])
            crops[c['id']] = apply_sets('video', c, sets)['crop']
        for rel, before in versions.items():
            after = word_files.checked(work, rel)[1]
            if not _same_media(before, after):
                return dict(failed=True)
        if not current() or hashlib.sha1(word_files.read(work, edit['file'], 64 << 20)).hexdigest() != edit['hash']:
            return dict(failed=True)
        return dict(crops=crops)
    except (Bad, OSError, KeyError, ValueError, TypeError, OverflowError):
        return dict(failed=True)


def _same_media(a, b):
    return os.path.samestat(a, b) and a.st_size == b.st_size and a.st_mtime_ns == b.st_mtime_ns


def auto_crop(work, doc, c):
    """crop=auto：量这一段素材用到的那几秒四边的黑边，裁净以后再按这一集的画幅从中间取，回 crop 的「l,t,r,b」写法。
    只用处理器解码、最多看 AUTO_CROP_SECONDS 秒（安静时段也能用）。量不出就照实说。"""
    if c.get('solid') or not c.get('media'):
        raise Bad(f'{c.get("id")} 不是素材片段（纯色、文字），没有黑边可量。')
    exe = shutil.which('ffmpeg')
    if not exe:
        raise Bad('这台电脑没找到 ffmpeg，crop=auto 量不了黑边；照 cut format 写 crop=t0.1,b0.1 这种数。')
    from . import word_files
    path, before = word_files.checked(work, c['media'])
    _, actual = media_path(work, c['media'])
    if path != actual or media_kind(c['media']) not in ('image', 'video'):
        raise Bad('请在项目中选择一张图片或一段视频。')
    speed = float(c.get('speed', 1) or 1)
    span = min(AUTO_CROP_SECONDS, float(c.get('duration', 0) or 0) * speed) or 1
    image = media_kind(c['media']) == 'image'
    try:
        done = subprocess.run([exe, '-v', 'info', '-nostdin', '-nostats', '-hwaccel', 'none', '-protocol_whitelist', 'file,pipe',
                               '-format_whitelist', 'mov,matroska,webm,avi,flv,mpeg,mpegts,asf,hevc,h264,mxf,ogg,gif,apng,png_pipe,jpeg_pipe,bmp_pipe,webp_pipe,tiff_pipe',
                               *(['-loop', '1', '-t', '1'] if image else ['-ss', f'{float(c.get("in", 0) or 0):.3f}', '-t', f'{span:.3f}']),
                               '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:v:0', '-vf', f'fps=2,cropdetect=limit={BLACK_LIMIT}:round=2:reset=0:skip=0', '-f', 'null', '-'],
                              capture_output=True, timeout=60, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise Bad(f'量 {c["media"]} 的黑边没成（ffmpeg 没跑完）。照 cut format 写 crop=t0.1,b0.1 这种数。') from None
    if done.returncode or not _same_media(before, word_files.checked(work, c['media'])[1]):
        raise Bad('无法完整读取素材，请核对素材后再试。')
    text = done.stderr.decode('utf-8', 'replace')
    boxes = re.findall(r'crop=(\d+):(\d+):(\d+):(\d+)', text)
    size = re.search(r'Video: [^\n]*?(\d{2,5})x(\d{2,5})', text)
    info = known(doc, c['media']) or {}
    W = int(size[1]) if size else int(info.get('width') or 0)
    H = int(size[2]) if size else int(info.get('height') or 0)
    if not boxes or not W or not H:
        raise Bad(f'量不出 {c["media"]} 的黑边（画面可能整段都很暗）。照 cut format 写 crop=t0.1,b0.1 这种数。')
    w, h, x, y = (int(v) for v in boxes[-1])   # reset=0：最后一行是整段里画面占过的最大范围
    if not (0 < w <= W - x and 0 < h <= H - y):
        raise Bad('无法判断画面边缘。请手动设定裁剪范围。')
    left, top, right, bottom = x / W, y / H, (W - x - w) / W, (H - y - h) / H
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    try:
        aspect = float(cv.get('width')) / float(cv.get('height'))
    except (TypeError, ValueError, ZeroDivisionError):
        aspect = None
    if aspect and w > 0 and h > 0:   # 裁净黑边以后，按这一集的画幅从中间再取，铺满不留边
        if w / h > aspect:
            extra = (w - h * aspect) / 2 / W
            left, right = left + extra, right + extra
        else:
            extra = (h - w / aspect) / 2 / H
            top, bottom = top + extra, bottom + extra
    tidy = [0.0 if v < 0.005 else round(min(v, 0.47), 3) for v in (left, top, right, bottom)]
    return ','.join(f'{v:g}' for v in tidy)


def with_auto(work, doc, c, sets):
    """键=值里 crop=auto 的那一个换成量出来的数。"""
    return [(k, auto_crop(work, doc, c) if k == 'crop' and str(v).strip().lower() == 'auto' else v) for k, v in sets]


def set_track(doc, t, sets, work=None):
    """cut set 集名 轨 键=值：这条轨上的每一段都改成这样（cut set 集名 v1 muted=true 回「没有编号 v1 的片段」；
    比如竖屏的字整条轨都放高了，一段段挪太费事）。改长短的 in、speed 不收，那要一段段对。整条轨算一版。"""
    timing = [k for k, _ in sets if k in ('in', 'speed', 'keys')]
    if timing:
        raise Bad(f'{"、".join(timing)} 会改各段的长短或关键帧，不能整条轨一起改，照片段编号一段段改（cut show 看编号）。')
    clips = [c for c in t['clips'] if isinstance(c, dict)]
    if not clips:
        raise Bad(f'{label(t)} 上没有片段，没有可改的。')
    fresh = {c['id']: apply_sets(t['kind'], c, with_auto(work, doc, c, sets) if work else sets) for c in clips}
    keys = '、'.join(fill(f'attr.{k}') for k, _ in sets)

    def apply(d):
        tt = track_of(d, t['id'])
        tt['clips'] = [fresh.get(x.get('id'), x) if isinstance(x, dict) else x for x in tt['clips']]
    first_at = min(c['start'] for c in clips)
    return dict(what=fill('cut.set', {'片段': lane(t), '改了哪些': keys}), track=t['id'], at=first_at,
                dur=r6(max(c['start'] + c['duration'] for c in clips) - first_at), tracks=[t['id']], apply=apply,
                say=lambda d: f'改好了 {label(t)} 上的 {len(clips)} 段：' + '，'.join(f'{k}={v}' for k, v in sets) + '。' + gradient_left(t['kind'], sets, list(fresh.values())) + other_text_tracks(doc, t, sets, list(fresh.values())[0]) + rev(d))


def other_text_tracks(doc, t, sets, done):
    """整条字幕轨改了字号、颜色这类样式：跟它成对的字幕轨（双语的另一行：有两句以上同一时刻起）哪几样没跟着改，点出来（比如只放大了中文那行，英文行没跟上）。
    章节标题这类时间对不上的字轨不算。"""
    keys = [k for k, _ in sets if k not in ('x', 'y', 'text')]
    if t['kind'] != 'text' or not keys:
        return ''
    starts = [float(c['start']) for c in t['clips'] if isinstance(c, dict)]
    left = []
    for o in doc['tracks']:
        clips = [c for c in o.get('clips') or [] if isinstance(c, dict)] if isinstance(o, dict) and o is not t and o.get('kind') == 'text' else []
        if sum(any(abs(float(c['start']) - s) < 0.05 for s in starts) for c in clips) < 2:
            continue
        diff = [f'{k} 是 {json.dumps(clips[0][k], ensure_ascii=False) if k in clips[0] else "默认"}' for k in keys if clips[0].get(k) != done.get(k)]
        left += [f'{label(o)}（{"、".join(diff)}）'] if diff else []
    return (f'跟它成对的字幕轨没跟着改：{"；".join(left)}。用户说的是全部字幕，就照用户的意思一起改（两行原来大小不同的，按原来的比例放大缩小）。'
            if left else '')


def move_clips(doc, ids, at, target='', magnet=False, linked=False, auto_track=False):
    """拖一组时以抓住的那段为准。主轨按剪点重排，联动的片段按原先所属主轨片段平移。"""
    if (not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids)
            or len(set(ids)) != len(ids)):
        raise Bad('请用 cut show 查看片段编号，每个编号只写一次。')
    if linked and not magnet:
        raise Bad('要让字幕和声音跟随主轨，请同时写 --magnet --linked。')
    if target and len(ids) > 1:
        raise Bad('一次只能给一个片段换轨。多个片段一起移动时，去掉 --track，写 --at 指定第一段的位置。')
    if not finite(at) or not 0 <= at <= LONGEST:
        raise Bad('移动的位置要在时间线内。请用 --at 指定秒数或 end。')
    result = dict(tracks=fresh_tracks(doc))
    tracks = result['tracks']
    selected = [clip_of(result, cid) for cid in ids]
    delta = r6(max(at - selected[0][1]['start'], -min(c['start'] for _, c in selected)))
    wanted = track_of(result, target) if target else None
    if wanted:
        open_track(wanted)
        if wanted['kind'] != selected[0][0]['kind']:
            raise Bad(f'{ids[0]} 只能挪到同类轨道。用 cut show 查一条同类轨的编号。')
    affected = set()
    for t, c in selected:
        open_track(t)
        affected.add(t['id'])
        t['clips'].remove(c)
    main = next((t for t in tracks if t.get('main')), None)
    block = []
    for t, c in sorted(selected, key=lambda pair: pair[1]['start']):
        dest = wanted or t
        affected.add(dest['id'])
        c['start'] = r6(c['start'] + delta)
        if magnet and dest is main:
            block.append(c)
        elif auto_track:
            affected.add(put_copy(tracks, dest['kind'], dest['id'], c)['id'])
        else:
            free(dest, c['start'], c['duration'])
            place(dest, c)
    if magnet and main and main['id'] in affected:
        sequence = main['clips']
        if block:
            i = sum(c['start'] + c['duration'] / 2 <= block[0]['start'] for c in sequence)
            sequence[i:i] = block
        pos = 0
        for c in sequence:
            c['start'] = pos
            pos = r6(pos + c['duration'])
        if pos > LONGEST:
            raise Bad('移动后时间线过长。请往前挪一点。')
        if linked:
            original = track_of(doc, main['id'])['clips']
            starts = {c['id']: c['start'] for c in sequence}
            spans = [(c['start'], c['start'] + c['duration'], starts[c['id']] - c['start'])
                     for c in original if c['id'] in starts]
            skip = set(ids)
            displaced = []
            for t in tracks:
                if t is main or t.get('locked'):
                    continue
                changed = False
                for c in t['clips']:
                    if c['id'] in skip:
                        continue
                    shift = next((d for a, b, d in spans if a - EPS <= c['start'] < b - EPS), 0)
                    if abs(shift) <= EPS:
                        continue
                    c['start'] = r6(max(0, c['start'] + shift))
                    if c['start'] + c['duration'] > LONGEST:
                        raise Bad('联动后时间线过长，这次没有移动。')
                    changed = True
                if changed:
                    affected.add(t['id'])
                    keep = []
                    for c in sorted(t['clips'], key=lambda item: item['start']):
                        if keep and keep[-1]['start'] + keep[-1]['duration'] > c['start'] + EPS:
                            displaced.append((t, c))
                        else:
                            keep.append(c)
                    t['clips'] = keep
            for t, c in displaced:
                affected.add(put_copy(tracks, t['kind'], t['id'], c)['id'])
    result['affected'] = [t['id'] for t in tracks if t['id'] in affected]
    return result


def cmd_move(work, me, argv, *, batch=None):
    p, rest, _ = clip_args('move', argv)
    p.add_argument('more', nargs='*')
    p.add_argument('--at', default='')
    p.add_argument('--track', default='')
    p.add_argument('--magnet', action='store_true')
    p.add_argument('--linked', action='store_true')
    p.add_argument('--auto-track', action='store_true')
    a = p.parse_args(rest)
    name, _, _ = episode(work, a.episode)
    if not a.at and not a.track:
        raise Bad(f'挪到哪：写 --at 秒（或 --at end），换轨写 --track 轨。比如 cut move {name} {a.clip} --at 12.5。')

    def plan(doc):
        t, c = clip_of(doc, a.clip)
        dest = track_of(doc, a.track) if a.track else t
        ids = [a.clip, *a.more]
        start = where(dict(dest, clips=[x for x in dest['clips'] if x['id'] not in ids]), a.at or 'end')
        result = move_clips(doc, ids, start, a.track, a.magnet, a.linked, a.auto_track)
        to, moved = clip_of(result, a.clip)
        start = moved['start']

        def apply(d):
            d['tracks'] = result['tracks']

        what = (fill('cut.move_track', {'片段': piece_name(t, c), '起': s1(c['start']), '轨道': lane(to), '秒': s1(start)}) if to['id'] != t['id']
                else fill('cut.move', {'片段': piece_name(t, c), '起': s1(c['start']), '秒': s1(start)}))
        if a.more:
            what = f'移动了 {len(ids)} 个片段'
        def say(d):
            return '挪好了：' + ''.join(placed(d, i) for i in ids) + rev(d) + f'用 cut show "{name}" 核对。'
        return dict(what=what, track=to['id'], clip=a.clip, at=start, dur=c['duration'],
                    tracks=result['affected'], apply=apply, say=say)
    return step(work, me, name, 'move', follow_subs(work, name, plan), a.why, a.force, batch=batch, near=dict(clip=a.clip, track=a.track, at=a.at))


# ---------- 波纹（--ripple）：剪短、删掉以后后面的跟着挪 ----------

def ripple_cut(clip, kind, a, b):
    """时间线上 [a, b] 这几秒在所有轨上一起去掉（剪辑软件的波纹删除）以后，一个片段（不是点名的那段）变成什么样。回 (片段, 怎么了)：
    '' 没动；moved 起点在 b 以后，往前挪 b-a；gone 整段在 [a, b] 里，片段回 None；short 跨着边：跨着 a 的尾巴剪到 a，跨着 b 的剪掉头（入点往后挪）、
    起点对齐到 a，同时跨过 a 和 b 的（一段长镜头盖着被删的这几秒）剪短尾巴 b-a，素材接着往下用，不在中间跳。文字片段同样剪短。"""
    s, e, gone = clip['start'], clip['start'] + clip['duration'], b - a
    if e <= a + EPS:
        return clip, ''
    if s >= b - EPS:
        return dict(clip, start=r6(s - gone)), 'moved'
    if s >= a - EPS and e <= b + EPS:
        return None, 'gone'
    if s < a - EPS and e > b + EPS:
        return ripple_across(clip, a - s, b - s), 'short'
    if s < a - EPS:
        out, front = piece(clip, 0, a - s, keep_transition=False), False
    else:
        out, front = dict(piece(clip, b - s, clip['duration'], keep_transition=True), start=r6(a)), True
    if kind != 'text' and not clip.get('solid'):
        out = refade(clip, out, front, not front)
    return out, 'short'


def ripple_across(clip, a, b):
    """同时跨过被删那几秒两头的片段（典型的是垫底配乐、一段长的画中画），a、b 是被删那几秒在片段里的起止（从片段开头算）：
    素材接着往下用、不在中间跳，片段短了 b-a；片段里的关键帧跟着时间线走，落在 [a, b] 里的去掉、后面的往前挪 b-a，
    cut duck 压低的地方仍然对着挪过来的口播；原来的淡出、渐隐（连同落到多少、曲线）照原样留在新的结尾上。"""
    out = piece(clip, 0, clip['duration'] - (b - a), keep_transition=True)
    for pre in ('fade', 'alpha'):
        for key in (f'{pre}_out', f'{pre}_out_to', f'{pre}_out_curve', f'{pre}_out_part'):
            out.pop(key, None)
            if key in clip:
                out[key] = clip[key]
    keys = {}
    for prop, points in (clip.get('keys') or {}).items():
        if not isinstance(points, list) or not points:
            continue
        head = keys_before(points, a, prop)
        rest = [[r6(p[0] + a)] + list(p[1:]) for p in keys_after(points, b, prop)]
        if abs(head[-1][0] - rest[0][0]) <= EPS and abs(head[-1][1] - rest[0][1]) <= EPS:   # 接口两边一样高：不留两个一样的关键帧
            head.pop()
        keys[prop] = head + rest
    if clip.get('keys'):
        out['keys'] = keys
    return out


def ripple_gap(clip, p, g):
    """在时间线第 p 秒插进 g 秒空当：起点在 p 以后的往后挪 g 秒（moved），跨着 p 的不动（cross），在 p 以前结束的不动（''）。"""
    if clip['start'] >= p - EPS:
        return dict(clip, start=r6(clip['start'] + g)), 'moved'
    return clip, 'cross' if clip['start'] + clip['duration'] > p + EPS else ''


def ripple_marks(markers, edits):
    """标记照同样的挪法：在被去掉的那几秒后面的往前挪，落在那几秒中间的挪到开头那一刻（标记不删）；插进空当处以后的往后挪。"""
    out = []
    for m in markers:
        if isinstance(m, dict) and finite(m.get('t')):
            t = m['t']
            for how, x, y in edits:
                if how == 'cut':
                    t = t - (y - x) if t >= y - EPS else x if t > x else t
                elif t >= x - EPS:
                    t += y
            m = dict(m, t=r6(t)) if abs(t - m['t']) > EPS else m
        out.append(m)
    return out


def ripple(doc, own, skip, edits):
    """--ripple 的那一半：edits 是按先后做的几处，('cut', a, b) 是去掉时间线上 [a, b]，('gap', p, g) 是在第 p 秒插进 g 秒空当。
    点名的片段 skip 由命令自己改，这里管所有轨上别的片段和标记。用户锁住的轨不动（own 那条除外：它锁了 step 会整条拒绝），本该跟着动的记进 locked。
    回 dict：clips {轨编号: 改好的片段表}（只有变了的轨）、moved [(轨, 挪了几段)]、short、gone、cross（片段编号）、locked [轨]、markers。"""
    r = dict(clips={}, moved=[], short=[], gone=[], cross=[], locked=[], markers=ripple_marks(doc.get('markers') or [], edits))
    for t in doc['tracks']:
        kept, moved, short, gone, cross = [], 0, [], [], []
        for c in t['clips']:
            now, hows = c, set()
            for how, x, y in edits if c.get('id') != skip else ():
                now, w = ripple_cut(now, t['kind'], x, y) if how == 'cut' else ripple_gap(now, x, y)
                hows.add(w)
                if now is None:
                    break
            if now is None:
                gone.append(c['id'])
                continue
            if abs(now['duration'] - c['duration']) > EPS:
                short.append(c['id'])
            elif abs(now['start'] - c['start']) > EPS:
                moved += 1
            else:
                now = c
                if 'cross' in hows:
                    cross.append(c['id'])
            kept.append(now)
        changed = bool(moved or short or gone)
        if t.get('locked') and t is not own:
            if changed:
                r['locked'].append(t)
            continue
        r['cross'] += cross
        if not changed:
            continue
        if any(x['start'] + x['duration'] > LONGEST for x in kept):
            raise Bad(f'往后挪了以后 {label(t)} 上有片段超出时间线最长的 {sec(LONGEST)} 秒，没有改。')
        r['clips'][t['id']] = sorted(kept, key=lambda x: x['start'])
        r['short'] += short
        r['gone'] += gone
        if moved:
            r['moved'].append((t, moved))
    return r


def ripple_apply(d, r):
    # 口播保护先试算，再用同一方案正式执行。删段、替换和排序都不能改到方案里的列表。
    for tid, clips in r['clips'].items():
        track_of(d, tid)['clips'] = clips.copy()
    d['markers'] = r['markers'].copy()


def few(ids, most=8):
    return '、'.join(ids[:most]) + (f' 等 {len(ids)} 段' if len(ids) > most else '')


def ripple_said(r, lead, shift, inner=None):
    """--ripple 的回话：lead 是开头那半句，shift 是点名那段后面的片段挪了几秒（负数往前），inner 是压在这一段上面的挪了几秒（和 shift 不一样时才给）。
    没有跟着动的就不写那半句。"""
    text = lead
    if r['moved']:
        names = [t.get('name') or '' for t, _ in r['moved']]
        counts = '、'.join(f'{t["name"] if t.get("name") and names.count(t["name"]) == 1 else label(t)} {n} {"句" if t["kind"] == "text" else "段"}' for t, n in r['moved'])
        way = lambda v: f'往{"前" if v < 0 else "后"}挪了 {sec(abs(v))} 秒'   # noqa: E731
        text += (f'，后面一起{way(shift)}' if abs(shift) > EPS else '，跟着挪好了') + (f'（压在这一段上面的{way(inner)}）' if inner is not None else '') + f'：{counts}'
    rest = ([f'剪短了 {few(r["short"])}'] if r['short'] else []) + ([f'删掉了 {few(r["gone"])}（整段在被删的那几秒里）'] if r['gone'] else [])
    if rest:
        text += ('；' if r['moved'] else '，') + '，'.join(rest)
    text += '。'
    if r['cross']:
        text += f'{few(r["cross"])} 跨着插进空当的那一刻，没挪；要它跟着挪，先在那一刻用 cut split 切开，再把后一段挪过去。'
    if r['locked']:
        text += f'{"、".join(label(t) for t in r["locked"])} {lock_words(*r["locked"])}，没跟着挪，上面的片段现在和别的轨错开了；要挪先问用户。'
    return text


# 点名文字轨上的片段又加了 --ripple：波纹会把那几秒从所有轨上去掉，下面的口播和画面也被剪掉。弱模型删字幕时常顺手加上，直接拒
RIPPLE_TEXT = '字幕片段不加 --ripple：那样会把这几秒的口播和画面一起剪掉。{only}用 {cmd} 不带 --ripple；要连这句口播一起{do}，点名口播那一段加 --ripple。'


def pair_trim(doc, first_id, pair):
    """左右两条一起算好再交给 step，外侧时间和其他片段不动。"""
    second_id, boundary, left, right = pair
    t, first_clip = clip_of(doc, first_id)
    other, second = clip_of(doc, second_id)
    if t is not other or t['kind'] != 'text' or first_id == second_id:
        raise Bad('请用 cut show 查看编号，--pair 只接受同一条文字轨上的两条不同字幕。')
    ordered = sorted(t['clips'], key=lambda c: c['start'])
    row = ordered.index(first_clip)
    if ordered.index(second) != row+1:
        raise Bad(f'{first_id} 和 {second_id} 不是按播放顺序相邻的字幕。请用 cut show 集名 {t["id"]} 核对。')
    a, b = first_clip['start'], r6(second['start']+second['duration'])
    mid = r6(number(boundary, '两条字幕的分界秒'))
    problems = []
    if first_clip['start']+first_clip['duration'] > second['start']+EPS:
        problems.append(f'{first_id} 与 {second_id} 已重叠，请先把前条剪到 {second["start"]:g} 秒。')
    if not 0 <= a < mid < b <= LONGEST or min(mid-a,b-mid) <= EPS:
        problems.append(f'分界 {mid:g} 秒必须大于 {a:g} 且小于 {b:g}，例如 {(a+b)/2:g}。')
    for clip in ordered:
        if clip is not first_clip and clip is not second and clip['start'] < b-EPS and clip['start']+clip['duration'] > a+EPS:
            problems.append(f'与 {clip["id"]}「{clip.get("text","")}」重叠，请先挪出 {a:g} 到 {b:g} 秒。')
    cv = doc.get('canvas') or {}
    fresh = []
    for n,c,text,x,y in ((row+1,first_clip,left,a,mid),(row+2,second,right,mid,b)):
        where = f'第 {n} 条 {c["id"]}「{c.get("text","")}」'
        if not text.strip():
            problems.append(where+'的新字幕不能为空。')
            continue
        if y-x <= EPS:
            continue
        candidate = stretch(c, max(0,c['start']-x), max(0,y-c['start']-c['duration']))
        offset = max(0,x-candidate['start'])
        if offset > EPS or y-x < candidate['duration']-EPS:
            candidate = piece(candidate,offset,offset+y-x,keep_transition=True)
        candidate.update(start=x, duration=r6(y-x))
        try:
            candidate['text'] = check('text','text',text,candidate)
        except Bad as error:
            problems.append(where+str(error))
            continue
        l,top,r,bottom = text_rect(doc,candidate)
        if l<0 or top<0 or r>cv.get('width',1920) or bottom>cv.get('height',1080):
            problems.append(where+f'改成「{text}」会出画，请缩短文字或先用 cut set 集名 {c["id"]} x=0 y=0 调整位置。')
        fresh.append(candidate)
    if problems:
        raise Bad('两条字幕都没有改。\n'+'\n'.join(problems))

    def apply(d):
        for item in fresh:
            # piece 会移除已经剪完的淡入、淡出，不能留下旧字段。
            track,old = clip_of(d,item['id'])
            track['clips'][track['clips'].index(old)] = item

    return dict(what=fill('cut.set', {'片段': f'{first_id}、{second_id}', '改了哪些': '文字和分界时间'}),
                track=t['id'], tracks=[t['id']], clip=first_id, at=a, dur=r6(b-a), apply=apply,
                unchanged=fresh==[first_clip,second],
                say=lambda d: f'{first_id}「{left}」从 {a:g} 到 {mid:g} 秒，{second_id}「{right}」从 {mid:g} 到 {b:g} 秒。'+rev(d))


def cmd_trim(work, me, argv, *, batch=None):
    p, rest, _ = clip_args('trim', argv)
    p.add_argument('--pair', nargs=4)
    p.add_argument('--dur', default='')
    p.add_argument('--head', default='')
    p.add_argument('--tail', default='')
    p.add_argument('--ripple', action='store_true')
    a = p.parse_args(rest)
    name, _, _ = episode(work, a.episode)
    if a.pair:
        if a.dur or a.head or a.tail or a.ripple:
            raise Bad('--pair 不能与 --head、--tail、--dur、--ripple 同用。写法：cut trim 集名 前条编号 --pair 后条编号 分界秒 前条新字 后条新字。')
        return step(work, me, name, 'trim', lambda d: pair_trim(d,a.clip,a.pair), a.why, a.force, batch=batch, near=dict(clip=a.clip))
    if a.ripple and (a.sync or a.preview):
        raise Bad('--ripple 会改整条时间线。只改本句或预览请去掉 --ripple。')
    if a.sync and a.dur and a.tail:
        raise Bad('--dur 和 --tail 只能选一个。给定新长度就去掉 --tail。')
    if not (a.dur or a.head or a.tail):
        raise Bad(f'怎么改长短：--dur 新长度、--head 从前面剪掉几秒、--tail 从后面剪掉几秒（负数是拉长）。比如 cut trim {name} {a.clip} --tail 0.5。')
    for what, given in (('--head', a.head), ('--tail', a.tail), ('--dur', a.dur)):
        if given and frame_count(given) is None:
            number(given, what)

    def plan(doc):
        t, c = clip_of(doc, a.clip)
        if a.ripple and t['kind'] == 'text':
            raise Bad(RIPPLE_TEXT.format(do='剪', cmd='cut trim', only='只改这条字幕'))
        dur = c['duration']
        g = None
        framed = next(((w, v) for w, v in (('--dur', a.dur), ('--head', a.head), ('--tail', a.tail)) if frame_count(v) is not None), None)
        if framed:   # 按素材帧数剪：换成时间线秒数（按这一段的变速）
            if t['kind'] == 'text' or c.get('solid') or c.get('freeze') or not c.get('media'):
                raise Bad(f'{a.clip} 是{"文字" if t["kind"] == "text" else "纯色" if c.get("solid") else "定格"}片段，没有素材帧可数，{framed[0]} {framed[1]} 改写成秒。')
            from . import word_files
            word_files.checked(work, c['media'])
            g = frames_ok(work, c['media'], (known(doc, c['media']) or {}).get('kind') or media_kind(c['media']), framed[1], framed[0])

        def amount(given, what):
            return span(g, given, c.get('speed', 1), what) if frame_count(given) is not None else number(given, what)
        head = amount(a.head, '--head') if a.head else 0.0
        tail_s = (dur - head - amount(a.dur, '--dur')) if a.dur else amount(a.tail, '--tail') if a.tail else 0.0
        fresh = voice_sync.resize(c, t['kind'], head, tail_s)
        if a.ripple or a.sync:   # 波纹：这一段的开头留在原处，剪掉（拉长）的那几秒在所有轨上一起去掉（空出来）
            fresh['start'] = r6(c['start'])
        if fresh['start'] < -EPS:
            raise Bad(f'往前拉长 {sec(-head)} 秒会到时间线 0 秒以前（{a.clip} 从第 {sec(c["start"])} 秒开始）。')
        if fresh.get('in', 0) < -EPS:
            raise Bad(f'素材前面不够了：{a.clip} 从素材第 {sec(c.get("in", 0))} 秒起用，往{"后" if c.get("reverse") else "前"}拉长不了这么多。')
        if t['kind'] != 'text' and not c.get('solid'):
            fits(fresh, known(doc, c.get('media')))
        if a.sync and (head < 0 or tail_s < 0):
            voice_sync.check_length(doc, fresh)
        related = voice_sync.follow(doc, t, c, fresh, head) if a.sync else {}
        r = None
        if not a.ripple:
            free(t, fresh['start'], fresh['duration'], skip=a.clip, hint='trim')
        elif fresh['start'] + fresh['duration'] > LONGEST:
            raise Bad(f'拉长以后 {a.clip} 会超出时间线最长的 {sec(LONGEST)} 秒，没有改。')
        else:
            s0, edits = c['start'], []
            end = s0 + dur - head   # 开头那一处做完以后，原来的结尾在哪
            edits += [('cut', s0, s0 + head)] if head > EPS else [('gap', s0, -head)] if head < -EPS else []
            edits += [('cut', end - tail_s, end)] if tail_s > EPS else [('gap', end, -tail_s)] if tail_s < -EPS else []
            r = ripple(doc, t, a.clip, edits)
        cuts = []
        s0 = c['start']
        if (r or a.sync) and head > EPS:
            cuts.append((s0, s0 + head))
        if (r or a.sync) and tail_s > EPS:
            cuts.append((s0 + dur - tail_s, s0 + dur))

        def apply(d):
            voice_sync.apply(d, related)
            if r is not None:
                ripple_apply(d, r)
            tt, cc = clip_of(d, a.clip)
            tt['clips'][tt['clips'].index(cc)] = fresh
            tt['clips'].sort(key=lambda x: x['start'])

        def say(d):
            if a.sync or a.preview or (r is None and voice_guard.role(t, c, doc) == 'voice'):
                return voice_sync.summary(name, doc, t, c, fresh, related) + ('' if a.preview else rev(d))
            if r is None:
                return '改好了：' + placed(d, a.clip) + rev(d)
            two = len(edits) > 1 and abs(head) > EPS
            return ripple_said(r, '改好了：' + placed(d, a.clip)[:-1], fresh['duration'] - dur, -head if two else None) + rev(d)
        old_time, new_time = s1(dur), s1(fresh['duration'])
        if old_time == new_time and r6(dur) != r6(fresh['duration']):
            old_time, new_time = (format(r6(v), '.6f').rstrip('0').rstrip('.') for v in (dur, fresh['duration']))
        return dict(what=fill('cut.shorten' if fresh['duration'] < dur else 'cut.lengthen', {'片段': piece_name(t, c), '原长': old_time, '新长': new_time}), track=t['id'], clip=a.clip, at=fresh['start'], dur=fresh['duration'],
                    tracks=[t['id'], *related] + [x for x in (r or {}).get('clips', {}) if x != t['id']], apply=apply, say=say, voice_cuts=cuts)
    return step(work, me, name, 'trim', voice_guard.guarded(follow_subs(work, name, plan), a, name), a.why, a.force, batch=batch, near=dict(clip=a.clip))


def ripple_removal(doc, cid):
    t, c = clip_of(doc, cid)
    open_track(t)
    if t['kind'] == 'text':
        raise Bad(RIPPLE_TEXT.format(do='删', cmd='cut rm', only='只删字幕'))
    return ripple(doc, t, cid, [('cut', c['start'], c['start'] + c['duration'])])


def remove_clip(doc, cid, result):
    if result is not None:
        ripple_apply(doc, result)
    t, c = clip_of(doc, cid)
    t['clips'].remove(c)


def ripple_preview(doc, cid):
    """剪辑页传来的只是内存副本。同一算法一次算出新轨道及确认时要列的影响。"""
    try:
        if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list) or not isinstance(doc.get('markers'), list):
            return dict(message='时间线数据不完整，不能波纹删除。')
        result = ripple_removal(doc, cid)
        t, c = clip_of(doc, cid)
        draft = dict(doc, tracks=[dict(track, clips=list(track['clips'])) for track in doc['tracks']])
        remove_clip(draft, cid, result)
        risks, _ = voice_guard.describe(doc, draft, [t['id'], *result['clips']],
                                        [(c['start'], c['start'] + c['duration'])])
        reply = dict(tracks=draft['tracks'], markers=draft['markers'], gone=len(result['gone']),
                     short=len(result['short']), locked=len(result['locked']))
        if risks:
            reply['warning'] = ''.join(risks)
        return reply
    except Bad as error:
        return dict(message=str(error))
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, ArithmeticError):
        return dict(message='这段的时间或属性不对，不能波纹删除。')


def fresh_tracks(doc):
    """轨道另抄一份来改。时间线都是 JSON 读来的，写一遍再读一遍和逐层 deepcopy 一样，几百个片段时快好几倍。"""
    return json.loads(json.dumps(doc['tracks'], ensure_ascii=False))


def remove_selection(doc, ids, magnet=False, linked=False):
    """先算实际移走的全部片段。剪切和删除用同一份结果，连带移走的也进入剪贴板。"""
    if (not isinstance(ids, list) or not ids or not all(isinstance(k, str) and k for k in ids)
            or len(set(ids)) != len(ids) or type(magnet) is not bool or type(linked) is not bool):
        raise Bad('请用 cut show 查看片段编号，每个编号只写一次。')
    if linked and not magnet:
        raise Bad('联动要同时写 --magnet --linked。')
    for cid in ids:
        open_track(clip_of(doc, cid)[0])
    targets = set(ids)
    tracks = fresh_tracks(doc)
    affected, items, spans = set(), [], []
    main = next((t for t in tracks if t.get('main')), None)
    if magnet and main and not main.get('locked') and any(c['id'] in targets for c in main['clips']):
        pos = 0
        for c in main['clips']:
            gone = c['id'] in targets
            spans.append((c['start'], c['start'] + c['duration'], None if gone else pos - c['start']))
            if not gone:
                c['start'] = pos
                pos = r6(pos + c['duration'])
    heads = [a for a, _, _ in spans]
    tidy = all(b[0] >= a[0] and b[0] >= a[1] - EPS for a, b in zip(spans, spans[1:]))

    def shift_of(start):   # 盖住这一刻的头一段。主轨一段接一段时二分找到附近，不用每句字幕都从头翻一遍；乱序、叠着的照旧从头翻
        i = bisect_right(heads, start + EPS) if tidy else 0
        # 正好落在两段接缝上（差一两微秒的取整）时前一段先算，所以从前一段看起
        return next((d for a, b, d in (spans[max(0, i - 2):i + 1] if tidy else spans) if a - EPS <= start < b - EPS), 0)
    displaced = []
    for t in tracks:
        if t.get('locked'):
            continue
        keep = []
        shifted = False
        for c in t['clips']:
            shift = 0
            if linked and spans and t is not main:
                shift = shift_of(c['start'])
            if c['id'] in targets or shift is None:
                items.append(dict(kind=t['kind'], trackId=t['id'], clip=c))
                affected.add(t['id'])
                continue
            if abs(shift) > EPS:
                c['start'] = r6(max(0, c['start'] + shift))
                affected.add(t['id'])
                shifted = True
            keep.append(c)
        if shifted:
            ordered, keep = sorted(keep, key=lambda c: c['start']), []
            for c in ordered:
                if keep and keep[-1]['start'] + keep[-1]['duration'] > c['start'] + EPS:
                    displaced.append((t, c))
                else:
                    keep.append(c)
        t['clips'] = keep
    for t, c in displaced:
        affected.add(put_copy(tracks, t['kind'], t['id'], c)['id'])
    return dict(tracks=tracks, items=items, affected=[t['id'] for t in tracks if t['id'] in affected])


def cmd_rm(work, me, argv, *, batch=None):
    p, rest, _ = clip_args('rm', argv)
    p.add_argument('more', nargs='*')
    p.add_argument('--magnet', action='store_true')
    p.add_argument('--linked', action='store_true')
    p.add_argument('--ripple', action='store_true')
    a = p.parse_args(rest)
    name, _, _ = episode(work, a.episode)

    def plan(doc):
        t, c = clip_of(doc, a.clip)
        if a.more or a.magnet or a.linked:
            if a.ripple:
                raise Bad('波纹删除一次只处理一个片段，不能同时指定 --magnet 或 --linked。')
            ids = [a.clip, *a.more]
            result = remove_selection(doc, ids, a.magnet, a.linked)
            gone = [i['clip']['id'] for i in result['items'] if i['clip']['id'] not in ids]
            what = f'删除了 {len(result["items"])} 个片段'
            if gone:
                what += f'，其中 {len(gone)} 个跟随主轨'
            def apply_selection(d):
                d['tracks'] = result['tracks']
            return dict(what=what, track=t['id'], tracks=result['affected'], clip=a.clip, at=c['start'],
                        dur=c['duration'], apply=apply_selection, say=lambda d:
                        what + '。' + rev(d) + f'用 cut show "{name}" 核对剩余片段。')
        r = ripple_removal(doc, a.clip) if a.ripple else None

        def apply(d):
            remove_clip(d, a.clip, r)

        def say(d):
            if r is None:
                return f'删掉了 {a.clip}。' + rev(d)
            return ripple_said(r, f'删掉了 {a.clip}（{sec(c["duration"])} 秒）', -c['duration']) + rev(d)
        return dict(what=fill('cut.remove', {'轨道': lane(t), '片段': piece_name(t, c), '起': s1(c['start']), '止': s1(c['start'] + c['duration'])}), track=t['id'], clip=a.clip, at=c['start'],
                    dur=c['duration'], tracks=[t['id']] + [x for x in (r or {}).get('clips', {}) if x != t['id']], apply=apply, say=say,
                    voice_cuts=[(c['start'], c['start'] + c['duration'])] if r else [])
    return step(work, me, name, 'rm', voice_guard.guarded(follow_subs(work, name, plan), a, name), a.why, a.force, batch=batch, near=dict(clip=a.clip))


def edit_key(doc, ids, prop, at, value=None, remove=False, *, window=False):
    """用全片时刻修改一个属性。没有指定数值时，按原曲线在此处取样。"""
    if (not isinstance(ids, list) or not ids or not all(isinstance(cid, str) and cid for cid in ids)
            or len(set(ids)) != len(ids) or not isinstance(prop, str) or prop not in KEYRANGE
            or not finite(at) or type(remove) is not bool):
        raise Bad('请指定片段编号、属性和全片时间。用 cut show 核对编号和起止时间。')
    if value is not None:
        lo, hi = KEYRANGE[prop]
        if remove or not finite(value) or not lo <= value <= hi:
            raise Bad(f'{prop} 的值要在 {lo} 到 {hi} 之间。删除关键帧不能同时指定新值。')
    changed, affected = [], []
    for cid in ids:
        track, clip = clip_of(doc, cid)
        open_track(track)
        u = r6(at - clip['start'])
        if prop not in KEYABLE[track['kind']] or not -EPS <= u <= clip['duration'] + EPS:
            if window:
                continue
            raise Bad(f'{cid} 不支持在第 {sec(at)} 秒改 {prop}。可用时间是第 {sec(clip["start"])} 到'
                      f' {sec(clip["start"] + clip["duration"])} 秒，可选属性有{"、".join(sorted(KEYABLE[track["kind"]]))}。')
        u = max(0, min(clip['duration'], u))
        if prop in MASK_KEYS and not isinstance(clip.get('mask'), dict):
            raise Bad(f'{cid} 还没有蒙版，先 cut set 集名 {cid} mask=linear（或 ellipse、rect、mirror）加上，再给 {prop} 打关键帧。')
        fresh = deepcopy(clip)
        keys = fresh.get('keys') or {}
        rows = keys.get(prop) or []
        i = next((j for j, point in enumerate(rows) if r6(point[0] - u) >= 0), len(rows))
        exists = i < len(rows) and r6(rows[i][0] - u) == 0
        if remove:
            if not exists:
                if window:
                    continue
                raise Bad(f'{cid} 的 {prop} 在第 {sec(at)} 秒没有关键帧。用 cut keys 查相邻位置。')
            old = kt(rows.pop(i))
            if i and kt(rows[i-1])[2] != 'linear':
                t, v, curve, p0, end = kt(rows[i-1])
                if curve == old[2] and abs(end - old[3]) < 1e-5:
                    rows[i-1] = kl(t, v, curve, p0, old[4])
                else:
                    rows[i-1] = kl(t, v, curve)
            if not rows:
                del keys[prop]
                set_plain(fresh, prop, old[1])
        elif exists:
            if value is None or r6(value) == rows[i][1]:
                continue
            rows[i][1] = r6(value)
        else:
            if value is None:
                value_here = interp(rows, u, prop) if rows else plain_value(fresh, prop)
            else:
                value_here = value
            row = kl(u, value_here)
            if 0 < i < len(rows):
                t, v, curve, p0, p1 = kt(rows[i-1])
                if curve != 'linear':
                    mid = r6(p0 + (p1 - p0) * (u - t) / (rows[i][0] - t))
                    if not p0 < mid < p1:
                        raise Bad('这里离相邻关键帧太近，请先移开一帧。')
                    rows[i-1], row = kl(t, v, curve, p0, mid), kl(u, value_here, curve, mid, p1)
            rows.insert(i, row)
            keys[prop] = rows
        if keys:
            fresh['keys'] = keys
        else:
            fresh.pop('keys', None)
        changed.append(fresh)
        if track['id'] not in affected:
            affected.append(track['id'])
    return dict(clips=changed, affected=affected)


def cmd_key(work, me, argv):
    p = parser('key')
    p.add_argument('ids', nargs='+')
    p.add_argument('--prop', required=True, choices=tuple(KEYRANGE))
    p.add_argument('--at', required=True)
    choice = p.add_mutually_exclusive_group()
    choice.add_argument('--value')
    choice.add_argument('--remove', action='store_true')
    a = p.parse_args(argv)
    name, _, _ = episode(work, a.episode)
    at = number(a.at, '--at')
    value = None if a.value is None else number(a.value, '--value')

    def plan(doc):
        result = edit_key(doc, a.ids, a.prop, at, value, a.remove)
        if not result['clips']:
            raise Bad(f'第 {sec(at)} 秒已有这个关键帧，时间线没改。给 --value 指定新值，或用 --remove 删除。')
        clips = {c['id']: c for c in result['clips']}
        cid = next(iter(clips))
        caption = dict(x='横向位置', y='纵向位置', scale='缩放', rotation='旋转', opacity='不透明度', volume='音量')
        caption.update({'mask.x': '蒙版横向位置', 'mask.y': '蒙版纵向位置', 'mask.w': '蒙版宽', 'mask.h': '蒙版高', 'mask.feather': '蒙版羽化', 'mask.angle': '蒙版转角'})
        action = '删除了' if a.remove else '设置了'
        what = f'在第 {sec(at)} 秒{action} {len(clips)} 个片段的{caption.get(a.prop) or fill(f"attr.{a.prop}")}关键帧'

        def apply(d):
            for key, fresh in clips.items():
                t, old = clip_of(d, key)
                t['clips'][t['clips'].index(old)] = fresh
        info = ''
        if not a.remove:
            first = clips[cid]
            actual = interp(first['keys'][a.prop], r6(at - first['start']), a.prop)
            info = f'{cid} 的 {a.prop} 为 {actual:.12g}。'
            if a.prop in MASK_KEYS:
                info += picture_facts.key_note(doc, first, at, known(doc, first.get('media')))
            if a.prop in grade.KEYS:   # 调色参数关键帧：量这一刻调色前后
                info += grade.key_note(work, doc, first, at)
        return dict(what=what, track=result['affected'][0], clip=cid, at=at, dur=None, tracks=result['affected'],
                    apply=apply, say=lambda d: f'{what}。{info}其他属性保留。{rev(d)}用 cut show "{name}" {cid} 核对。')
    return step(work, me, name, 'key', plan, a.why, a.force, near=dict(clip=a.ids[0], at=at))


def freeze_at(doc, cid, at, length, linked):
    """在指定帧插入无声画面。原片两侧按分割的规则保留关键帧和转场。"""
    if not finite(at) or not finite(length) or length < .04 or length > LONGEST or type(linked) is not bool:
        raise Bad('请指定时间线上的秒数，定格时长至少 0.04 秒。')
    tracks = deepcopy(doc['tracks'])
    tr, clip = clip_of(dict(tracks=tracks), cid)
    open_track(tr)
    if tr['kind'] != 'video' or clip.get('solid') or not clip.get('media'):
        raise Bad('先选一个画面片段')
    start, dur = clip['start'], clip['duration']
    if not start - EPS <= at < start + dur - EPS:
        raise Bad(f'播放头没压在这个片段上。请选择第 {sec(start)} 秒起、到 {sec(start + dur)} 秒之前的画面。')
    u = max(0, r6(at - start))
    if u <= EPS:
        u = 0
    at, length = r6(start + u), r6(length)
    source = clip.get('in', 0)
    if not clip.get('freeze'):
        speed = clip.get('speed', 1)
        source += max(0, (dur - u) * speed - .001) if clip.get('reverse') else u * speed
    frame = dict(clip, id=new_id(doc, 'v_'), start=at, duration=length, freeze=True, volume=0)
    frame['in'] = r6(source)
    for key in list(frame):
        if key in ('reverse', 'keys', 'transition') or key.startswith(('alpha_', 'fade_')):
            frame.pop(key)
    for prop in ('x', 'y', 'rotation', 'opacity', 'scale', *grade.KEYS):
        points = (clip.get('keys') or {}).get(prop)
        if points:
            frame[prop] = r6(interp(points, u, prop))
    for prop in MASK_KEYS:   # 蒙版打了关键帧：定格停在这一刻的蒙版
        points = (clip.get('keys') or {}).get(prop)
        if points and isinstance(frame.get('mask'), dict):
            set_plain(frame, prop, r6(interp(points, u, prop)))
    opacity = frame.get('opacity', 1)
    if clip.get('alpha_in') or clip.get('alpha_out'):
        opacity *= ramp(u, clip.get('alpha_in', 0), clip.get('alpha_in_from', 0),
                        clip.get('alpha_in_curve', 'linear'), clip.get('alpha_in_part', 0))
        opacity *= ramp_out(dur - u, clip.get('alpha_out', 0), clip.get('alpha_out_to', 0),
                            clip.get('alpha_out_curve', 'linear'), clip.get('alpha_out_part', 1))
        frame['opacity'] = r6(opacity)
    affected = {tr['id']}
    # 空隙里开始的字幕没有挂在主轨画面上，锁住的轨道也不能动。
    spans = [(max(at, c['start']), c['start'] + c['duration']) for c in tr['clips']
             if c['start'] + c['duration'] > at + EPS]
    for t in tracks:
        if t is not tr and (not linked or not tr.get('main') or t.get('locked')):
            continue
        for c in t['clips']:
            if c is clip or c['start'] < at - EPS:
                continue
            if t is not tr and not any(a - EPS <= c['start'] < b - EPS for a, b in spans):
                continue
            c['start'] = r6(c['start'] + length)
            affected.add(t['id'])
    index = tr['clips'].index(clip)
    left = [piece(clip, 0, u, False)] if u else []
    right = dict(piece(clip, u, dur, True), id=new_id(doc)) if u else dict(clip)
    right['start'] = r6(at + length)
    tr['clips'][index:index + 1] = left + [frame, right]
    for t in tracks:
        if t['id'] not in affected:
            continue
        last = 0
        for c in t['clips']:
            if c['start'] < last - EPS:
                raise Bad(f'插入定格会让{label(t)}上的片段重叠，请先关闭联动。')
            last = c['start'] + c['duration']
            if last > LONGEST:
                raise Bad('插入定格后时间线太长，没有改动。')
    return dict(tracks=tracks, id=frame['id'], track=tr['id'], affected=sorted(affected), source=frame['in'])


def cmd_freeze(work, me, argv):
    p, rest, _ = clip_args('freeze', argv)
    p.add_argument('--at', required=True)
    p.add_argument('--dur', default='3')
    p.add_argument('--linked', action='store_true')
    a = p.parse_args(rest)
    name, _, _ = episode(work, a.episode)
    at, length = number(a.at, '--at'), number(a.dur, '--dur')

    def plan(doc):
        result = freeze_at(doc, a.clip, at, length, a.linked)
        what = f'在第 {sec(at)} 秒插入了 {sec(length)} 秒静音定格'
        cid = result['id']

        def apply(d):
            d['tracks'] = result['tracks']
        return dict(what=what, track=result['track'], clip=a.clip, at=at, dur=length, tracks=result['affected'],
                    new=cid, apply=apply, say=lambda d: f'{what}。定格片段 {cid} 取自素材第 {sec(result["source"])} 秒。'
                    f'后面的画面已顺延，改动轨道为{"、".join(result["affected"])}。{rev(d)}用 cut show "{name}" {cid} 核对。')
    return step(work, me, name, 'freeze', plan, a.why, a.force, near=dict(clip=a.clip, at=at))


def cmd_split(work, me, argv, *, batch=None):
    p, rest, _ = clip_args('split', argv)
    p.add_argument('--at', required=True)
    a = p.parse_args(rest)
    name, _, _ = episode(work, a.episode)
    nth = frame_count(a.at)
    at = None if nth is not None else number(a.at, '--at')

    def plan(doc):
        t, c = clip_of(doc, a.clip)
        here = at
        if nth is not None:   # 切在素材第 N 帧开始的地方：后一段从第 N 帧起
            if t['kind'] == 'text' or c.get('solid') or c.get('freeze') or not c.get('media'):
                raise Bad(f'{a.clip} 是{"文字" if t["kind"] == "text" else "纯色" if c.get("solid") else "定格"}片段，没有素材帧，--at {a.at} 改写成时间线上的秒。')
            if c.get('reverse'):
                raise Bad(f'{a.clip} 是倒放的，按素材帧号切会弄反，--at 改写成时间线上的秒。')
            g = frames_ok(work, c['media'], (known(doc, c['media']) or {}).get('kind') or media_kind(c['media']), a.at, '--at')
            speed, inn = c.get('speed', 1), c.get('in', 0)
            # 切口放在时间线上第 N 帧开始的那一刻，入点为读对帧多垫的 FRAME_PAD 不算进切口：片段入点在某一帧开头（含垫的那 2 毫秒）时，
            # 按差几帧算，切口正好落在时间线的帧线上；入点在一帧中间、或在画面起点之前的，按第 N 帧真正开始的时刻算。
            # 后一段的入点照 piece 接着前一段算，切开前后每一帧都不变（垫过的片段切出来仍垫着，没垫的仍没垫）。
            # 原来切口跟着垫了 2 毫秒，入点是第 0 帧（不垫）的片段切出来晚 2 毫秒，时间线那一帧还算前一段；后一段再 cut swap 成
            # 从头放的成片，换上去的画面就整段晚一帧（前面多一帧原片，后面少一帧）。
            m = frame_of(g, inn)
            aligned = 0 <= inn - frame_at(g, m) <= FRAME_PAD + 1e-6
            u = (nth - m) * g['den'] / g['num'] / speed if aligned else (frame_at(g, nth) - inn) / speed
            pad = inn - frame_at(g, m)   # 前一段入点离它那一帧开头多远：垫过的是 FRAME_PAD，没垫的是 0（入点存到微秒，差一点按整的算）
            pad = FRAME_PAD if abs(pad - FRAME_PAD) < 1e-5 else 0.0 if abs(pad) < 1e-5 else pad
            right_in = r6(frame_at(g, nth) + pad) if aligned else None   # 和 piece 算的一样，只是不带入点存到微秒的小数误差
            if not EPS * 1000 < u < c['duration'] - EPS * 1000:
                last = max(frame_of(g, inn), frame_of(g, inn + c['duration'] * speed - 2 * FRAME_PAD))
                raise Bad(f'素材第 {nth} 帧不在 {a.clip} 中间：它用的是 {c["media"]} 第 {frame_of(g, inn)} 到第 {last} 帧，切不了'
                          + ('（切在第一帧上等于没切）。' if nth == frame_of(g, inn) else '。'))
            here = c['start'] + u
        u = here - c['start']
        if not EPS * 1000 < u < c['duration'] - EPS * 1000:
            raise Bad(f'{a.clip} 在 {sec(c["start"])} 到 {sec(c["start"] + c["duration"])} 秒，--at {sec(here)} 不在它中间，切不了。')
        cid = new_id(doc)
        left, right = piece(c, 0, u, keep_transition=False), dict(piece(c, u, c['duration'], keep_transition=True), id=cid)
        if nth is not None and right_in is not None:
            right['in'] = right_in

        def apply(d):
            tt, cc = clip_of(d, a.clip)
            tt['clips'][tt['clips'].index(cc)] = left
            place(tt, right)
        return dict(what=fill('cut.split', {'秒': s1(here), '片段': piece_name(t, c)}), track=t['id'], clip=a.clip, at=r6(here), dur=None, tracks=[t['id']], new=cid,
                    apply=apply, say=lambda d: f'切好了：前一段 {placed(d, a.clip)[:-1]}，后一段 {placed(d, cid)[:-1]}' + (f'，从素材第 {nth} 帧起。' if nth is not None else '。') + rev(d))
    return step(work, me, name, 'split', plan, a.why, a.force, batch=batch, near=dict(clip=a.clip, at=at))


def reserve_ids(doc):
    """同一步里新增的多个片段、组合和轨道也不能重名。"""
    used = {c.get(k) for t in doc['tracks'] for c in t['clips'] for k in ('id', 'group')} | {t['id'] for t in doc['tracks']}
    def fresh(prefix):
        for attempt in range(200):
            key = prefix + secrets.token_hex(2 if attempt < 100 else 3)
            if key not in used:
                used.add(key)
                return key
        raise Bad('没能分配片段编号。请重试。')
    return fresh


class SelectionLimit(Bad):
    """这类选区错误在窗口也能直接说明。"""


def separate_sound(doc, track, clip, fresh):
    if track['kind'] != 'video':
        raise SelectionLimit('选中有声音的画面片段再分离')
    if clip.get('reverse'):
        raise SelectionLimit('倒放的片段不能分离音频，先取消倒放')
    media = clip.get('media')
    info = (doc.get('media') or {}).get(media, {})
    keys = (clip.get('keys') or {}).get('volume')
    if (not media or clip.get('freeze') or info.get('has_audio') is False or info.get('kind') == 'image'
            or media_kind(media) == 'image' or (clip.get('volume', 1) == 0 and not keys)):
        raise SelectionLimit('选中的片段没有声音，分离不出单独音轨。')
    # 原声放在独立的音频轨上。隐藏视频轨不关闭原声，整轨静音则要沿用。
    audio = {k: clip[k] for k in ('media', 'start', 'duration', 'in', 'speed', 'pitch', 'keep_pitch', 'volume', 'hidden',
                                  'fade_in', 'fade_out', 'fade_in_from', 'fade_out_to',
                                  'fade_in_curve', 'fade_out_curve', 'fade_in_part', 'fade_out_part') if k in clip}
    audio['id'] = fresh('c_')
    if keys:
        audio['keys'] = dict(volume=clip['keys'].pop('volume'))
        if not clip['keys']:
            del clip['keys']
    clip['volume'] = 0
    start, end = audio['start'], audio['start'] + audio['duration']
    mute = bool(track.get('muted'))
    for other in doc['tracks']:
        if (other['kind'] != 'audio' or other.get('locked') or bool(other.get('muted')) != mute
                or other.get('hidden')):
            continue
        if all(c['start'] + c['duration'] <= start + EPS or end <= c['start'] + EPS for c in other['clips']):
            place(other, audio)
            return other, audio
    n = 1
    while any(x['id'] == f'a{n}' for x in doc['tracks']):
        n += 1
    target = dict(id=f'a{n}', kind='audio', name='', muted=mute, hidden=False, locked=False, clips=[audio])
    doc['tracks'].append(target)
    return target, audio


def put_copy(tracks, kind, source, clip):
    """优先放回原轨。原处放不下时，不挤掉已有片段，也不钻进别人的主轨。另找的、新开的轨，隐藏和静音都跟原轨一样：藏起来、关了声音的不会自己冒出来。"""
    same = [t for t in tracks if t['kind'] == kind]
    target = next((t for t in same if t['id'] == source), None)
    hidden, muted = (bool(target and target.get(k)) for k in ('hidden', 'muted'))
    start, end = clip['start'], clip['start'] + clip['duration']
    if not 0 <= start < end <= LONGEST:
        raise Bad('粘贴后的时间超出时间线范围。请往前挪一点。')
    for t in sorted(same, key=lambda t: t is not target):
        if t.get('locked') or (t.get('main') and t is not target):
            continue
        if t is not target and (bool(t.get('hidden')), bool(t.get('muted'))) != (hidden, muted):
            continue
        if all(c['start'] + c['duration'] <= start + EPS or end <= c['start'] + EPS for c in t['clips']):
            place(t, clip)
            return t
    prefix = kind[0]
    n = 1
    while any(t['id'] == f'{prefix}{n}' for t in tracks):
        n += 1
    lane = dict(id=f'{prefix}{n}', kind=kind, name='', muted=muted, hidden=hidden, locked=False, clips=[clip])
    if kind == 'video' and not same:
        lane['main'] = True
    where = max((i + 1 for i, t in enumerate(tracks) if t['kind'] == kind), default=0 if kind == 'video' else len(tracks))
    tracks.insert(len(tracks) if kind == 'text' else where, lane)
    return lane


def insert_room(tracks, items, first, at, linked, affected):
    """整组选区只吸附一次。先给副本让位，避免字幕仍留在鼠标原来的落点。"""
    main = next((t for t in tracks if t.get('main') and not t.get('locked')), None)
    if not main:
        return at
    selected = [i['clip'] for i in items if i['trackId'] == main['id'] and i['kind'] == main['kind']]
    if not selected:
        return at
    lead = selected[0]['start'] - first
    clips = main['clips']
    index = sum(c['start'] + c['duration'] / 2 <= at + lead for c in clips)
    left = clips[index - 1] if index else None
    seam = r6(left['start'] + left['duration']) if left else 0
    at = r6(max(0, seam - lead))
    if index == len(clips):
        return at
    # 保留原有空隙和所选片段之间的相对位置。锁定轨道不参加联动。
    shift = r6(at + max(c['start'] + c['duration'] for c in selected) - first - seam)
    spans = [(c['start'], c['start'] + c['duration']) for c in clips[index:]]
    displaced = []
    for t in tracks:
        if t.get('locked') or (t is not main and not linked):
            continue
        for c in (clips[index:] if t is main else t['clips']):
            if t is not main and not any(a - EPS <= c['start'] < b - EPS for a, b in spans):
                continue
            c['start'] = r6(c['start'] + shift)
            if c['start'] + c['duration'] > LONGEST:
                raise Bad('粘贴后时间线太长，这次没有粘贴。')
            affected.add(t['id'])
        # 原来落在主轨空隙里的声音不联动。和移动后的片段冲突时另找同类轨道。
        if t is not main and t['id'] in affected:
            keep, conflicts = [], []
            for c in sorted(t['clips'], key=lambda x: x['start']):
                if keep and keep[-1]['start'] + keep[-1]['duration'] > c['start'] + EPS:
                    conflicts.append(c)
                else:
                    keep.append(c)
            t['clips'] = keep
            displaced.extend((t, c) for c in conflicts)
    for t, c in displaced:
        affected.add(put_copy(tracks, t['kind'], t['id'], c)['id'])
    return at


def copy_clips(doc, items, at, magnet=False, linked=False):
    """接受窗口的剪贴板快照或命令选区。原片段和原组号不变。"""
    if not items or not finite(at) or at < 0:
        raise Bad('先选片段，再用 --at 写粘贴到全片的第几秒。')
    if linked and not magnet:
        raise Bad('要联动跟随主轨的片段，请同时写 --magnet --linked。')
    for item in items:
        c = item['clip']
        if (item['kind'] not in KIND or not finite(c['start']) or c['start'] < 0
                or not finite(c['duration']) or c['duration'] <= 0):
            raise Bad('这组片段的类型或时间不对。请重新选择。')
    items = sorted(items, key=lambda i: i['clip']['start'])
    tracks = deepcopy(doc['tracks'])
    fresh = reserve_ids(doc)
    first = items[0]['clip']['start']
    affected, made, groups = set(), [], {}
    if magnet:
        at = insert_room(tracks, items, first, at, linked, affected)
    for item in items:
        old = item['clip'].get('group')
        if old:
            if old not in groups:
                groups[old] = None
            elif not groups[old]:
                groups[old] = fresh('g_')
    for item in items:
        c = deepcopy(item['clip'])
        c['id'] = fresh('c_')
        c['start'] = r6(at + (c['start'] - first))
        group = groups.get(c.pop('group', None))
        if group:
            c['group'] = group
        dest = put_copy(tracks, item['kind'], item['trackId'], c)
        affected.add(dest['id'])
        made.append(c['id'])
    return dict(tracks=tracks, affected=[t['id'] for t in tracks if t['id'] in affected], made=made)


def cmd_copy(work, me, argv):
    p = parser('copy')
    p.add_argument('--cut', action='store_true')
    p.add_argument('ids', nargs='+')
    p.add_argument('--at', required=True)
    p.add_argument('--magnet', action='store_true')
    p.add_argument('--linked', action='store_true')
    a = p.parse_args(argv)
    if len(set(a.ids)) != len(a.ids):
        raise Bad('同一片段的编号只写一次。')
    name, _, _ = episode(work, a.episode)
    def plan(doc):
        after = remove_selection(doc, a.ids, a.magnet, a.linked) if a.cut else doc
        at = (max((c['start'] + c['duration'] for t in after['tracks'] for c in t['clips']), default=0)
              if a.at == 'end' else number(a.at, '--at'))
        if a.cut:
            items = after['items']
        else:
            items = []
            for cid in a.ids:
                track, clip = clip_of(doc, cid)
                items.append(dict(kind=track['kind'], trackId=track['id'], clip=clip))
        result = copy_clips(after, items, at, a.magnet, a.linked)
        if a.cut:
            result['affected'] = list(dict.fromkeys(after['affected'] + result['affected']))
        made = result['made']
        what = ('剪切并' if a.cut else '') + f'粘贴了 {len(made)} 个片段'
        first_track, first_copy = clip_of(result, made[0])
        def apply(d):
            d['tracks'] = result['tracks']
        def say(d):
            return what + '。' + ''.join(placed(d, i) for i in made) + rev(d) + f'用 cut show "{name}" 核对。'
        return dict(what=what, track=first_track['id'], tracks=result['affected'], clip=made[0],
                    at=first_copy['start'], dur=first_copy['duration'], apply=apply, say=say)
    return step(work, me, name, 'copy', plan, a.why, a.force, near=dict(clip=a.ids[0]))


def selection_edit(doc, action, ids):
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids):
        raise Bad('请用 cut show 查看片段编号，每个编号只写一次。')
    if action not in ('group', 'ungroup', 'detach'):
        raise Bad('支持 group、ungroup 和 detach。')
    # 先在副本上试完所有片段。锁定、无声或找不到编号都不能只改一半。
    d = dict(tracks=deepcopy(doc['tracks']), media=doc.get('media') or {})
    pairs = [clip_of(d, i) for i in ids]
    fresh = reserve_ids(d)
    if action in ('group', 'ungroup'):
        old = {c['group'] for _, c in pairs if c.get('group')}
        if action == 'ungroup' and not old:
            raise SelectionLimit('选中的片段没有组合')
        selected = set(ids)
        pairs = [(t, c) for t in d['tracks'] for c in t['clips'] if c['id'] in selected or c.get('group') in old]
        if action == 'group' and len(pairs) < 2:
            raise SelectionLimit('选两个以上的片段再组合')
    if any(t.get('locked') for t, _ in pairs):
        raise SelectionLimit('选中了锁定轨道上的片段，时间线没有改动。解锁轨道后再试。')
    affected = list(dict.fromkeys(t['id'] for t, _ in pairs))
    made = []
    if action == 'detach':
        for track, clip in pairs:
            target, sound = separate_sound(d, track, clip, fresh)
            if target['id'] not in affected:
                affected.append(target['id'])
            made.append(sound['id'])
    else:
        group = fresh('g_') if action == 'group' else None
        for _, clip in pairs:
            if group:
                clip['group'] = group
            else:
                clip.pop('group', None)
    return dict(tracks=d['tracks'], affected=affected, count=len(pairs), made=made)


def cmd_selection(work, me, argv, action):
    p = parser(action)
    p.add_argument('ids', nargs='+')
    a = p.parse_args(argv)
    name, _, _ = episode(work, a.episode)

    def plan(doc):
        result = selection_edit(doc, action, a.ids)
        track, clip = clip_of(doc, a.ids[0])
        what = {'group': f'组合了 {result["count"]} 个片段', 'ungroup': '取消了组合', 'detach': '分离了音频'}[action]
        def apply(d):
            d['tracks'] = result['tracks']
        def say(d):
            detail = ''
            if result['made']:
                detail = ''.join(placed(d, k) for k in result['made']) + '原画面片段已静音。'
            return what + '。' + detail + rev(d) + f'用 cut show "{name}" 核对。'
        return dict(what=what, track=track['id'], tracks=result['affected'], clip=clip['id'],
                    at=clip['start'], dur=clip['duration'], apply=apply, say=say)
    return step(work, me, name, action, plan, a.why, a.force, near=dict(clip=a.ids[0]))


def edit_marker(markers, action, at, label=None):
    """只处理标记。窗口用播放头所在帧，命令用全片秒数。"""
    if not finite(at) or at < 0:
        raise Bad('标记的位置要写非负秒数。')
    if not isinstance(markers, list) or any(not isinstance(m, dict) or not finite(m.get('t')) for m in markers):
        raise Bad('已有标记的时间不对。请先核对时间线。')
    if action == 'rename' and label is None:
        raise Bad('请用 --label 指定标记名。')
    if action == 'remove' and label is not None:
        raise Bad('删除只需指定 --at，不要同时写 --label。')
    if label is not None and (not isinstance(label, str) or len(label) > 80 or '\n' in label or '\r' in label):
        raise Bad('标记名请用一行，最多 80 个字。')
    at = r6(at)
    hits = [m for m in markers if abs(m['t'] - at) < .001]
    if len(hits) > 1:
        raise Bad('这个位置有多个标记，无法确定要改哪一个。请先核对时间线。')
    if action == 'add' and hits:
        raise Bad('这里已经有标记。请用 cut mark 集名 rename --at 秒数 --label 新名字。')
    if action in ('rename', 'remove') and not hits:
        raise Bad('这里没有标记。请用 cut show 集名 看标记时间。')
    name = (label or '').strip()
    items = list(markers)
    if action == 'add':
        items.append(dict(t=at, label=name))
    elif action == 'rename':
        items[items.index(hits[0])] = dict(hits[0], label=name)
    elif action == 'remove':
        items.remove(hits[0])
    else:
        raise Bad('可用 add、rename 或 remove。')
    return sorted(items, key=lambda m: m['t'])


RATIOS = ('16:9', '9:16', '1:1', '4:3', '3:4', '21:9')


def edit_canvas(current, changes):
    """只改画布。窗口和命令的比例、帧率、底色都在这里校验。"""
    if not isinstance(current, dict) or not isinstance(changes, dict) or not changes:
        raise Bad('请选择比例、分辨率、帧率或底色。比如 cut canvas 第1集 --ratio 9:16。')
    if changes.keys() - {'ratio', 'size', 'fps', 'background', 'fill'} or not all(
            isinstance(v, str) and 0 < len(v.strip()) <= 64 for v in changes.values()):
        raise Bad('请填写有效的画布设置。用 cut canvas -h 查看写法。')
    if 'ratio' in changes and 'size' in changes:
        raise Bad('画布比例和分辨率选一种。比如 --ratio 9:16 或 --size 1080x1920。')
    cv = dict(current)
    if 'size' in changes:
        cv['width'], cv['height'] = canvas_size(changes['size'])
    if 'ratio' in changes:
        ratio = changes['ratio'].strip()
        if ratio not in RATIOS:
            raise Bad('比例可选 ' + '、'.join(RATIOS) + '。其他比例请用 --size 宽x高。')
        width, height = cv.get('width', 1920), cv.get('height', 1080)
        if not all(finite(n) and 16 <= n <= 8192 and n == int(n) for n in (width, height)):
            raise Bad('原画布尺寸不完整。请直接指定分辨率，比如 --size 1080x1920。')
        a, b = map(int, ratio.split(':'))
        long = int(max(width, height))
        short = int(long * min(a, b) / max(a, b) / 2 + .5) * 2
        if short < 16:
            raise Bad('按这个比例换算后短边不足 16 像素，请先调大分辨率。')
        cv['width'], cv['height'] = (long, short) if a >= b else (short, long)
    if 'fps' in changes:
        cv['fps'] = canvas_fps(changes['fps'])
    if 'background' in changes:
        color = changes['background'].strip().lower()
        if not re.fullmatch('#[0-9a-f]{6}', color):
            raise Bad('底色要写成六位颜色值，比如 --background "#233044"。')
        cv['background'] = color
    if 'fill' in changes:   # 背景填充：素材路径在 cmd_canvas 里先核过
        cv.pop('fill', None)
        cv.update(picture_facts.fill_value(changes['fill']))
    return cv


def cmd_canvas(work, me, argv):
    p = parser('canvas')
    for key in ('size', 'ratio', 'fps', 'background', 'fill'):
        p.add_argument('--' + key)
    a = p.parse_args(argv)
    name, _, _ = episode(work, a.episode)
    changes = {k: v for k, v in vars(a).items() if k in ('size', 'ratio', 'fps', 'background', 'fill') and v is not None}
    fill_media = picture_facts.fill_media(work, changes.get('fill'))
    if fill_media:
        changes['fill'] = fill_media[0]

    def plan(doc):
        cv = edit_canvas(doc['canvas'], changes)
        desc = fill('cut.canvas', {'宽': cv.get('width', 1920), '高': cv.get('height', 1080), '帧率': sec(cv.get('fps', 30))})
        label = '画布参数已更新。' + desc + '，底色 ' + str(cv.get('background', '#000000'))
        same = cv == doc['canvas']
        if fill_media:
            remember(doc, fill_media[0], fill_media[1])
        facts = picture_facts.fill_note(doc, cv, lambda rel: known(doc, rel)) if 'fill' in changes else ''
        def apply(d):
            if fill_media:
                remember(d, fill_media[0], fill_media[1])
            return d.update(canvas=cv)
        return dict(what=label, tracks=[], unchanged=same, apply=apply,
                    say=lambda d: ('画布已经符合要求，没有重复保存。' if same else '已更新画布，剪点和片段时长不变。')
                    + desc + '，底色 ' + str(cv.get('background', '#000000')) + '。' + facts + rev(d) + f'用 cut show "{name}" 核对。')
    return step(work, me, name, 'canvas', plan, a.why, a.force)


def cmd_mark(work, me, argv):
    p = parser('mark')
    p.add_argument('action', choices=('add', 'rename', 'remove'))
    p.add_argument('--at', required=True)
    p.add_argument('--label')
    a = p.parse_args(argv)
    name, _, _ = episode(work, a.episode)
    at = number(a.at, '--at')
    action = {'add': '添加标记', 'rename': '重命名标记', 'remove': '删除标记'}[a.action]

    def plan(doc):
        markers = edit_marker(doc.get('markers', []), a.action, at, a.label)
        def apply(d):
            d['markers'] = markers
        return dict(what=action, tracks=[], at=at, apply=apply,
                    say=lambda d: f'已在 {r6(at)} 秒{action}，现在有 {len(markers)} 个标记。'
                    + rev(d) + f'用 cut show "{name}" 核对。')
    return step(work, me, name, 'mark', plan, a.why, a.force)


def track_visibility(track, action):
    if track.get('kind') not in ('video', 'text'):
        raise Bad('声音轨请用 cut track 集名 mute 轨号 关闭声音，或用 unmute 恢复。')
    if action not in ('hide', 'show'):
        raise Bad('请用 hide 隐藏或 show 显示。')
    return dict(hidden=action == 'hide')


def track_edit(doc, action, target, title):
    """新建和改名的窗口与命令入口都从这里取得轨号和名称。"""
    if not isinstance(title, str) or not isinstance(target, str):
        raise Bad('轨道和名字都要用文字。')
    title = title.strip()[:40]
    if action == 'add':
        if target not in KIND:
            raise Bad('加轨写 cut track 集名 add video（画面）、audio（音频）或 text（文字）。')
        n = 1
        while any(t.get('id') == f'{target[0]}{n}' for t in doc['tracks']):
            n += 1
        # 手动建立的空轨留给后续素材。拖动时临时生成的空轨由窗口照旧整理。
        track = dict(id=f'{target[0]}{n}', kind=target, name=title, muted=False, hidden=False,
                     locked=False, keep_empty=True, clips=[])
        if target == 'video' and not any(t.get('kind') == 'video' for t in doc['tracks']):
            track['main'] = True
        return track
    if action == 'rename' and title:
        track = track_of(doc, target)
        open_track(track)
        return dict(track, name=title, keep_empty=True)
    raise Bad('请选择轨道，写好新名字。')


def timeline_preview(edit, work=None):
    """窗口只传当前内容的副本。提交、版本冲突和撤销仍由剪辑页处理。"""
    try:
        if edit['style'] == 'trackEdit':
            return dict(track=track_edit(edit['doc'], edit['action'], edit['target'], edit['title']))
        if edit['style'] == 'canvas':
            try:
                return dict(canvas=edit_canvas(edit['canvas'], edit['changes']))
            except Bad as error:
                msg = str(error)
                issue = 'canvasSizeBad' if msg.startswith('--size') else 'canvasFpsBad' if msg.startswith('--fps') else None
                return dict(message=msg, issue=issue)
        if edit['style'] == 'singleKey':
            try:
                return edit_key(edit['doc'], edit['ids'], edit['prop'], edit['at'], remove=edit['remove'], window=True)
            except Bad as error:
                return dict(message=str(error))
        if edit['style'] == 'freeze':
            try:
                return freeze_at(edit['doc'], edit['id'], edit['at'], 3, edit['linked'])
            except Bad as error:
                return dict(message=str(error))
        if edit['style'] == 'subtitlePreview':
            try:
                return subtitle_preview(edit)
            except Bad as error:
                return dict(message=str(error))
        if edit['style'] == 'voiceTrim':
            try:
                return voice_sync.window_trim(edit)
            except Bad as error:
                return dict(message=str(error))
        if edit['style'] == 'swapClip':
            return single_swap_preview(edit, work)
        if edit['style'] == 'moveClips':
            return move_clips(edit['doc'], edit['ids'], edit['at'], edit.get('target') or '',
                              edit['magnet'], edit['linked'], True)
        if edit['style'] == 'removeClips':
            try:
                doc = edit['doc']
                selection = remove_selection(doc, edit['ids'], edit['magnet'], edit['linked'])
                risks, _ = voice_guard.describe(doc, dict(doc, tracks=selection['tracks']), selection['affected'])
                if risks:
                    selection['warning'] = ''.join(risks)
                return selection
            except Bad as error:
                return dict(message=str(error))
        if edit['style'] == 'copyClips':
            return copy_clips(edit['doc'], edit['items'], edit['at'], edit['magnet'], edit['linked'])
        if edit['style'] == 'selection':
            return selection_edit(edit['doc'], edit['action'], edit['ids'])
        if edit['style'] == 'marker':
            return dict(markers=edit_marker(edit['markers'], edit['action'], edit['at'], edit.get('label')))
        if edit['style'] == 'visibility':
            return track_visibility(edit['track'], edit['action'])
    except SelectionLimit as err:
        return dict(message=str(err))
    except (Bad, TypeError, AttributeError, KeyError, ValueError):
        pass
    return dict(message='选中的片段不支持这个操作，时间线没有改动。')


def cmd_track(work, me, argv, *, batch=None):
    if argv[1:2] and argv[1].lower() in ('lock', 'unlock'):   # 锁轨
        from . import ui_ops
        return ui_ops.track_lock(work, me, argv)
    if argv[1:2] and argv[1].lower() in ('remove', 'delete', 'del', 'rm', 'drop', '删', '删除'):   # 等两次：cut track 集名 remove a3
        which = argv[2] if len(argv) > 2 else '轨号'
        raise Bad(f'cut 没有删轨这一条，空轨留着不影响成片。要这条轨不出声：cut track {argv[0]} mute {which}；要清掉上面的片段：照单子 cut add {argv[0]} --rows 单子 --track {which} --replace，'
                  f'或者 cut show {argv[0]} {which} 看编号再一段段 cut rm。')
    p = parser('track')
    p.add_argument('action', choices=('add', 'rename', 'mute', 'unmute', 'hide', 'show'))
    p.add_argument('what')
    p.add_argument('label', nargs='?', default='')
    p.add_argument('--name', default='')
    a = p.parse_args(argv)
    name, _, _ = episode(work, a.episode)

    if a.action == 'add':
        def plan(doc):
            track = track_edit(doc, 'add', a.what, a.name or a.label)
            tid, title = track['id'], track['name']
            kind = fill(f'cut.track_kind_{a.what}')
            what = fill('cut.track_add', {'种类': kind, '轨名': title}) if title else fill('cut.track_add_plain', {'种类': kind})
            return dict(what=what, track=tid, tracks=[tid],
                        apply=lambda d: d['tracks'].append(track), say=lambda d: f'加好了 {tid}' + (f'「{title}」' if title else '') + '，这条轨归你用。' + rev(d))
        return step(work, me, name, 'track', plan, a.why, a.force, batch=batch)   # 混合编辑里加轨（anim put 叠加层上面没有空轨时先加一条再放）
    if a.action in ('hide', 'show'):
        if a.name or a.label:
            raise Bad('整轨显隐只要一个轨号。用 cut show 集名 查看轨号。')

        def plan(doc):
            track = track_of(doc, a.what)
            props = track_visibility(track, a.action)
            what, undo = ('隐藏这条轨', 'show') if props['hidden'] else ('显示这条轨', 'hide')
            def apply(d):
                track.update(props)
            return dict(what=what, track=track['id'], tracks=[track['id']], apply=apply,
                        say=lambda d: f'{label(track)} 已{"隐藏" if props["hidden"] else "显示"}，声音不变。'
                        + rev(d) + f'用 cut track "{name}" {undo} {track["id"]} 恢复。')
        return step(work, me, name, 'track', plan, a.why, a.force)
    if a.action in ('mute', 'unmute'):   # 整条轨的声音：卡点混剪画面原声要全关，cut set 不认轨号
        on = a.action == 'mute'

        def plan(doc):
            t = track_of(doc, a.what)
            if t['kind'] == 'text':
                raise Bad(f'{label(t)} 是文字轨，没有声音。关原声写画面轨或声音轨的编号（cut show 看）。')

            def apply(d):
                track_of(d, t['id'])['muted'] = on

            def say(d):
                if on:
                    return f'{label(t)} 整条轨的声音关了，片段和各自的音量都没动，成片里这条轨不出声；要开回来写 cut track {name} unmute {t["id"]}。' + rev(d)
                return f'{label(t)} 整条轨的声音开回来了。' + rev(d)
            return dict(what=fill('cut.set', {'片段': lane(t), '改了哪些': fill('attr.volume')}), track=t['id'], tracks=[t['id']], apply=apply, say=say)
        return step(work, me, name, 'track', plan, a.why, a.force)
    title = (a.label or a.name).strip()[:40]
    if not title:
        raise Bad(f'新名字写在后面：cut track {name} rename {a.what} 新名字。')

    def plan(doc):
        t = track_of(doc, a.what)

        changed = track_edit(doc, 'rename', t['id'], title)

        def apply(d):
            track_of(d, t['id']).update(changed)
        return dict(what=fill('cut.track_rename', {'轨道': lane(t), '轨名': title}), track=t['id'], tracks=[t['id']], apply=apply, say=lambda d: f'改好了：{a.what} 现在叫「{title}」。' + rev(d))
    return step(work, me, name, 'track', plan, a.why, a.force)


VOICE = re.compile(r'口播|旁白|配音|人声|解说|讲解|主讲|对白|voice|\bvo\b|narrat|speech|dialog', re.I)


def audible(doc, t, c):
    """这个片段在成片里有没有声音可听：声音片段，或者带声音的画面片段（原声）；隐藏的、静音轨上的、音量 0 的、图片定格纯色没有声音的不算。"""
    if t.get('kind') not in ('audio', 'video') or t.get('muted') or c.get('hidden'):
        return False
    if t['kind'] == 'video':
        info = known(doc, c.get('media')) or {}
        if c.get('solid') or c.get('freeze') or not c.get('media') or media_kind(c['media']) == 'image' or info.get('has_audio') is False or info.get('kind') == 'image':
            return False
    return not (c.get('volume', 1) == 0 and not (c.get('keys') or {}).get('volume'))


def lanes_of(doc, text, what):
    """逗号隔开的几条轨（写编号，也认轨名），文字轨没有声音不收。"""
    out = []
    for given in [x.strip() for x in str(text).split(',') if x.strip()]:
        t = track_of(doc, given)
        if t['kind'] == 'text':
            raise Bad(f'{label(t)} 是文字轨，没有声音，{what}要写声音轨或画面轨（cut show 看编号）。')
        if t not in out:
            out.append(t)
    return out


def voice_lanes(doc):
    """没写 --under 时找口播轨：名字里带口播、旁白、配音、人声、解说、voice 这类字，并且上面有有声的片段。找不到就照实说。"""
    found = [t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') != 'text' and VOICE.search(str(t.get('name') or '')) and any(audible(doc, t, c) for c in t['clips'])]
    if found:
        return found
    have = '、'.join(label(t) for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') != 'text' and any(audible(doc, t, c) for c in t['clips'])) or '没有有声音的轨'
    raise Bad(f'没找到口播轨：轨的名字里要带「口播」「旁白」「配音」之类的字，上面还要有声音片段。现有有声的轨：{have}。'
              '口播在哪条轨就用 --under 写出来，例：cut duck 集名 a1 --under a2（把 a1 压在 a2 的口播下面），不写要压的轨就是除口播以外所有有声的轨。')


def duck_windows(spans, ramp_s, lead, bridge):
    """口播有声的时段 spans 合并（空档不到 bridge 秒的不抬回），每一段回 (开始往下压, 压到底, 开始抬回, 抬回到头)。"""
    merged = []
    for s, e in sorted(spans):
        if merged and s - merged[-1][1] < bridge:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s - lead - ramp_s, s - lead, e + lead, e + lead + ramp_s) for s, e in merged]


def duck_keys(windows, base, low, c0, dur):
    """一个片段（时间线上 c0 秒开始、长 dur）里的音量关键帧：压低和抬回的斜坡写 in_out（按分贝走），平的那段匀速；片段头尾落在斜坡中间就照样分成两截。"""
    seq = []
    for d0, d1, u0, u1 in windows:
        for t, v, c in ((d0, base, 'in_out'), (d1, low, 'linear'), (u0, low, 'in_out'), (u1, base, 'linear')):
            if seq and abs(seq[-1][0] - (t - c0)) < EPS and abs(seq[-1][1] - v) < 1e-9:
                seq.pop()   # 前一个窗口抬回到头的那一点，正好是后一个窗口开始往下压的那一点
            seq.append(kl(t - c0, v, c))
    if seq[0][0] < -EPS:
        seq = keys_after(seq, 0, 'volume')
    if seq[-1][0] > dur + EPS:
        seq = keys_before(seq, dur, 'volume')
    return seq


def cmd_duck(work, me, argv):
    p = parser('duck')
    p.add_argument('target', nargs='?', default='')
    p.add_argument('--under', default='')
    p.add_argument('--db', default='-16')
    p.add_argument('--ramp', default='0.4')
    p.add_argument('--lead', default='0.2')
    p.add_argument('--hold', default='0.6')
    p.add_argument('--replace', action='store_true')
    a = p.parse_args(argv)
    name, rel, path = episode(work, a.episode)
    plan = duck_plan(a, name, work)
    try:   # 几个 GB 的录音核对一遍要几十秒：先读好再去拿锁，别人这段时间照样能改这一集
        doc = load_doc(path, rel)
        talk_rows(work, doc, lanes_of(doc, a.under, '--under ') if a.under else voice_lanes(doc))
    except (Bad, OSError):   # 集读不了、轨写得不对：下面拿了锁照旧说
        pass
    return step(work, me, name, 'duck', plan, a.why, a.force, near=dict(track=(a.target.split(',')[0] if a.target else None) or None))


def duck_plan(a, name, work=None):
    db, ramp_s, lead, hold = number(a.db, '--db'), number(a.ramp, '--ramp'), number(a.lead, '--lead'), number(a.hold, '--hold')
    if not -60 <= db < 0:
        raise Bad(f'--db 写要压低多少分贝，是个负数，-60 到 -1 之间，比如 -16（你写的是 {a.db}）。')
    if not 0.05 <= ramp_s <= 5:
        raise Bad(f'--ramp 是压低和抬回各用几秒（斜坡长度），0.05 到 5 之间，比如 0.4（你写的是 {a.ramp}）。')
    if not 0 <= lead <= 5 or not 0 <= hold <= 30:
        raise Bad(f'--lead 是口播开口前几秒已经压到底，0 到 5 之间，比如 0.2；--hold 是两段口播中间空不到几秒就不抬回，0 到 30 之间，比如 0.6（你写的是 {a.lead}、{a.hold}）。')

    def plan(doc):
        under = lanes_of(doc, a.under, '--under ') if a.under else voice_lanes(doc)
        ids = {t['id'] for t in under}
        aim = lanes_of(doc, a.target, '') if a.target else [t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') != 'text' and t['id'] not in ids and any(audible(doc, t, c) for c in t['clips'])]
        if ids & {t['id'] for t in aim}:
            raise Bad(f'{"、".join(sorted(ids & {t["id"] for t in aim}))} 既是口播轨又是要压的轨。口播轨用 --under 写，要压的轨写别的，例：cut duck {name} a1 --under a2。')
        if not aim:
            raise Bad(f'除了口播轨 {"、".join(sorted(ids))}，这一集没有别的有声音的轨，没有可压的。先把配乐、原声放上轨再压。')
        spans = duck_spans(talk_rows(work, doc, under))
        if not spans:
            raise Bad(f'口播轨 {"、".join(label(t) for t in under)} 上没有有声音的片段，不知道口播在哪。')
        bridge = max(hold, 2 * (lead + ramp_s))   # 空档比两头的斜坡加起来还短，抬不回去，也算连着
        windows = duck_windows(spans, ramp_s, lead, bridge)
        factor = 10 ** (db / 20)
        changes, blocked, skipped = [], [], 0
        for t in aim:
            for c in t['clips']:
                if not audible(doc, t, c):
                    continue
                c0, c1 = c['start'], c['start'] + c['duration']
                if not any(w[0] < c1 - EPS and w[3] > c0 + EPS for w in windows):
                    skipped += 1
                    continue
                if (c.get('keys') or {}).get('volume') and not a.replace:
                    blocked.append(c['id'])
                    continue
                base = c['volume'] if finite(c.get('volume')) else 1.0
                changes.append((t, c, duck_keys(windows, r6(base), r6(base * factor), c0, c['duration'])))
        if blocked:
            raise Bad(f'{"、".join(blocked[:8])}{f" 等 {len(blocked)} 个" if len(blocked) > 8 else ""}片段已经有音量关键帧，没有改（怕盖掉你或用户打好的）。'
                      f'要盖掉就加 --replace，例：cut duck {name}{" " + a.target if a.target else ""}{" --under " + a.under if a.under else ""} --replace。')
        if not changes:
            raise Bad(f'要压的轨上没有和口播（{"、".join(f"{sec(s)}到{sec(e)}秒" for s, e in spans[:4])}{"…" if len(spans) > 4 else ""}）重叠的有声片段，没有改。')
        changed = list(dict.fromkeys(t['id'] for t, _, _ in changes))
        lanes = [t for t in doc['tracks'] if t.get('id') in changed]

        def apply(d):
            for _, c, seq in changes:
                tt, cc = clip_of(d, c['id'])
                cc['keys'] = {**(cc.get('keys') or {}), 'volume': seq}

        def say(d):
            talk = '、'.join(f'{sec(w[1] + lead)}到{sec(w[2] - lead)}秒' for w in windows[:6]) + ('…' if len(windows) > 6 else '')
            return (f'压好了：{len(changes)} 个片段（{"、".join(c["id"] for _, c, _ in changes[:10])}{"…" if len(changes) > 10 else ""}，在 {"、".join(changed)}）写了音量关键帧，'
                    f'口播（{"、".join(sorted(ids))}）有声的 {len(windows)} 段（{talk}）里压低 {sec(-db)} 分贝，口播前 {sec(lead)} 秒已压到底，斜坡 {sec(ramp_s)} 秒，'
                    f'口播停后 {sec(lead)} 秒起抬回；空档不到 {sec(bridge)} 秒的不抬回。' + (f'另有 {skipped} 个片段和口播不重叠，没动。' if skipped else '') + rev(d))
        return dict(what=fill('cut.set', {'片段': '、'.join(lane(t) for t in lanes), '改了哪些': fill('attr.volume')}), track=changed[0], clip=None,
                    at=r6(max(0.0, windows[0][0])), dur=r6(windows[-1][3] - max(0.0, windows[0][0])), tracks=changed, apply=apply, say=say, affected=[c['id'] for _, c, _ in changes], skipped=skipped)
    return plan


TALK_REST = 3.0       # 一句和一句之间空不到几秒，压音乐时当成连着说（刚抬起来又要压，听着一起一伏）


def talk_words(work, medias):
    """{素材: [(句号, 开始, 结束, 词), …]}：转写过、逐词表对得上的录音才有。转写以后录音换过、表里缺了整句的、声音比画面晚开始的（逐词表从有声处数起，会差一截）不算。"""
    from . import word_files
    about, out = {}, {}
    try:
        table = material_words(work, about=about)
    except (Bad, OSError, ValueError):
        return out
    for m in dict.fromkeys(medias) if table else ():
        try:
            src = words_source(work, m, table)
            rows = table.get(src) or ()
            heard = {r[0] for r in rows}
            if (heard and heard == set(range(1, max(heard) + 1)) and not late_sound(media_path(work, m)[1])   # 句号从 1 起一句不缺：缺的那句没有词的时间
                    and word_files.transcribed(work, src, about[src])):   # 大录音要整份读，放在最后比
                out[m] = rows
        except (Bad, OSError, ValueError):
            continue
    return out


def late_sound(path):
    """声音比文件开头晚 0.1 秒以上才开始，或者量不出来。"""
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=start_time:format=start_time', '-of', 'json', str(path)],
                              capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
        data = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
        first = float((data.get('format') or {}).get('start_time') or 0)
        return float(data['streams'][0].get('start_time') or 0) - first > 0.1
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
        return True


def talk_times(c, rows):
    """这一段口播在说话的时段 [(从, 到)…]（时间线上的秒数），照逐词表。没有逐词表、倒放的、一个词都没落在这一段里的，都算整段在说。"""
    c0, inn, speed = float(c['start']), float(c.get('in', 0) or 0), float(c.get('speed', 1) or 1)
    end = inn + float(c['duration']) * speed
    rows = [] if c.get('reverse') else [(a, max(b, a + 0.1)) for _, a, b, _ in rows or ()]   # 起止写成一样的词也占一点时间
    out = [(c0 + (max(a, inn) - inn) / speed, c0 + (min(b, end) - inn) / speed) for a, b in rows if b > inn and a < end]
    return out or [(c0, c0 + float(c['duration']))]


def talk_rows(work, doc, voice):
    """口播轨上每个有声片段和它在说话的时段：[(片段, talk_times 的结果)]。"""
    clips = [c for t in voice for c in t['clips'] if audible(doc, t, c)]
    words = talk_words(work, [str(c['media']).replace('\\', '/') for c in clips if c.get('media')]) if work else {}
    return [(c, talk_times(c, words.get(str(c.get('media')).replace('\\', '/')))) for c in clips]


def duck_spans(rows):
    """压音乐用的说话时段。两句之间空不到 TALK_REST 秒的，中间有口播片段盖着的部分也算在说，音乐不会一句一抬。"""
    talk = sorted((r6(s), r6(e)) for _, times in rows for s, e in times)
    out, end = list(talk), None
    for s, e in talk:
        if end is not None and 0 < r6(s - end) < TALK_REST:
            out += [(max(end, c['start']), min(s, c['start'] + c['duration'])) for c, _ in rows if c['start'] < s and c['start'] + c['duration'] > end]
        end = e if end is None else max(end, e)
    return out


def only_talk(work, doc, voice, energy):
    """口播的能量（每 MIX_STEP 一格）里，照逐词表没人说话的那几格归零：停顿里的现场声不算口播。没有逐词表的一格不动。"""
    said = {k for s, e in duck_spans(talk_rows(work, doc, voice)) for k in range(math.floor(s / MIX_STEP + EPS), math.ceil(e / MIX_STEP - EPS))}
    return [x if k in said else 0.0 for k, x in enumerate(energy)]


MIX_STEP = 0.1        # cut mix 每隔几秒看一次（ebur128 的瞬时响度也是每 0.1 秒一个）
TALK_FLOOR = -45.0    # 口播这一刻的瞬时响度高过它才算在说话
MIX_GOOD = (12, 25)   # 口播说话时比其余声音高这么多 dB 之间算合适：听得清，配乐又不空
MIX_CLOSE = 8         # 差不到这么多、连着 1 秒以上的，单独点出来


def momentary(mpath, cancelled=None):
    """一个素材的瞬时响度（ebur128 的 M，0.4 秒一窗，每 0.1 秒一个），[LUFS…]，第 k 个是第 k×0.1 秒结束的那一窗；没有声音或量不出回 None。"""
    exe = shutil.which('ffmpeg')
    if not exe:
        return None
    try:
        args = [exe, '-v', 'info', '-nostdin', '-nostats', '-vn', '-sn', '-dn', '-dts_delta_threshold', '1000000', '-i', str(mpath),
                '-map', '0:a:0', '-af', 'ebur128=framelog=info', '-f', 'null', '-']
        with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=HIDE, stdin=subprocess.DEVNULL) as proc:
            until = time.monotonic() + 900
            while True:
                try:
                    _, log = proc.communicate(timeout=.25 if cancelled else 900)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= until or cancelled and cancelled():
                        proc.kill()
                        proc.communicate()
                        return None
            if proc.returncode:
                return None
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.findall(r'\bt:\s*[\d.]+\s+TARGET: *-?\d+ LUFS +M: *(-?[\d.]+|-?inf|nan)', log.decode('utf-8', 'replace'))
    if not found:
        return None
    return [float(x) if x not in ('inf', '-inf', 'nan') else -120.0 for x in found]


def key_value(seq, t):
    """音量关键帧在片段里第 t 秒的值：两点之间按直线走（斜坡按分贝走的那种这里也按直线估，平的那段是准的）。"""
    pts = sorted((float(k[0]), float(k[1])) for k in seq if isinstance(k, (list, tuple)) and len(k) >= 2)
    if not pts:
        return None
    if t <= pts[0][0]:
        return pts[0][1]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t <= t1:
            return v0 if t1 - t0 < EPS else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return pts[-1][1]


def lane_energy(doc, t, levels, steps):
    """一条轨在时间线上每一格的能量（10 的 LUFS/10 次方，几段叠着就相加）。levels：素材 → momentary 的结果。"""
    out = [0.0] * steps
    for c in t['clips']:
        if not audible(doc, t, c) or not levels.get(c.get('media')):
            continue
        m, speed, inn = levels[c['media']], float(c.get('speed', 1) or 1), float(c.get('in', 0) or 0)
        seq = (c.get('keys') or {}).get('volume')
        base = float(c['volume']) if finite(c.get('volume')) else 1.0
        first, last = max(0, math.ceil(c['start'] / MIX_STEP - EPS)), min(steps, math.floor((c['start'] + c['duration']) / MIX_STEP + EPS))
        for k in range(first, last):
            local = k * MIX_STEP - c['start']
            gain = key_value(seq, local) if seq else base
            if not gain or gain <= 0:
                continue
            at = int(round((inn + local * speed) / MIX_STEP)) + 1   # 那一刻居中的那一窗（M 的窗 0.4 秒，结束在它后面 0.2 秒）
            loud = m[min(len(m) - 1, max(0, at))] + 20 * math.log10(gain)
            out[k] += 10 ** (loud / 10)
    return out


def level(values):
    values = [v for v in values if v > 0]
    return 10 * math.log10(sum(values) / len(values)) if values else None


EVEN_TOL = 1.5      # cut even：和要拉到的响度差不到这么多 dB 的段不动
EVEN_SPREAD = 6.0   # cut mix：口播各段说话时最响和最轻差这么多 dB 以上就点出来
TALK_RANGE = 25.0   # 一段里比它最响的时刻低这么多 dB 以内才算在说话
LOUDEST = 4.0       # 片段音量最大 4 倍（+12 dB）


def measure(work, medias, cancelled=None):
    """几个素材的瞬时响度：回 ({素材: momentary 的结果}, [读不出声音的素材])。只用处理器。"""
    levels, missing = {}, []
    for m in medias:
        if cancelled and cancelled():
            raise Bad('已停止分析音量。')
        try:
            rel, mpath = media_path(work, m)
            if project_entry(work, rel) != mpath or not live.plain_file(mpath):
                raise Bad('请使用项目里独立的普通素材。')
            got = momentary(mpath, cancelled) if cancelled else momentary(mpath)
        except Bad:
            got = None
        if got:
            levels[m] = got
        else:
            missing.append(m)
    return levels, missing


def clip_talk(doc, t, c, levels):
    """一段口播说话时的响度（LUFS，照素材本身的响度和这一段的音量、音量关键帧算）：这一段里比它最响的时刻低 TALK_RANGE 以内、
    又高过 -70 的那些时刻平均。量不出回 None。"""
    m = levels.get(c.get('media'))
    if not m or not audible(doc, t, c):
        return None
    speed, inn = float(c.get('speed', 1) or 1), float(c.get('in', 0) or 0)
    seq = (c.get('keys') or {}).get('volume')
    base = float(c['volume']) if finite(c.get('volume')) else 1.0
    got = []
    for k in range(int(c['duration'] / MIX_STEP + EPS)):
        local = k * MIX_STEP
        gain = key_value(seq, local) if seq else base
        if gain and gain > 0:
            got.append(m[min(len(m) - 1, max(0, int(round((inn + local * speed) / MIX_STEP)) + 1))] + 20 * math.log10(gain))
    got = [x for x in got if x > -70]
    if not got:
        return None
    top = max(got)
    return level([10 ** (x / 10) for x in got if x >= top - TALK_RANGE])


def voice_rows(doc, voice, levels):
    """口播轨上量得出说话声的每一段：[(轨, 片段, 说话时的响度)]，按在时间线上的先后排。"""
    rows = [(t, c, clip_talk(doc, t, c, levels)) for t in voice for c in t['clips'] if isinstance(c, dict)]
    return sorted([r for r in rows if r[2] is not None], key=lambda r: r[1]['start'])


def middle(values):
    v = sorted(values)
    return (v[(len(v) - 1) // 2] + v[len(v) // 2]) / 2


def gap_text(gap):
    return f'最少只高 {gap:.1f} dB' if gap >= 0 else f'最低时比其他声音低 {-gap:.1f} dB'


def mix_levels(work, doc, voice, cancelled=None):
    """按同一刻的音量比较口播和其他声音。时间线没人在说话的地方要断开，不把两句话之间的停顿算进警告。"""
    ids = {t['id'] for t in voice}
    rest = [t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') != 'text' and t['id'] not in ids and any(audible(doc, t, c) for c in t['clips'])]
    length = max([c['start'] + c['duration'] for t in voice + rest for c in t['clips'] if audible(doc, t, c)] or [0])
    if length <= 0:
        raise Bad(f'{"、".join(label(t) for t in voice)} 上没有有声音的片段，量不了。')
    used = list(dict.fromkeys(c['media'] for t in voice + rest for c in t['clips'] if audible(doc, t, c) and c.get('media')))
    if not math.isfinite(length) or length > LONGEST:
        raise Bad('这次没法核对声音，请检查时间线的长度。')
    levels, missing = measure(work, used, cancelled)
    if cancelled and cancelled():
        raise Bad('已停止分析音量。')
    steps = int(math.ceil(length / MIX_STEP))
    talk_e = only_talk(work, doc, voice, [sum(x) for x in zip(*[lane_energy(doc, t, levels, steps) for t in voice])])
    each = {t['id']: lane_energy(doc, t, levels, steps) for t in rest}
    rest_e = [sum(x) for x in zip(*each.values())] if each else [0.0] * steps
    talking = [k for k in range(steps) if talk_e[k] > 0 and 10 * math.log10(talk_e[k]) > TALK_FLOOR]
    v = level([talk_e[k] for k in talking])
    under = level([rest_e[k] for k in talking])
    gap = v - under if under is not None and v is not None else None
    parts = [(t, level([each[t['id']][k] for k in talking])) for t in rest]
    parts = sorted([(t, x) for t, x in parts if x is not None], key=lambda p: -p[1])
    close, run_start = [], None
    quiet = []
    for k in range(steps + 1):
        spoken = k < steps and talk_e[k] > 0 and 10 * math.log10(talk_e[k]) > TALK_FLOOR
        if not spoken and k < steps and rest_e[k] > 0:
            quiet.append(rest_e[k])
        diff = 10 * math.log10(talk_e[k] / rest_e[k]) if spoken and rest_e[k] > 0 else None
        if diff is not None and diff < MIX_CLOSE:
            if run_start is None:
                run_start, worst = k, diff
            worst = min(worst, diff)
        elif run_start is not None:
            if (k - run_start) * MIX_STEP >= 1:
                close.append((run_start * MIX_STEP, k * MIX_STEP, worst))
            run_start = None
    rows = voice_rows(doc, voice, levels)
    spread = max(r[2] for r in rows) - min(r[2] for r in rows) if rows else 0
    return missing, v, under, gap, parts, close, rows, spread, level(quiet)


def mix_preview(folder, doc, selected, cancelled):
    try:
        voice = [t for t in doc['tracks'] if t['id'] in selected and t['kind'] in ('video', 'audio')]
        if not voice or len(voice) != len(selected):
            raise Bad('请选中口播所在的画面或音频轨。')
        result = mix_levels(Path(folder).resolve(strict=True), doc, voice, cancelled)
        missing, v, under, gap, parts, close, _, spread, pause = result
        if v is None:
            raise Bad('没有量到说话声。请检查选中的轨道是否静音，素材能否正常播放。')
        advice = []
        if gap is None:
            advice.append('说话时没有听到其他声音。')
        elif gap < MIX_GOOD[0] or close:
            t = parts[0][0]
            advice.append(f'配乐或原声可能盖住口播。可以选中「{t.get("name") or t["id"]}」上的片段，点「口播时压低」。')
        elif gap > MIX_GOOD[1]:
            advice.append('说话时几乎听不到配乐。如果想保留背景声，可以调高一点。')
        else:
            advice.append('说话声和背景声的音量差合适。')
        if spread >= EVEN_SPREAD:
            advice.append(f'各段口播相差 {spread:.1f} 分贝，可以用「拉齐口播音量」。')
        if missing:
            advice.insert(0, f'有 {len(missing)} 份素材读不出声音，结果只包含能读到的部分。')
        return dict(advice=''.join(advice), voice=v, other=under, gap=gap, pause=pause,
                    ranges=[dict(start=round(a, 1), end=round(b, 1), gap=round(d, 1)) for a, b, d in close])
    except Bad as problem:
        return dict(message=str(problem))
    except (TypeError, KeyError, ValueError, OSError, AttributeError, IndexError, OverflowError):
        return dict(message='没能核对音量。请检查素材和片段。')


def mix_sections(work, doc):
    # 窗口与成员只量当前版本。没装分段分析组件时原有的口播比例仍可用。
    from . import word_files
    try:
        from .mix_windows import timeline_levels
    except ImportError:
        return ['分段响度未核，缺少分段声音分析组件。']
    try:
        word_files.root(work)
        for media in {c.get('media') for t in doc['tracks'] for c in t.get('clips', []) if audible(doc, t, c)}:
            word_files.checked(work, media)
        return timeline_levels(work, doc)
    except (Bad, ValueError, TypeError, OSError, OverflowError, KeyError):
        return ['分段响度未核。请检查各轨的录音是否完整，并用项目内的独立文件。']


def mix_window_preview(folder, edit, cancelled):
    work = Path(folder)
    try:
        doc = saved_timeline(work, edit.get('file'), edit.get('hash'))
        if cancelled():
            return dict(message='分段检查已停止。')
        rows = mix_sections(work, doc)
        saved_timeline(work, edit.get('file'), edit.get('hash'))
        return dict(rows=rows)
    except (Bad, ValueError, TypeError, OSError, RecursionError):
        return dict(message='分段响度未核，请确认已保存这一集，再重新检查。')


def cmd_mix(work, me, argv):
    p = parser('mix')
    p.add_argument('--voice', default='')
    a = p.parse_args(argv)
    name, rel, path = episode(work, a.episode)
    doc = load_doc(path, rel)
    sections = mix_sections(work, doc)
    try:
        voice = lanes_of(doc, a.voice, '--voice ') if a.voice else voice_lanes(doc)
    except Bad:
        have = '、'.join(label(t) for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') != 'text' and any(audible(doc, t, c) for c in t['clips'])) or '没有有声音的轨'
        hint = f'口播比例未核，没找到口播轨。现有有声的轨为 {have}。请指定口播所在的轨，例如 cut mix {name} --voice a2。'
        return '\n'.join([hint, *sections]), 1
    result = mix_levels(work, doc, voice)
    missing, v, under, gap, parts, close, rows, spread, pause = result
    voice_names = '、'.join(label(t) for t in voice)
    head = f'{name} 的声音比例（照素材本身的响度和时间线上的音量、音量关键帧算的，没出片；淡入淡出没算，差一两个 dB 以内）：'
    if v is None:
        lines = [head, f'- 口播比例未核。口播轨 {voice_names} 上量不出说话声（素材读不出声音，或者音量太低）。']
        if missing:
            lines.append('读不出声音的素材：'+'、'.join(missing[:5])+'。')
        return '\n'.join(lines + sections), 0
    lines = [head]
    if under is None:
        lines.append(f'- 口播（{voice_names}）说话时约 {v:.1f} LUFS；说话时没有别的声音（没有配乐、原声，或者都压没了）。')
    else:
        judge = ('合适' if MIX_GOOD[0] <= gap <= MIX_GOOD[1] else '配乐、原声偏响，口播可能被盖住' if gap < MIX_GOOD[0] else '配乐、原声几乎听不见')
        lines.append(f"- 口播（{voice_names}）说话时约 {v:.1f} LUFS；同一时刻其余声音合起来约 {under:.1f} LUFS，{'口播高' if gap >= 0 else '口播低'} {abs(gap):.1f} dB，{judge}"
                     f'（一般 {MIX_GOOD[0]} 到 {MIX_GOOD[1]} dB 之间：听得清，配乐又不空）。')
        if len(parts) > 1:
            lines.append('- 口播说话时其余各条：' + '；'.join(f'{label(t)} 约 {x:.1f} LUFS（比口播低 {v - x:.1f} dB）' for t, x in sorted(parts, key=lambda p: -p[1])) + '。')
        if close:
            lines.append(f'- 这几段口播比其余声音高不到 {MIX_CLOSE} dB，可能听不清：' + '、'.join(f'{sec(round(s, 1))} 到 {sec(round(e, 1))} 秒（{gap_text(d)}）' for s, e, d in close[:6])
                         + ('…' if len(close) > 6 else '') + '。')
        if gap < MIX_GOOD[0] or close:
            loudest = max(parts, key=lambda p: p[1])[0] if parts else None
            factor = 10 ** ((gap - 18) / 20) if gap < MIX_GOOD[0] else None
            lines.append(f'  压低配乐：cut duck {name} --db -20 --replace（口播说话时压低、停了抬回）'
                         + (f'，或者整条调小：cut set {name} {loudest["id"]} volume={max(0.05, round(factor, 2))}（大约让口播高 18 dB）' if loudest and factor else '') + '。改完再量一次。')
        elif gap > MIX_GOOD[1]:
            lines.append('  要听得见配乐就把它调大一点（cut set 集名 轨号 volume=…），或者 cut duck 时 --db 写小一点（比如 -10）。改完再量一次。')
    if spread >= EVEN_SPREAD:   # 各段口播忽大忽小
        mid = middle([r[2] for r in rows])
        off = [r for r in rows if abs(r[2] - mid) >= EVEN_SPREAD / 2]
        lines.append(f'- 口播各段说话时的响度差得多（最响和最轻差 {max(r[2] for r in rows) - min(r[2] for r in rows):.1f} dB），听起来会忽大忽小：'
                     + '、'.join(f'{c["id"]}（{sec(round(c["start"], 1))} 到 {sec(round(c["start"] + c["duration"], 1))} 秒）约 {x:.1f} LUFS' for _, c, x in off[:6])
                     + ('…' if len(off) > 6 else '') + f'，其余在 {mid:.1f} 上下。拉齐：cut even {name}' + (f' --voice {a.voice}' if a.voice else '') + '（调各段音量拉到一样，一步一版）。')
    if pause is not None and under is not None:
        lines.append(f'- 口播停下的地方，其余声音约 {pause:.1f} LUFS。')
    if missing:
        lines.append(f'- 这几个素材读不出声音，没算进去：{"、".join(missing[:5])}{"…" if len(missing) > 5 else ""}。')
    lines.append('出片时整条声音会一起调到 -16 LUFS 上下，上面各条之间差多少不变。')
    return '\n'.join(lines + sections), 0


def even_changes(doc, voice, levels, missing):
    # 剪辑页显示的变化和 cut even 写入的变化用同一份计算。
    locked = [label(t) for t in voice if t.get('locked')]
    if locked:
        raise Bad(f'{"、".join(locked)} {lock_words(*[t for t in voice if t.get("locked")])}，改不了。要改先问用户。')
    rows = voice_rows(doc, voice, levels)
    if len(rows) < 2:
        raise Bad(f'{"、".join(label(t) for t in voice)} 上量得出说话声的不到两段，没有可拉齐的。'
                  + (f'读不出声音的素材：{"、".join(missing[:5])}。' if missing else ''))
    mid = middle([x for _, _, x in rows])

    def top(c):   # 这一段现在最大的音量倍数（有音量关键帧就看关键帧里最大的）
        seq = [k for k in (c.get('keys') or {}).get('volume') or [] if isinstance(k, (list, tuple)) and len(k) >= 2]
        return max([float(k[1]) for k in seq] or [float(c['volume']) if finite(c.get('volume')) else 1.0])
    room = min(20 * math.log10(LOUDEST / top(c)) - (mid - x) if top(c) > 0 else 99 for _, c, x in rows)
    lower = min(0.0, room)   # 最轻那段调到 4 倍还够不着：整条一起往下挪这么多
    target = mid + lower
    picked = [(t, c, x, target - x) for t, c, x in rows if abs(target - x) >= EVEN_TOL]
    if not picked:
        raise Bad(f'口播各段说话时的响度已经差不多了（都在 {mid:.1f} LUFS 上下 {EVEN_TOL:g} dB 以内），没有改。')
    fresh = {}
    for t, c, _, db in picked:
        f = 10 ** (db / 20)
        sets = [('volume', f'{min(LOUDEST, r6((float(c["volume"]) if finite(c.get("volume")) else 1.0) * f)):g}')]
        seq = (c.get('keys') or {}).get('volume')
        if seq:
            moved = [[k[0], min(LOUDEST, r6(float(k[1]) * f)), *k[2:]] if isinstance(k, (list, tuple)) and len(k) >= 2 else k for k in seq]
            sets.append(('keys', json.dumps({**c['keys'], 'volume': moved}, ensure_ascii=False)))
        fresh[c['id']] = apply_sets(t['kind'], c, sets)
    return fresh, picked, target, lower


def even_media(doc, voice):
    return list(dict.fromkeys(c['media'] for t in voice for c in t['clips'] if audible(doc, t, c) and c.get('media')))


def even_preview(folder, doc, cancelled):
    try:
        voice = doc['tracks']
        if not voice or any(t['kind'] not in ('video', 'audio') for t in voice):
            raise Bad('请选有声音的画面或音频轨。')
        if any(t.get('locked') for t in voice):
            raise Bad('选中的轨道里有锁住的，请先解锁。')
        if sum(audible(doc, t, c) for t in voice for c in t['clips']) < 2:
            raise Bad('至少要有两段能听见的声音。请检查轨道是否静音。')
        levels, missing = measure(Path(folder).resolve(strict=True), even_media(doc, voice), cancelled)
        if cancelled():
            return dict(message='已停止分析音量。')
        fresh, picked, _, _ = even_changes(doc, voice, levels, missing)
        edits = []
        for t, c, _, db in picked:
            new = fresh[c['id']]
            edits.append(dict(track=t['id'], id=c['id'], volume=new['volume'], keys=(new.get('keys') or {}).get('volume'),
                              at=c['start'], db=round(db, 1)))
        return dict(edits=edits, missing=len(missing), total=sum(len(t['clips']) for t in voice))
    except Bad as problem:
        return dict(message=str(problem))
    except (TypeError, KeyError, ValueError, OSError, AttributeError, IndexError, OverflowError):
        return dict(message='没能分析这一轨的音量。请核对素材和片段，音量没有改动。')


def cmd_even(work, me, argv):
    """口播各段说话时的响度拉齐（几段录音接在一起时，各段音量常常不一样）。量每段说话时的响度，把各段音量调到和中间那段一样；调大最多到 4 倍（+12 dB），够不着就整条口播一起往下挪，出片时整体响度会再拉回目标。
    只动口播轨上要动的段，音量关键帧跟着等比挪，一步一版。量只用处理器。"""
    p = parser('even')
    p.add_argument('--voice', default='')
    a = p.parse_args(argv)
    name, rel, path = episode(work, a.episode)
    seen = load_doc(path, rel)

    def lanes(doc):
        try:
            return lanes_of(doc, a.voice, '--voice ') if a.voice else voice_lanes(doc)
        except Bad:
            have = '、'.join(label(t) for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') != 'text' and any(audible(doc, t, c) for c in t['clips'])) or '没有有声音的轨'
            raise Bad(f'没找到口播轨（轨名里带「口播」「旁白」「配音」这类字的）。现有有声的轨：{have}。口播在哪条就写出来：cut even {name} --voice a2。') from None
    levels, missing = measure(work, even_media(seen, lanes(seen)))   # 量在拿锁以前

    def plan(doc):
        voice = lanes(doc)
        fresh, picked, target, lower = even_changes(doc, voice, levels, missing)
        changed = list(dict.fromkeys(t['id'] for t, _, _, _ in picked))

        def apply(d2):
            for tid in changed:
                tt = track_of(d2, tid)
                tt['clips'] = [fresh.get(x.get('id'), x) if isinstance(x, dict) else x for x in tt['clips']]

        def say(d2):
            each = '；'.join(f'{c["id"]}（{sec(round(c["start"], 1))} 到 {sec(round(c["start"] + c["duration"], 1))} 秒）{x:.1f} 调到 {target:.1f} LUFS（{db:+.1f} dB）'
                            for _, c, x, db in picked[:8]) + ('…' if len(picked) > 8 else '')
            return (f'拉齐了 {len(picked)} 段口播：{each}。'
                    + (f'最轻的那段调到 4 倍还够不着，整条口播一起往下挪了 {-lower:.1f} dB，出片时整体响度会再拉回目标。' if lower < 0 else '')
                    + f'配乐、原声没动，口播比它们高几 dB 变了，再运行 cut mix {name} 看一眼。'
                    + (f'读不出声音、没算进去的素材：{"、".join(missing[:5])}。' if missing else '') + rev(d2))
        first_c, last_c = picked[0][1], max((c for _, c, _, _ in picked), key=lambda c: c['start'] + c['duration'])
        return dict(what=fill('op.set'), track=changed[0], clip=first_c['id'], at=first_c['start'], dur=r6(last_c['start'] + last_c['duration'] - first_c['start']),
                    tracks=changed, apply=apply, say=say)
    return step(work, me, name, 'even', plan, a.why, a.force, near=dict(track=(a.voice.split(',')[0] if a.voice else None) or None))


def cmd_play(work, me, argv):
    p = parser('play')
    p.add_argument('--from', dest='start')
    p.add_argument('--to', dest='end')
    p.add_argument('--clip')
    p.add_argument('--rate', default='1')
    p.add_argument('--loop', action='store_true')
    a = p.parse_args(argv)
    name, rel, path = episode(work, a.episode)
    if a.rate not in ('-4', '-2', '-1', '1', '2', '4'):
        raise Bad('--rate 可写 1、2、4 倍。倒着看用 -1、-2、-4。')
    if a.clip is not None and (a.start is not None or a.end is not None):
        raise Bad('选片段用 --clip，选时间用 --from 和 --to。请只用一种。')
    rate = int(a.rate)
    try:
        with live.Lock(work, name):
            doc = load_doc(path, rel)
            length = max((tail(t) for t in doc['tracks']), default=0)
            if not length:
                raise Bad(f'这一集还没有片段。先用 cut add {name} 加一段。')
            if a.clip is not None:
                c = next((c for t in doc['tracks'] for c in t['clips'] if c['id'] == a.clip), None)
                if not c:
                    raise Bad(f'找不到片段 {a.clip}。用 cut show {name} 查编号。')
                start, end = c['start'], c['start'] + c['duration']
            else:
                start = number(a.start, '--from') if a.start is not None else 0
                end = number(a.end, '--to') if a.end is not None else length
            if not (0 <= start < end <= length + 1e-6) or end - start < 1/doc['canvas']['fps'] - 1e-6:
                raise Bad(f'请在 0 到 {sec(length)} 秒内选至少一帧，起点要在终点前面。')
            end = min(end, length)
            hits = [c['id'] for t in doc['tracks'] for c in t['clips']
                    if not t.get('hidden') and not c.get('hidden') and c['start'] < end and c['start'] + c['duration'] > start]
            label = f'{sec(start)} 到 {sec(end)} 秒，{abs(rate)} 倍' + ('倒看' if rate < 0 else '播放') + ('，循环' if a.loop else '')
            live.note(work, name, me if me.get('seat') else dict(me, seat='owner'), phase='done', op='note', at=start, dur=end-start, what=label,
                      playRate=rate, repeat=a.loop, playFrom=start, playTo=end, playRev=doc.get('revision', 0))
    except live.Busy:
        raise Bad('这一集有人在改。等改完再发回看。')
    detail = '、'.join(hits[:12]) + ('等' if len(hits) > 12 else '') if hits else '没有可见片段'
    return f'已放到剪辑页的「回看」菜单。{label}。点这条才播放，时间线没改。范围内有 {len(hits)} 段，{detail}。', 0


def cmd_note(work, me, argv):
    p = parser('note')
    p.add_argument('words')
    p.add_argument('--step', default=None)
    p.add_argument('--why', default='')
    p.add_argument('--at', default='')
    p.add_argument('--track', default='')
    p.add_argument('--clip', default='')
    a = p.parse_args(argv)
    name, _, _ = episode(work, a.episode, must=False)
    if not a.words.strip():
        raise Bad('写一句你在做什么，比如 cut note 第1集 "在看开头 10 秒的画面" --why "找能当开头的一句"。')
    at = number(a.at, '--at') if a.at else None
    extra = {}
    if a.step is not None:
        match = re.fullmatch(r'([1-9][0-9]{0,3})/([1-9][0-9]{0,3})', a.step)
        if not match or int(match[1]) > int(match[2]):
            raise Bad('请用 --step 2/5 表示共 5 步，正在做第 2 步。步数不确定时请省略 --step。')
        extra.update(step=int(match[1]), total=int(match[2]))
    try:
        with live.Lock(work, name):
            live.note(work, name, me, 'done', 'note', track=a.track or None, clip=a.clip or None, at=at, what=a.words.strip()[:1600], why=a.why.strip()[:1600], **extra)
    except live.Busy:
        raise Bad(f'等了 {sec(live.wait_s())} 秒，这一集一直有别人在改，这句没记上。过一会儿再说一次。')
    if extra:
        return f'已在「{name}」的剪辑页显示第 {a.step} 步。时间线没有改动。', 0
    return '记下了。', 0


OP_WORDS = dict(key='set', freeze='add', copy='add', group='set', ungroup='set', detach='set', mark='set', ramp='set', curve='set', transition='set', find='set', keymove='set', preset='set', paste='set', duck='set', motion='set', even='set')   # duck 改的是片段的音量设置、motion 改的是关键帧，用 op.set 那句，不另起一句给用户看的字
WORD_EDGE = 0.03   # 一个词有这么多秒以上落在这段外面，算剪开处切进了词
WORD_GAP = 0.6     # 两个词之间空这么久以上，另起一条字幕
LONG_PAUSE = 1.0   # 口播两段之间空这么久以上，自查里点出来
CJK = re.compile(r'[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]')


def material_words(work, uncertain=None, about=None):
    """项目里 material 转过的录音：{素材的相对路径: [(句号, 开始, 结束, 词), …]}。读 .creator/scratch 下 material/*/manifest.json 里的 source
    和同一个文件夹的 逐词时间.tsv；同一段录音转过几次，用最新的那一份。"""
    found = {}
    from . import word_files
    for manifest in word_files.manifests(work):
        try:   # 草稿区的文件可能坏了、不是 UTF-8、套了几千层：读不出的这一份当没有
            # 按真实位置还在项目里的才读：成员把 material 下的文件夹换成指到外面的目录联接，不读外面的清单和逐词表
            table = manifest.parent / '逐词时间.tsv'
            info = json.loads(word_files.text(work, manifest))
        except (OSError, ValueError, RecursionError, Bad):
            continue
        source = info.get('source') if isinstance(info, dict) else None
        if not isinstance(source, str):
            continue
        try:
            records = word_files.text(work, table).splitlines()
            lines = records[1:]
            column = next((i for i, s in enumerate(records[0].split('\t'))
                           if s.strip().lower() in ('置信度', 'confidence', 'probability')), None) if records else None
        except (OSError, ValueError, Bad):
            continue
        rows, weak = [], []
        for line in lines:
            cells = line.split('\t')
            if len(cells) < 4 or not cells[3].strip():
                continue
            try:
                row = (int(float(cells[0])), float(cells[1]), float(cells[2]), cells[3].strip())
            except (ValueError, OverflowError):
                continue
            if math.isfinite(row[1]) and math.isfinite(row[2]):
                rows.append(row)
                if uncertain is not None:
                    try:
                        value = cells[column] if column is not None else info.get('confidence', 1)
                        if not .7 <= float(value) <= 1:
                            weak.append(row[1:3])
                    except (TypeError, IndexError, ValueError, OverflowError):
                        weak.append(row[1:3])
        if rows:
            if uncertain is not None:
                uncertain[source.replace('\\', '/')] = weak
            if about is not None:
                about[source.replace('\\', '/')] = info
            found[source.replace('\\', '/')] = sorted(rows, key=lambda r: (r[1], r[2]))
    return found


LEDGER = '.creator/scratch/audiofix/来源.jsonl'   # audiofix 处理出来的每份记一行：由哪份来、两份各多长、内容指纹（plugins/audiofix/main.py remember）
MUSIC = re.compile(r'音乐|配乐|背景乐|bgm|music', re.I)


def print_of(path):
    """文件内容的指纹：大小加头尾各 1 MB 的 sha1，和 audiofix 记来源时用的同一个算法（plugins/audiofix/main.py print_of）。"""
    from .word_files import stream_print
    with open(path, 'rb') as f:
        return stream_print(f)


def words_source(work, media, table):
    """media 的逐词时间在 table 里记在哪份录音名下：自己转写过就是自己；没转写过，照 audiofix 记的来源一层层往回找（最多 5 层），
    找到转写过的那份、每层前后一样长（差不过 0.05 秒）就回那份，处理过的录音不用再转写一遍。找不到回 None。"""
    media = media.replace('\\', '/')
    if media in table:
        return media
    try:
        rows = []
        from . import word_files
        for line in word_files.text(work, Path(LEDGER)).splitlines():   # 记录本身换成指到外面的链接不读
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        here = word_files.fingerprint(work, media)
    except (OSError, ValueError, Bad):   # 不是 UTF-8 的记录（UnicodeDecodeError）当没记过；在项目外的不碰
        return None
    for _ in range(5):
        row = next((r for r in reversed(rows) if r.get('print') == here), None)
        try:
            if row is None or not abs(float(row['src_s']) - float(row['out_s'])) <= 0.05:   # 写成 nan 的也不认
                return None
        except (KeyError, TypeError, ValueError):
            return None
        src = str(row.get('src') or '').replace('\\', '/')
        try:   # 记录里写的来源在项目外（绝对路径、..、指出去的链接）：不去算外面文件的指纹
            # 原录音可能已经换成同名的另一份，它的逐词时间不能算到这份修过音的头上
            if not word_files.still(work, media, row, 'output_sha256', 'print') or not word_files.still(work, src, row, 'source_sha256', 'source_print'):
                return None
            if src in table:
                return src
            media, here = src, word_files.fingerprint(work, src)
        except (OSError, ValueError, Bad):
            return None
    return None


def voice_on_music(work, name, t, medias):
    """往名字像配乐的声音轨上放了 material 转写过的录音：回一句提醒，不是就回空串。"""
    if t.get('kind') != 'audio' or not MUSIC.search(str(t.get('name') or '')) or VOICE.search(str(t.get('name') or '')):
        return ''
    table = material_words(work)
    spoken = next((m for m in dict.fromkeys(medias) if words_source(work, m, table)), None)
    if spoken is None:
        return ''
    return (f'提醒：{spoken} 是 material 转写过的录音，像是口播，却放在了 {label(t)} 上。口播要放在名字带「口播」的声音轨上，cut words 出字幕才找得到、成片的轨名也对：'
            f'cut track {name} add audio --name 口播 加一条，再 cut move {name} 片段 --track 新轨号 挪过去（照单子放的就加 --track 新轨号 重放一遍，再删掉这里的）。它真是配乐就不用管。')


SNAP_LEAD = 0.05   # cut words --snap 把刀口挪到词外面时，离词留这么多秒


def snap_cuts(doc, t, clips, table):
    """cut words --snap：照逐词时间把口播段切进词里的刀口挪回词缝。入点切进一个词：词的大半在段里就挪到词开头前（不越过前一个词），只露出一点就挪到下一个词开头前；
    出点同理。口播轨后面的段跟着挪，别的轨不动。回 ({片段编号: (start, in, duration)}, 挪了几处, [挪不开的说法], 轨尾挪了多少秒)。"""
    fresh, moved, stuck, deltas = {}, 0, [], []
    for n, c in enumerate(clips, 1):
        words = table[c['media'].replace('\\', '/')]
        speed, inn = float(c.get('speed', 1) or 1), float(c.get('in', 0) or 0)
        out = inn + float(c['duration']) * speed
        full = (known(doc, c['media']) or {}).get('duration')
        new_in, new_out, notes = inn, out, []
        for k, (_, ws, we, w) in enumerate(words):
            prev_end = words[k - 1][2] if k else 0.0
            next_start = words[k + 1][1] if k + 1 < len(words) else math.inf
            big = max(WORD_EDGE, 0.4 * (we - ws))
            if ws < inn < we:   # 入点切在这个词里
                if we - inn >= big:
                    to = max(ws - SNAP_LEAD, prev_end + 0.01)
                    ok = to <= ws - 0.005
                else:
                    to = max(we + 0.01, next_start - SNAP_LEAD) if math.isfinite(next_start) else we + 0.01
                    ok = to < next_start - 0.005
                if ok:
                    new_in = max(0.0, to)
                else:
                    notes.append(f'第 {n} 段的入点（「{w}」前后没有停顿）')
            if ws < out < we:   # 出点切在这个词里
                if out - ws >= big:
                    to = min(we + SNAP_LEAD, next_start - 0.01)
                    ok = to >= we + 0.005
                else:
                    to = min(prev_end + SNAP_LEAD, ws - 0.01)
                    ok = to > prev_end + 0.005 and k > 0
                if ok:
                    new_out = min(to, full) if full else to
                else:
                    notes.append(f'第 {n} 段的出点（「{w}」前后没有停顿）')
        if (new_in != inn or new_out != out) and (c.get('keys') or new_out - new_in < 0.05):
            notes.append(f'第 {n} 段' + ('带关键帧，没动' if c.get('keys') else '挪完就不剩什么了，没动'))
            new_in, new_out = inn, out
        moved += (new_in != inn) + (new_out != out)
        stuck += notes
        dur = r6((new_out - new_in) / speed)
        if new_in != inn or new_out != out:
            fresh[c['id']] = (r6(new_in), dur)
            deltas.append((float(c['start']), dur - float(c['duration'])))
    places = {}
    for x in t['clips']:   # 口播轨上每一段：前面改了长短的，往后（往前）挪同样多
        if isinstance(x, dict):
            shift = sum(d for s, d in deltas if s < float(x['start']) - EPS)
            if x['id'] in fresh or abs(shift) > EPS:
                inn, dur = fresh.get(x['id'], (x.get('in', 0), x['duration']))
                places[x['id']] = (r6(float(x['start']) + shift), inn, dur)
    return places, moved, stuck, sum(d for _, d in deltas)


def apply_word_cuts(track, places):
    """窗口预览与命令实际写入按同一组落点修剪。无效结果不能覆盖原片段。"""
    open_track(track)
    end = 0
    for clip in sorted(track['clips'], key=lambda c: c['start']):
        start, inn, dur = places.get(clip['id'], (clip['start'], clip.get('in', 0), clip['duration']))
        if (not all(finite(x) for x in (start, inn, dur)) or start < end - EPS or inn < 0 or dur <= EPS
                or start + dur > LONGEST):
            raise Bad('调整后的片段时间重叠或超出范围，请核对口播轨。')
        end = start + dur
    for clip in track['clips']:
        if clip['id'] in places:
            clip['start'], clip['in'], clip['duration'] = places[clip['id']]


def join_words(words):
    """英文词之间加空格，中文日文挨着写。"""
    out = ''
    for w in words:
        if out and not (CJK.search(out[-1]) or CJK.search(w[:1])) and not w[:1] in ',.?!;:\'"’)':
            out += ' '
        out += w
    return out


BREAK_AFTER = set('的了着过呢吧啊吗呀嘛哦么们')   # 断在这些字后面
BREAK_BEFORE = set('在和跟把被从对向就都也还又才却但可而所因如让给是')   # 断在这些字前面（material 那张里的「说」「然」「到」去掉了：乱 / 说、当 / 然、收 / 到 多半是劈词）
ADVERBS = ('全部', '全都', '一直', '已经', '其实', '确实', '总是', '正在', '仍然', '依然', '还是', '就是', '只是', '都', '也', '就', '还', '才', '只', '正', '全', '总', '最', '很', '太', '更', '再')
MEASURES = ('一个', '两个', '这个', '那个', '每个', '某个', '下一个', '上一个', '一种', '这种', '那种', '一些', '这些', '那些', '一位', '一次', '一条', '一点')
BOUND = ('起来', '出来', '下去', '上来', '过来', '进去', '出去', '下来', '上去', '回来', '过去')
MEASURE_CHARS = set('个份条次件张只位名家项种套台部')   # 「买了 / 份早餐」：虚词后面紧跟量词的不算好断处
NOSPLIT = set("""现在 存在 实在 正在 所在 自在 内在 好在 得到 看到 想到 达到 受到 遇到 做到 感到 直到 听到 来到 回到 找到 提到 拿到 收到 等到 说到 讲到
用到 见到 学到 走到 碰到 谈到 总和 温和 平和 柔和 缓和 共和 自从 服从 遵从 面对 针对 相对 绝对 反对 应对 核对 方向 一向 指向 走向 面向 倾向 转向
成就 早就 也就 那就 本就 大都 首都 成都 人才 天才 刚才 方才 冷却 不但 不可 许可 认可 然而 因而 从而 进而 反而 场所 厕所 原因 基因 起因 比如
例如 假如 不如 譬如 小说 据说 听说 学说 转让 交给 送给 供给 发给 带给 留给 但是 还是 就是 可是 于是 总是 只是 正是 也是 都是 不是 要是 凡是 虽然
突然 当然 自然 显然 果然 仍然 竟然 依然 居然 既然 忽然 必然 偶然 固然 不然 了解 了不 着急 着手 着想 过程 过于 过度 过去 的确 和平 都市 把握 对象
被子 给予 让步 将来 向往 在乎 在于 对于 与其 而且 并且 而是 还有 就要 也许 从来 又是 才能 可以 可能 因为 所以 如果 说明 是否 然后 才会 可是
一样 这样 那样 怎样 一起 一下 一定 一般 一切 自己 东西 时候 问题 事情 知道 觉得 需要 应该 或者 不过 只要 只有 比较 非常 特别 最后 开始 今天
明天 昨天 这里 那里 哪里 大家 我们 你们 他们 它们 什么 怎么 这么 那么 多么 为了 因此 如何 结果 方法 办法 工具 信息 内容 时间 地方 世界 文字
回答 模型 语言 生成 预测 搜索 来源 资料 消息 营业 错误 事实 情况 文本 汉字 比方 天气 输入 规律 声明 电子 权限 安全 视频 用户 手机 公司 软件 么样""".split())


def break_cost(p, c):
    """在 p 的第 c 个字前面断成两条字幕有多不好，0 最好。照 material 拆句的规矩（不拆
    「已经 / 全部做完」不拆成「全 / 部」，「下一个 / 周末」不拆成「下一 / 个」），加上中英文交界算好断处，常见两字词（NOSPLIT）一律不劈。"""
    head, tail = p[:c], p[c:]
    a, b = p[c - 1], p[c]
    letter = lambda ch: ch.isascii() and ch.isalpha()
    if any(tail.startswith(w) and not head.endswith(w[0]) for w in ADVERBS if len(w) > 1) and not any(head.endswith(m) for m in MEASURES):
        worse = 0   # 断在「全部」「已经」这类副词前面：「这几道题已经 / 全部做完了」
    elif any(tail.startswith(m) and not head.endswith(m[0]) for m in MEASURES):
        worse = 0   # 断在「下一个」「这种」前面：「再等 / 下一个周末」
    elif letter(a) != letter(b):
        worse = 0   # 英文字母和中文交界（只认字母，数字连着单位不算）
    else:
        worse = (0 if (a in BREAK_AFTER or b in BREAK_BEFORE) and b not in MEASURE_CHARS
                 else 2 if p[max(0, c - 2):c] in NOSPLIT or p[c:c + 2] in NOSPLIT   # 紧挨着一个认得的两字词：多半是词和词之间
                 else 3)   # 两边都不认得：中文里多半就在一个词中间
    if b in BREAK_BEFORE and any(head.endswith(w) for w in ADVERBS):
        worse = max(worse, 1.5)   # 「全都 / 是」「都 / 在」：副词和它修饰的那个字拆开了
    if any(head.endswith(m) for m in MEASURES):
        worse = max(worse, 1.5)   # 「借了一个 / 带轮子的箱子」：量词和后面的名词拆开了
    if any(tail.startswith(x) for x in BOUND) or any(head.endswith(w[:k]) and tail.startswith(w[k:]) for w in ADVERBS + MEASURES + BOUND if len(w) > 1 for k in range(1, len(w))):
        worse = max(worse, 4)   # 劈开了「听 / 起来」「全 / 部」「一 / 个」
    if a + b in NOSPLIT or b == '不' and c + 1 < len(p) and p[c + 1] == a or a == '不' and c >= 2 and p[c - 2] == b:
        worse = max(worse, 4)   # 现 / 在、看 / 到、当 / 然；对 / 不对、对不 / 对
    if a in '地得' and worse == 3:
        worse = 1   # 「一步一步地 / 往前走」不算好断处，但比劈开一个词强
    for n in (1, 2):   # 叠词（一步一步、慢慢）中间不断
        if any(p[i:i + n] == p[i + n:i + 2 * n] and i < c < i + 2 * n for i in range(max(0, c - 2 * n + 1), c)):
            worse = max(worse, 4)
    if len(head.strip()) < 3 or len(tail.strip()) < 3:
        worse += 2   # 甩出一截一两个字的
    if b in '地得的了着过们么呢吧啊吗呀嘛':
        worse = max(worse, 4)   # 这几个字粘着前面，不放在一行开头
    if a.isascii() and a.isalnum() and b.isascii() and b.isalnum():
        worse += 100   # 英文词、数字中间
    return worse


def fold(text, lines_of):
    """要折成两行的中文字幕自己挑折行的地方，写成「上一行\n下一行」：两行差不多长、不劈词（break_cost），各自一行放得下。
    已经有换行的、不带中文的、一行放得下或三行以上的原样回。原来字幕会把「送给」折成两行、
    「给」跑到下一行开头（导出器照宽度一个字一个字折，不管词）。"""
    if '\n' in text or not CJK.search(text) or lines_of(text) != 2:
        return text
    best = None
    for c in range(1, len(text)):
        head, tail = text[:c].rstrip(), text[c:].lstrip()
        if not head or not tail or lines_of(head) > 1 or lines_of(tail) > 1:
            continue
        score = (break_cost(text, c) + abs(c - len(text) / 2) / 6, abs(c - len(text) / 2))   # 劈词比两行差几个字更难看
        if best is None or score < best[0]:
            best = (score, head, tail)
    return f'{best[1]}\n{best[2]}' if best else text


def cue_pieces(words, lines_of, most=None):
    """一句话（[(开始, 结束, 词)]）断成几条字幕：每条 most 行以内（默认两行）、6 秒以内，尽量断在句号、逗号这类标点后面。"""
    most = most or wrap.MOST
    p = ''.join(x[2] for x in words)
    ends, n = [], 0
    for x in words:
        n += len(x[2])
        ends.append(n)
    chinese = bool(CJK.search(p))
    cues, cur, at = [], [], 0   # at：cur 的第一个词是这一句的第几个词
    for w in words:
        trial = cur + [w]
        if cur and (lines_of(join_words([x[2] for x in trial])) > most or trial[-1][1] - trial[0][0] > SUB_LONGEST):
            stops = [k for k, x in enumerate(cur[:-1]) if x[2][-1:] in SUB_STOPS]
            if stops and stops[-1] + 1 >= len(cur) / 2:
                k = stops[-1]
            elif chinese and len(cur) >= 4:   # 没有标点可断：后半段里挑最不劈词的地方，一样好就挑靠后的
                k = min(range(max(1, (len(cur) - 1) // 2), len(cur)), key=lambda i: (break_cost(p, ends[at + i]), -i))
            else:
                k = len(cur) - 1
            cues.append(cur[:k + 1])
            at += k + 1
            cur = cur[k + 1:] + [w]
        else:
            cur = trial
    if cur:
        cues.append(cur)
    return cues


def word_table(work, clips, uncertain=None):
    table = material_words(work) if uncertain is None else material_words(work, uncertain)
    via = {}
    for m in dict.fromkeys(c['media'].replace('\\', '/') for c in clips):
        src = words_source(work, m, table)
        if src and src != m:
            table[m], via[m] = table[src], src
    missing = sorted({c['media'] for c in clips if c['media'].replace('\\', '/') not in table})
    return table, via, missing


def timed_lines(group, lines_of, most, chars):
    """同一条字幕里换行也只能在词缝。没有合适的两行断点，就按单行出两条。"""
    def fits(text):
        return max(lines_of(text), math.ceil(len(text)/chars)) if chars else lines_of(text)

    def joined(seq):
        return join_words([w for _,_,w in seq])

    if chars:
        long_words = [f'第 {a:g} 秒「{w}」有 {len(w)} 字' for a,b,w in group if len(w)>chars]
        if long_words:
            raise Bad('、'.join(long_words) + f'，超过 {chars} 字，请增大 --chars（1 到 60）或核对逐词表。')
    for piece in cue_pieces(group, fits, most):
        text = joined(piece)
        if fits(text) <= 1:
            yield piece, text
            continue
        choices = []
        if most > 1:
            for i in range(1,len(piece)):
                left, right = joined(piece[:i]), joined(piece[i:])
                if fits(left) <= 1 and fits(right) <= 1:
                    cost = break_cost(text, len(left)) if CJK.search(text) else 0
                    choices.append((cost + abs(len(left)-len(right))/12, left+'\n'+right))
        if choices:
            yield piece, min(choices)[1]
            continue
        # 逐词表可能把整段当作一个词，不能凭空给这个词分配两个时间。
        line = []
        for item in piece:
            if line and fits(joined(line+[item])) > 1:
                yield line, joined(line)
                line = []
            line.append(item)
        if line:
            yield line, joined(line)


def word_cues(doc, t, clips, table, most, chars=None):
    said, edges, used = [], [], {}
    for n, c in enumerate(clips, 1):
        inn, speed, start = float(c.get('in', 0) or 0), float(c.get('speed', 1) or 1), float(c['start'])
        end_src = inn + float(c['duration']) * speed
        used.setdefault(c['media'], []).append((inn, end_src, n))
        for sent, ws, we, w in table[c['media'].replace('\\', '/')]:
            if we <= inn + WORD_EDGE or ws >= end_src - WORD_EDGE:
                if we > inn and ws < end_src:   # 只露出一点点：剪开处切在这个词的边上
                    edges.append((n, w, start + (max(ws, inn) - inn) / speed))
                continue
            if ws < inn - WORD_EDGE or we > end_src + WORD_EDGE:
                edges.append((n, w, start + (max(ws, inn) - inn) / speed))
            said.append((n, sent, start + (max(ws, inn) - inn) / speed, start + (min(we, end_src) - inn) / speed, w))
    said.sort(key=lambda x: x[2])
    try:
        look = apply_sets('text', dict(id='c_0', start=0.0, duration=1.0, text='字'), subs_look([], doc))
        lines_of = lambda words: wrap.line_count(doc, dict(look, text=words))   # noqa: E731
    except Bad:
        lines_of = lambda words: 1 + len(words) // 40   # noqa: E731
    groups, cur = [], []
    for x in said:
        if cur and ((x[0], x[1]) != (cur[-1][0], cur[-1][1]) or x[2] - cur[-1][3] > WORD_GAP):
            groups.append(cur)
            cur = []
        cur.append(x)
    if cur:
        groups.append(cur)
    cues, too_long = [], []
    for g in groups:
        spans = word_break.groups([x[4] for x in g])
        g = [(*g[i][:3], g[j-1][3], ''.join(x[4] for x in g[i:j])) for i,j,_ in spans]
        if chars:
            too_long.extend(f'第 {x[1]} 句 {x[2]:g} 秒「{x[4]}」有 {len(x[4])} 字' for x in g if len(x[4])>chars)
            if too_long:
                continue
        for piece, text in timed_lines([(x[2], x[3], x[4]) for x in g], lines_of, most, chars):
            cues.append([piece[0][0], piece[-1][1], text])
    if too_long:
        raise Bad('、'.join(too_long)+f'，超过 {chars} 字，请增大 --chars（1 到 60）或核对逐词表。')
    for k, cue in enumerate(cues if not chars else []):   # 每条在最后一个词说完后多留 0.15 秒；离下一条不到 0.35 秒的小缝补上，字幕不一闪一闪；不压到下一条
        nxt = cues[k + 1][0] if k + 1 < len(cues) else None
        end = cue[1] + 0.15
        if nxt is not None:
            end = nxt if nxt - end < 0.35 else end
        cue[1] = max(end, cue[0] + 0.3) if nxt is None else min(max(end, cue[0] + 0.3), nxt)
    if not cues:
        raise Bad(f'{label(t)} 上的口播段落里一个词都没对上转写的逐词时间（看看口播段用的是不是转写过的那段录音、从第几秒起对不对）。')
    twice = []
    for media, spans_ in used.items():
        spans_.sort()
        for (a0, a1, i), (b0, b1, j) in zip(spans_, spans_[1:]):
            if min(a1, b1) - max(a0, b0) > 0.2:
                twice.append(f'第 {i}、{j} 段都用了 {media} 的 {sec(round(max(a0, b0), 2))} 到 {sec(round(min(a1, b1), 2))} 秒')
    pauses = [(clips[k]['start'] + clips[k]['duration'], clips[k + 1]['start']) for k in range(len(clips) - 1)
              if clips[k + 1]['start'] - (clips[k]['start'] + clips[k]['duration']) > LONG_PAUSE]
    return cues, edges, used, twice, pauses


def literal(text):
    """逐字比用：去掉断句的标点和空白。问号、英文词间的空格、大小写（只放过句首那个词）和跟数字连着的标点都留着：
    「可以退款。」和「可以退款？」、5 和 -5、1、2 号线和 12 号线、mW 和 MW 都不是同一句。"""
    text = re.sub(r'[！-～]', lambda m: chr(ord(m[0]) - 0xfee0), str(text or '')).strip()   # 全角的字母、数字、标点换成半角
    text = re.sub(r'^[A-Z](?=[a-z]*\b)', lambda m: m[0].lower(), text)
    text = re.sub(r'(?<!\d)[，、；！：…。,;:!"“”‘’\x27（）()《》「」【】]+|[，、；！：…。,;:!"“”‘’\x27（）()《》「」【】]+(?!\s*\d)', ' ', text)
    text = re.sub(r'\.(?!\s*\d)', ' ', text)
    return re.sub(r'(?<![!-~])\s+|\s+(?![!-~])', '', re.sub(r'\s+', ' ', text)).strip()


UNFINISHED = re.compile(r'(?:(?<![目真])的|因为|所以|如果|虽然|但是|而且|以及|或者|为了|关于|\b(?:to|the|an|and|because))[，、。,.…\s]*$', re.I)   # 「温和」「服从」「一把」这类整词的尾字和别的字分不清，不收


def sure_retake(first, second):
    """有把握的：两遍一字不差，或者前一遍停在「的、因为、to」这类没说完的词上、后一遍从头说全了。
    前一遍自己是完整的话就不算（「可以退款。」和「可以退款吗？」、去上海和去上海南站），长得像也不算（黄色的票、蓝色的票）。"""
    a, b = literal(first), literal(second)
    if not a or a == b:
        return bool(a)
    if re.search(r'[是会挺够].*的\W*$', str(first)):   # 「这本是我的」「他会来的」是说完了的话
        return False
    return bool(UNFINISHED.search(str(first))) and b.startswith(a) and not re.match(r'[A-Za-z0-9]{2}', b[len(a) - 1:])


def twice_pairs(sents, spans):
    """相邻几句里说了两遍的，回 (有把握的, 只是像的)。先配有把握的，免得黄、蓝、蓝三句先把黄和蓝配走。切进了词里的句子听不准说的是什么，只算像的。"""
    from .proof import retake_pairs, weight, RETAKE_GAP, RETAKE_LEN
    sure = []
    for i, s in enumerate(sents):
        for o in sents[i + 1:i + 4]:
            if o['start'] - s['end'] > RETAKE_GAP:
                break
            if not s.get('cut') and not o.get('cut') and weight(s['text']) >= RETAKE_LEN and sure_retake(s['text'], o['text']):
                sure.append((s, o))
                break
    gone = {id(s) for s, _ in sure}
    return sure, retake_pairs([s for s in sents if id(s) not in gone], spans)


def said_twice(name, clips, table):
    """口播轨上同一句话出现了两次，录音里却是两段不同的时间（「同一段录音用了两次」查不出来）。
    按逐词时间把每段说的句子换到时间线上比相邻几句（twice_pairs）。回 (有把握的, 只是像的)。
    有把握的每处回一句：哪两段、各在时间线第几秒、这句在录音里出现在哪几秒，和一条照抄就能去掉前一遍的命令；从后往前排，一段一次只给一处，前面做了不影响后面的秒数。
    只是像的只说在哪、各说了什么，不给命令、不给片段编号：可能是排比、对照的好话，要听过再定。"""
    sents, spans = [], []
    for n, c in enumerate(clips, 1):
        inn, speed, start = float(c.get('in', 0) or 0), float(c.get('speed', 1) or 1), float(c['start'])
        end_src = inn + float(c['duration']) * speed
        spans.append((start, start + float(c['duration'])))
        cur, here = None, []
        for sent, ws, we, w in table[c['media'].replace('\\', '/')]:
            if we <= inn + WORD_EDGE or ws >= end_src - WORD_EDGE:
                continue
            t0, t1 = start + (max(ws, inn) - inn) / speed, start + (min(we, end_src) - inn) / speed
            if cur is None or cur['sent'] != sent or t0 - cur['end'] > WORD_GAP:
                cur = dict(n=n, clip=c, sent=sent, start=t0, end=t1, said=[], words=[], cut=False)
                here.append(cur)
            cur['end'] = t1
            cur['said'].append(w)
            if ws < inn - WORD_EDGE or we > end_src + WORD_EDGE:
                cur['cut'] = True
            else:
                cur['words'].append((ws, we))
        sents += [dict(s, text=join_words(s['said'])) for s in here if s['words']]
    by_clip = {}
    for s in sents:
        by_clip.setdefault(s['n'], []).append(s)
    sure, like = twice_pairs(sents, spans)
    alike = []
    for s, o in like[:4]:
        a, b = s['text'].strip(), o['text'].strip()
        at = max(0, len(os.path.commonprefix([a, b])) - 15)   # 长句从不一样的地方附近截，不然两句看着一样
        a, b = (('…' if at else '') + x[at:at + 30] for x in (a, b))
        alike.append(f'时间线 {sec(round(s["start"], 2))} 秒「{a}」和 {sec(round(o["start"], 2))} 秒「{b}」')
    one = {}   # 一段一次只给一处，先给在段头段尾的：剪过一处，这一段里别处的秒数就变了
    for s, o in reversed(sure):
        mine = by_clip[s['n']]
        if s['n'] not in one or (s is mine[0] or s is mine[-1]) > one[s['n']][2]:
            one[s['n']] = (s, o, s is mine[0] or s is mine[-1])
    out = []
    for s, o, _ in list(one.values())[:4]:
        c, inn, speed = s['clip'], float(s['clip'].get('in', 0) or 0), float(s['clip'].get('speed', 1) or 1)
        mine = by_clip[s['n']]
        k = mine.index(s)
        before = mine[k - 1]['words'][-1][1] if k else None
        after = mine[k + 1]['words'][0][0] if k + 1 < len(mine) else None
        first, last = s['words'][0][0], s['words'][-1][1]
        cid = c.get('id') or f'第 {s["n"]} 段'
        tight = [x for x in ((before, first), (last, after)) if x[0] is not None and x[1] is not None and x[1] - x[0] < CUT_PAUSE]
        if before is None and after is None:
            fix = f'第 {s["n"]} 段只说了这一句，整段删掉：cut rm {name} {cid} --ripple（会先停下让你核对）'
        elif tight:   # 剪口两边的字连着说、零停顿：不给秒数（落在两个连着说的字之间的剪口，会带进半个字），也不叫删整段（段里还有别的话）
            fix = (f'这句在第 {s["n"]} 段里和前后的字连着说、中间没有停顿，软件不给剪口秒数，免得切进前后的字。'
                   f'先核对这一段的逐词时间，再照口播表重新选范围，这句只留一遍，段里别的话要留住')
        elif after is None:
            fix = f'把第 {s["n"]} 段收到这句前面：cut trim {name} {cid} --dur {sec(round(((before + first) / 2 - inn) / speed, 3))} --ripple --confirm-voice'
        elif before is None:
            fix = f'把第 {s["n"]} 段开头这句剪掉：cut trim {name} {cid} --head {sec(round(((last + after) / 2 - inn) / speed, 3))} --ripple --confirm-voice'
        else:
            a = c['start'] + ((before + first) / 2 - inn) / speed
            b = c['start'] + ((last + after) / 2 - inn) / speed
            fix = (f'这句在第 {s["n"]} 段中间：在时间线第 {sec(round(a, 3))} 秒和第 {sec(round(b, 3))} 秒各切一刀（cut split {name} {cid} --at 秒），先切靠后的那刀，'
                   f'再删掉中间那段（cut rm {name} 新编号 --ripple）')
        text, heard = literal(s['text']), {}
        for sent, ws, we, w in table[c['media'].replace('\\', '/')]:
            heard.setdefault(sent, [ws, []])[1].append(w)
        where = [ws for ws, said in heard.values() if literal(join_words(said)) == text]
        shown = '、'.join(sec(round(x, 2)) for x in sorted(where)[:8]) + (' 等' if len(where) > 8 else '')
        pair = (f'第 {s["n"]} 段里先后两遍（时间线 {sec(round(s["start"], 2))} 秒和 {sec(round(o["start"], 2))} 秒）' if s['n'] == o['n'] else
                f'第 {s["n"]} 段（时间线 {sec(round(s["start"], 2))} 秒）和第 {o["n"]} 段（时间线 {sec(round(o["start"], 2))} 秒）')
        out.append(pair + f'说的是同一句「{s["text"].strip()[:30]}」' + (f'，录音里第 {shown} 秒都说过' if len(where) > 1 else '')
                   + (f'。留后一遍，{fix}。' if s['n'] == o['n'] else f'。留第 {o["n"]} 段那遍，{fix}。'))
    if len(sure) > 1:
        out.append(f'一共 {len(sure)} 处，这里先给 {len(out)} 处，照着从上往下做，做完再出一次字幕，看还剩几处。')
    return out, alike


SUB_TRACK = re.compile(r'字幕|subtitles?|captions?', re.I)
HEARD_PAD = 0.18   # 字幕起止前后各放宽这么多秒找它底下说的词（和交片核对的口径一样）
HEARD_SHARE = 0.6  # 字幕的字有这么多按顺序出现在底下说的词里，算对得上


def spoken(doc, table, sentences=False, source=None):
    """时间线上口播轨说出来的每个词：[(起, 止, 词)]，按逐词时间换到时间线秒数。没转写过的录音不算。sentences 为真时每项多一个转写里的句号。"""
    out = []
    for t in doc['tracks']:
        if not isinstance(t, dict) or t.get('kind') != 'audio' or t.get('muted'):
            continue
        selected = t is source if source is not None else VOICE.search(str(t.get('name') or ''))
        if not selected:
            continue
        for c in t['clips']:
            if not isinstance(c, dict) or c.get('hidden') or not c.get('media') or c.get('media', '').replace('\\', '/') not in table:
                continue
            inn, speed, start = float(c.get('in', 0) or 0), float(c.get('speed', 1) or 1), float(c['start'])
            end_src = inn + float(c['duration']) * speed
            for sent, ws, we, w in table[c['media'].replace('\\', '/')]:
                if we <= inn + WORD_EDGE or ws >= end_src - WORD_EDGE:
                    continue
                out.append((start + (max(ws, inn) - inn) / speed, start + (min(we, end_src) - inn) / speed, w, *((sent,) if sentences else ())))
    return sorted(out)


def heard_fits(text, words, a, b):
    """这条字幕（a 到 b 秒）的字，按顺序有 HEARD_SHARE 以上出现在它底下说的词里。"""
    from .proof import flat
    want = flat(text)
    if not want:
        return True
    got = flat(''.join(w for s, e, w in words if a - HEARD_PAD <= (s + e) / 2 <= b + HEARD_PAD))
    if not got:
        return False
    same = sum(m.size for m in difflib.SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks())
    return same >= HEARD_SHARE * len(want)


def subs_drift(work, name, before, after, changed):
    """口播轨挪了、删了、剪了以后，字幕轨上哪几条和声音对不上了（改之前对得上、改之后对不上），哪段口播没字幕了，回一句和照抄的重放命令；
    都还对得上就说一句「不用重放」，免得自己写脚本重排字幕。没动口播轨、没有字幕、录音没转写过的不说。"""
    voice = [t for t in after['tracks'] if isinstance(t, dict) and t.get('id') in changed and t.get('kind') == 'audio' and VOICE.search(str(t.get('name') or ''))]
    subs = [t for t in after['tracks'] if isinstance(t, dict) and t.get('kind') == 'text' and SUB_TRACK.search(str(t.get('name') or ''))
            and any(isinstance(c, dict) and c.get('text') for c in t['clips'])]
    if not voice or not subs:
        return ''
    clips = [c for d in (before, after) for t in d['tracks'] if isinstance(t, dict) and t.get('kind') == 'audio' and VOICE.search(str(t.get('name') or ''))
             for c in t['clips'] if isinstance(c, dict) and c.get('media')]
    try:
        table, _, missing = word_table(work, clips)
    except (Bad, OSError, ValueError):
        table, missing = {}, ['']
    if missing:
        def spans(d):
            return {c['id']: (c['start'], c['start'] + c['duration'], c.get('in'), c.get('media')) for t in d['tracks'] if isinstance(t, dict) and t.get('id') in changed
                    for c in t['clips'] if isinstance(c, dict) and c.get('id')}
        a, b = spans(before), spans(after)
        windows = [w[:2] for k in set(a) | set(b) if a.get(k) != b.get(k) for w in (a.get(k), b.get(k)) if w]
        cues = [(c['start'], c['start'] + c['duration']) for d in (before, after) for t in d['tracks'] if isinstance(t, dict) and t.get('kind') == 'text'
                and SUB_TRACK.search(str(t.get('name') or '')) for c in t['clips'] if isinstance(c, dict) and c.get('text')]
        if not any(x < q and p < y for x, y in cues for p, q in windows):
            return ''
        return f'字幕和改过的口播对不对得上未核：{"、".join(m for m in missing if m)[:80] or "录音"} 没有逐词时间（先 material 转写）。'
    was, now = spoken(before, table), spoken(after, table)
    old = {c['id']: c for t in before['tracks'] if isinstance(t, dict) and t.get('kind') == 'text' for c in t['clips'] if isinstance(c, dict) and c.get('id')}
    said = []
    for t in subs:
        cues = sorted((c for c in t['clips'] if isinstance(c, dict) and c.get('text')), key=lambda c: c['start'])
        off, matched = [], 0
        for k, c in enumerate(cues, 1):
            o = old.get(c.get('id'))
            fit_before = bool(o) and heard_fits(o['text'], was, o['start'], o['start'] + o['duration'])
            matched += fit_before
            if fit_before and not heard_fits(c['text'], now, c['start'], c['start'] + c['duration']):
                off.append(f'第 {k} 条 {sec(round(c["start"], 2))} 秒「{str(c["text"]).replace(chr(10), "")[:12]}」')

        def bare(words):
            return [w for w in words if not any(c['start'] - HEARD_PAD <= (w[0] + w[1]) / 2 <= c['start'] + c['duration'] + HEARD_PAD for c in cues)]
        before_bare = {w[2] for w in bare(was)}
        lost, run = [], []
        for w in bare(now):
            if run and w[0] - run[-1][1] > WORD_GAP:
                lost.append(run)
                run = []
            run.append(w)
        lost = [r for r in (lost + [run] if run else []) if not all(x[2] in before_bare for x in r)]
        if off or lost:
            said.append(f'{label(t)}：' + '、'.join(off[:6]) + (f' 等 {len(off)} 条' if len(off) > 6 else '') + ('和声音对不上了' if off else '')
                        + ('；' if off and lost else '') + '、'.join(f'{sec(round(r[0][0], 2))} 到 {sec(round(r[-1][1], 2))} 秒说的「{join_words([x[2] for x in r])[:16]}」没有字幕' for r in lost[:4]))
    if not said and not matched:   # 译文、精简字幕从来没有逐字对上过：不能说「对得上」
        return '这条字幕轨和口播本来就没有逐字对上（译文或精简字幕），没按这次改动核。'
    if not said:
        return '字幕和改过的口播还对得上，不用重放字幕。'
    to = f' --to {subs[0]["id"]}' if len(subs) == 1 else ''
    return ('口播改了以后，' + '；'.join(said) + f'。照逐词时间重出整条字幕：cut words {name} --put --replace{to}'
            + f'（字幕照稿件改过字的，先 cut words {name} 出 .srt，改好字再 cut subs {name} 那份.srt --replace{to}）。')


def follow_subs(work, name, plan):
    """把 subs_drift 接到 cut trim、cut move、cut rm 的回话后面。step 会在原地改时间线，改之前的轨先拷一份。"""
    def wrapped(doc):
        change = plan(doc)
        before = dict(tracks=deepcopy(doc['tracks']))
        say = change['say']

        def said(d):
            text = say(d)
            if change.get('unchanged') or d is None or not isinstance(d.get('tracks'), list):
                return text
            try:
                note = subs_drift(work, name, before, d, set(change.get('tracks') or ()))
            except (KeyError, TypeError, ValueError, AttributeError):
                note = ''
            end = rev(d)
            return text[:-len(end)] + note + end if note and text.endswith(end) else text + note
        change['say'] = said
        return change
    return wrapped


def plain_said(text):
    """认同一句用：只留字母数字、英文小写，地得他她当成的的它它（和交片核对 material 的 sync.plain 一样）。"""
    return ''.join(c for c in str(text or '').lower() if c.isalnum()).translate(str.maketrans('地得他她', '的的它它'))


def locate_cue(start, end, line, text, stamps, starts):
    """在字幕原位前后 9 秒里找这一整句说在哪：(起, 止)，找不到或拿不准回 None。和交片核对 material 的 sync.locate 同一套，
    这样照它重排过的字幕，交片对时一定认得上。"""
    from bisect import bisect_left
    key = plain_said(line)
    if not stamps or not 4 <= len(key) <= 120:
        return None
    lo, hi = bisect_left(starts, start - 9), bisect_left(starts, end + 9)
    if any(y - x > 1.6 and x < end and y > start for x, y in stamps[lo:hi]):
        return None
    pos = text.find(key, lo, hi)
    choices = []
    while pos >= 0:
        choices.append((stamps[pos][0], stamps[pos + len(key) - 1][1]))
        pos = text.find(key, pos + 1, hi)
    if choices:
        if len(choices) > 1 and not any(x < end and y > start for x, y in choices):
            return None
        return min(choices, key=lambda pair: abs(pair[0] - start) + abs(pair[1] - end))
    if len(key) < 7 or hi - lo > 800:
        return None
    match = difflib.SequenceMatcher(None, key, text[lo:hi], autojunk=False).find_longest_match()
    if match.size >= .8 * len(key) and text.find(key[match.a:match.a + match.size], lo + match.b + 1, hi) < 0:
        i = lo + match.b
        return stamps[i][0], stamps[i + match.size - 1][1]
    return None


CUT_PAUSE = 0.005   # 剪口两边的字界差不到这么多秒算零停顿（转写的起止只记到毫秒，留一点舍入）；和 material 对稿 collate.TOUCH 一样
RETIME_PAD, RETIME_JOIN = 0.15, 0.35   # 最后一个字说完多留几秒；和下一条之间小于这么多的缝补上（和 cut words 出字幕一样）


def together(cues):
    """双语同轨：有两条同时显示超过 0.2 秒，一条是中文、一条是没有汉字的外文。同一种文字的重叠（手挪出来的）不算，照常重排、把重叠去掉。"""
    def cjk(t):
        return bool(re.search(r'[㐀-鿿]', str(t)))
    cues = sorted(cues, key=lambda c: c[0])
    return any(min(b1, b2) - a2 > 0.2 and cjk(t1) != cjk(t2) and re.search(r'[A-Za-z]', str(t1) + str(t2))
               for k, (a1, b1, t1) in enumerate(cues) for a2, b2, t2 in cues[k + 1:k + 4] if a2 < b1)


def retimed(cues, text, stamps):
    """每条字幕照逐词时间重排起止，字不动：[(原起, 原止, 字)] → [(新起, 新止, 找到没有)]。找不到的不动；
    找到的位置比上一条还早（同一句在附近说了两遍）也不动。交片核对 material 的 sync.retimed 是同一套。"""
    if together(cues):   # 同一条轨上两条字幕同时显示（中英各一条）：重排会把它们排散，不排，交给人看
        return [(a, b, False) for a, b, _ in cues]
    starts = [a for a, _ in stamps]
    out = []
    for a, b, line in cues:
        got = locate_cue(a, b, line, text, stamps, starts)
        if got and (not out or got[0] >= out[-1][0]):
            out.append([got[0], got[1] + RETIME_PAD, True])
        else:
            out.append([a, b, False])
    for k in range(len(out) - 1):
        nxt = out[k + 1][0]
        if out[k][2] and (out[k][1] > nxt or 0 < nxt - out[k][1] < RETIME_JOIN):
            out[k][1] = nxt
    return [tuple(x) for x in out]


RETIME_LEFT = 0.3   # 对不上的那句最多让到只剩这么多秒，再短就看不清了


def settled(cues, fresh):
    """重排后互相压着的理开：[(新起, 新止)]、尾巴让短的句号、排不下的 [(前一句, 后一句, 没动的那句)]，都从 0 数。
    对不上的那句开头不动，尾巴让到后一句开头；让不下的，对上的那句放回原来的时间，别的照样排。原来就叠着、这次都没动的不管。"""
    old = [(a, b) for a, b, _ in cues]
    moves = [found and b - a > EPS for a, b, found in fresh]
    stuck = []
    while True:
        spans = [fresh[k][:2] if moves[k] else old[k] for k in range(len(cues))]
        cut, last, bad = [], None, None
        for k, (a, b) in enumerate(spans):
            if last is not None and (moves[last] or moves[k]) and spans[last][1] > a + EPS:
                s, e = spans[last]
                need = 0.05 if moves[last] else min(RETIME_LEFT, old[last][1] - old[last][0])
                if a - s < need - EPS:
                    bad = (last, k, k if moves[k] else last)
                    break
                spans[last] = (s, a)
                if not moves[last] and e - a > 1e-3:
                    cut.append(last)
            if last is None or spans[k][1] >= spans[last][1]:
                last = k
        if bad is None:
            return spans, cut, stuck
        moves[bad[2]] = False
        stuck.append(bad)


def retime_subs(work, me, name, doc, table, to, why, force, source=None):
    """cut words 集名 --retime：字幕轨上每条字不动，起止照口播的逐词时间重排，适合照文稿改了字、重新断了句、起止是手填的字幕。cut words --put --replace 会把改过的字换回转写原文，模型不抄。"""
    subs = [t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'text' and SUB_TRACK.search(str(t.get('name') or '')) and t.get('clips')]
    if to:
        subs = [track_of(doc, to)]
    if len(subs) != 1:
        raise Bad(f'有 {len(subs)} 条带字幕的文字轨，用 --to 写重排哪一条，例：cut words {quoted(name)} --retime --to t1。' if subs else
                  '没有名字带「字幕」的文字轨可重排。先放字幕（cut words 集名 --put），再 --retime。')
    t = subs[0]
    text, stamps = '', []
    for t0, t1, w in spoken(doc, table, source=source):
        piece = plain_said(w)
        text += piece
        stamps += [(t0, t1)] * len(piece)
    cues = sorted((c for c in t['clips'] if isinstance(c, dict) and str(c.get('text') or '').strip()), key=lambda c: c['start'])
    if not cues:
        raise Bad(f'{label(t)} 上没有字幕。')
    if together([(c['start'], c['start'] + c['duration'], str(c.get('text') or '')) for c in cues]):
        return (f'{label(t)} 上有两条字幕同时显示（中英各占一条之类），照逐词时间重排会把它们排散，没有动。'
                '要对齐就分成两条轨（中文一条、译文一条）再对中文那条 --retime --to 轨，或者手挪。')
    fresh = retimed([(c['start'], c['start'] + c['duration'], str(c['text'])) for c in cues], text, stamps)
    spans, cut, stuck = settled([(c['start'], c['start'] + c['duration'], c['text']) for c in cues], fresh)
    moved = [(c, r6(a), r6(b - a)) for c, (a, b) in zip(cues, spans) if b - a > EPS and (abs(a - c['start']) > 1e-3 or abs(b - a - c['duration']) > 1e-3)]
    lost = [k for k, (_, _, found) in enumerate(fresh, 1) if not found]
    left = (f'第 {"、".join(map(str, lost[:8]))}{" 等" if len(lost) > 8 else ""} 条在口播里找不到整句（改写太多，或太短），开头没动，未核。' if lost else '')
    if cut:
        left += (f'其中第 {"、".join(str(k + 1) for k in cut[:8])}{" 等" if len(cut) > 8 else ""} 条的结尾和后一句叠住，让到了后一句开头。')

    def line(k):
        return f'第 {k + 1} 条「{str(cues[k]["text"])[:12]}」（{cues[k]["id"]}）'
    for one, two, still in stuck[:4]:
        left += (f'{line(one)}和{line(two)}排不下，第 {still + 1} 条留在原来的时间。照录音核对这两句，用 cut merge {quoted(name)} {cues[one]["id"]} {cues[two]["id"]} 合成一条，'
                 '或用 cut trim、cut move 改好其中一条，再对齐一次。')
    if len(stuck) > 4:
        left += f'还有 {len(stuck) - 4} 处也排不下，改好这几处再对齐会接着列。'
    if not moved and (lost or stuck):
        return f'{label(t)} 没有调整字幕时间。' + left
    if not moved:
        return f'{label(t)} 上 {len(cues)} 条字幕都已经照口播的逐词时间排好，没有要挪的。' + left

    def plan(d):
        if d != doc:
            raise Bad('核对期间时间线变了，请重新对齐字幕。')
        tt = track_of(d, t['id'])
        ids = {c['id']: (a, n) for c, a, n in moved}
        # 最后再查一遍：这次挪出来的重叠一处都不存（没有字的片段不参加对齐，也在这里查）；原来就叠着、没动的照旧
        spans = sorted((*ids.get(c['id'], (c['start'], c['duration'])), c['id']) for c in tt['clips'])
        hit = next(((x, y) for (a, n, x), (b, _, y) in zip(spans, spans[1:]) if a + n > b + EPS and (x in ids or y in ids)), None)
        if hit:
            raise Bad(f'对齐后 {hit[0]} 和 {hit[1]} 会叠在一起，原时间没动。先用 cut move 或 cut trim 把这两条错开，再对齐一次。')

        def apply(d2):
            for c in track_of(d2, t['id'])['clips']:
                if c.get('id') in ids:
                    c['start'], c['duration'] = ids[c['id']]
            track_of(d2, t['id'])['clips'].sort(key=lambda c: c['start'])
        first = min(a for _, a, _ in moved)
        return dict(what=fill('op.subs'), track=tt['id'],
                    at=first, dur=r6(max(a + n for _, a, n in moved) - first), tracks=[tt['id']], apply=apply, say=lambda d2: rev(d2))
    done = step(work, me, name, 'subs', plan, why or '字不动，照口播的逐词时间重排字幕起止', force, near=dict(track=t['id']))
    worst = max(abs(a - c['start']) for c, a, _ in moved)
    return (f'照口播的逐词时间重排了 {label(t)} 上 {len(moved)} 条字幕的起止（字没动，挪得最多的一条 {sec(round(worst, 2))} 秒）。{done}' + left)


def word_srt(cues):
    return ''.join(f'{k}\n{stamp_srt(s)} --> {stamp_srt(e)}\n{w}\n\n' for k, (s, e, w) in enumerate(cues, 1))


def word_rows(work, clips, table, used, as_csv=False):
    rows = [['保留或删掉', '素材', '从第几秒', '到第几秒', '放在时间线第几秒', '说的话'] + (['原因'] if as_csv else [])]
    for media, spans_ in used.items():
        words = table[media.replace('\\', '/')]
        drops = drop_notes(work, media) if as_csv else []
        why = lambda s, e: '；'.join(dict.fromkeys(h for d0, d1, h in drops if d0 < (e if e is not None else 1e9) - 0.05 and d1 > s + 0.05)) or '时间线上没用这一段'   # noqa: E731
        mark = 0.0
        for s0, s1, n in sorted(spans_):
            gone = [w for _, ws, we, w in words if ws >= mark - WORD_EDGE and we <= s0 + WORD_EDGE]
            if gone and s0 - mark > 0.05:
                rows.append(['删掉', media, sec(round(mark, 3)), sec(round(s0, 3)), '', join_words(gone)] + ([why(mark, s0)] if as_csv else []))
            kept = [w for _, ws, we, w in words if ws >= s0 - WORD_EDGE and we <= s1 + WORD_EDGE]
            at = next(c['start'] for k, c in enumerate(clips, 1) if k == n)
            rows.append(['保留', media, sec(round(s0, 3)), sec(round(s1, 3)), sec(round(at, 3)), join_words(kept)] + ([''] if as_csv else []))
            mark = max(mark, s1)
        rest_words = [w for _, ws, we, w in words if ws >= mark - WORD_EDGE]
        if rest_words:
            rows.append(['删掉', media, sec(round(mark, 3)), '', '', join_words(rest_words)] + ([why(mark, None)] if as_csv else []))
    return rows


def cmd_seams(work, me, argv):
    from . import seams
    return seams.command(work, me, argv)


def cmd_words(work, me, argv, heard=None):
    rest, _ = split_sets(argv)
    renamed = ''
    p = parser('words')
    p.add_argument('--track', default='')
    p.add_argument('--srt', default='')
    p.add_argument('--list', dest='listing', default='')
    p.add_argument('--lines', default='2')
    p.add_argument('--chars')
    p.add_argument('--snap', action='store_true')
    p.add_argument('--put', action='store_true')
    p.add_argument('--to', default='')
    p.add_argument('--replace', action='store_true')
    p.add_argument('--retime', action='store_true')
    a = p.parse_args(rest)
    if a.lines.strip() not in ('1', '2'):
        raise Bad('--lines 写 1 或 2：每条字幕最多几行（不写是 2；客户要单行字幕写 1）。')
    if a.chars is not None and not re.fullmatch(r'[1-9]|[1-5][0-9]|60', a.chars):
        raise Bad('每行最多 1 到 60 字，比如 cut words 集名 --chars 12。')
    most = int(a.lines)
    name, rel, path = episode(work, a.episode)
    srt_rel, target = made_file(work, a.srt or f'.creator/scratch/字幕_{name}.srt', '.srt', '--srt', f'.creator/scratch/字幕_{name}.srt')   # 写之前先查，写不了就别白算
    list_rel, list_out = made_file(work, a.listing, ('.tsv', '.csv'), '--list', '.creator/scratch/口播清单.tsv') if a.listing else ('', None)
    doc = load_doc(path, rel)
    if a.track:
        t = track_of(doc, a.track)
    else:
        found = [x for x in doc['tracks'] if isinstance(x, dict) and x.get('kind') == 'audio' and VOICE.search(str(x.get('name') or '')) and x.get('clips')]
        if not found:   # 没有名字像口播的轨：哪条声音轨上放的是转写过的录音，就是它
            table = material_words(work)
            found = [x for x in doc['tracks'] if isinstance(x, dict) and x.get('kind') == 'audio' and x.get('clips')
                     and any(isinstance(c, dict) and c.get('media') and words_source(work, c['media'], table) for c in x['clips'])]
            if len(found) != 1:
                raise Bad('没找到口播轨：轨的名字里要带「口播」「旁白」「配音」之类的字。口播在哪条声音轨就用 --track 写出来，例：cut words 集名 --track a3。')
            renamed = (f'没有名字带「口播」的轨，{label(found[0])} 上放的是转写过的录音，照它出的字幕；它就是口播的话把轨名改了：'
                       f'cut track {name} rename {found[0]["id"]} 口播。')
        t = found[0]
    if t['kind'] != 'audio':
        raise Bad(f'{label(t)} 不是声音轨。--track 写口播所在的那条声音轨（cut show 看编号）。')
    clips = sorted((c for c in t['clips'] if isinstance(c, dict) and c.get('media') and not c.get('hidden')), key=lambda c: c['start'])
    if not clips:
        raise Bad(f'{label(t)} 上没有口播片段。先把口播放上去（cut add 集名 --rows 口播单子.tsv --track {t["id"]}），再出字幕。')
    table, via, missing = word_table(work, clips)
    if missing:
        raise Bad('这几段录音还没用 material 转写过，没有逐词时间，字幕一条都没出：' + '、'.join(missing[:6])
                  + f'。每段运行一次 material 录音文件（比如 material {missing[0]}），转好了再运行这一条。')
    if a.retime:
        return retime_subs(work, me, name, doc, table, a.to, a.why, a.force, t)
    snapped_note = ''
    if a.snap:
        places, moved, stuck, total = snap_cuts(doc, t, clips, table)
        left = f'还剩 {len(stuck)} 处挪不开，要人对着录音看：' + '；'.join(stuck[:8]) + ('等' if len(stuck) > 8 else '') + '。' if stuck else ''
        if places:
            def plan(d):
                tt = track_of(d, t['id'])

                if tt != t or d['revision'] != doc['revision']:
                    raise Bad('口播轨已经变了。请先用 cut show 核对，再重新调整剪口。')

                def apply(d2):
                    apply_word_cuts(track_of(d2, t['id']), places)
                first_at = min(v[0] for v in places.values())
                return dict(what=fill('op.trim'), track=tt['id'], at=first_at, dur=r6(max(v[0] + v[2] for v in places.values()) - first_at),
                            tracks=[tt['id']], apply=apply, say=lambda d2: d2['revision'])
            done = step(work, me, name, 'trim', plan, a.why or '照逐词时间把刀口挪回词缝', a.force, near=dict(track=t['id']))
            way = '往后' if total > 0 else '往前'
            snapped_note = (f'照逐词时间挪了 {moved} 处刀口（第 {done} 版），{label(t)} 上后面的段跟着{way}挪了 {sec(round(abs(total), 2))} 秒，画面和字幕没动，'
                            f'要对齐就照这个数挪。{left}')
            doc = load_doc(path, rel)
            t = track_of(doc, t['id'])
            clips = sorted((c for c in t['clips'] if isinstance(c, dict) and c.get('media') and not c.get('hidden')), key=lambda c: c['start'])
        else:
            snapped_note = '刀口都在词缝里，没有要挪的。' + left if not stuck else left
    cues, edges, used, twice, pauses = word_cues(doc, t, clips, table, most, int(a.chars) if a.chars else None)
    try:
        again = said_twice(name, clips, table)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, ZeroDivisionError):   # 自查出意外不拖垮出字幕
        again = None
    target.parent.mkdir(parents=True, exist_ok=True)
    actual = save_text(target, word_srt(cues), encoding='utf-8')
    srt_rel = Path(srt_rel).with_name(actual.name).as_posix()
    lines = [f'{label(t)} 上 {len(clips)} 段口播，用了 {len({c["media"] for c in clips})} 段录音的逐词时间，换算出 {len(cues)} 条字幕'
             f'（每条{"一行" if most == 1 else "两行以内"}、6 秒以内），存在 {srt_rel}。字是本机转写的，人名、外文词照听写或文稿改好这份再放。']
    if word_break.library() is None and any(CJK.search(c[2]) for c in cues):
        lines.append('未核，系统词界不可用，逐字时间的中文折行可能拆词。')
    lines += [renamed] if renamed else []
    lines += [snapped_note] if snapped_note else []
    lines += [f'{m} 是 audiofix 由 {src} 处理出来的、一样长，用的是 {src} 的逐词时间。' for m, src in via.items()]
    checks = []
    if edges:
        shown = '、'.join(f'第 {n} 段（时间线 {sec(round(at, 2))} 秒，「{w}」）' for n, w, at in edges[:6])
        checks.append(f'有 {len(edges)} 处剪开的地方切进了词里：{shown}' + (f' 等' if len(edges) > 6 else '') + '。照逐词时间把这几段的入点、出点挪到词外面（cut set 或 cut trim）。')
    if twice:
        checks.append('同一段录音用了两次，会听到同一句两遍：' + '；'.join(twice[:4]) + '。删掉其中一段（要后面跟着挪就加 --ripple）。')
    if again and again[0]:
        checks.append('同一句话在口播轨上说了两遍（录音里是两次不同的说法）：' + ' '.join(again[0]) + '有意重复的（排比、副歌、先引原话再评论）不用管。')
    if again and again[1]:
        checks.append('这几处两句像，先核对文稿：' + '；'.join(again[1]) + '。可能是排比、对照的好话，字不一样就多半两句都要留。核实是说错重来的，才去掉说错的那遍。')
    if again is None:
        checks.append('同一句话有没有说两遍没查成，未核。')
    if pauses:
        checks.append('口播之间有空当超过 1 秒：' + '、'.join(f'时间线 {sec(round(s, 2))} 到 {sec(round(e, 2))} 秒' for s, e in pauses[:6])
                      + '。有意留的不用管，不是就把后面的往前挪。')
    lines.append('自查：' + ' '.join(checks) if checks else '自查：剪开的地方都没切进词里，同一段录音没用两次，同一句话没说两遍，口播之间没有超过 1 秒的空当。')
    if a.listing:
        out = list_out
        as_csv = list_rel.lower().endswith('.csv')   # 要 CSV 就直接出，不让成员自己转
        rows = word_rows(work, clips, table, used, as_csv)
        out.parent.mkdir(parents=True, exist_ok=True)
        if as_csv:   # Excel 直接双击打开不乱码：UTF-8 带 BOM、Windows 换行
            import csv
            import io
            buf = io.StringIO()
            csv.writer(buf, lineterminator='\r\n').writerows(rows)
            actual = save_text(out, buf.getvalue(), encoding='utf-8-sig', newline='')
        else:
            actual = save_text(out, '\n'.join('\t'.join(str(x) for x in r) for r in rows) + '\n', encoding='utf-8')
        list_rel = Path(list_rel).with_name(actual.name).as_posix()
        lines.append(f'保留和删掉的段写在 {list_rel}（每行：保留或删掉、素材、从第几秒到第几秒、放在时间线第几秒、说的话' + ('、删掉的原因' if as_csv else '') + '）。'
                     + ('要交 CSV 就交这份，不用再自己转。' if as_csv else ''))
    if a.put:
        more = [name, srt_rel] + (['--track', a.to] if a.to else []) + (['--replace'] if a.replace else []) + (['--why', a.why] if a.why else []) + (['--force'] if a.force else [])
        put = cmd_subs(work, me, more, heard)
        lines.append(put[0] if isinstance(put, tuple) else put)
    else:
        from .main import command_target
        extra = f' --chars {a.chars}' if a.chars and most == 2 else ''
        lines.append(f'要放上字幕轨就加 --put（已有字幕要换掉再加 --replace）。要照稿件用字，保留这份字幕的逐词起止，改好文字再用 cut subs {command_target(name)} {command_target(srt_rel)}{extra} 放。')
    return '\n'.join(lines)


def drop_notes(work, media):
    """material 转写这段录音时记下的删句清单：[(原录音起, 原录音止, 怎么处理)]，只要「删」开头的；没有回空。"""
    out = []
    from . import word_files
    for manifest in word_files.manifests(work):
        try:
            if json.loads(word_files.text(work, manifest)).get('source', '').replace('\\', '/') != media.replace('\\', '/'):
                continue
            text = word_files.text(work, manifest.parent / '删句清单.tsv')
        except (OSError, ValueError, AttributeError, RecursionError, Bad):
            continue
        for line in text.splitlines():
            cells = line.split('\t')
            if len(cells) >= 4 and cells[3].startswith('删'):
                try:
                    out.append((float(cells[1]), float(cells[2]), cells[3]))
                except ValueError:
                    continue
    return out


def made_file(work, given, suffix, flag, example):
    """cut words 写出来的 .srt、.tsv 放在哪：(规整后的相对路径, 绝对路径)。只写项目里；.creator 里面是软件自己的文件，只有 .creator/scratch 下面能写；
    已有文件一律另存。"""
    rel = str(given).replace('\\', '/').strip()
    while rel.startswith('./'):
        rel = rel[2:]
    allowed = (suffix,) if isinstance(suffix, str) else tuple(suffix)
    if not rel or Path(rel).suffix.lower() not in allowed:
        raise Bad(f'{flag} 写项目里的一个 {" 或 ".join(allowed)} 文件，比如 {example}。')
    target = inside(work, rel)
    parts = [x.lower() for x in target.relative_to(Path(os.path.realpath(work))).parts]
    scratch = len(parts) > 2 and parts[:2] == ['.creator', 'scratch']
    if parts[0] == '.creator' and not scratch:
        raise Bad(f'{rel} 在 .creator 里，是软件自己的内部文件，不写（.creator/scratch 下面可以），比如 {example}。')
    return rel, target


def stamp_srt(v):
    ms = int(round(max(0.0, v) * 1000))
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


GAP_WORDS = ('空', '静音', '空白', '留空', 'gap', 'blank', 'silence')   # 单子里素材那一格写这些：这一行只空出一段


def shot_number(title):
    """白模用「镜1 推门」，也认剪辑表里的「01 推门」。不要从镜名中间猜镜号。"""
    m = re.fullmatch(r'(?:镜|镜头)?([0-9]{1,8})(?:\s+.*)?', title.strip()) if isinstance(title, str) else None
    return int(m[1]) if m and int(m[1]) else None


def swap_sheet(work, given):
    rel, text = small_text(work, given, {'.csv'}, '四列剪辑表')
    rows, measured = checked_rows(work, rel, text, updating=True)
    media = rows[0][0]
    info = measured.get(media) or {}
    if info.get('kind') != 'video' or not finite(info.get('duration')) or info['duration'] <= 0:
        raise Bad(f'读不出 {media} 的视频长度，无法核对镜头。')
    g = media_grid(work, media, 'video')
    shots, last = {}, 0
    for _, start, length, title in sorted(rows, key=lambda row: row[1]):
        n = shot_number(title)
        if not n:
            raise Bad(f'第四列「{title}」没有明确的镜号。请写成「镜1 推门」。')
        if n in shots:
            raise Bad(f'四列表里的镜{n} 重复了。每个镜号只能写一行。')
        if start < last - EPS or start + length > info['duration'] + .001:
            raise Bad(f'镜{n} 和前一镜重叠，或超出了 {media} 的长度。请检查四列表的起点和时长。')
        last = start + length
        shots[n] = {'media': media, 'shot': title, 'in': r6(in_point(g, str(start), '素材入点')), 'duration': r6(length)}
    return media, info, shots


def legacy_shots(work, doc, old, pairs):
    """旧版没有原入点。只接受按镜号完整铺满旧片、没有缺口或重叠的原始素材区间。"""
    info = known(doc, old) or {}
    problem = '这份旧时间线没有记录镜头的原入点，且无法从旧素材完整还原。请逐段核对并用「替换素材」单独更换。'
    if info.get('kind') != 'video' or not finite(info.get('duration')) or not info['duration']:
        raise Bad(problem)
    rel, path = media_path(work, old)
    if project_entry(work, rel) != path or not live.plain_file(path):
        raise Bad(problem)
    g, start, sources = grid(path), 0.0, {}
    for n, _, c in sorted(pairs, key=lambda x: x[0]):
        if (n in sources or c.get('freeze') or c.get('speed', 1) != 1 or 'shot_source' in c
                or not finite(c.get('in')) or abs(c['in'] - in_point(g, str(start), '素材入点')) > .0001):
            raise Bad(f'镜{n} 无法确认。{problem}')
        sources[n] = {'media': old, 'shot': c['shot'], 'in': c.get('in', 0), 'duration': c['duration']}
        start += c['duration']
    if abs(start - info['duration']) > .001:
        raise Bad(problem)
    return sources


def swap_edits(work, doc, sheet, selected=None):
    """页面和命令共用。只按素材所在目录和镜号认，时间线上的先后、轨道和位置都可以改。"""
    media, info, shots = sheet
    folder = Path(media).parent
    pairs, originals, clip_ids = [], set(), set()
    for t in doc['tracks']:
        for c in t['clips']:
            if c['id'] in clip_ids:
                raise Bad('有重复的片段编号，无法判断要更新哪一段。')
            clip_ids.add(c['id'])
            if t['kind'] != 'video':
                continue
            old = c.get('media')
            if (not old or Path(old).parent != folder
                    or ((known(doc, old) or {}).get('kind') or media_kind(old)) != 'video'):
                continue
            source = c.get('shot_source')
            n = shot_number(c.get('shot'))
            if source is not None:
                if not isinstance(source, dict) or source.get('media') != old or not shot_number(source.get('shot')):
                    raise Bad(f'{c["id"]} 的原镜头信息不完整，无法判断原入点。')
                if n and n != shot_number(source['shot']):
                    raise Bad(f'{c["id"]} 的镜号和原镜号不一致，请先核对镜名。')
                n = shot_number(source['shot'])
            if n:
                pairs.append((n, t, c))
                if n in shots:
                    originals.add(old)
    pairs = [(n, t, c) for n, t, c in pairs if c['media'] in originals]
    if not pairs:
        raise Bad(f'时间线上找不到来自「{folder}」且带镜号的画面。请核对集名和场景。')
    if len(originals) != 1:
        raise Bad(f'「{folder}」里有多份带镜号的素材，无法判断要更新哪一份。请逐段核对。')
    old = next(iter(originals))
    if selected is not None and not any(c['id'] == selected for _, _, c in pairs):
        raise Bad('这张表和选中的镜头不属于同一组，请核对场景和文件夹。')
    if Path(old) == Path(media):
        raise Bad('时间线已经使用这份素材。请先另存新版预演片并选用新版的四列表。')
    found = {n for n, _, _ in pairs}
    if found != set(shots):
        missing = sorted(found - shots.keys())
        side, nums = ('新表', missing) if missing else ('时间线', sorted(shots.keys() - found))
        raise Bad(f'{side}缺少镜{"、镜".join(map(str, nums[:10]))}，镜号对不上。请核对增删的镜头。')
    legacy = legacy_shots(work, doc, old, pairs) if any('shot_source' not in c for _, _, c in pairs) else {}
    edits, seen = [], {}
    for n, t, c in pairs:
        open_track(t)
        src, new = c.get('shot_source') or legacy.get(n), shots[n]
        if (not src or not finite(src.get('in')) or src['in'] < 0 or not finite(src.get('duration'))
                or src['duration'] <= 0 or src != seen.setdefault(n, src)):
            raise Bad(f'镜{n} 的原入点或原长度不明确，请逐段核对。')
        if (not finite(c.get('in')) or not finite(c.get('speed', 1)) or c.get('speed', 1) <= 0
                or not finite(c.get('duration')) or c['duration'] <= 0):
            raise Bad(f'镜{n} 的入点、时长或速度不明确，请核对片段。')
        offset = r6(c['in'] - src['in'])
        needed = offset + (0 if c.get('freeze') else c['duration'] * c.get('speed', 1))
        if offset < 0 or offset >= src['duration'] or needed > src['duration'] + EPS:
            raise Bad(f'镜{n} 的片段 {c["id"]} 用到了原镜头以外的画面，无法保留剪点。')
        if offset >= new['duration'] or needed > new['duration'] + EPS:
            raise Bad(f'镜{n} 新画面只有 {sec(new["duration"])} 秒，{c["id"]} 要用到镜内第 {sec(needed)} 秒。请延长新镜头。')
        edit = dict(id=c['id'], track=t['id'], media=media, shot_source=new)
        edit['in'] = r6(new['in'] + offset)
        if c.get('shot') == src['shot']:
            edit['shot'] = new['shot']
        edits.append(edit)
    return dict(edits=edits, old=old, media=media, info=info, count=len(shots))


def sheet_media(work, rel):
    """一张四列表指向的素材。读不出、不是小片表或素材已经不在，都回 None。"""
    import csv
    try:
        _, text = small_text(work, rel, {'.csv'}, '四列剪辑表')
        for row in csv.reader(text.splitlines()):
            if len(row) == 4 and row[0].strip() not in ('', '素材', 'media'):
                media, path = media_path(work, row[0].strip())
                return (media, path) if shot_number(row[3]) else None
    except (Bad, OSError, ValueError, csv.Error):
        pass
    return None


def latest_sheet(work, doc, selected):
    """窗口没有指定表时，在选中画面的素材文件夹里找最新一版小片的表。
    同名小片比版本号，不同名的比小片写好的时间。以前每次出片都写进同一张表，那张表也按它指向的小片来比。"""
    old = clip_of(doc, selected)[1].get('media')
    if not old:
        raise Bad('选中的片段没有素材，请改选白模画面。')
    folder = Path(old).parent.as_posix()
    newest = {}
    for entry in sorted(project_entry(work, folder).iterdir()):
        if entry.suffix.lower() != '.csv':
            continue
        rel = entry.name if folder == '.' else f'{folder}/{entry.name}'
        media, path = sheet_media(work, rel) or (None, None)
        if not media or Path(media).parent.as_posix() != folder:
            continue
        m = re.fullmatch(r'(.*)_v([0-9]{1,9})', Path(media).stem)
        name, version = (m[1], int(m[2])) if m else (Path(media).stem, 0)
        rank = (version, entry.stem == Path(media).stem, path.stat().st_mtime_ns, rel)
        newest[name] = max(newest.get(name, rank), rank)
    if not newest:
        raise Bad(f'「{folder}」里没有找到新版小片的剪辑表。请先在白模里重新出一版小片，或者填写剪辑表在项目里的位置。')
    return max(newest.values(), key=lambda rank: rank[2])[3]


def swap_preview(folder, edit):
    # 窗口只拿到替换清单。确认、撤销和保存走剪辑页原来的路径。
    rows = {}
    try:
        work = Path(folder).resolve(strict=True)
        rows = dict(rows=edit['rows'] or latest_sheet(work, edit['doc'], edit['selected']))
        return dict(swap_edits(work, edit['doc'], swap_sheet(work, rows['rows']), edit['selected']), **rows)
    except Bad as problem:
        return dict(message=str(problem), **rows)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return dict(message='没能核对剪辑表和原镜头。请检查文件位置和镜号，原剪辑没有改动。')


def swap_rows(work, me, argv):
    if sum(x == '--rows' or x.startswith('--rows=') for x in argv) != 1:
        raise Bad('每次只更新一张四列表。')
    p = parser('swap')
    p.add_argument('--rows', required=True)
    p.add_argument('--confirm-voice', action='store_true')
    a = p.parse_args(argv)
    name, _, _ = episode(work, a.episode)
    try:
        sheet = swap_sheet(work, a.rows)
    except Bad as problem:
        raise Bad(f'{problem} 这一批没有改动。请核对四列表后重试。') from problem

    was, now = {}, {}

    def plan(doc):
        was.update(unmasked.pictures(doc))
        result = swap_edits(work, doc, sheet)
        edits = {e['id']: e for e in result['edits']}
        ids = list(dict.fromkeys(e['track'] for e in edits.values()))
        what = f'更新了 {result["count"]} 个镜头，共 {len(edits)} 段画面'

        def apply(d):
            remember(d, result['media'], result['info'])
            for t in d['tracks']:
                for c in t['clips']:
                    if c['id'] in edits:
                        c.update({k: v for k, v in edits[c['id']].items() if k not in ('id', 'track')})
        return dict(what=what, track=ids[0], tracks=ids, apply=apply,
                    say=lambda d: now.update(doc=d) or f'{what}。{result["old"]} 换成了 {result["media"]}。剪点、其他素材、音轨和字幕都保留。'
                    + rev(d) + f'用 cut show {name} 核对。')
    try:
        said = step(work, me, name, 'set', voice_guard.guarded(plan, a, name), a.why, a.force)
        return unmasked.batch(work, was, now.get('doc'), said)
    except Bad as problem:
        raise Noted(f'{problem} 这一批没有改动。用 cut show {name} 核对。') from problem


def swapped_clip(doc, t, c, mrel, kind, info, inn):
    """普通替换只更改来源。新素材装不下整段时，两个入口都保留原剪点。"""
    open_track(t)
    if t['kind'] == 'text' or c.get('solid') or not c.get('media'):
        raise Bad(f'{c.get("id")} 是{"文字" if t["kind"] == "text" else "纯色"}片段，没有素材可换。文字用 cut set 改 text=。')
    if kind == 'audio' and t['kind'] == 'video':
        raise Bad(f'{mrel} 是声音文件，换不到画面轨 {label(t)} 的片段上。')
    if t['kind'] == 'audio' and (kind == 'image' or (info or {}).get('has_audio') is False):
        raise Bad(f'{mrel} 没有声音，换到音频轨 {label(t)} 上听不到。')
    if not finite(inn) or inn < 0 or (kind == 'image' and inn != 0):
        raise Bad('截取起点不能是负数。图片从第 0 秒开始，视频和声音可以指定 --in 秒数。')
    old = c['media']
    fresh = dict(c, media=mrel, **{'in': r6(inn)})
    if old != mrel:
        fresh.pop('shot_source', None)
    was_still = ((known(doc, old) or {}).get('kind') or media_kind(old)) == 'image'
    if kind == 'image':
        fresh['freeze'] = True
        fresh.pop('reverse', None)
    elif was_still:   # 原来是图片才定格的：换成视频就照常播
        fresh.pop('freeze', None)
    fits(fresh, info)
    return fresh


def single_swap_preview(edit, work=None):
    doc, info = edit['doc'], edit['info']
    t, c = clip_of(doc, edit['id'])
    media, kind = edit['media'], info['kind']
    if (not isinstance(media, str) or not media or kind not in ('video', 'audio', 'image')
            or (kind != 'image' and (not finite(info['duration']) or info['duration'] <= 0))):
        raise Bad('这个文件读不出来')
    try:
        start = edit.get('start', 0)
        if not finite(start) or start < 0 or start > LONGEST:
            raise Bad('截取起点无效。')
        g = None
        if start and kind == 'video':
            from . import word_files
            if work is None or media_kind(media) != 'video':
                raise Bad('请选择项目内的视频。')
            placeable(media.replace(chr(92), '/'))
            path, stat = word_files.checked(work, media)
            g = grid(path)
            if not _same_media(stat, word_files.checked(work, media)[1]):
                raise Bad('素材更新了，请重新选择。')
        inn = in_point(g, str(start), '--in')
        fresh = swapped_clip(doc, t, c, media, kind, info, inn)
        trial = dict(media={media: info}, tracks=[dict(t, clips=[fresh])])
        risks, _ = voice_guard.describe(dict(doc, tracks=[dict(t, clips=[c])]), trial, [t['id']])
        return dict(clip=fresh, warning=''.join(risks)) if risks else dict(clip=fresh)
    except OSError:
        return dict(message='素材更新了，请重新选择。')
    except SourceTooShort as error:
        return dict(message=str(error), shortSource=True)
    except Bad as error:
        return dict(message=str(error))


def cmd_swap(work, me, argv, *, batch=None):
    """cut swap 集名 片段 素材 [--in 秒]：只换这一段用的素材和入点，位置、长短、轨、音量、关键帧、淡入淡出都留着（卡点混剪核对完换几格，原来要一格格 cut rm 再 cut add 同位置同长度，很费时间）。"""
    if any(x == '--rows' or x.startswith('--rows=') for x in argv):
        return swap_rows(work, me, argv)
    p, rest, _ = clip_args('swap', argv)
    p.add_argument('media')
    p.add_argument('--dur', default='')
    p.add_argument('--in', dest='inn', default='0')
    a = p.parse_args(rest)
    if a.dur and not a.sync:
        raise Bad('换音源同时改长度，请加 --sync。只换素材就去掉 --dur。')
    name, rel, path = episode(work, a.episode)
    from . import word_files
    mrel, mpath = media_path(work, a.media)
    word_files.checked(work, mrel)
    placeable(mrel, scratch_ok=batch is None)
    if batch is not None:
        batch.source(mrel)
    brought = ''
    seen = batch.doc if batch is not None else peek(path, rel)
    info = (known(seen, mrel) if seen else None) or probe(mpath)
    must_read(mrel, mpath, info)
    kind = (info or {}).get('kind') or media_kind(mrel)
    if kind is None:
        raise Bad(f'{mrel} 不是画面或声音文件，换不上去。')
    if frame_count(a.inn) is not None:
        g = frames_ok(work, mrel, kind, a.inn, '--in')
    else:
        g = media_grid(work, mrel, kind) if a.inn.strip() not in ('0', '0.0', '') else None
    inn = in_point(g, a.inn, '--in')
    if inn < 0:
        raise Bad('--in 不能是负数：它是从新素材的第几秒开始用。')
    used = {}

    def plan(doc):
        t, c = clip_of(doc, a.clip)
        old = c.get('media')
        source = c
        if a.dur:
            duration = number(a.dur, '--dur')
            if not EPS < duration <= LONGEST:
                raise Bad(f'--dur 要大于 {EPS} 且不超过 {LONGEST} 秒。')
            source = voice_sync.resize(c, t['kind'], 0, c['duration'] - duration)
            free(t, source['start'], source['duration'], skip=a.clip, hint='trim')
        fresh = swapped_clip(doc, t, source, mrel, kind, known(doc, mrel) or info, inn)
        related = voice_sync.follow(doc, t, c, fresh, 0) if a.sync else {}
        if a.sync:
            voice_sync.check_length(dict(doc, media={mrel: known(doc, mrel) or info}), fresh)
        if t['kind'] == 'video':
            used.update(fresh)

        def simulate(d):
            voice_sync.apply(d, related)
            remember(d, mrel, info)
            tt, cc = clip_of(d, a.clip)
            tt['clips'][tt['clips'].index(cc)] = fresh

        def apply(d):
            nonlocal mrel, brought
            mrel, _, brought = voice_guard.swap_source(work, mrel, mpath)
            fresh['media'] = mrel
            simulate(d)

        def say(d):
            if a.sync or a.preview or voice_guard.role(t, c, doc) == 'voice':
                return voice_sync.summary(name, doc, t, c, fresh, related) + ('' if a.preview else rev(d))
            return f'换好了：{a.clip} 原来用 {old}，现在用 {mrel} 从第 {sec(inn)} 秒起，位置、长短、音量、关键帧都没动。' + rev(d)
        return dict(simulate=simulate, what=fill('cut.set', {'片段': piece_name(t, c), '改了哪些': fill('clip.media', {'素材': book(mrel), '起': s1(inn)})}),
                    track=t['id'], clip=a.clip, at=c['start'], dur=fresh['duration'], tracks=[t['id'], *related], apply=apply, say=say)
    said = unmasked.first(work, mrel, used, step(work, me, name, 'set', voice_guard.guarded(plan, a, name), a.why, a.force, batch=batch, near=dict(clip=a.clip)), float((info or {}).get('fps') or 0))
    return (brought + '\n' + said) if brought and isinstance(said, str) else said


MOTION = {'alternate': '慢推、慢拉一段一段交替', 'push': '慢推', 'pull': '慢拉', 'pan': '放大后左右来回慢移'}
MOVED = ('scale', 'x', 'y')


def tall_share(doc, c):
    """这一段画面按「整个放进画布」摆好时，高度占画布高的几成（y 的 1 等于半个画布高，所以上边在 y + 这个数 × scale）。量不出就当占满。"""
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    m = known(doc, c.get('media')) or {}
    try:
        canvas, picture = float(cv['width']) / float(cv['height']), float(m['width']) / float(m['height'])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return 1.0
    return min(1.0, canvas / picture) if picture > 0 else 1.0   # motion 打的关键帧管的属性：这几样已经有关键帧的段不动，--replace 才盖


def cmd_motion(work, me, argv, *, batch=None):
    """给一条画面轨上的静止画面一次打好缓入缓出的慢推、慢拉或平移（用户要整条的图都慢慢动时，
    原来只能一段段 cut set keys=…，八九十格就是八九十条命令，PowerShell 里 JSON 的引号还容易坏）。整条轨一步一版。"""
    rest, _ = split_sets(argv)
    p = parser('motion')
    p.add_argument('--track', default='')
    p.add_argument('--style', default='alternate')
    p.add_argument('--zoom', default='1.06')
    p.add_argument('--keep', choices=('center', 'top', 'bottom'), default='center')
    p.add_argument('--all', dest='every', action='store_true')
    p.add_argument('--replace', action='store_true')
    p.add_argument('--from', dest='frm', default=None)   # 写了 --from、--to：这几秒里所有画面轨一起推（together.py）
    p.add_argument('--to', default=None)
    p.add_argument('--center', default='0,0')
    p.add_argument('--clips', default='')   # 只推这几段（anim put 的清单里写 @行号）
    a = p.parse_args(rest)
    name, _, _ = episode(work, a.episode)
    if a.frm is not None or a.to is not None:
        from . import together
        return step(work, me, name, 'motion', together.plan(a, name), a.why, a.force, batch=batch, near=dict(at=a.frm))
    if a.center != '0,0' or a.clips:
        raise Bad('--center、--clips 是几层一起推近用的，要和 --from 秒 --to 秒 一起写。')
    return step(work, me, name, 'motion', motion_plan(a, name), a.why, a.force, batch=batch, near=dict(track=a.track or None))


def motion_plan(a, name):
    if a.keep not in ('center', 'top', 'bottom'):
        raise Bad('要固定画面中间、上边或下边。')
    style = a.style.strip().lower()
    if style not in MOTION:
        raise Bad(f'--style 写 {"、".join(MOTION)} 之一：' + '，'.join(f'{k} 是{v}' for k, v in MOTION.items()) + '。')
    zoom = number(a.zoom, '--zoom')
    if not 1.01 <= zoom <= 1.5:
        raise Bad('--zoom 写 1.01 到 1.5 之间的数：推到原来的多少倍，常用 1.05 到 1.1。')

    def plan(doc):
        t = track_of(doc, a.track) if a.track else first(doc, 'video', main=True)
        if t is None or t['kind'] != 'video':
            raise Bad(('这一集没有画面轨。' if t is None else f'{label(t)} 不是画面轨。') + '--track 写放图片的那条画面轨（cut show 看编号），比如 v1。')
        if t.get('locked'):
            raise Bad(f'{label(t)} {lock_words(t)}，改不了。要改先问用户。')
        picked, kept, moving = [], 0, 0
        for c in sorted((c for c in t['clips'] if isinstance(c, dict) and not c.get('solid')), key=lambda c: c['start']):
            media = c.get('media') or ''
            still = c.get('freeze') or ((known(doc, media) or {}).get('kind') or media_kind(media)) == 'image'
            if not still and not a.every:
                moving += 1
            elif set(c.get('keys') or {}) & set(MOVED) and not a.replace:
                kept += 1
            else:
                picked.append(c)
        if not picked:
            raise Bad(f'{label(t)} 上没有能加的段：' + '，'.join(x for x in (f'{moving} 段是会动的视频（也要加就写 --all）' if moving else '',
                      f'{kept} 段已经有大小、位置的关键帧（要盖掉就写 --replace）' if kept else '') if x) + '。' if moving or kept else f'{label(t)} 上没有片段。')
        fresh = {}
        for n, c in enumerate(picked):
            how = style if style != 'alternate' else ('push', 'pull')[n % 2]
            d, base, x0 = r6(c['duration']), float(c.get('scale', 1) or 1), float(c.get('x', 0) or 0)
            keys = {k: v for k, v in (c.get('keys') or {}).items() if k not in MOVED}
            big = r6(base * zoom)
            if how == 'push':
                keys['scale'] = [[0, base, 'in_out'], [d, big]]
            elif how == 'pull':
                keys['scale'] = [[0, big, 'in_out'], [d, base]]
            else:   # 放大到 zoom 倍再左右挪，挪的距离不超过放大多出来的那一圈，边上不露底
                shift, way = r6((zoom - 1) * base * 0.8), 1 if n % 2 == 0 else -1
                keys['scale'] = [[0, big], [d, big]]
                keys['x'] = [[0, r6(x0 - way * shift), 'in_out'], [d, r6(x0 + way * shift)]]
            if how in ('push', 'pull') and a.keep != 'center':   # 上边（或下边）不动：放大多出来的高度全往另一头长
                y0, f = float(c.get('y', 0) or 0), tall_share(doc, c)
                grow = f * (big - base) * (1 if a.keep == 'bottom' else -1)
                ends = (y0, r6(y0 + grow)) if how == 'push' else (r6(y0 + grow), y0)
                keys['y'] = [[0, ends[0], 'in_out'], [d, ends[1]]]
            fresh[c['id']] = apply_sets('video', c, [('keys', json.dumps(keys))])

        def apply(d2):
            tt = track_of(d2, t['id'])
            tt['clips'] = [fresh.get(x.get('id'), x) if isinstance(x, dict) else x for x in tt['clips']]

        def say(d2):
            pinned = {'top': '，上边不动', 'bottom': '，下边不动'}.get(a.keep, '') if style != 'pan' else ''
            skipped = ''.join(x for x in (f'{moving} 段是会动的视频，没加（也要加就写 --all）。' if moving else '',
                                          f'{kept} 段已经有大小、位置的关键帧，没动（要盖掉就写 --replace）。' if kept else '') if x)
            return (f'给 {label(t)} 上 {len(picked)} 段{"画面" if a.every else "静止画面"}打好了缓入缓出的{MOTION[style]}（{zoom:g} 倍{pinned}），'
                    f'编号从 {picked[0]["id"]} 到 {picked[-1]["id"]}，整条轨算一版。{skipped}'
                    f'关键帧照现在的长度打：以后改了哪段的长短，再运行一次 cut motion {name} --track {t["id"]} --replace。' + rev(d2))
        first_at, last = picked[0]['start'], picked[-1]
        return dict(what=fill('op.set'), track=t['id'], clip=picked[0]['id'], at=first_at, dur=r6(last['start'] + last['duration'] - first_at),
                    tracks=[t['id']], apply=apply, say=say, affected=list(fresh), skipped=moving+kept)
    return plan


def track_preview(edit):
    """只接收窗口传来的这几条轨和媒体信息，不在这里找项目或写盘。"""
    doc = edit['doc']
    motion = edit['style'] == 'trackMotion'
    opts = edit['options']
    try:
        target = track_of(doc, opts['track'])
        if target.get('locked'):
            return dict(message='这条轨锁住了。先解锁再改。')
        replace = opts.get('replace') is True
        if motion:
            args = argparse.Namespace(track=target['id'], style=opts['mode'], zoom=opts['zoom'],
                                      keep=opts['keep'], every=opts.get('every') is True, replace=replace)
            plan = motion_plan(args, '')
        elif edit['style'] == 'trackDuck':
            under = track_of(doc, opts['voice'])
            if target is under or any(',' in t['id'] for t in (target, under)):
                return dict(message='请把口播和配乐放在不同的轨上。')
            args = argparse.Namespace(target=target['id'], under=under['id'], db=opts['db'], ramp=opts['ramp'],
                                      lead=opts['lead'], hold=opts['hold'], replace=replace)
            plan = duck_plan(args, '')
        else:
            return dict(message='没有这个操作。')
        result = plan(doc)
        for tid in result['tracks']:
            open_track(track_of(doc, tid))
        ids = set(result['affected'])
        changed = [c for c in target['clips'] if c['id'] in ids]
        props = MOVED if motion else ('volume',)
        overwritten = sum(bool(set(c.get('keys') or {}) & set(props)) for c in changed)
        result['apply'](doc)
        # 只把新的关键帧送回窗口。片段的媒体路径、位置等始终留在原项目。
        keys = [{'id': c['id'], 'keys': c['keys']} for c in target['clips'] if c['id'] in ids]
        return dict(keys=keys, skipped=result['skipped'], overwritten=overwritten)
    except Bad as error:
        if motion:
            if '没有能加' in str(error):
                return dict(message='没有可加动画的片段。视频和已有动画的片段默认会跳过。')
            return dict(message='请检查放大幅度和片段原来的大小，换小一点的幅度再试。')
        if '已经有音量关键帧' in str(error):
            return dict(message='有些片段已经调过音量。勾选替换才会改。')
        return dict(message='两条轨上没有同时出声的片段。请检查时间、静音开关和口播轨。')


def cover_words(name, doc, rows):
    """上层没跟着淡的那几段（rows 是 seam_cover.follow 回的）怎么说：没来得及看的、没动的、多盖了半个转场的，多盖的给撤掉的命令。"""
    if not rows:
        return ''
    from . import seam_cover
    ep = seam_cover.arg(name)
    mid = {c['id']: c['start'] + c['duration'] / 2 for t in doc['tracks'] for c in t['clips']}
    rows = [r for r in rows if r[1] in mid]   # 一批改动里后面又删掉的不说

    def names(who):
        lanes = {}
        for t, c in who:
            lanes.setdefault(t, []).append(c)
        return '、'.join(f'上层 {t} 的 {"、".join(dict.fromkeys(cs))}' for t, cs in lanes.items())
    say, held = '', {}
    late = list(dict.fromkeys((t, c) for t, c, _, _, missed in rows if missed))
    if late:
        spots = ','.join(sec(mid[c]) for _, c in late[:24])   # cut still 一次最多取 24 格
        say += f'注意：{names(late)} 没看成（查底下有没有脸超时），可能用来挡脸，请看一眼（cut still {ep} --at {spots}）。'
    bare = [(t, c) for t, c, k, _, _ in rows if k == 'bare']
    if bare:
        say += f'注意：{names(bare)} 正好在切点处开始或结束，没有动它。要是拿来挡脸、挡字的，转场时底下会露出来，先看一遍，确认后往切点那边再拉长半个转场。'
    for t, c, k, v, missed in rows:
        if k in ('longer', 'earlier'):
            held.setdefault((k, v, missed), []).append((t, c))
    for (k, v, missed), who in held.items():
        part, gone, cut, fade = ('结尾往后', '结束时直接消失', 'tail', 'alpha_out') if k == 'longer' else ('开头往前', '开始时直接出现', 'head', 'alpha_in')
        say += (f'{names(who)} {"先当挡脸的" if missed else "像在挡东西"}，没跟着淡，{part}多盖 {sec(v)} 秒，转场时不露底下，{gone}。'
                f'要是普通配图，先收回多盖的一截（cut trim {ep} {who[0][1]} --{cut} {sec(v)}），想跟着淡再设（cut set {ep} {who[0][1]} {fade}={sec(v)}）'
                + ('；别的几段换各自编号照跑' if len(who) > 1 else '') + '。')
    return say


def follow_seams(work, name, me, doc, tid, ids, look=None, batch=None):
    """转场设到 tid 这条轨 ids 这几段片尾以后（doc 是设好的样子），上层在切点收尾、开头的叠层跟着淡（seam_cover.follow）。
    别的成员在用的轨不动。look 是认脸的本子，不给就是正拿着锁，只看几秒；一批改动（batch）合用一本，没跟着淡的攒在 batch.covers 里，存好以后一起说。
    回 (改法 [(轨, 片段, 键, 秒, 没来得及看)], 动到的轨, 回话一句)。"""
    from . import seam_cover
    try:
        rows = seam_cover.follow(work, doc, tid, set(ids), look or (seam_cover.Look(seam_cover.LOCKED) if batch is None else batch.look))
    except Exception:   # 算不出来不挡转场本身，回话说一句
        return [], [], '上层在切点收尾、开头的叠层这次没算出来，没跟着淡；要淡就 cut set 集名 片段 alpha_out=秒（开头用 alpha_in）。'
    taken = live.owners(work, name, me, {r[0] for r in rows}) if me.get('seat') != 'owner' else {}   # 没有身份的调用也不动别的成员在用的轨
    rows = [r for r in rows if r[0] not in taken]
    words = {'alpha_out': ('收尾', '淡出'), 'alpha_in': ('开头', '淡进')}
    covers = [r for r in rows if r[2] not in words]
    if batch is not None:
        batch.covers += covers
    say = cover_words(name, doc, covers)
    say += ''.join(f'上层 {t} 的 {c} 在切点{words[k][0]}，跟着转场{words[k][1]} {sec(v)} 秒，不在转场中间硬切（不要就 cut set {seam_cover.arg(name)} {c} {k}=0）。'
                   for t, c, k, v, _ in rows if k in words)
    say += ''.join(f'上层 {t} 现在是别的成员在用，没跟着淡。' for t in dict.fromkeys(taken))
    rows = [r for r in rows if r[2] != 'bare']
    return rows, list(dict.fromkeys(r[0] for r in rows)), say


def put_follow(d, rows):
    for tid, cid, key, v, _ in rows:
        c = next((x for x in (track_of(d, tid) or {}).get('clips') or [] if x.get('id') == cid), None)
        if c is not None and key in ('longer', 'earlier'):   # 图片、纯色块：没有入点，长一点短一点都是同一张
            new = stretch(c, v if key == 'earlier' else 0, v if key == 'longer' else 0)
            c.update({k: new[k] for k in ('start', 'duration', 'keys') if k in new})
        elif c is not None and key not in c:   # 写成 0 的是用户撤过的，不加回来
            c[key] = v


def cmd_transition(work, me, argv):
    p = parser('transition')
    p.add_argument('kind')
    p.add_argument('--track')
    p.add_argument('--dur', default='0.5')
    p.add_argument('--replace', action='store_true')
    a = p.parse_args(argv)
    kind = presets.transition_kind(a.kind)
    if not kind:
        raise Bad(f'不认识转场 {a.kind}。写 {presets.transition_names()} 之一（中文名、英文名都行），去掉转场写 none。')
    a.kind = kind
    name, rel, path = episode(work, a.episode)
    duration = number(a.dur, '--dur')
    from . import seam_cover
    look = seam_cover.Look()

    def plan(doc):
        t = track_of(doc, a.track) if a.track else first(doc, 'video', main=True)
        if not t:
            raise Bad('还没有画面轨。用 cut show 查轨道。')
        try:
            result = presets.transitions(t, a.kind, duration, a.replace)
        except ValueError as err:
            hint = ' 确定要替换时加 --replace。' if str(err) == '切点已有转场。' else ''
            raise Bad(str(err) + hint) from err
        edits = result['edits']
        values = {row['id']: row['value'] for row in edits}

        def put(d):
            for clip in track_of(d, t['id'])['clips']:
                if clip['id'] not in values:
                    continue
                if a.kind == 'none':
                    clip.pop('transition', None)
                else:
                    clip['transition'] = values[clip['id']]

        rows, more, followed = [], [], ''
        if a.kind != 'none':   # 上层在切点收尾、开头的叠层跟着淡
            ahead = deepcopy(doc)
            put(ahead)
            rows, more, followed = follow_seams(work, name, me, ahead, t['id'], values, look)

        def apply(d):
            put(d)
            put_follow(d, rows)

        verb = '清除了转场' if a.kind == 'none' else f'用了 {sec(duration)} 秒的{result["label"]}'
        summary = f'{label(t)} 有 {len(edits)} 个切点{verb}。'
        if result['kept']:
            summary += f'保留了 {result["kept"]} 个已有转场。'
        summary += followed
        return dict(what=summary, track=t['id'], tracks=[t['id'], *more], clip=edits[0]['id'], at=edits[0]['at'],
                    dur=0, apply=apply, say=lambda d: summary + rev(d) + f'用 cut show "{name}" {edits[0]["id"]} 查第一处。')
    if a.kind != 'none':   # 认脸慢：拿锁以前先照现在的样子走一遍，看过的记在 look 里，拿着锁只补这中间别人改过的那几格，别的成员不用等
        try:
            plan(load_doc(path, rel))
        except (Bad, OSError):   # 加不了的原因，拿了锁那一遍会说
            pass
        look.left = min(look.left, seam_cover.LOCKED)
    return step(work, me, name, 'transition', plan, a.why, a.force, near=dict(track=a.track))


def cmd_find(work, me, argv):
    p = parser('find')
    p.add_argument('query')
    p.add_argument('--with', dest='replacement')
    p.add_argument('--ids', nargs='+')
    a = p.parse_args(argv)
    name, rel, path = episode(work, a.episode)

    def matches(doc):
        ids = set(a.ids or [])
        pairs = {c['id']: (t, c) for t in doc['tracks'] if t['kind']=='text'
                 for c in t['clips'] if not ids or c['id'] in ids}
        if ids - pairs.keys():
            raise Bad(f'请只写文字片段编号。用 cut show {name} 核对。')
        items = [dict(kind='text', clip=c, locked=t.get('locked')) for t, c in pairs.values()]
        try:
            r = presets.search_text(items, a.query, a.replacement)
        except ValueError as e:
            raise Bad(str(e)) from e
        return pairs, r['matches'], f'{len(r["matches"])} 个片段里的 {r["count"]} 处文字'

    if a.replacement is None:
        _, rows, summary = matches(load_doc(path, rel))
        lines = [f'找到 {summary}。'] + [f'{m["id"]}  第 {m["at"]} 秒  {"已锁定" if m["locked"] else ""} {m["text"][:100]}' for m in rows[:40]]
        if len(rows) > 40:
            lines.append('这里只列前 40 条。')
        return '\n'.join(lines + ['加 --with 新文字 就能替换。只改其中几条请加 --ids 和片段编号。'])

    def plan(doc):
        pairs, rows, summary = matches(doc)
        if not rows or a.query == a.replacement:
            raise Bad('没有需要替换的文字。去掉 --with 先查原文。')
        first_t, c = pairs[rows[0]['id']]
        def apply(d):
            for row in rows:
                pairs[row['id']][1]['text'] = row['text']
        what = '替换了' + summary
        return dict(what=what, track=first_t['id'], clip=c['id'], at=c['start'], dur=c['duration'],
                    tracks=list(dict.fromkeys(pairs[m['id']][0]['id'] for m in rows)), apply=apply,
                    say=lambda d: what + '。' + rev(d) + f'用 cut show {name} {c["id"]} 核对第一条。')
    return step(work, me, name, 'find', plan, a.why, a.force)


SPEED_SHAPES = {
    'accelerate': (0.5, 0.65, 1, 1.5, 2),
    'decelerate': (2, 1.5, 1, 0.65, 0.5),
    'valley': (1.75, 0.85, 0.35, 0.85, 1.75),
    # 补的六种。五个数是等距位置的相对速度，和上面三种一样整体折算，片段总时长不变。
    'montage': (2.6, 0.55, 2.6, 0.55, 2.6),      # 蒙太奇：快慢交替
    'hero': (1.8, 1.8, 0.28, 1.4, 2.2),          # 英雄时刻：冲进去、在中间那一下几乎停住、再冲出去
    'bullet': (2.8, 0.3, 0.27, 0.3, 2.8),        # 子弹时间：两头飞快，中间一大段极慢
    'jump': (0.7, 3.2, 0.7, 3.2, 0.7),           # 跳接：慢快慢快慢，像跳着往前
    'flash_in': (4, 2.4, 1, 0.8, 0.8),           # 闪进：开头一下闪进来再落回常速
    'flash_out': (0.8, 0.8, 1, 2.4, 4),          # 闪出：常速走着最后一下闪走
}
SPEED_ALIAS = {'蒙太奇': 'montage', '英雄时刻': 'hero', '子弹时间': 'bullet', '跳接': 'jump', '闪进': 'flash_in', '闪出': 'flash_out',
               '先慢后快': 'accelerate', '先快后慢': 'decelerate', '两头快中间慢': 'valley'}


class RampLimit(Bad):
    """窗口和命令都能直接解释的变速限制。"""


def speed_sections(clip, fps, before, weights):
    """在画布帧边界分段。首尾帧和两端转场保留原速，内部按平均速度分配原片。"""
    start, dur, speed = clip['start'], clip['duration'], clip.get('speed', 1)
    if (not all(finite(v) for v in (start, dur, speed, fps, clip.get('in', 0)))
            or not 1 <= fps <= 120 or dur <= 0 or not 0.1 <= speed <= 10):
        raise Bad('请先检查片段时长、倍速和画布帧率。')
    # 和导出的 rational、trackSlots 一致。23.976、29.97 等按原分数对齐。
    n = round(fps)
    fps = n * 1000 / 1001 if n >= 10 and abs(fps - n) > .002 and abs(fps - n*1000/1001) < .002 else round(fps, 3)
    first = math.ceil((start - EPS) * fps)
    last = math.ceil((start + dur - EPS) * fps) - 1
    lead = max(first + 1, math.ceil((start + before - EPS) * fps))
    tail = min(last, math.floor((start + dur - (clip.get('transition') or {}).get('duration', 0) + EPS) * fps))
    frames = tail - lead
    if frames < 5:
        raise RampLimit('预留首尾和转场后不到 5 帧，不能应用，先拉长片段。')
    # 分段越短，声音的变速滤镜越容易在接缝处听到间断。
    count = min(frames, max(5, min(32, round(frames / fps * 6))))
    edges = [r6((lead + round(i * frames / count)) / fps - start) for i in range(count + 1)]
    if edges[0] <= EPS or dur - edges[-1] <= EPS:
        raise Bad('片段首尾没对齐画布帧。请把剪点对齐再试。')
    def integral(x):
        # 相对速度在相邻控制点之间线性变化，积分得到已经走过的素材长度。
        p = max(0, min(4, 4 * x))
        j = min(3, int(p))
        t = p - j
        return (sum((weights[i] + weights[i + 1]) / 2 for i in range(j))
                + t * (weights[j] + (weights[j + 1] - weights[j]) * t / 2))
    mid = edges[-1] - edges[0]
    area = integral(1)
    positions = [speed * (edges[0] + mid * integral((u - edges[0])/mid) / area) for u in edges]
    edges = [0, *edges, dur]
    positions = [0, *positions, dur * speed]
    for i, (a, b) in enumerate(zip(edges, edges[1:])):
        rate = speed if i in (0, count + 1) else (positions[i + 1] - positions[i]) / (b - a)
        if not .1 - 1e-9 <= rate <= 10 + 1e-9:
            raise RampLimit('换算后的实际速度超出 0.1 到 10 倍，缩小各点差距。')
        out = piece(clip, a, b, i == count + 1)
        out['in'] = r6(clip.get('in', 0) + positions[i])
        out['speed'] = round(rate, 12)
        yield out


class RampChanged(RampLimit):
    """拆分后有人动过局部剪点，不能直接按旧曲线重算。"""


def speed_reedit(track, clip, fps, mode, weights):
    """先复算旧曲线，确认每一段仍吻合。只更换每段的源入点和速度。"""
    def check(condition):
        if not condition:
            raise RampChanged('原来的变速组已改动，不能整体重算。请先撤销拆组、剪点或速度的改动。')

    curve = clip['speed_curve']
    check(isinstance(curve, dict))
    index, count, old = (curve.get(k) for k in ('index', 'count', 'points'))
    check(type(index) is int and type(count) is int and 0 <= index < count and 7 <= count <= 34)
    check(isinstance(old, list) and len(old) == 5 and all(finite(v) and .25 <= v <= 4 for v in old))
    at = track['clips'].index(clip) - index
    check(at >= 0 and at + count <= len(track['clips']) and clip.get('group'))
    parts = track['clips'][at:at + count]
    first, last = parts[0], parts[-1]
    for i, part in enumerate(parts):
        check(part.get('speed_curve') == dict(curve, index=i) and part.get('group') == clip['group']
              and part.get('media') == clip['media'] and not part.get('freeze') and not part.get('reverse')
              and not (i < count - 1 and part.get('transition')))
        check(all(finite(part.get(k)) for k in ('start', 'duration', 'speed', 'in')))
    source = dict(start=first['start'], duration=r6(last['start'] + last['duration'] - first['start']),
                  speed=first['speed'], transition=last.get('transition'), **{'in': first['in']})
    before = max(((c.get('transition') or {}).get('duration', 0) for c in track['clips'] if c is not first
                  and abs(c['start'] + c['duration'] - first['start']) <= .001), default=0)
    expected = list(speed_sections(source, fps, before, old))
    check(len(expected) == count)
    for actual, want in zip(parts, expected):
        check(all(abs(actual[k] - want[k]) < 1e-7 for k in ('start', 'duration', 'in', 'speed')))
    new = list(speed_sections(source, fps, before, weights))
    if all(a['speed'] == b['speed'] and a['in'] == b['in'] for a, b in zip(parts, new)):
        raise RampLimit('这组片段已经是这个速度了。')
    return [dict(part, speed=timing['speed'], speed_curve=dict(curve, mode=mode, points=list(weights), index=i),
                 **{'in': timing['in']}) for i, (part, timing) in enumerate(zip(parts, new))]


def speed_edit(doc, cid, mode, points=None):
    track, clip = clip_of(doc, cid)
    open_track(track)
    if track['kind'] not in ('video', 'audio') or not clip.get('media') or clip.get('freeze') or clip.get('reverse'):
        raise Bad('请选择正常播放的视频或声音片段。图片、定格和倒放的片段不能做曲线变速。')
    if mode == 'custom':
        if not isinstance(points, list) or len(points) != 5 or not all(finite(v) and .25 <= v <= 4 for v in points):
            raise Bad('请用 --points 填五个相对速度，每个在 0.25 到 4 之间。')
        if max(points) == min(points):
            raise Bad('五个速度点一样，片段没有变化。请调整一个点。')
        weights = points
    elif mode in SPEED_SHAPES and points is None:
        weights = SPEED_SHAPES[mode]
    else:
        raise Bad('只有 custom 能指定 --points。请用 cut ramp -h 查看示例。')
    before = max(((c.get('transition') or {}).get('duration', 0) for c in track['clips'] if c is not clip
                  and abs(c['start'] + c['duration'] - clip['start']) <= .001), default=0)
    if 'speed_curve' in clip:
        parts = speed_reedit(track, clip, doc['canvas'].get('fps', 30), mode, weights)
        return track, clip, parts
    parts = list(speed_sections(clip, doc['canvas'].get('fps', 30), before, weights))
    fresh = reserve_ids(doc)
    group = clip.get('group') or fresh('g_')
    for i, part in enumerate(parts):
        part['speed_curve'] = dict(mode=mode, points=list(weights), index=i, count=len(parts))
        part['group'] = group
        if i:
            part['id'] = fresh('c_')
    return track, clip, parts


def speed_preview(edit):
    """只接收窗口里这一版的副本，不读写工程。"""
    try:
        _, clip, parts = speed_edit(edit['doc'], edit['cid'], edit['mode'], edit.get('points'))
        return dict(parts=parts, replaceCount=len(parts) if 'speed_curve' in clip else 1)
    except RampChanged as err:
        return dict(message=str(err), issue='rampChanged')
    except RampLimit as err:
        return dict(message=str(err))
    except (Bad, TypeError, AttributeError, KeyError, IndexError, ArithmeticError, ValueError):
        pass
    return dict(message='选中的片段不支持曲线变速，时间线保持原样。')


def cmd_ramp(work, me, argv):
    p, rest, _ = clip_args('ramp', argv)
    p.add_argument('mode', choices=(*SPEED_SHAPES, *SPEED_ALIAS, 'custom'))
    p.add_argument('--points', nargs=5)
    a = p.parse_args(rest)
    a.mode = SPEED_ALIAS.get(a.mode, a.mode)
    name, _, _ = episode(work, a.episode)
    points = [number(v, '--points') for v in a.points] if a.points else None

    def plan(doc):
        track, clip, parts = speed_edit(doc, a.clip, a.mode, points)
        again = 'speed_curve' in clip
        at = track['clips'].index(clip) - (clip['speed_curve']['index'] if again else 0)
        rates = [c['speed'] for c in parts]
        duration = sum(c['duration'] for c in parts)
        prefix = f'已重新调整 {len(parts)} 段的速度曲线' if again else f'已将 {a.clip} 拆成 {len(parts)} 段并编组'

        def apply(d):
            track['clips'][at:at + (len(parts) if again else 1)] = parts
        return dict(what='曲线变速', track=track['id'], tracks=[track['id']], clip=a.clip, at=parts[0]['start'],
                    dur=duration, apply=apply, say=lambda d:
                    prefix + f'，实际速度 {min(rates):.3g} 到 {max(rates):.3g} 倍。'
                    f'时长仍为 {sec(duration)} 秒。' + rev(d) + f'用 cut show "{name}" {track["id"]} 查看各段。')
    return step(work, me, name, 'ramp', plan, a.why, a.force, near=dict(clip=a.clip))


def saved_args(a):
    action = a.style
    title, *ids = a.ids or ['']
    if a.replace or (a.groups is not None) != (action == 'save'):
        raise Bad('保存预设时要写 --groups 属性组。套用预设会替换保存的属性，不需要 --replace。')
    if (action == 'list' and a.ids or action != 'list' and not title or action == 'save' and len(ids) != 1
            or action == 'apply' and not ids or action == 'remove' and ids):
        raise Bad('保存要写名称和一个来源编号，套用要写名称和目标编号，删除只写名称。详见 cut preset -h。')
    return dict(style='saved', action=action, name=title,
                groups=[g.strip() for g in (a.groups or '').split(',')]), ids


def other_presets(path, own):
    """同一项目别的集存的预设 [(集名, 预设)]：存在哪一集，别的集照样能套。名字和本集重的、读不出的不算；
    两集存了同名的，两份都列，套的时候写「集名/预设名」挑。"""
    seen, out = {e.get('name', '').casefold() for e in own if isinstance(e, dict) and isinstance(e.get('name'), str)}, []
    for other in sorted(path.parent.glob('*.json')):
        if other == path or not live.plain_file(other):
            continue
        try:
            saved = json.loads(read_bytes(other).decode('utf-8-sig')).get('saved_presets') or []
        except (OSError, ValueError, AttributeError):
            continue
        for e in saved if isinstance(saved, list) else []:
            if (isinstance(e, dict) and isinstance(e.get('name'), str) and e['name'].casefold() not in seen and isinstance(e.get('groups'), list)
                    and e['groups'] and all(isinstance(g, str) and g in presets.GROUPS for g in e['groups'])):
                out.append((other.stem, e))
    return out


def borrow(path, own, saved):
    """套的预设本集没有时，从别的集借那一份：写「集名/预设名」就用那一集的；只写名字、几集各存了一份时不猜，请写清用哪一集的。"""
    want = saved['name']
    if any(isinstance(e, dict) and str(e.get('name', '')).casefold() == want.casefold() for e in own):
        return []
    ep, _, short = want.rpartition('/')
    hits = [(o, e) for o, e in other_presets(path, own) if e['name'].casefold() == short.casefold() and (not ep or o == ep)]
    if len({o for o, _ in hits}) > 1:
        raise Bad(f'「{short}」在 {"、".join(o for o, _ in hits)} 几集里各存了一份，写成 "集名/{short}" 指定用哪一集的。')
    return [hits[0][1]] if hits else []


def saved_list(doc, name, path):
    r = presets.reply(dict(style='saved', action='list', saved=doc.get('saved_presets', [])))
    if 'saved' not in r:
        raise Bad(r['message'])
    rows = [e['name'] + '（' + '、'.join(presets.GROUPS[g] for g in e['groups']) + '）' for e in r['saved']]
    borrowed = other_presets(path, r['saved'])
    if not rows and not borrowed:
        return f'这个项目还没有保存预设。用 cut preset "{name}" save 名称 来源编号 --groups transform 保存一组属性。'
    first = (r['saved'] or [e for _, e in borrowed])[0]['name']
    return '\n'.join(([f'这一集有 {len(rows)} 个预设。', *rows] if rows else ['这一集自己没存预设。'])
                     + ([f'别的集存的 {len(borrowed)} 个，这一集也能直接套：', *(f'{e["name"]}（存在「{ep}」里）' for ep, e in borrowed)] if borrowed else [])
                     + [f'用 cut preset "{name}" apply "{first}" 目标编号 套用，其他属性不变。'])


def cmd_effect(work, me, argv, op):
    p = parser(op)
    if op == 'curve':
        p.add_argument('--prop', required=True, choices=tuple(KEYRANGE))
        p.add_argument('--at', required=True)
        p.add_argument('--handles', nargs=2, required=True)
    elif op == 'keymove':
        p.add_argument('--from', dest='old', required=True)
        p.add_argument('--to', dest='new', required=True)
    elif op == 'paste':
        p.add_argument('source')
        p.add_argument('--groups', required=True)
        p.add_argument('--same-track', action='store_true')
    elif op == 'keys':
        p.add_argument('style', choices=('prev', 'next'))
        p.add_argument('at')
    else:
        p.add_argument('style', choices=(*presets.LABELS, 'list', 'save', 'apply', 'remove'))
        p.add_argument('--groups')
        p.add_argument('--replace', action='store_true')
    p.add_argument('ids', nargs='*' if op in ('paste', 'preset') else '+')
    a = p.parse_args(argv)
    name, rel, path = episode(work, a.episode)
    saved = None
    if op == 'preset':
        if a.style not in presets.LABELS:
            saved, a.ids = saved_args(a)
            if a.style == 'list':
                return saved_list(load_doc(path, rel), name, path)
        elif a.groups is not None:
            raise Bad('保存本集预设才需要 --groups。详见 cut preset -h。')
        elif not a.ids:
            raise Bad('请在效果名后写片段编号。先用 cut show 查看。')
    ids = list(dict.fromkeys(a.ids))
    same_track = op == 'paste' and a.same_track
    if same_track and ids:
        raise Bad('--same-track 会改来源同轨的其他片段。只改指定片段时，请去掉 --same-track。')
    if not same_track and not ids and not saved:
        raise Bad('请写目标片段编号。要统一这一轨的字幕样式，用 cut paste 集名 来源编号 --same-track --groups text。')
    near_id = a.source if same_track else ids[0] if ids else None
    hint = f'用 cut show {name} {near_id} 核对这一段。'

    def selected(doc):
        by_id = {c['id']: (t, c) for t in doc['tracks'] for c in t['clips']}
        return [by_id.get(cid) or clip_of(doc, cid) for cid in ids]

    def request(pairs, **fields):
        r = presets.reply(dict(items=[dict(kind=t['kind'], clip=c, locked=t.get('locked')) for t, c in pairs], work=str(work), **fields))   # work：套上的 LUT 文件得在项目里
        if r.get('conflict'):
            raise Bad(r['message'] + '确认覆盖才加 --replace。' + hint)
        return r

    if op == 'keys':
        r = request(selected(load_doc(path, rel)), style=a.style, at=number(a.at, '秒数'))
        if 'time' not in r:
            return r['message'] + hint
        return f'全片第 {r["time"]} 秒。' + '，'.join(f'{i} 的 {k}={v}' for i, k, v in r['values']) + '。' + hint

    def plan(doc):
        if same_track:
            track, source = clip_of(doc, a.source)
            pairs = [(track, c) for c in track['clips'] if c['id'] != source['id']]
            if not pairs:
                raise Bad('这条轨上没有其他片段。' + hint)
        else:
            pairs = selected(doc)
        if saved:
            list_hint = f'用 cut preset "{name}" list 查看本集的预设。'
            own = doc.get('saved_presets', [])
            borrowed = borrow(path, own, saved) if saved['action'] == 'apply' and isinstance(own, list) else []
            r = request(pairs, saved=own + borrowed if borrowed else own, **(dict(saved, name=borrowed[0]['name']) if borrowed else saved))   # 套用时别的集存的也认；存、删只动本集
            if 'saved' in r:
                return dict(what=r['label'], tracks=[], apply=lambda d: d.update(saved_presets=r['saved']),
                            say=lambda d: r['label'] + '。已有片段不变。' + rev(d) + list_hint)
            if 'message' in r:
                raise Bad(r['message'] + list_hint)
        elif op == 'curve':
            r = request(pairs, style='curve', prop=a.prop, at=number(a.at, '--at'), values=[number(v, '--handles') for v in a.handles])
        elif op == 'keymove':
            r = request(pairs, style='keymove', old=number(a.old, '--from'), new=number(a.new, '--to'))
        elif op == 'paste':
            t, source = clip_of(doc, a.source)
            groups = [g.strip() for g in a.groups.split(',')]
            r = request(pairs, style='paste', source=dict(kind=t['kind'], clip=source), groups=groups)
        else:
            r = request(pairs, style=a.style, replace=a.replace)
        if 'clips' not in r:
            raise Bad(r['message'] + hint)
        changed = [(t, c, new) for (t, c), new in zip(pairs, r['clips']) if c != new]
        track, first_clip, _ = changed[0]
        what = f'给 {len(changed)} 个片段应用了「{r["label"]}」'
        def apply(d):
            for _, clip, new in changed:
                clip.clear()
                clip.update(new)
        return dict(what=what, track=track['id'], clip=first_clip['id'], at=first_clip['start'],
                    dur=first_clip['duration'], tracks=list(dict.fromkeys(t['id'] for t, _, _ in changed)),
                    apply=apply, say=lambda d: what + '。' + rev(d) +
                    (f'用 cut show "{name}" {first_clip["id"]} 核对第一处。' if same_track else hint))
    return step(work, me, name, op, plan, a.why, a.force, near=dict(clip=near_id) if near_id else None)


COMMANDS = dict(canvas=cmd_canvas, copy=cmd_copy, detach=lambda *args: cmd_selection(*args, 'detach'),
                group=lambda *args: cmd_selection(*args, 'group'), ungroup=lambda *args: cmd_selection(*args, 'ungroup'),
                mark=cmd_mark, ramp=cmd_ramp, curve=lambda *args: cmd_effect(*args, 'curve'), transition=cmd_transition, list=cmd_list, play=cmd_play, find=cmd_find, keymove=lambda *args: cmd_effect(*args, 'keymove'), preset=lambda *args: cmd_effect(*args, 'preset'), paste=lambda *args: cmd_effect(*args, 'paste'),
                keys=lambda *args: cmd_effect(*args, 'keys'), new=cmd_new, show=cmd_show, add=cmd_add, text=cmd_text, subs=cmd_subs, set=cmd_set, move=cmd_move, trim=cmd_trim, rm=cmd_rm,
                key=cmd_key, freeze=cmd_freeze, split=cmd_split, track=cmd_track, duck=cmd_duck, motion=cmd_motion, swap=cmd_swap, note=cmd_note, seams=cmd_seams, words=cmd_words, mix=cmd_mix, even=cmd_even)
COMMANDS['adjust'] = grade.cmd_adjust   # 调节片段


def cmd_style(work, me, argv):   # 预设库：文字入场出场循环、花字、画面和贴纸动画（looks.py、looks_cmd.py）
    from .looks_cmd import command
    return command(work, me, argv)


COMMANDS['style'] = cmd_style


def cmd_fx(work, me, argv):   # 画面特效和特效模板（fx.py、fx_cmd.py，做法在 shell/cut/fx.js）
    from .fx_cmd import command
    return command(work, me, argv)


COMMANDS['fx'] = cmd_fx
from .looks import USAGE as _STYLE_USAGE, EXAMPLE as _STYLE_EXAMPLE   # noqa: E402
USAGE['style'], EXAMPLE['style'] = _STYLE_USAGE, _STYLE_EXAMPLE
from .fx import FX_USAGE as _FX_USAGE, FX_EXAMPLE as _FX_EXAMPLE   # noqa: E402
USAGE['fx'], EXAMPLE['fx'] = _FX_USAGE, _FX_EXAMPLE


from . import color_cmds   # noqa: E402 cut filter 滤镜库和强度、cut color 一键调色、色彩匹配、人脸补光
color_cmds.register(COMMANDS, USAGE, EXAMPLE, HOW, HOW_OF, ALIAS, OP_WORDS)
from . import follow_cmds   # noqa: E402  cut face 认脸跟踪、cut camera 智能运镜、cut reframe 智能横竖屏（cut follow 收起来了，指到 post 跟住）
follow_cmds.register(COMMANDS, USAGE, EXAMPLE, HOW, HOW_OF, ALIAS, OP_WORDS)
from . import smooth_cmd   # noqa: E402  cut smooth 智能补帧、变速后补帧
smooth_cmd.register(COMMANDS, USAGE, EXAMPLE, HOW, HOW_OF, ALIAS, OP_WORDS)


from . import more_ops   # noqa: E402  补的命令：merge、undo、align，和 cut add 的纯色片段
COMMANDS.update(more_ops.COMMANDS)
from . import drafts   # noqa: E402  cut rename、cut delete，cut list --sort time
COMMANDS.update(drafts.COMMANDS)
from . import preview_cmd   # noqa: E402  cut preview，剪辑页预览全屏和预览画质
COMMANDS.update(preview_cmd.COMMANDS)
from . import slowmo   # noqa: E402  cut slowmo：某一秒突然放慢、拖几秒再恢复，成片变长
COMMANDS.update(slowmo.COMMANDS)
from . import ui_ops   # noqa: E402  剪辑页上才有的几样补成命令
from . import bilingual_subs   # noqa: E402  cut bilingual 双语字幕放成两条轨上的两行字
from . import batch4   # noqa: E402  cut template 成片模板和片头片尾、cut quick 一键成片、cut sticker 贴纸库、cut fav 收藏
batch4.register(COMMANDS, USAGE, EXAMPLE, HOW, HOW_OF, ALIAS, OP_WORDS)
from . import said   # noqa: E402  cut said：时间线上某几秒说了什么（anim 的要点卡片照它填字）
COMMANDS['said'], USAGE['said'], EXAMPLE['said'], HOW['said'], HOW_OF['said'] = said.command, said.USAGE, said.EXAMPLE, said.HOW, 'said'


def lost(op):
    """敲了不存在的子命令：猜它想做什么（常见的错叫法、拼错的），回对的写法和一个能照抄的例子。不写子命令时给最常用的几步。"""
    if not op:
        return '最常用的几步：\n' + '\n'.join(EXAMPLE[k] for k in ('list', 'new', 'add', 'subs', 'duck', 'export')) + '\n'
    low = op.lower().replace('-', '_')
    guess = ALIAS.get(low) or next(iter(difflib.get_close_matches(low, list(EXAMPLE), 1, 0.6)), None)
    text = f'没有 {op} 这个子命令。'
    if guess:
        text += f'你要做的大概是 cut {guess}。' + (f'写法：{USAGE[guess]}\n' if guess in USAGE else '') + f'例：{EXAMPLE[guess]}\n'
    else:
        text += '能用的子命令：' + '、'.join('cut ' + name for name in EXAMPLE) + f'。例：{EXAMPLE["add"]}\n'
    return text


def run(args, ctx):
    """按 COMMANDS 里的子命令分派。回 (给 AI 看的话, 退出码)。"""
    op = args[0] if args else ''
    if op == 'cards':
        from . import cards
        return cards.command(args, ctx)
    if op not in COMMANDS:
        # 工具会截断很长的回话。纠错示例必须留在模型能看到的部分。
        if op:
            return lost(op) + '完整写法见 cut help。', 1
        return (lost(op) + '改时间线的命令：\n' + '\n'.join(USAGE.values()) + '\n' + '\n'.join(HOW.values())
                + '\n出片：cut export 集名 --name 成片名 [--fps 帧率] [--height 短边像素]；cut wait 编号；cut keep 集名；cut format（看时间线文件的格式）。'), 1
    if op in USAGE and len(args) > 1 and (args[1] in ('-h', '--help', 'help') or '-h' in args[2:] or '--help' in args[2:]):   # cut add 集名 --help 也算问写法；收起来的命令没有写法，交给它自己回一句
        how = HOW_OF.get(op, ())
        return f'写法：{USAGE[op]}' + ''.join(f'\n{HOW[k]}' for k in ((how,) if isinstance(how, str) else how)), 0
    if op in ('set', 'trim', 'swap', 'rm', 'add', 'subs'):
        from . import word_files
        try:
            work = word_files.root(Path(ctx['work']).absolute())
            for directory in ('.creator', '.creator/cut'):
                try:
                    word_files.checked(work, directory, directory=True)
                except FileNotFoundError:
                    break
        except (Bad, OSError):
            return '项目或剪辑记录目录不是普通目录，请检查路径中的链接。', 1
    else:
        work = Path(ctx['work']).resolve()
    try:
        extra = {'heard': ctx.get('heard')} if op in ('subs', 'words') else {}
        sheet = op == 'add' and any(x.split('=', 1)[0] == '--rows' for x in args)
        if sheet:
            extra['ctx'] = ctx
        out = COMMANDS[op](work, live.who(ctx, work), list(args[1:]), **extra)
        if op == 'add' and not (sheet and guarded_rows(args, ctx)) and len(args) > 1 and not args[1].startswith('-'):
            from . import cards
            out = cards.after_add(args[1], out, ctx)
        return out if isinstance(out, tuple) else (out, 0)
    except Noted as problem:
        return str(problem), 1
    except Bad as problem:
        failed(work, ctx, op, args, str(problem))
        return str(problem), 1
    except OSError as error:
        failed(work, ctx, op, args, '读写文件出错。')
        return f'读写文件出错：{plain_os(error)}。确认文件没被别的程序占着，再试一次。', 1
    except Exception as error:   # noqa: BLE001  命令自己的毛病也回一句人话、退出码 1：核心兜底时回的是 0，AI 会以为改成了
        failed(work, ctx, op, args, '命令自己出了错。')
        return (f'cut {op} 自己出了错，这一步没改成（{type(error).__name__}）。用 cut show 看一眼现在的样子再接着做；'
                '一直这样就换个写法，回报里说一句。'), 1


def failed(work, ctx, op, args, why):
    """改动命令在拿锁之前就被拦下（素材不在项目里、参数不对、编号写错）时，现场记录里也记一行 fail，页面上看得到它没改成。
    已经记过的（Noted）、只看不改的（show、note）、集名本身写错的不记。"""
    if op in ('list', 'show', 'note', 'mix', 'seams', 'keys', 'play', 'preview', 'zoom', 'shortcuts') or len(args) < 2:   # preview、zoom、shortcuts 只动剪辑页上怎么看、按什么键，不是改时间线；preview、shortcuts 的第一个词也不是集名
        return
    episodes = [x for x in args[1:] if not x.startswith('--') and not re.match(r'^[A-Za-z_]+=', x)]   # 集名是第一个不是选项、不是 键=值 的
    try:
        if not episodes:
            return
        name, _, path = episode(work, episodes[0], must=False)
        if op != 'new' and not path.is_file():   # 这一集还没有：不为一个不存在的集留现场记录
            return
        if op == 'add' and any(x.split('=', 1)[0] == '--rows' for x in args):
            from .atomic_rows import check_log
            check_log(work, name)
        me = live.who(ctx, work)
        with live.Lock(work, name, wait=2):
            live.note(work, name, me, 'fail', op, what=fill(f'op.{OP_WORDS.get(op, op)}'), why='', detail=first_sentence(why))
    except (Bad, live.Busy, OSError):
        pass
