"""演示：三位成员同时剪一条片子。不用任何模型，是这个脚本在发 cut 命令，不是 AI。

用来调光标和锁、给自查截图录像、先看一遍效果。用法：

    python -B tools/cut_demo.py <项目文件夹> <素材相对路径> [--episode 演示] [--pace slow|normal|fast] [--fast] [--seats viola,subs,sfx]
                                [--add-seats] [--music <音频相对路径>] [--plain]

重放一遍给人看（放慢）：

    python -B tools/cut_demo.py <项目文件夹> 素材/视频1.mp4 --episode 演示 --pace slow

--episode 写这一集从哪个名字起；时间线/ 里已经有这一集时往后编号（演示2、演示3……），旧的那几集不动，所以同一条命令可以反复跑。
--pace 定每步之间隔多久：slow 隔 3 到 8 秒（给人看，一遍几分钟），normal 隔 1 到 4 秒（默认），fast 隔 0.1 到 0.3 秒（测试用，--fast 一样）。

它起三个不开窗口的子进程扮三位成员：第一位（Viola）把素材一段一段排到主轨上，第二位一句一句上字幕，第三位垫音乐、加音效。
三位同时干，每一步都是真的 cut 命令：像核心那样按文件载入 plugins/cut/main.py 调它的 run（core/for_model/kit.py 的 run_plugin），
main.py 还没把这些子命令转给 ops.py 时直接调 ops.run。

剪之前和剪的中间，三位也像真活一样去找素材、看画面、量东西，并且真的去做（都不用模型）：列素材文件夹、ffprobe 查规格、
载入 plugins/look/main.py 抽帧拼图再打开那张图看、ffmpeg 找镜头切点、量停顿（转写要用模型，这里用量停顿代替）、量响度、
没有配乐音效时用 ffmpeg 合成。每做一件事，照 Claude Code 底座记进这位那件假活的 events.jsonl：先一行 tool（Bash 带 command 和
description，看图是 Read，canon 是 read_image），做完一行 tool_end；抽帧时 look 插件自己报的事记成 look.evidence。
剪辑页的素材栏、素材条、正在看的画面就靠这些。抽出来的图在项目的 .creator/scratch/ 下，演示完不删。

软件要认得这三位「活还在跑」：每位在 <项目>/.creator/jobs/<编号>/ 里有一件假活，job.json 的 beat 指着这位自己每 5 秒刷一次的心跳文件
（.creator/cut/demo/ 下，内容是它的进程号）。做完、被 Ctrl+C 停下、出错，都写 job.end 和 result.json 收工，不留一直在跑的假活。
三位要在项目 .creator/project.json 的 seats 里。默认用 viola 加项目里另外两位；不够三位时加 --add-seats，照Viola的 AI 程序和模型补两位
（字幕、配乐），不加就不改 project.json，直接退出。

素材在 20 秒以上时排一条约 30 秒的精华（--plain 不排）：镜头边界用 ffmpeg 的画面变化量找，有人说话的段落用 ffmpeg 的静音检测找，
都不用模型；按场挑说话多的五六段、按原来的先后接到主轨上，每段里说话的地方配一句字幕。字幕的字是脚本编的示意，不是素材里真说的话，
给人看之前要说清楚。项目里没有音乐、音效文件时，配乐那位找过以后用 ffmpeg 合成一段示意配乐（一个和弦慢慢起伏）和一声转场风声，
放进 素材/，名字里写明是合成的。

假活怎么开（publish_jobs）：每件在临时名字里整件写好、心跳先写上，再一下子换成编号，窗口一看到编号就认得出在干活（见那里的说明）。

最后用 node 跑 shell/cut/model.js 的 normalize 把生成的时间线规整一遍，查有没有丢东西、轨道数和片段数变没变；
再把三件假活的记录查一遍：tool 和 tool_end 对得上、seq 一路往上、抽出来的图都在。
"""
import argparse
import collections
import hashlib
import importlib
import importlib.util
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
ROOT = Path(__file__).resolve().parents[1]
HOME, SCRATCH, DIR = '.creator', '.creator/scratch', '时间线'
FIRST = '这是演示脚本在发 cut 命令，不是 AI：三位成员都是 tools/cut_demo.py 扮的，没有用任何模型。'
ROLES = ('viola', 'subs', 'sfx')
ADDED_TITLE = dict(subs='字幕', sfx='配乐')    # --add-seats 补上的两位叫什么
HINT = dict(subs='字幕', sfx='配乐|音乐|音效')   # 项目里已有的成员，称呼里有这些字的先派这一样
JOB_WORDS = dict(viola='把素材一段一段排到主轨上', subs='照主轨一句一句上字幕', sfx='垫背景音乐，在换画面的地方加音效')
AUDIO = {'.mp3', '.m4a', '.wav', '.aac', '.flac', '.ogg', '.opus'}
GROUP = dict(done='做完', cancelled='没做完', crashed='断了')   # 和 core/events.py 的 GROUP 对得上
BEAT_S = 5
PACES = dict(slow=(3.0, 8.0), normal=(1.0, 4.0), fast=(0.1, 0.3))   # --pace：每步之间隔几秒（最少, 最多）
WAIT_LIMIT = dict(slow=900, normal=400, fast=90)   # 等同伴最多等几秒
TOOL_TEXT = 600   # tool_end 里留多少字（正式干活时留 2000，演示的短一些）
TOOL_ID = random.SystemRandom()   # 工具调用的编号另用一个随机数，不打乱剧本的节奏
ALNUM = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
PNG, JPG = b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff'

# 剪辑页上给作者看的台词：三位每一步的「在做什么」（cut note 那句）和「为什么」（cut 命令的 --why、cut note 的 --why、
# 假活记录里每次调工具的 description），示意字幕的字，合成的示意配乐和转场音效的文件名，全在这张表里，代码里用键取。
# 这张表里的台词原样给用户看，改字只改这里。
# 键名需与剪辑页前端保持一致。
# 键的最后一段：what 是在做什么（20 个字以内），why 是为什么（30 个字以内），line.N 是一句示意字幕（12 个字以内），
# sfx.file.* 是合成声音的文件名（20 个字以内，不带 .m4a）。同一前缀带 .1、.2……的是一组，按第几次轮着用（见 nth）。
# 变量：【秒】【说话秒】是秒数，最多一位小数；【第几段】【镜头数】【段数】是整数。
LIMIT = dict(what=20, why=30, line=12, file=20)
WORDS = {
    # Viola：开工找素材、看画面、找镜头切点时调工具的 description（两种排法都用）
    'viola.tool.list.why': '先看清素材目录里都有哪些可用文件',
    'viola.tool.probe.why': '确认片长、画面规格和声音情况，建轨照这个来',
    'viola.tool.overview.why': '快速把握整段素材的画面内容和场景分布',
    'viola.tool.scenes.why': '找出完整镜头边界，后面挑段不会切碎画面',
    'viola.tool.look_head.why': '确认第 1 段开场画面清晰，没有废帧',
    'viola.tool.look_tail.why': '看清这段尾部的画面落点，免得剪伤动作',
    # Viola：两种排法都有的几步
    'viola.new.why': '规格对齐原素材，四条轨道分头开工不打架',
    'viola.wait.what': '等字幕和配乐收工', 'viola.wait.why': '主画面轨已经修完，等字幕、音乐和音效都落位',
    'viola.review.what': '回到片头准备通看', 'viola.review.why': '四条轨道都已收工，从 0 秒起过一遍成片',
    # Viola：排精华
    'viola.story.start.what': '开工，先看手头素材', 'viola.story.start.why': '先了解画面和镜头结构，再挑出精华段落',
    'viola.story.pick.what': '选定 【段数】 段精华片段', 'viola.story.pick.why': '从 【镜头数】 个镜头里挑说话密的，凑够约 【秒】 秒',
    'viola.story.shot.first.why': '拿这段起头，【秒】 秒里有 【说话秒】 秒说话，进片利落',
    'viola.story.shot.talk.why.1': '这段说话有 【说话秒】 秒，顺着片头把内容接上',
    'viola.story.shot.talk.why.2': '说话密度够高，留 【秒】 秒稳住中段节奏',
    'viola.story.shot.talk.why.3': '第 【第几段】 段含 【说话秒】 秒人声，信息量很足',
    'viola.story.shot.talk.why.4': '用 【秒】 秒说话密的一场，把内容往结尾推一步',
    'viola.story.shot.quiet.why': '第 【第几段】 段人声少，用 【秒】 秒做个画面过渡',
    'viola.story.shot.last.why': '收尾定在这段，【秒】 秒把整条精华收住',
    'viola.story.listen.what': '听一下第 1 处接口', 'viola.story.listen.why': '确认前两段声画接得顺不顺，再继续往后排',
    'viola.story.head.what': '回到片头开始精修', 'viola.story.head.why': '主画面轨排齐了，先检查片头，再修整接口',
    'viola.story.trim.why': '尾端多出 【秒】 秒空余，收紧一点接口更利落',
    'viola.story.move.why': '紧接前一段落点，主画面轨中间不留空档',
    'viola.story.volume.why': '让开场声音起得柔和，不至于一进片就太冲',
    'viola.story.fade.why': '让结尾自然收住，不至于突然黑屏断声',
    # Viola：老排法（--plain）
    'viola.plain.start.what': '开工，先查素材信息', 'viola.plain.start.why': '确认基本规格后，按均匀间隔切段排上主画面轨',
    'viola.plain.add.why.1': '拿前段 【秒】 秒开篇，先立住片头画面', 'viola.plain.add.why.2': '顺着片头往下接，第 【第几段】 段给 【秒】 秒',
    'viola.plain.add.why.3': '继续往中段铺，保住画面先后顺序', 'viola.plain.add.why.4': '中段补足 【秒】 秒，整体时长更均衡',
    'viola.plain.add.why.5': '排到第 【第几段】 段已过半，保持片段长度匀称', 'viola.plain.add.why.6': '往后段推进 【秒】 秒，衔接前面不跳脱',
    'viola.plain.add.why.7': '后半程需要画面过渡，第 【第几段】 段正好顶上', 'viola.plain.add.why.8': '接近尾声，留 【秒】 秒让后段节奏稳下来',
    'viola.plain.add.why.9': '再带一段过渡，给最后收尾做好衔接',
    'viola.plain.add.last.why': '全片第 【第几段】 段收底，【秒】 秒把主画面轨落稳',
    'viola.plain.gap.what': '检查第 1 处接口', 'viola.plain.gap.why': '确认前两段紧挨着，中间没有留出黑缝',
    'viola.plain.head.what': '回片头查看第 1 段', 'viola.plain.head.why': '排过半程先回头看一眼开头，确认起片画面没问题',
    'viola.plain.volume.why': '让开场声音柔和些，进片不那么刺耳',
    'viola.plain.trim.why': '收紧 【秒】 秒尾拍，让进入结尾段更干脆',
    'viola.plain.move.why': '紧接剪短后的倒数第二段，主画面轨不留空档',
    'viola.plain.tail.what': '查看尾段衔接位置', 'viola.plain.tail.why': '看看最后两段的收尾节奏，准备微调尾段长度',
    'viola.plain.cut_last.why': '省去片尾 【秒】 秒拖尾，让结尾更干脆',

    # 字幕：量停顿、对口型时调工具的 description（两种排法都用）
    'subs.tool.silence.why': '找出停顿和开口区间，后面好定每句上字落点',
    'subs.tool.lips.why': '对照开口瞬间和句中画面，确认上字时机合拍',
    # 字幕：两种排法都有的几步
    'subs.wait.what': '等主画面轨排好再上字', 'subs.wait.why': '主画面轨片段还不够，等画面落稳再对字幕',
    'subs.no_main.what': '主画面轨为空，先收工', 'subs.no_main.why': '一直没等到主画面轨片段，这次先不铺字幕',
    'subs.first.what': '回到片头准备铺字幕', 'subs.first.why': '主画面轨已有片段，从第 1 段起逐句对上字幕',
    'subs.lips.what': '停下核对这句口型', 'subs.lips.why': '准备看两帧开口画面，确认字幕没早没晚',
    'subs.follow.trim.why': '给后面要挪过来的字幕让出空位，避免叠字',
    'subs.follow.stuck.what': '这句放不下，先不动', 'subs.follow.stuck.why': '前一句实在剪不出余量，硬挪会压字，先保留原位',
    'subs.follow.move.why': '跟着挪动后的画面片段对齐，保持字画同步',
    # 字幕：精华里的示意字幕（不是素材里真说的话）和每一句的为什么
    'subs.story.line.1': '北境的星火熄灭了', 'subs.story.line.2': '迷雾正顺着山谷漫过来', 'subs.story.line.3': '长老把旧灯交给我',
    'subs.story.line.4': '说尽头还剩最后一枚火种', 'subs.story.line.5': '断桥下面全是沉睡的石像', 'subs.story.line.6': '每走一步，风声都更近了',
    'subs.story.line.7': '高塔顶端的石门自己开了', 'subs.story.line.8': '微弱的蓝光就在裂隙深处', 'subs.story.line.9': '我抬起提灯，迎向那道光',
    'subs.story.line.10': '沉寂百年的符文逐一亮起', 'subs.story.line.11': '厚重的云层被光芒撕开', 'subs.story.line.12': '天亮前，山谷又有了灯火',
    'subs.story.why.1': '全片第一句，卡在首次开口处，把故事头立起来', 'subs.story.why.2': '紧跟下一处说话段落切入，补出故事背景', 'subs.story.why.3': '对准新的说话起点，接着交代前情',
    'subs.story.why.4': '顺着这段说话继续往下接，控制在 3 秒内好读', 'subs.story.why.5': '卡准开口位置继续铺字，把故事往前带', 'subs.story.why.6': '按说话时长收在 3 秒内，留足看字时间',
    'subs.story.why.7': '对准中后段的人声落点，带出故事转折', 'subs.story.why.8': '跟紧这段人声起落，避免单句停在屏上太久', 'subs.story.why.9': '贴着开口节拍接上这句，把高潮推起来',
    'subs.story.why.10': '顺着后续声段往下铺，交代故事里的变化', 'subs.story.why.11': '临近尾声卡准开口落点，开始往结局收', 'subs.story.why.12': '全片最后一句，贴着尾段人声给故事收尾',
    'subs.story.first_big.why': '让开场第一句更醒目，离底边稍远一眼就能看清',
    # 字幕：老排法里的示意字幕和每一句的为什么
    'subs.plain.line.1': '银雾漫过旧城的石阶', 'subs.plain.line.2': '钟楼顶上的铜铃响了三声', 'subs.plain.line.3': '我握紧怀里那把骨钥匙',
    'subs.plain.line.4': '林子深处的古树缓缓让路', 'subs.plain.line.5': '沉睡的守护兽睁开了眼睛', 'subs.plain.line.6': '它低下头，允我穿过密林',
    'subs.plain.line.7': '树影尽头是一片无边雪原', 'subs.plain.line.8': '冰湖中央浮着半座残殿', 'subs.plain.line.9': '水面泛起一圈金色涟漪',
    'subs.plain.line.10': '真正的试炼此刻才算开始',
    'subs.plain.why.1': '开篇第一句贴着片头出，把画面氛围带起来', 'subs.plain.why.2': '避开前一句结尾再起，让两句字不打架', 'subs.plain.why.3': '随第 3 段画面切入上字，顺着往下交代',
    'subs.plain.why.4': '卡在画面换段处出现，控制在 3 秒内够看清', 'subs.plain.why.5': '跟紧新片段开头，把故事推到关键处', 'subs.plain.why.6': '顺着这段画面起头落字，给前六段收个小结',
    'subs.plain.why.7': '主画面轨还有后续，接着段首继续往下铺', 'subs.plain.why.8': '错开前句时长贴着段首出，画面切得更顺', 'subs.plain.why.9': '按每段开头一句的节奏，保持字幕匀称',
    'subs.plain.why.10': '最后一段开头补上收尾句，全片字幕排齐',
    'subs.plain.space.what': '核对前两句字幕间距', 'subs.plain.space.why': '确认第 2 句已避开第 1 句，中间不重叠',
    'subs.plain.first_big.why': '把开场第一句突出出来，进片更抓眼',

    # 配乐音效：找声音文件、合成、量响度时调工具的 description
    'sfx.tool.find_audio.why': '确认项目里有没有现成的音乐和音效文件',
    'sfx.tool.make_music.why': '项目里没有现成配乐，需要一段低起伏底音垫着',
    'sfx.tool.make_whoosh.why': '项目里缺转场音效，需要一声短风声拿来衔接',
    'sfx.tool.loudness.why': '掌握片头原声的响度起伏，后面压配乐有依据',
    # 配乐音效：两种排法都有的几步
    'sfx.no_main.what': '没等到画面，先收工', 'sfx.no_main.why': '主画面轨一直没排好，定不了时长，这次不铺声音',
    'sfx.music.why': '给全片托住氛围，同时给人声留出足够余量',
    'sfx.music_fade.why': '让音乐首尾起落柔和，不至于突然进出',
    'sfx.music_fit.why': '主画面轨修短了，音乐跟着齐头收尾不留空响',
    # 配乐音效：精华
    'sfx.story.start.what': '开工，先找声音素材', 'sfx.story.start.why': '先看项目里缺不缺配乐和音效，缺什么现补',
    'sfx.story.pick.what': '定好底乐和音量比例', 'sfx.story.pick.why': '刚量完原声响度，准备铺上配乐并压出人声空间',
    'sfx.story.no_music.what': '音乐轨先空着', 'sfx.story.no_music.why': '底音合成没成功，手头也没现成音频，跳过配乐',
    'sfx.story.joins.what': '标出要垫音效的接口', 'sfx.story.joins.why': '主画面轨接口较多，挑隔开的几处垫声转场',
    'sfx.story.hit.why.1': '在第 2 处接口前略微提前起声，带顺这次切换', 'sfx.story.hit.why.2': '隔开一处再到第 4 处垫声，中后段不显得太满', 'sfx.story.hit.why.3': '后段接口补一声轻转场，让收尾前衔接更顺',
    # 配乐音效：老排法
    'sfx.plain.start.what': '开工，搜现成声音素材', 'sfx.plain.start.why': '看看项目里有哪些可用音频，准备铺音乐和音效',
    'sfx.plain.pick.what': '挑好要铺的配乐', 'sfx.plain.pick.why': '对照片头原声响度，准备铺上底层音乐',
    'sfx.plain.own_music.why': '项目里没有音频文件，借原片声音轻垫一层底',
    'sfx.plain.no_music.what': '跳过音乐轨铺底', 'sfx.plain.no_music.why': '项目里没音频文件，素材本身也没声音，没法垫底',
    'sfx.plain.joins.what': '看主画面轨接口位置', 'sfx.plain.joins.why': '挑出几处画面接口，看手头音频够不够垫转场',
    'sfx.plain.hit.why.1': '在接口前稍提前落一声，让画面换段更顺滑', 'sfx.plain.hit.why.2': '分散到后面一处接口补声，避免前半段太挤', 'sfx.plain.hit.why.3': '再在后段接口轻点一下，拉齐整条片的听感',
    'sfx.plain.loud.what': '留意首个音效的音量', 'sfx.plain.loud.why': '对照片头原声响度确认一下，别让转场声盖过人声',
    # 配乐音效：合成的两个声音文件叫什么（放在 素材/ 下，后面加 .m4a）
    'sfx.file.music': '示意氛围底音_脚本生成',
    'sfx.file.whoosh': '示意转场风声_脚本生成',
}


def words(key, **values):
    """WORDS 里 key 那一句，把【变量名】换成 values 里的值（小数先留一位）；模板里有、values 里没给的变量换成空串。表里没有这个键时回 〔键名〕。
    调的时候键写成字面的字符串、变量一个一个写开（不用 **），tools/test_cut_demo.py 照代码查每个键用到了、占位里的变量对得上。"""
    template = WORDS.get(key)
    if template is None:
        return f'〔{key}〕'

    def value(m):
        v = values.get(m[1], '')
        return num(round(v, 1)) if isinstance(v, float) else str(v)
    return re.sub(r'【([^【】]*)】', value, template)


def series(prefix):
    """WORDS 里 prefix.1、prefix.2……这一组键，按编号排好。"""
    return sorted((k for k in WORDS if k.rpartition('.')[0] == prefix and k.rpartition('.')[2].isdigit()), key=lambda k: int(k.rpartition('.')[2]))


def nth(prefix, n, **values):
    """一组里第 n 次用哪一句（从 0 数，用完了从头轮）。"""
    keys = series(prefix)
    return words(keys[n % len(keys)], **values)


def sound_file(key):
    """合成的声音放在项目里哪儿：素材/ 下，名字是 WORDS 里 key 那一句去掉不能做文件名的字符，后面加 .m4a。"""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '', words(key)).strip(' .')
    return f'素材/{name or key}.m4a'


# ---------- 文件 ----------

def load(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return default


def save(path, value):
    """先写临时文件再换名：读的人读到的总是一整份。软件正好在读、换名一时不成时，等一下再试。"""
    path = Path(path)
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex[:6]}.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for n in range(100):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if n == 99:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.03)


def log_event(record, kind, **fields):
    """往活的记录里加一行，和 core/events.py 的 emit 同一个样子：{t, kind, …}。一行一次写完、只往后加；每位只写自己那件活的记录。"""
    with open(Path(record) / 'events.jsonl', 'a', encoding='utf-8') as f:
        f.write(json.dumps(dict(t=round(time.time(), 3), kind=kind, **fields), ensure_ascii=False) + '\n')


def last_seq(record, size=65536):
    """一件活的记录里最大的 seq，从尾巴读（和 core/events.py 的 last_seq 一个读法）；没有记录、没有 seq 是 0。"""
    try:
        with open(Path(record) / 'events.jsonl', 'rb') as f:
            f.seek(max(0, f.seek(0, 2) - size))
            return max((int(n) for n in re.findall(rb'"seq": (\d+)', f.read())), default=0)
    except OSError:
        return 0


def project_seq(work):
    """项目里已经用到的最大 seq（项目的记录和每件活的记录），假活的 seq 接着往后数，和核心开项目时数的一样。"""
    home = Path(work) / HOME
    return max([last_seq(home)] + [last_seq(p) for p in (home / 'jobs').glob('*') if p.is_dir()])


def check_record(record):
    """一件活的记录查一遍：各类事件几行、tool 和 tool_end 的 id 有没有落单的、seq 是不是一路往上、look.evidence 报的图在不在。"""
    rows = []
    try:
        for line in (Path(record) / 'events.jsonl').read_text(encoding='utf-8').splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    seqs = [r['seq'] for r in rows if isinstance(r.get('seq'), int)]
    starts = {r.get('id') for r in rows if r.get('kind') == 'tool'}
    ends = {r.get('id') for r in rows if r.get('kind') == 'tool_end'}
    images = [f for r in rows if r.get('kind') == 'look.evidence' for f in r.get('files') or []]
    work = Path(record).resolve().parents[2]   # <项目>/.creator/jobs/<编号>
    return dict(kinds=dict(collections.Counter(r.get('kind') for r in rows)), unmatched=sorted(map(str, starts ^ ends)),
                seq_up=all(a < b for a, b in zip(seqs, seqs[1:])), images=images, missing=[f for f in images if not (work / f).is_file()])


SAFE_ARG = re.compile(r'[A-Za-z0-9_./=:,@+%-]+')


def sh(args):
    """一条命令写成在 bash 里敲的样子（Claude Code 的 Bash 用的是 bash）：除了字母数字和几个常见符号，别的参数都用双引号括起来。"""
    return ' '.join(a if SAFE_ARG.fullmatch(a) else '"' + re.sub(r'(["\\$`])', r'\\\1', a) + '"' for a in map(str, args))


def spread(total, n):
    """整段素材上均匀取 n 个时刻（秒，一位小数），都落在片长以内；素材很短时少取几个。"""
    n = max(1, min(n, int(total * 2)))
    return [round(total * (k + 0.5) / n, 1) for k in range(n)]


def within(clip, n):
    """时间线上一段画面在素材里的 n 个时刻（素材里的秒）。"""
    return [round((clip.get('in') or 0) + clip['duration'] * (k + 0.5) / n, 2) for k in range(n)]


def tail_of(clip):
    """一段画面结尾那一秒在素材里的三个时刻。"""
    a, d = clip.get('in') or 0, clip['duration']
    return sorted({round(a + max(0.0, d - back), 2) for back in (1.2, 0.7, 0.2)})


def gap(rng, pace):
    """两步之间隔几秒：照 --pace。"""
    lo, hi = PACES[pace]
    return rng.uniform(lo, hi)


def next_episode(work, name):
    """这次用哪一集：时间线/ 里没有 name 就用它，有了就往后编号（演示2、演示3……），旧的不动。"""
    episode, k = name, 2
    while (Path(work) / DIR / f'{episode}.json').exists():
        episode, k = f'{name}{k}', k + 1
    return episode


def fresh_beat(path, within=30):
    """心跳文件 within 秒内改过、里面是一个整数进程号（和 core/events.py 的 owner 一样的判法）。"""
    try:
        return time.time() - os.path.getmtime(path) < within and type(load(path)) is int
    except OSError:
        return False


def probe(path):
    """(长度秒, 有没有声音)；读不出长度时长度是 None。"""
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type', '-of', 'json', str(path)],
                              capture_output=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=HIDE)
        info = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, True
    try:
        seconds = float((info.get('format') or {}).get('duration'))
    except (TypeError, ValueError):
        seconds = None
    return (seconds if seconds and seconds > 0 else None), any(s.get('codec_type') == 'audio' for s in info.get('streams') or [])


def num(v):
    return ('%.3f' % v).rstrip('0').rstrip('.') or '0'


def up(v):   # 往后取整到千分之一秒：接在别的片段后面时不会因为舍入压上去
    return math.ceil(v * 1000 - 1e-6) / 1000


def down(v):
    return math.floor(v * 1000 + 1e-6) / 1000


def shown(args):
    return ' '.join(a if a and not re.search(r'[\s"]', a) else json.dumps(a, ensure_ascii=False) for a in args)


def clip_id(text, code):
    """新片段的编号：办成了的回话里第一个 c_ 加十六进制。"""
    m = re.search(r'(?<![0-9A-Za-z_])c_[0-9a-f]+', str(text)) if code == 0 else None
    return m[0] if m else None


def load_plugin(name):
    """像核心那样按文件载入 plugins/<name>/main.py（core/for_model/kit.py 的 run_plugin），回这个模块。"""
    folder = ROOT / 'plugins' / name
    spec = importlib.util.spec_from_file_location(f'creator_plugin_{name}', folder / 'main.py', submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def plugin(ctx, episode):
    """载入 plugins/cut/main.py。回 (调用的函数, 走的是哪一条)。
    main.py 还没把改时间线的子命令转给 ops.py 时（回的是它自己的用法），退回直接调同一个包里的 ops.run。"""
    main = load_plugin('cut')
    ops = importlib.import_module('creator_plugin_cut.ops')
    out = main.run(['show', episode], ctx)   # 只读，不记现场
    text = out[0] if isinstance(out, tuple) else str(out)
    if getattr(main, 'USAGE', None) and main.USAGE in text:
        return ops.run, 'plugins/cut/ops.py 的 run（main.py 还没把这些子命令转过去）'
    return main.run, 'plugins/cut/main.py 的 run，和核心调插件是同一条路'


# ---------- 长素材排一条精华（不用模型） ----------

STORY_MIN = 20.0    # 素材至少这么长才按「精华」排
STORY_LONG = 30.0   # 精华大约多长
# 示意字幕（WORDS 里的 subs.story.line.*）不是素材里真说的话，是演示脚本编的（演示前要说明）；配乐、转场音效合成出来叫什么见 sfx.file.*


def ff_lines(args, timeout=180, cwd=None):
    """跑一次 ffmpeg（不开窗口），回 (它往标准错误写的每一行, 退出码)；画面变化量、静音检测、响度都写在标准错误里。"""
    try:
        done = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', *args], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=HIDE,
                              cwd=None if cwd is None else str(cwd))
        return done.stderr.decode('utf-8', 'replace').splitlines(), done.returncode
    except (OSError, subprocess.SubprocessError):
        return [], -1


# 量东西的几条 ffmpeg：总进程排精华时用，成员开工时也照样跑一遍并记下来。只量、不出片（输出到 null），
# 视频编码器参数在这里用不上
def scene_args(src):
    return ['-i', str(src), '-filter_complex', "[0:v]select='gt(scene,0.3)',showinfo[v]", '-map', '[v]', '-c:v', 'h264_qsv', '-f', 'null', '-']


def silence_args(src):
    return ['-i', str(src), '-af', 'silencedetect=noise=-30dB:d=0.35', '-vn', '-c:v', 'h264_qsv', '-f', 'null', '-']


def loudness_args(src, start, dur):
    # 早跳 1 秒再截准：跳过去以后的第一包声音，新版 ffmpeg 会丢掉。ts、mpg 不丢，照旧直接跳
    ts = str(src).lower().endswith(('.ts', '.mts', '.m2ts', '.m2t', '.mpg', '.mpeg', '.vob'))
    skip = 0 if ts else start if start <= 1.2 else 1   # 离开头太近的不跳：带 B 帧的 flv 会错跳到一两秒以后
    seek = ['-ss', num(start - skip)] if ts or start > 1.2 else []
    return [*seek, '-t', num(skip + dur), '-i', str(src), '-af', f'atrim=start={num(skip)},asetpts=PTS-STARTPTS,ebur128', '-vn', '-c:v', 'h264_qsv', '-f', 'null', '-']


def scenes(path):
    """镜头换了的那几秒（画面变化量大于 0.3 的帧）。"""
    lines, _ = ff_lines(scene_args(path))
    return sorted({round(float(m[1]), 3) for line in lines for m in [re.search(r'pts_time:([0-9.]+)', line)] if m})


def speech(path, total):
    """有人说话的段落 [(起, 止)]：静音检测（-30 dB 以下、超过 0.35 秒算停顿）以外的部分。"""
    lines, _ = ff_lines(silence_args(path))
    quiet, start = [], None
    for line in lines:
        m = re.search(r'silence_(start|end): ([0-9.]+)', line)
        if m and m[1] == 'start':
            start = float(m[2])
        elif m and start is not None:
            quiet.append((start, float(m[2])))
            start = None
    if start is not None:
        quiet.append((start, total))
    out, at = [], 0.0
    for a, b in sorted(quiet):
        if a - at > 0.3:
            out.append((round(at, 3), round(a, 3)))
        at = max(at, b)
    if total - at > 0.3:
        out.append((round(at, 3), round(total, 3)))
    return out


def overlap(a, b, c, d):
    return max(0.0, min(b, d) - max(a, c))


def plan_story(path, total, rng):
    """排精华：按镜头切，挑说话多的五六个镜头，按原来的先后排，凑到 30 秒左右；每个镜头里说话的地方配一句示意字幕。
    回 dict(shots=[{in, dur, speech, why}], subs=[{shot, off, dur, text, why}], cuts, talk)，素材太短或读不出镜头回 None。"""
    if not total or total < STORY_MIN:
        return None
    cuts = [t for t in scenes(path) if 0.8 < t < total - 0.8]
    talk = speech(path, total)
    bounds = [0.0] + cuts + [total]
    shots = [[a, b] for a, b in zip(bounds, bounds[1:]) if b - a > 0.05]
    merged = []
    for a, b in shots:   # 连着的几个短镜头并成一场（至少 4 秒），精华按场挑
        if merged and merged[-1][1] - merged[-1][0] < 4.0:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    if len(merged) > 1 and merged[-1][1] - merged[-1][0] < 4.0:   # 最后剩下的一小截并到前一场
        merged[-2][1] = merged.pop()[1]
    if len(merged) < 4:
        return None
    for m in merged:
        m.append(sum(overlap(m[0], m[1], s, e) for s, e in talk))
    pick, length = [], 0.0
    for a, b, said in sorted(merged, key=lambda m: (-m[2] / max(0.1, m[1] - m[0]), -(m[1] - m[0]))):
        if len(pick) >= 6 or length >= STORY_LONG - 1:
            break
        pick.append((a, b, said))
        length += min(7.5, b - a - 0.1)
    if len(pick) < 5:
        return None
    pick.sort()
    out, talks = [], 0
    for i, (a, b, said) in enumerate(pick):
        start = round(a + 0.05, 3)
        end = min(b - 0.05, start + 7.5)
        ends = [e for s, e in talk if start + 2.5 < e <= end + 0.01]   # 收在一句话说完的地方
        end = round(max(ends) + 0.15 if ends and b - a > 7.7 else end, 3)
        dur = round(min(end, b - 0.05) - start, 3)
        here = sum(overlap(start, start + dur, s, e) for s, e in talk)   # 用上的这几秒里有几秒在说话
        if i == 0:
            why = words('viola.story.shot.first.why', 第几段=i + 1, 秒=dur, 说话秒=here)
        elif i == len(pick) - 1:
            why = words('viola.story.shot.last.why', 第几段=i + 1, 秒=dur, 说话秒=here)
        elif said > 1.0:
            why, talks = nth('viola.story.shot.talk.why', talks, 第几段=i + 1, 秒=dur, 说话秒=here), talks + 1
        else:
            why = words('viola.story.shot.quiet.why', 第几段=i + 1, 秒=dur, 说话秒=here)
        out.append(dict(**{'in': start}, dur=dur, speech=round(said, 2), why=why))
    count = len(series('subs.story.line'))   # 示意字幕一共几句，用完就不再加
    subs, n = [], 0
    for k, shot in enumerate(out):
        s0, s1 = shot['in'], shot['in'] + shot['dur']
        for a, b in talk:
            a, b = max(a, s0), min(b, s1)
            parts = max(1, math.ceil((b - a) / 2.8))   # 一句字最长 2.8 秒左右，长的一段话分几句
            pieces = [(a + (b - a) * j / parts, a + (b - a) * (j + 1) / parts) for j in range(parts)]
            for x, y in pieces:
                if y - x >= 0.7 and n < count:
                    subs.append(dict(shot=k, off=round(x - s0 + 0.05, 3), dur=round(min(3.0, y - x - 0.1), 3), text=nth('subs.story.line', n), why=nth('subs.story.why', n)))
                    n += 1
    return dict(shots=out, subs=subs, cuts=cuts, talk=talk)


def sound_args(rel, graph):
    """合成一段声音的 ffmpeg 参数：一条滤镜链凭空生成，只出声音（视频编码器参数用不上）。"""
    return ['-y', '-filter_complex', graph, '-vn', '-c:v', 'h264_qsv', '-c:a', 'aac', '-b:a', '128k', rel]


def make_sound(work, rel, graph):
    """用 ffmpeg 合成一段声音放进项目（已经有就不再做）。回相对路径，做不成回空串。"""
    target = Path(work) / rel
    if target.is_file():
        return rel
    target.parent.mkdir(parents=True, exist_ok=True)
    _, code = ff_lines(sound_args(rel, graph), timeout=60, cwd=work)
    return rel if code == 0 and target.is_file() else ''


def music_graph(seconds):
    """示意配乐：A 小调的一个和弦慢慢起伏，两头淡入淡出。不是真音乐，名字里写明是合成的。"""
    d = round(seconds + 2, 1)
    wave = ("0.10*sin(2*PI*220*t)*(0.8+0.2*sin(2*PI*0.25*t))+0.07*sin(2*PI*261.63*t)+0.07*sin(2*PI*329.63*t)"
            "+0.04*sin(2*PI*440*t*(1+0.003*sin(2*PI*0.2*t)))+0.03*sin(2*PI*110*t)")
    return f"aevalsrc='{wave}':s=44100:d={d},afade=t=in:d=2,afade=t=out:st={num(max(0.0, d - 3))}:d=3"


# 示意转场音效：一声 0.7 秒的风声（粉红噪声滤一滤，两头渐变）
WHOOSH_GRAPH = 'anoisesrc=d=0.7:c=pink:a=0.6,highpass=f=400,lowpass=f=5000,afade=t=in:d=0.3,afade=t=out:st=0.35:d=0.35'


def viola_survey(p):
    """Viola开工先找素材：列素材文件夹、ffprobe 查规格、整段抽一张总览图打开看、ffmpeg 找镜头切点。都真的做，记进这件活的记录。"""
    media, total = p.run['media'], p.run['media_s']
    p.list_files(media.rpartition('/')[0], words('viola.tool.list.why'))
    p.pause()
    p.probe_tool(media, words('viola.tool.probe.why'))
    if total:
        p.pause()
        p.look_frames(media, spread(total, 8), words('viola.tool.overview.why'))
    p.pause()
    p.scenes_tool(media, words('viola.tool.scenes.why'))


def sfx_survey(p):
    """配乐那位开工先找项目里有没有音乐、音效文件；总进程看过没有、说了要合成的（排精华时），再用 ffmpeg 合成，命令照样记下来。"""
    p.find_audio(words('sfx.tool.find_audio.why'))
    make = p.run.get('make') or {}
    if make.get('music'):
        p.pause()
        made = p.make_sound_tool(sound_file('sfx.file.music'), music_graph(make['music']), words('sfx.tool.make_music.why'))
        p.run['music'] = dict(path=made, seconds=probe(p.work / made)[0], own=False) if made else None
    if make.get('whoosh'):
        p.pause()
        made = p.make_sound_tool(sound_file('sfx.file.whoosh'), WHOOSH_GRAPH, words('sfx.tool.make_whoosh.why'))
        p.run['sfx'] = [dict(path=made, seconds=probe(p.work / made)[0] or 0.7)] if made else []


def lip_times(src, dur):
    """对口型抽的两帧：这句开口那一下、说到一半（素材里的秒）。"""
    return [round(src + 0.15, 2), round(src + max(0.3, min(1.0, dur / 2)), 2)]


def measure_first(p):
    """配乐那位量主轨第一段在素材里那几秒的响度（素材有声音才量）。"""
    first = p.clips('v1')[:1]
    if first and p.run.get('media_audio', True):
        p.pause()
        p.loudness_tool(p.run['media'], first[0].get('in') or 0, first[0]['duration'], words('sfx.tool.loudness.why'))


def story_viola(p):
    st, media = p.run['story'], p.run['media']
    p.note('viola.story.start')
    p.pause()
    viola_survey(p)
    p.pause()
    text, code = p.cut('new', p.ep, '--from', media, '--why', words('viola.new.why'))
    if code != 0 and not p.doc():
        raise RuntimeError(f'建不了这一集，后面没法剪：{text.strip().splitlines()[0] if text.strip() else text}')
    p.pause()
    p.note('viola.story.pick', 镜头数=len(st['cuts']) + 1, 段数=len(st['shots']), 秒=int(STORY_LONG))
    laid = []
    for i, shot in enumerate(st['shots']):
        p.pause()
        cid = clip_id(*p.cut('add', p.ep, media, '--track', 'v1', '--in', float(shot['in']), '--dur', float(shot['dur']), '--why', shot['why']))
        laid += [cid] if cid else []
        if i == 1:
            p.pause()
            p.note('viola.story.listen', end_of(p.clips('v1')[:1]))
    p.mark('laid')
    clips = p.clips('v1')
    if len(laid) >= 3:
        p.pause()
        p.note('viola.story.head', 0.0)
        p.pause()
        p.look_frames(media, within(clips[0], 4), words('viola.tool.look_head.why'))
        quiet = [c for c in clips if c['id'] in laid and not any(overlap(c['in'] + c['duration'] - 0.6, c['in'] + c['duration'], s, e) for s, e in st['talk'])]
        target = quiet[0] if quiet else clips[len(clips) // 2]
        p.pause()
        p.look_frames(media, tail_of(target), words('viola.tool.look_tail.why'))
        p.pause()
        _, code = p.cut('trim', p.ep, target['id'], '--tail', 0.4, '--why', words('viola.story.trim.why', 秒=0.4))
        after = [c for c in p.clips('v1') if c['start'] > target['start']]
        if code == 0:
            shorter = find(p.clips('v1'), target['id'])
            end = shorter['start'] + shorter['duration']
            for c in after:   # 后面的一段一段往前挪，主轨不留空
                p.pause()
                p.cut('move', p.ep, c['id'], '--at', up(end), '--why', words('viola.story.move.why'))
                end = up(end) + c['duration']
    if laid:
        p.pause()
        p.cut('set', p.ep, laid[0], 'volume=0.85', 'fade_in=0.5', '--why', words('viola.story.volume.why'))
        p.pause()
        p.cut('set', p.ep, laid[-1], 'fade_out=0.8', 'alpha_out=0.8', '--why', words('viola.story.fade.why'))
    p.mark('tidied')
    if not (p.ended('subs') and p.ended('sfx')):
        p.pause()
        p.note('viola.wait')
        p.wait_for(lambda: p.ended('subs') and p.ended('sfx'))
    p.pause()
    p.note('viola.review', 0.0)
    return f'演示：照素材排了 {len(laid)} 段精华，又收拾了几处。这是脚本在发命令，不是 AI。'


def story_subs(p):
    st, media = p.run['story'], p.run['media']
    p.silence_tool(media, words('subs.tool.silence.why'))   # 转写要用模型，演示用量停顿代替：两次停顿之间就是在说话
    p.pause()
    p.note('subs.wait')
    want = len(st['shots'])
    if not p.wait_for(lambda: len(p.clips('v1')) >= min(2, want), lambda: p.ended('viola')):
        p.note('subs.no_main')
        return '演示：主轨一直没排出来，这次没上字。这是脚本在发命令，不是 AI。'
    p.pause()
    p.note('subs.first', 0.0)
    placed, n = {}, 0
    for item in st['subs']:
        if not p.wait_for(lambda: len(p.clips('v1')) > item['shot'], lambda: p.ended('viola')):
            break
        shot = sorted(p.clips('v1'), key=lambda c: c['start'])[item['shot']]
        at = up(shot['start'] + item['off'])
        room = shot['start'] + shot['duration'] - at
        others = p.clips('t1')
        nxt = min([t['start'] for t in others if t['start'] >= at - 1e-6] + [at + item['dur']])
        dur = down(min(item['dur'], room, nxt - at))
        if dur < 0.6 or any(t['start'] < at + dur - 1e-6 and at < t['start'] + t['duration'] - 1e-6 for t in others):
            continue
        p.pause()
        tid = clip_id(*p.cut('text', p.ep, item['text'], '--track', 't1', '--at', at, '--dur', dur, '--why', item['why']))
        if tid:
            placed[tid] = (shot['id'], at - shot['start'])
            n += 1
        if tid and n == 3:
            p.pause()
            p.note('subs.lips', at)
            p.pause()
            p.look_frames(media, lip_times((shot.get('in') or 0) + at - shot['start'], dur), words('subs.tool.lips.why'), sheet=False, reads=2)
    p.wait_for(lambda: p.viola_phase() == 'tidied', lambda: p.ended('viola'))
    follow(p, [(tid, vid, off) for tid, (vid, off) in placed.items()])   # 主轨挪过的，字跟着挪
    first = next(iter(placed), None)
    if first:
        p.pause()
        p.cut('set', p.ep, first, 'size=8.5', 'y=-0.75', '--why', words('subs.story.first_big.why'))
    return f'演示：上了 {n} 句示意字幕（字是脚本编的，不是素材里说的话）。这是脚本在发命令，不是 AI。'


def story_sfx(p):
    p.note('sfx.story.start')
    p.pause()
    sfx_survey(p)
    music = p.run['music']
    if not p.wait_for(lambda: p.viola_phase() in ('laid', 'tidied'), lambda: p.ended('viola')):
        p.note('sfx.no_main')
        return '演示：主轨一直没排出来，这次没配乐。这是脚本在发命令，不是 AI。'
    measure_first(p)
    p.pause()
    p.note('sfx.story.pick')
    music_id = None
    if music:
        p.pause()
        length = down(min(end_of(p.clips('v1')), (music['seconds'] or 999) - 0.05))
        music_id = clip_id(*p.cut('add', p.ep, music['path'], 'volume=0.22', '--track', 'a1', '--at', 0.0, '--in', 0.0, '--dur', length,
                                  '--why', words('sfx.music.why')))
        if music_id:
            p.pause()
            p.cut('set', p.ep, music_id, 'fade_in=1.5', 'fade_out=2', '--why', words('sfx.music_fade.why'))
    else:
        p.pause()
        p.note('sfx.story.no_music')
    sources, placed = p.run['sfx'], 0
    if sources:
        p.pause()
        p.note('sfx.story.joins', end_of(p.clips('v1')[:1]))
        joins = [c['start'] for c in p.clips('v1')[1:]]
        for i, j in enumerate(joins[1::2][:3]):
            src = sources[0]
            at = up(max(0.0, j - 0.35))
            p.pause()
            if clip_id(*p.cut('add', p.ep, src['path'], 'volume=0.45', '--track', 'a2', '--at', at, '--in', 0.0, '--dur', min(0.7, src['seconds'] or 0.7),
                              '--why', nth('sfx.story.hit.why', i))):
                placed += 1
    if music_id:   # 主轨收拾完，音乐对齐画面的结尾
        p.wait_for(lambda: p.viola_phase() == 'tidied', lambda: p.ended('viola'))
        clip = find(p.clips('a1'), music_id)
        if clip:
            want = end_of(p.clips('v1')) - clip['start']
            if music['seconds']:
                want = min(want, music['seconds'] - clip.get('in', 0) - 0.05)
            if want > 0.5 and abs(want - clip['duration']) > 0.2:
                p.pause()
                p.cut('trim', p.ep, music_id, '--dur', down(want), '--why', words('sfx.music_fit.why'))
    return f'演示：{"垫了音乐，" if music_id else ""}在换镜头的地方加了 {placed} 声。这是脚本在发命令，不是 AI。'


# ---------- 一件假活 ----------

def open_job(work, record, seat, info, title, role, beat):
    """在一件活的记录目录里写 card.json、job.json、events.jsonl（job.start、round.start），软件的项目状态就把这位算成在干活。
    record 是还没换成编号的临时目录（见 publish_jobs）。"""
    record = Path(record)
    record.mkdir(parents=True, exist_ok=True)
    task = f'演示：{title}{JOB_WORDS[role]}。这是 tools/cut_demo.py 脚本在发 cut 命令，不是 AI，没有用任何模型。'
    job = dict(work=work.as_posix(), seat=seat, base=info.get('base'), model=info.get('model'), beat=str(beat), scratch=SCRATCH,
               top=sorted(os.listdir(work)), skip=[HOME], reads_visible=False, demo='tools/cut_demo.py')
    save(record / 'card.json', dict(task=task, scratch=SCRATCH))
    save(record / 'job.json', job)
    seq = project_seq(work)   # 和真活一样每行带 seq，接着项目里已经用到的往后数
    log_event(record, 'job.start', seq=seq + 1, seat=seat, base=job['base'], model=job['model'], work=job['work'], task=task[:300])
    log_event(record, 'round.start', seq=seq + 2, n=1)
    return record


def close_job(record, status, why, reply, started, changed):
    """收工：events.jsonl 加 job.end，再写 result.json（和核心 desk.end 同一个先后）。已经收过的、没开起来的不动。"""
    record = Path(record)
    if (record / 'result.json').exists() or not (record / 'job.json').exists():
        return False
    job = load(record / 'job.json', {})
    log_event(record, 'job.end', seq=last_seq(record) + 1, status=status, why=why)
    save(record / 'result.json', dict(status=status, group=GROUP[status], why=why, reply=reply, answers=[], rounds=1, pushbacks=[], cut=None, issues=[],
                                      changed=changed, unseen='', others=[], session=None, seat=job.get('seat'), base=job.get('base'), model=job.get('model'),
                                      seconds=round(time.time() - started, 1), detail='', record=record.as_posix(), outside=[]))
    return True


class Beat:
    """这位成员自己的心跳：文件里是进程号，每 5 秒刷一次改动时间。停下时删掉。"""

    def __init__(self, path):
        self.path, self.done = Path(path), threading.Event()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        save(self.path, os.getpid())
        self.thread = threading.Thread(target=self.keep, daemon=True)
        self.thread.start()

    def keep(self):
        while not self.done.wait(BEAT_S):
            try:
                os.utime(self.path)
            except OSError:
                pass

    def end(self):
        self.done.set()
        self.thread.join(2)
        self.path.unlink(missing_ok=True)


# ---------- 一位成员 ----------

class Stopped(Exception):
    """被 Ctrl+C 叫停了（总进程放了停止标记）。"""


class Player:
    def __init__(self, run, role):
        self.run, self.role = run, role
        me = run['crew'][role]
        self.seat, self.title, self.job = me['seat'], me['title'], me['job']
        self.work, self.ep, self.fast = Path(run['work']), run['episode'], run['fast']
        self.pace = run.get('pace') or ('fast' if self.fast else 'normal')
        self.demo = self.work / HOME / 'cut' / 'demo'
        self.record = self.work / HOME / 'jobs' / str(self.job)   # 这位那件假活的记录目录，只有这位往里面的 events.jsonl 写
        self.rng = random.Random(f'{run["seed"]}-{role}')
        self.ctx = dict(work=str(self.work), scratch=SCRATCH, max_width=2560, emit=lambda kind, **f: None, seat=self.seat, job=self.job, title=self.title)
        self.call, self.route = None, ''
        self.steps, self.refused = 0, []
        self.limit = WAIT_LIMIT[self.pace]   # 等同伴最多等几秒
        self.seq = None   # 记录里的 seq 从这件活已有的往后数，第一次写时读
        self.did = collections.Counter()   # 调了几次工具：find、look、measure、other；images 是抽了几张图
        self.look_run = None

    # 发命令
    def cut(self, *args):
        args = [num(a) if isinstance(a, float) else str(a) for a in args]
        self.check_stop()
        print(f'[{self.title}] cut {shown(args)}', flush=True)
        try:
            out = self.call(args, self.ctx)
            text, code = out if isinstance(out, tuple) else (str(out), 0)
        except Exception as error:   # 接口说 run 不抛异常；抛了就照实记一笔，接着演
            text, code = f'命令抛了异常：{type(error).__name__}: {error}', 'exception'
        lines = str(text).strip().splitlines() or ['（没有回话）']
        print(f'[{self.title}] 退出码 {code}：{lines[0]}' + ''.join(f'\n[{self.title}]     {line}' for line in lines[1:]), flush=True)
        if args[0] != 'show':
            self.steps += 1
            if code != 0:
                self.refused.append(f'cut {args[0]}：{lines[0]}')
        return str(text), code

    def note(self, key, at=None, **values):
        """cut note：在做什么是 WORDS 里 key.what 那一句，为什么是 key.why 那一句，两句填同样的变量。"""
        return self.cut('note', self.ep, words(key + '.what', **values), '--why', words(key + '.why', **values), *(['--at', float(at)] if at is not None else []))

    # 像真活一样调工具：照 Claude Code 底座记进这件活的 events.jsonl（core/desk/job.py 的 emit 写的样子）
    def log(self, kind, **fields):
        if self.seq is None:
            self.seq = last_seq(self.record)
        self.seq += 1
        log_event(self.record, kind, seq=self.seq, **fields)

    def tool(self, name, args, canon, do, path=None, **extra):
        """先记一行 tool，真的去做 do()，做完记一行 tool_end。do 回 (办成没有, 给 tool_end 的一段短话, 结果)；做的时候出错算没办成。
        回 (办成没有, 结果)。"""
        self.check_stop()
        tid = 'toolu_01' + ''.join(TOOL_ID.choice(ALNUM) for _ in range(22))   # Claude Code 的编号长这样
        self.log('tool', id=tid, name=name, args=args, canon=canon, path=path, **extra)
        try:
            ok, text, value = do()
        except Exception as error:   # 做不成就照实记一笔，接着演
            ok, text, value = False, f'{type(error).__name__}: {error}', None
        self.log('tool_end', id=tid, ok=bool(ok), text=str(text)[:TOOL_TEXT])
        return bool(ok), value

    def bash(self, command, why, do, kind):
        """调一次 Bash：args 是 command 和 description（这一步为什么做），canon 是 shell。kind 只用来数：find、look、measure、other。"""
        print(f'[{self.title}] $ {command}\n[{self.title}]     （{why}）', flush=True)
        ok, value = self.tool('Bash', dict(command=command, description=why), 'shell', do)
        self.did[kind] += 1
        if not ok:
            print(f'[{self.title}]     没办成', flush=True)
        return ok, value

    def shell_run(self, argv, timeout=180):
        """在项目文件夹里真的跑一条命令（不开窗口），回 (退出码, 标准输出, 标准错误)。"""
        done = subprocess.run([str(a) for a in argv], cwd=str(self.work), capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=HIDE)
        return done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace')

    def list_files(self, folder, why):
        """找素材：列一下素材文件夹（Python 列，不起 shell）。回里面的名字。"""
        def do():
            names = sorted(n for n in os.listdir(self.work / folder) if not n.startswith('.'))
            return True, '\n'.join(names), names
        return self.bash(sh(['ls', folder]) if folder else 'ls', why, do, 'find')[1] or []

    def find_audio(self, why):
        """找音乐音效：项目里的音频文件（和总进程挑配乐用的是同一个找法）。回相对路径。"""
        def do():
            found = audio_files(self.work, None)
            return True, '\n'.join('./' + f for f in found), found
        names = ' -o '.join(sh(['-iname', '*' + e]) for e in sorted(AUDIO))
        return self.bash(f'find . -type f \\( {names} \\) -not -path "./.creator/*"', why, do, 'find')[1] or []

    def probe_tool(self, rel, why):
        """查规格：真的跑一次 ffprobe。"""
        argv = ['ffprobe', '-v', 'error', '-show_entries', 'format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate', '-of', 'compact', rel]

        def do():
            code, out, err = self.shell_run(argv, 60)
            return code == 0, (out if code == 0 else err).strip(), out
        return self.bash(sh(argv), why, do, 'measure')[0]

    def ffmpeg_tool(self, args, why, keep, only=False, kind='measure'):
        """量东西：真的跑一次 ffmpeg（输出到 null），记成 AI 会敲的样子，后面接 grep 只留要看的几行。回 (办成没有, 留下的那几行)。"""
        command = sh(['ffmpeg', '-hide_banner', *args]) + f' 2>&1 | grep -{"o" if only else ""}E "{keep}"'

        def do():
            lines, code = ff_lines(args, cwd=self.work)
            got = [m[0] if only else line.strip() for line in lines for m in [re.search(keep, line)] if m]
            return code == 0, '\n'.join(got) if code == 0 else '\n'.join(lines[-5:]), got
        return self.bash(command, why, do, kind)

    def scenes_tool(self, rel, why):
        return self.ffmpeg_tool(scene_args(rel), why, 'pts_time:[0-9.]+', only=True)

    def silence_tool(self, rel, why):
        return self.ffmpeg_tool(silence_args(rel), why, 'silence_(start|end)')

    def loudness_tool(self, rel, start, dur, why):
        return self.ffmpeg_tool(loudness_args(rel, start, dur), why, r'^\s+(I|LRA):')

    def make_sound_tool(self, rel, graph, why):
        """合成一段声音放进项目：真的跑 ffmpeg，记下这条命令。回相对路径，做不成回空串。"""
        def do():
            if (self.work / rel).is_file():
                return True, f'{rel} 已经有了，没再合成', rel
            made = make_sound(self.work, rel, graph)
            return bool(made), f'合成好了：{made}' if made else '没合成出来', made
        return self.bash(sh(['ffmpeg', '-hide_banner', *sound_args(rel, graph)]), why, do, 'other')[1] or ''

    def look_ctx(self, files):
        """给 look 插件的 ctx，和核心给插件的一样：它报的事记进这件活的记录，kind 前面加 look.（核心那里也不带 seq）。"""
        def emit(kind, **fields):
            log_event(self.record, f'look.{kind}', **fields)
            if kind == 'evidence':
                files.extend(f for f in fields.get('files') or [] if isinstance(f, str))
        return dict(work=str(self.work), scratch=SCRATCH, max_width=2560, emit=emit, seat=self.seat, job=self.job, title=self.title)

    def look_frames(self, rel, at, why, sheet=True, reads=1):
        """看画面：像核心那样载入 plugins/look/main.py，调 run(['frames', 素材, '--at', …, '--sheet'])，图放在 .creator/scratch/ 下（演示完不删）；
        抽完歇一下，再打开抽出来的图看（最多 reads 张）。回抽出来的图（项目里的相对路径）。"""
        args = ['frames', rel, '--at', ','.join(num(float(t)) for t in at)] + (['--sheet'] if sheet else [])
        files = []

        def do():
            if self.look_run is None:
                self.look_run = load_plugin('look').run
            text, code = self.look_run(args, self.look_ctx(files))
            try:
                got = json.JSONDecoder().raw_decode(str(text).lstrip())[0]
            except ValueError:
                got = {}
            short = dict(ok=True, command=got.get('command'), files=[f.get('path') for f in got.get('files') or [] if isinstance(f, dict)]) if got.get('ok') else got
            return code == 0, json.dumps(short or {'text': str(text)[:200]}, ensure_ascii=False), list(files)
        ok, got = self.bash(sh(['python', '.creator/kit/tool.py', 'look', *args]), why, do, 'look')
        self.did['images'] += len(files)
        for rel_image in (got or [])[:reads]:
            self.sleep(gap(self.rng, self.pace) / 2)
            self.read_image(rel_image)
        return got or []

    def read_image(self, rel):
        """看图：记一条 Claude Code 的 Read（file_path 是完整路径，path 是项目里的相对路径，带 sha，canon 是 read_image），真的把图读一遍。"""
        path = self.work / rel
        try:
            data = path.read_bytes()
        except OSError:
            return False
        print(f'[{self.title}] 打开图 {rel}', flush=True)
        ok, _ = self.tool('Read', dict(file_path=str(path)), 'read_image', lambda: (data.startswith(PNG) or data.startswith(JPG), '', None),
                          path=rel, sha=hashlib.sha256(data).hexdigest())
        self.did['look'] += 1
        return ok

    # 节奏
    def check_stop(self):
        if (self.demo / f'stop-{self.run["key"]}').exists():
            raise Stopped()

    def sleep(self, seconds):
        end = time.monotonic() + seconds
        while True:
            self.check_stop()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.1, left))

    def pause(self):
        self.sleep(gap(self.rng, self.pace))

    def wait_for(self, ready, give_up=lambda: False):
        end = time.monotonic() + self.limit
        while time.monotonic() < end:
            if ready():
                return True
            if give_up():
                return ready()
            self.sleep(0.05 if self.fast else 0.25)
        return False

    # 看时间线（只读文件；命令每次都是整份换上的）
    def doc(self):
        """这一集现在的样子；还没建是 None。别的成员正好在换上新的一份时 Windows 会一时打不开，等一下再读，不当成空的。"""
        path = self.work / DIR / f'{self.ep}.json'
        for _ in range(100):
            try:
                return json.loads(path.read_text(encoding='utf-8-sig'))
            except FileNotFoundError:
                return None
            except (OSError, ValueError):
                time.sleep(0.03)
        raise RuntimeError(f'{DIR}/{self.ep}.json 三秒都没读出来')

    def clips(self, tid):
        doc = self.doc()
        for t in (doc or {}).get('tracks') or []:
            if isinstance(t, dict) and (t.get('id') == tid or tid == 'v1' and t.get('main') and t.get('kind') == 'video'):
                return sorted((c for c in t.get('clips') or [] if isinstance(c, dict) and 'start' in c and 'duration' in c), key=lambda c: c['start'])
        return []

    # Viola走到哪了：laid 是主轨排完，tidied 是收拾完
    def mark(self, phase):
        (self.demo / f'viola-{self.run["key"]}.txt').write_text(phase, encoding='utf-8')

    def viola_phase(self):
        try:
            return (self.demo / f'viola-{self.run["key"]}.txt').read_text(encoding='utf-8')
        except OSError:
            return ''

    def ended(self, role):
        return (self.work / HOME / 'jobs' / str(self.run['crew'][role]['job']) / 'result.json').exists()


def find(clips, cid):
    return next((c for c in clips if c.get('id') == cid), None)


def end_of(clips):
    return max([c['start'] + c['duration'] for c in clips] or [0.0])


def segments(rng, total, n):
    """从素材里挑 n 段：(素材里第几秒起, 用几秒)，每段 2 到 5 秒（素材短就短些），起点分散在素材各处。"""
    hi = max(0.5, min(5.0, total * 0.8))
    lo = min(2.0, hi * 0.6)
    out = []
    for i in range(n):
        dur = round(rng.uniform(lo, hi), 2)
        room = max(0.0, total - dur - 0.05)
        out.append((round(min(room, room * (i + rng.random()) / n), 2), dur))
    return out


def play_viola(p):
    if p.run.get('story'):
        return story_viola(p)
    media, total = p.run['media'], p.run['media_s'] or 30.0
    p.note('viola.plain.start')
    p.pause()
    viola_survey(p)
    p.pause()
    text, code = p.cut('new', p.ep, '--from', media, '--why', words('viola.new.why'))
    if code != 0 and not p.doc():
        raise RuntimeError(f'建不了这一集，后面没法剪：{text.strip().splitlines()[0] if text.strip() else text}')
    plan, laid = segments(p.rng, total, p.rng.randint(6, 10)), []
    for i, (start, dur) in enumerate(plan):
        p.pause()
        why = words('viola.plain.add.last.why', 第几段=i + 1, 秒=dur) if i == len(plan) - 1 else nth('viola.plain.add.why', i, 第几段=i + 1, 秒=dur)
        cid = clip_id(*p.cut('add', p.ep, media, '--track', 'v1', '--in', float(start), '--dur', float(dur), '--why', why))
        laid += [cid] if cid else []
        if i == 1 and len(laid) == 2:
            p.pause()
            p.note('viola.plain.gap', end_of(p.clips('v1')[:1]))
        if i == 4:
            p.pause()
            p.note('viola.plain.head', 0.0)
            for first in p.clips('v1')[:1]:
                p.pause()
                p.look_frames(media, within(first, 3), words('viola.tool.look_head.why'))
    p.mark('laid')
    # 别人在上字、配乐的时候，接着收拾主轨
    if laid:
        p.pause()
        p.cut('set', p.ep, laid[0], 'volume=0.8', '--why', words('viola.plain.volume.why'))
    if len(laid) >= 3:
        before, last = laid[-2], laid[-1]
        p.pause()
        _, code = p.cut('trim', p.ep, before, '--tail', 0.5, '--why', words('viola.plain.trim.why', 秒=0.5))
        shorter = find(p.clips('v1'), before)
        if code == 0 and shorter:
            p.pause()
            p.cut('move', p.ep, last, '--at', up(shorter['start'] + shorter['duration']), '--why', words('viola.plain.move.why'))
        p.pause()
        p.note('viola.plain.tail', shorter['start'] if shorter else None)
        p.pause()
        p.cut('trim', p.ep, last, '--tail', 0.3, '--why', words('viola.plain.cut_last.why', 秒=0.3))
    p.mark('tidied')
    if not (p.ended('subs') and p.ended('sfx')):
        p.pause()
        p.note('viola.wait')
        p.wait_for(lambda: p.ended('subs') and p.ended('sfx'))
    p.pause()
    p.note('viola.review', 0.0)
    return f'演示：主轨上排了 {len(laid)} 段，又收拾了几处。这是脚本在发命令，不是 AI。'


def text_slot(clip, texts, longest=3.0):
    """这段画面上放一句字的位置 (第几秒, 几秒)：不压前后的字，最长 3 秒；放不下回 None。"""
    s, e = clip['start'], clip['start'] + clip['duration']
    at = s
    for t in texts:
        if t['start'] <= at < t['start'] + t['duration'] - 1e-6:
            at = t['start'] + t['duration']
    at = up(at)
    nxt = min([t['start'] for t in texts if t['start'] >= at - 1e-6] + [e])
    dur = down(min(longest, nxt - at, e - at))
    return (at, dur) if dur >= 0.6 else None


def play_subs(p):
    if p.run.get('story'):
        return story_subs(p)
    if p.run.get('media_audio', True):
        p.silence_tool(p.run['media'], words('subs.tool.silence.why'))   # 转写要用模型，演示用量停顿代替
        p.pause()
    p.note('subs.wait')
    laid = lambda: p.viola_phase() in ('laid', 'tidied')   # noqa: E731
    if not p.wait_for(lambda: len(p.clips('v1')) >= 3 or laid() and p.clips('v1'), lambda: p.ended('viola')):
        p.note('subs.no_main')
        return '演示：主轨一直没排出来，这次没上字。这是脚本在发命令，不是 AI。'
    p.pause()
    p.note('subs.first', p.clips('v1')[0]['start'])
    p.pause()
    p.cut('show', p.ep)
    covered, n = {}, 0
    while True:
        todo = [c for c in p.clips('v1') if c['id'] not in covered]
        if not todo:
            if laid() or p.ended('viola'):
                break
            p.sleep(0.05 if p.fast else 0.3)
            continue
        clip = todo[0]
        slot = text_slot(clip, p.clips('t1'))
        covered[clip['id']] = None
        if not slot:
            continue
        p.pause()
        covered[clip['id']] = clip_id(*p.cut('text', p.ep, nth('subs.plain.line', n), '--track', 't1', '--at', slot[0], '--dur', slot[1],
                                             '--why', nth('subs.plain.why', n)))
        n += 1
        if n == 2:
            p.pause()
            p.note('subs.plain.space', slot[0])
        if n == 4:
            p.pause()
            p.note('subs.lips', slot[0])
            p.pause()
            p.look_frames(p.run['media'], lip_times((clip.get('in') or 0) + slot[0] - clip['start'], slot[1]), words('subs.tool.lips.why'), sheet=False, reads=2)
    p.wait_for(lambda: p.viola_phase() == 'tidied', lambda: p.ended('viola'))
    follow(p, [(tid, vid, 0.0) for vid, tid in covered.items() if tid])
    first = next((t for t in covered.values() if t), None)
    if first:
        p.pause()
        p.cut('set', p.ep, first, 'size=9', '--why', words('subs.plain.first_big.why'))
    return f'演示：上了 {n} 句字幕。这是脚本在发命令，不是 AI。'


def follow(p, texts):
    """Viola挪过的画面，字跟过去。texts 是 [(字的编号, 画面的编号, 字从这段画面的第几秒起)]。
    按字现在的先后从前往后挪：画面都是往前挪的，前面的字先让开，后面的才放得下。前一句挡着就先收短前一句，还是放不下就说一声、先放着。"""
    starts = {c['id']: c['start'] for c in p.clips('t1')}
    for tid, vid, off in sorted(texts, key=lambda x: starts.get(x[0], 0.0)):
        v1, t1 = p.clips('v1'), p.clips('t1')
        clip, caption = find(v1, vid), find(t1, tid) if tid else None
        if not clip or not caption or abs(caption['start'] - (clip['start'] + off)) < 0.05:
            continue
        at = up(clip['start'] + off)
        others = [t for t in t1 if t['id'] != tid]
        ahead = [t for t in others if t['start'] < at < t['start'] + t['duration'] - 1e-6]
        if ahead and at - ahead[0]['start'] >= 0.6:
            p.pause()
            p.cut('trim', p.ep, ahead[0]['id'], '--dur', down(at - ahead[0]['start']), '--why', words('subs.follow.trim.why'))
            others = [t for t in p.clips('t1') if t['id'] != tid]
        if any(t['start'] < at + caption['duration'] - 1e-6 and at < t['start'] + t['duration'] - 1e-6 for t in others):
            p.pause()
            p.note('subs.follow.stuck', at)
            continue
        p.pause()
        p.cut('move', p.ep, tid, '--at', at, '--why', words('subs.follow.move.why'))


def play_sfx(p):
    if p.run.get('story'):
        return story_sfx(p)
    p.note('sfx.plain.start')
    p.pause()
    sfx_survey(p)
    laid = lambda: p.viola_phase() in ('laid', 'tidied')   # noqa: E731
    if not p.wait_for(lambda: len(p.clips('v1')) >= 3 or laid() and p.clips('v1'), lambda: p.ended('viola')):
        p.note('sfx.no_main')
        return '演示：主轨一直没排出来，这次没配乐。这是脚本在发命令，不是 AI。'
    measure_first(p)
    p.pause()
    p.note('sfx.plain.pick')
    music, music_id = p.run['music'], None
    if music:
        p.pause()
        length = end_of(p.clips('v1'))
        length = down(min(length, music['seconds'] - 0.05) if music['seconds'] else length)
        why = words('sfx.plain.own_music.why') if music['own'] else words('sfx.music.why')
        music_id = clip_id(*p.cut('add', p.ep, music['path'], 'volume=0.25', '--track', 'a1', '--at', 0.0, '--in', 0.0, '--dur', length, '--why', why))
        if music_id:
            p.pause()
            p.cut('set', p.ep, music_id, 'fade_in=1', 'fade_out=1.5', '--why', words('sfx.music_fade.why'))
    else:
        p.pause()
        p.note('sfx.plain.no_music')
    p.pause()
    p.note('sfx.plain.joins')
    sources, placed = p.run['sfx'], 0
    for i in range(p.rng.randint(2, 3) if sources else 0):
        joins = [c['start'] for c in p.clips('v1')[1:]]
        a2 = p.clips('a2')
        dur = round(p.rng.uniform(0.4, 0.8), 2)
        spots = [up(max(0.0, j - 0.1)) for j in joins]
        spots = [s for s in spots if not any(c['start'] < s + dur and s < c['start'] + c['duration'] for c in a2)]
        if not spots:
            break
        at = spots[min(len(spots) - 1, i * max(1, len(spots) // 3))]
        src = sources[i % len(sources)]
        start = round(p.rng.uniform(0, max(0.0, (src['seconds'] or 1.0) - dur - 0.05)), 2)
        p.pause()
        if clip_id(*p.cut('add', p.ep, src['path'], 'volume=0.35', '--track', 'a2', '--at', at, '--in', float(start), '--dur', float(dur),
                          '--why', nth('sfx.plain.hit.why', i))):
            placed += 1
        if i == 0:
            p.pause()
            p.note('sfx.plain.loud', at)
    if music_id:   # 主轨收拾完，音乐对齐画面的结尾
        p.wait_for(lambda: p.viola_phase() == 'tidied', lambda: p.ended('viola'))
        clip = find(p.clips('a1'), music_id)
        if clip:
            want = end_of(p.clips('v1')) - clip['start']
            if music['seconds']:
                want = min(want, music['seconds'] - clip.get('in', 0) - 0.05)
            if want > 0.5 and abs(want - clip['duration']) > 0.2:
                p.pause()
                p.cut('trim', p.ep, music_id, '--dur', down(want), '--why', words('sfx.music_fit.why'))
    return f'演示：{"垫了音乐，" if music_id else ""}加了 {placed} 个音效。这是脚本在发命令，不是 AI。'


PLAYS = dict(viola=play_viola, subs=play_subs, sfx=play_sfx)


def play(run_file, role):
    """子进程：扮一位成员，从开工到收工。"""
    run = load(run_file)
    p = Player(run, role)
    me = run['crew'][role]
    beat = Beat(me['beat'])
    started, status, why, reply = time.time(), 'crashed', '', ''
    try:
        if not (p.work / HOME / 'jobs' / str(p.job) / 'job.json').exists():   # 总进程已经整件开好了；没开好（老的跑法）才在这里开
            open_job(p.work, p.work / HOME / 'jobs' / str(p.job), p.seat, me['info'], p.title, role, me['beat'])
        p.call, p.route = plugin(p.ctx, p.ep)
        reply = PLAYS[role](p)
        status, why = 'done', '演示做完了。'
    except Stopped:
        status, why, reply = 'cancelled', '演示被停下了，没有做完。', '演示被停下了。'
    except BaseException as error:
        status, why, reply = 'crashed', f'演示脚本出错停了：{type(error).__name__}: {error}', ''
        print(f'[{p.title}] 出错了：\n' + traceback.format_exc(), flush=True)
    finally:
        close_job(p.work / HOME / 'jobs' / str(p.job), status, why, reply, started, [f'{DIR}/{p.ep}.json'])
        beat.end()
        print('@@DEMO ' + json.dumps(dict(role=role, steps=p.steps, refused=p.refused, status=status, why=why, did=dict(p.did)), ensure_ascii=False), flush=True)
    return 0 if status == 'done' else 1


# ---------- 总进程 ----------

def relative(work, given, what):
    rel = str(given).replace('\\', '/').strip()
    while rel.startswith('./'):
        rel = rel[2:]
    if not rel or rel.startswith('/') or re.match(r'^[A-Za-z]:', rel) or '..' in rel.split('/'):
        raise SystemExit(f'{what}要写项目文件夹里的相对路径，用 / 分隔，比如 素材/开头.mp4。你写的是 {given!r}。')
    if not (work / rel).is_file():
        raise SystemExit(f'项目里没有 {rel}（{what}）。')
    return rel


def pick_seats(work, given, add):
    """三位 [(role, seat, title, 这位在 project.json 里的设置)]，和要往 project.json 里加的几位。不够三位又没给 --add-seats 时说清楚退出，不改 project.json。"""
    path = work / HOME / 'project.json'
    project = load(path)
    seats = project.get('seats') if isinstance(project, dict) else None
    if not isinstance(seats, dict) or not isinstance(seats.get('viola'), dict):
        raise SystemExit(f'{path} 里读不出成员（要有 seats 和其中的 viola）。先在软件里打开这个文件夹，建成项目，再跑演示。')
    if given:
        names = [s.strip() for s in given.split(',') if s.strip()]
        if len(names) != 3 or len(set(names)) != 3:
            raise SystemExit('--seats 写三位不同成员的内部名，逗号隔开：第一位排主轨，第二位上字幕，第三位配乐音效，比如 --seats viola,subs,sfx。')
    else:   # 名字或称呼对得上的先用（subs、「字幕」；sfx、「配乐」「音效」），够三位时其余按项目里的先后补
        others = [n for n in seats if n != 'viola' and isinstance(seats[n], dict)]
        fits = {r: next((n for n in others if n == r or re.search(HINT[r], str(seats[n].get('title') or ''))), None) for r in ('subs', 'sfx')}
        if fits['subs'] == fits['sfx']:
            fits['sfx'] = None
        if len(others) >= 2:
            rest = iter(n for n in others if n not in fits.values())
            fits = {r: fits[r] or next(rest) for r in fits}
        elif add:
            taken = set(seats) | set(project.get('removed') or {})
            fits = {r: fits[r] or next(f'{r}-{k}' if k > 1 else r for k in range(1, 99) if (f'{r}-{k}' if k > 1 else r) not in taken) for r in fits}
        names = ['viola'] + [fits[r] for r in ('subs', 'sfx') if fits[r]]
    missing = [n for n in names if n not in seats]
    if len(names) < 3 or missing and not add:
        have = '、'.join(f'{n}（{seats[n].get("title") or ("Viola" if n == "viola" else n)}）' for n in seats if isinstance(seats[n], dict))
        need = f'项目里没有 {"、".join(missing)}' if missing else f'项目里只有 {len(seats)} 位'
        raise SystemExit(f'演示要三位成员，{need}。现有的：{have}。没改 project.json。'
                         f'加 --add-seats 让脚本照Viola的 AI 程序和模型补上（叫「字幕」「配乐」），或者用 --seats 换成项目里有的三位。')
    added = []
    for n in missing:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', n) or n in ('viola', 'owner', 'desk', 'box'):
            raise SystemExit(f'成员的内部名只用英文字母、数字、横线、下划线，也不能是 viola、owner、desk、box：{n}')
        role = ROLES[names.index(n)]
        titles = {(i.get('title') or n2) for n2, i in seats.items() if isinstance(i, dict)}
        title = next(t for t in [ADDED_TITLE.get(role, n)] + [f'{ADDED_TITLE.get(role, n)} {k}' for k in range(2, 99)] if t not in titles)
        added.append((n, dict(base=seats['viola'].get('base'), model=seats['viola'].get('model'), session=None, title=title, trade=None)))
    if added:   # 写之前再读一遍：软件开着时它也会写这个文件
        project = load(path)
        for n, info in added:
            project['seats'].setdefault(n, info)
        save(path, project)
        seats = project['seats']
    crew = [(role, n, seats[n].get('title') or ('Viola' if n == 'viola' else n), seats[n]) for role, n in zip(ROLES, names)]
    return crew, added


def audio_files(work, skip):
    """项目里的音频文件（不进 .creator、导出、时间线），按路径排好。"""
    out = []
    for top, dirs, files in os.walk(work):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in ('导出', DIR, 'node_modules'))
        for f in sorted(files):
            rel = (Path(top) / f).relative_to(work).as_posix()
            if Path(f).suffix.lower() in AUDIO and rel != skip:
                out.append(rel)
        if len(out) > 200:
            break
    return out


def publish_jobs(work, people, beat_dir, key):
    """给每位开一件假活，回 [(编号, 心跳文件)]。people 是 [(role, seat, title, info)]。
    每件活先在 .creator/jobs/ 下一个不是数字的临时名字里整件写好（job.json、card.json、events.jsonl），心跳文件先由这个总进程写上
    自己的进程号（子进程起来后换成它自己的），再一下子换名成编号。这样 jobs 文件夹里一出现这个编号，里面就是一件完整的、在跑的活。
    原因：窗口在没人干活时只看 .creator/jobs 的修改时间决定要不要重读核心状态；先建空的编号文件夹的话，它可能正好读到「有编号、
    没有 job.json」，当成没人在干活，之后往文件夹里写 job.json 不改 jobs 的修改时间，它就不再读，剪辑页一直不锁。"""
    jobs = work / HOME / 'jobs'
    jobs.mkdir(parents=True, exist_ok=True)
    beat_dir.mkdir(parents=True, exist_ok=True)
    out, n = [], max([int(e.name) for e in os.scandir(jobs) if e.name.isdigit()], default=0)
    for role, seat, title, info in people:
        beat = beat_dir / f'{seat}-{key}.beat'
        save(beat, os.getpid())
        tmp = jobs / f'.demo-{uuid.uuid4().hex[:8]}'
        open_job(work, tmp, seat, info, title, role, beat)
        while True:
            n += 1
            try:
                os.rename(tmp, jobs / str(n))   # 编号已经有了（软件刚好开了一件活）就往后挪一个
                break
            except FileExistsError:
                continue
            except PermissionError:
                if (jobs / str(n)).exists():
                    continue
                raise
        out.append((n, beat))
    return out


CHECK_JS = r"""
const fs=require('fs');const M=require(process.argv[2]);
const raw=JSON.parse(fs.readFileSync(process.argv[1],'utf8').replace(/^﻿/,''));
const n=M.normalize(raw);const count=d=>(d.tracks||[]).reduce((s,t)=>s+((t&&Array.isArray(t.clips))?t.clips.length:0),0);
console.log(JSON.stringify({dropped:n.dropped,tracks:[(raw.tracks||[]).length,n.doc.tracks.length],clips:[count(raw),count(n.doc)]}));
"""


def self_check(work, ep):
    """用 shell/cut/model.js 的 normalize 规整一遍：dropped 是空的、轨道数和片段数都没变才算过。回 (过没过或 None, 一句话)。"""
    path = work / DIR / f'{ep}.json'
    if not path.is_file():
        return False, f'没有 {DIR}/{ep}.json，没东西可查。'
    node = shutil.which('node')
    if not node:
        return None, '这台电脑上没找到 node，没查。'
    try:
        done = subprocess.run([node, '-e', CHECK_JS, str(path), str(ROOT / 'shell' / 'cut' / 'model.js')], capture_output=True, timeout=60,
                              stdin=subprocess.DEVNULL, creationflags=HIDE)
        got = json.loads(done.stdout.decode('utf-8', 'replace').strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as error:
        return False, f'node 没跑成（{error}）。'
    ok = not got['dropped'] and got['tracks'][0] == got['tracks'][1] and got['clips'][0] == got['clips'][1]
    doc = load(path) or {}
    each = '，'.join(f'{t.get("id")}「{t.get("name")}」{len(t.get("clips") or [])} 段' for t in doc.get('tracks') or [])
    return ok, (f'{"过了" if ok else "没过"}：规整前后轨道 {got["tracks"][0]} 条对 {got["tracks"][1]} 条，片段 {got["clips"][0]} 个对 {got["clips"][1]} 个，'
                f'丢掉的 {len(got["dropped"])} 样{("（" + "、".join(got["dropped"][:5]) + "）") if got["dropped"] else ""}。第 {doc.get("revision")} 版，{each}。')


def look(work, ep):
    """现场记录和谁在剪，各一行。"""
    rows = []
    try:
        for line in (work / HOME / 'cut' / f'{ep}.live.jsonl').read_text(encoding='utf-8').splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    count = lambda **k: sum(all(r.get(a) == b for a, b in k.items()) for r in rows)   # noqa: E731
    print(f'现场记录 .creator/cut/{ep}.live.jsonl：{len(rows)} 行，aim {count(phase="aim")}、done {count(phase="done")}（其中 note {count(op="note")}）、'
          f'fail {count(phase="fail")}；没带 why 的 {sum("why" not in r for r in rows)} 行。')
    busy = (load(work / HOME / 'cut' / f'{ep}.busy.json') or {}).get('seats') or {}
    print('谁在剪 .creator/cut/' + f'{ep}.busy.json：' + ('；'.join(f'{s}「{i.get("title")}」第 {i.get("job")} 件，动过 {"、".join(i.get("tracks") or []) or "没有轨"}'
                                                            for s, i in busy.items() if isinstance(i, dict)) or '没有登记'))


def viola_main(a):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')
    print(FIRST, flush=True)
    work = Path(a.project).resolve()
    if not work.is_dir():
        raise SystemExit(f'没有这个项目文件夹：{a.project}')
    outside = Path(a.media)
    if outside.is_absolute() and outside.is_file() and not outside.resolve().is_relative_to(work):   # 项目外面的视频：先复制进 素材/
        target = work / '素材' / outside.name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(outside, target)
            print(f'素材在项目外面，复制了一份进项目：素材/{outside.name}（原文件不动）。')
        a.media = f'素材/{outside.name}'
    media = relative(work, a.media, '素材')
    music = relative(work, a.music, '--music') if a.music else ''
    if not (ROOT / 'plugins' / 'cut' / 'ops.py').is_file():
        raise SystemExit('卡在这里：plugins/cut/ops.py 还没有，改时间线的命令还用不了。')
    episode = a.episode
    if re.search(r'[\\/:*?"<>|]', episode) or not episode.strip():
        raise SystemExit(f'集名写错了：{episode!r}。集名就是 时间线/ 里的文件名，不带 .json。')
    base, episode = episode, next_episode(work, episode)
    if episode != base:
        print(f'{DIR}/{base}.json 已经有了，这次演示用新的一集「{episode}」（旧的不动）。')
    try:   # 先在这里载入一次：命令那一头起不来就不建假活、不改 project.json
        _, route = plugin(dict(work=str(work), scratch=SCRATCH, max_width=2560, emit=lambda kind, **f: None), episode)
    except Exception as error:
        raise SystemExit(f'卡在这里：载入 plugins/cut 的命令出错了（{type(error).__name__}: {error}），演示没开始。')
    print(f'命令走 {route}。')
    crew, added = pick_seats(work, a.seats, a.add_seats)
    for n, info in added:
        print(f'往 .creator/project.json 里加了一位：{n}「{info["title"]}」，和Viola一样用 {info["base"]} 的 {info["model"]}。演示完不会自动去掉，不要了在软件的成员设置里删。')
    desk = fresh_beat(work / HOME / 'kit' / 'box' / 'alive')
    if desk:
        print('软件正开着这个项目，演示照样跑：剪辑页会锁住，三位收工以后解锁。')
    media_s, media_audio = probe(work / media)
    if not media_s:
        print(f'读不出 {media} 有多长，按 30 秒算。')
    found = audio_files(work, media)
    made_music, made_whoosh = sound_file('sfx.file.music'), sound_file('sfx.file.whoosh')   # 以前的演示合成过的这两个，按表里的名字认，不靠猜
    pick = music or (made_music if made_music in found else
                     next((f for f in found if f != made_whoosh and re.search(r'乐|music|bgm|song', f, re.I)), next((f for f in found if f != made_whoosh), '')))
    own = not pick and media_audio
    music_info = dict(path=pick or media, seconds=probe(work / pick)[0] if pick else media_s, own=own) if pick or own else None
    effects = ([f for f in found if f not in (pick, made_music) and (f == made_whoosh or re.search(r'效|sfx|effect|音效', f, re.I))]
               or [f for f in found if f not in (pick, made_music)][:2])
    sfx = [dict(path=f, seconds=probe(work / f)[0]) for f in effects[:3]] or ([dict(path=media, seconds=media_s)] if media_audio else [])
    story = None if a.plain else plan_story(work / media, media_s, random.Random(1))
    make = {}
    if story:
        talk = sum(e - s for s, e in story['talk'])
        print(f'素材 {num(media_s)} 秒，照它排一条约 {int(STORY_LONG)} 秒的精华：ffmpeg 找到 {len(story["cuts"]) + 1} 个镜头、{num(talk)} 秒有人说话，'
              f'留 {len(story["shots"])} 段，字幕 {len(story["subs"])} 句。字幕的字是脚本编的示意，不是素材里真说的话。')
        if not pick:   # 配乐那位开工找过以后自己合成（sfx_survey），命令记进它那件活
            make['music'] = round(sum(x['dur'] for x in story['shots']), 1)
            music_info = None
            print(f'项目里没有音乐文件，配乐那位会用 ffmpeg 合成一段示意配乐放进 {made_music}（一个和弦慢慢起伏，不是真音乐）。')
        if not effects:
            make['whoosh'] = True
            print(f'项目里没有音效文件，配乐那位会用 ffmpeg 合成一声示意的转场风声放进 {made_whoosh}。')
    demo = work / HOME / 'cut' / 'demo'
    demo.mkdir(parents=True, exist_ok=True)
    key = uuid.uuid4().hex[:8]
    opened = publish_jobs(work, crew, demo, key)   # 整件开好再出现，见 publish_jobs
    numbers = [n for n, _ in opened]
    run = dict(work=str(work), episode=episode, media=media, media_s=media_s, media_audio=media_audio, fast=a.pace == 'fast', pace=a.pace,
               seed=random.randrange(1 << 30), key=key, music=music_info, sfx=sfx, make=make, story=story, crew={})
    for (role, seat, title, info), (number, beat) in zip(crew, opened):
        run['crew'][role] = dict(seat=seat, title=title, job=number, beat=str(beat), info=dict(base=info.get('base'), model=info.get('model')))
    run_file = demo / f'run-{key}.json'
    save(run_file, run)
    jobs = '；'.join(f'{m["title"]}（{m["seat"]}）第 {m["job"]} 件，{JOB_WORDS[r]}' for r, m in run['crew'].items())
    print(f'这一集：{DIR}/{episode}.json，素材 {media}（{num(media_s) + " 秒" if media_s else "长度不明"}）。')
    print(f'三位：{jobs}。')
    music_said = made_music + '（配乐那位合成）' if make.get('music') else music_info['path'] if music_info else '（没有）'
    sfx_said = made_whoosh + '（配乐那位合成）' if make.get('whoosh') else '、'.join(s['path'] for s in sfx) or '（没有）'
    lo, hi = PACES[a.pace]
    print(f'配乐用 {music_said}，音效用 {sfx_said}。每步隔 {num(lo)} 到 {num(hi)} 秒（--pace {a.pace}）。', flush=True)

    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
    if a.pace == 'fast':
        env.setdefault('CREATOR_CUT_PACE_MS', '30')
    stats, procs, threads, said = {}, [], [], threading.Lock()

    def pump(proc):
        for raw in proc.stdout:
            line = raw.decode('utf-8', 'replace').rstrip('\r\n')
            if line.startswith('@@DEMO '):
                try:
                    got = json.loads(line[7:])
                    stats[got['role']] = got
                except ValueError:
                    pass
                continue
            with said:
                print(line, flush=True)

    interrupted, started = False, time.time()
    try:
        for role in ROLES:
            proc = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--play', role, '--run', str(run_file)], cwd=str(work), env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=HIDE)
            procs.append(proc)
            threads.append(threading.Thread(target=pump, args=(proc,), daemon=True))
            threads[-1].start()
        while any(p.poll() is None for p in procs):
            time.sleep(0.2)
    except KeyboardInterrupt:
        interrupted = True
        print('收到 Ctrl+C：叫三位停下、收工……', flush=True)
        (demo / f'stop-{key}').write_text('stop', encoding='utf-8')
        try:
            end = time.time() + 10
            while any(p.poll() is None for p in procs) and time.time() < end:
                time.sleep(0.1)
        except KeyboardInterrupt:
            pass
    finally:
        for p in procs:   # 只停自己起的这三个
            if p.poll() is None:
                p.kill()
                p.wait(10)
        for t in threads:
            t.join(3)
        for role, m in run['crew'].items():   # 子进程没来得及收工的，替它收
            record = work / HOME / 'jobs' / str(m['job'])
            if close_job(record, 'cancelled' if interrupted else 'crashed', '演示被停下了，没有做完。' if interrupted else '演示的这一位没收工就退出了。',
                         '', started, [f'{DIR}/{episode}.json']):
                print(f'{m["title"]} 没来得及自己收工，替它收了（第 {m["job"]} 件）。')
            elif record.is_dir() and not any(record.iterdir()):
                record.rmdir()
            Path(m['beat']).unlink(missing_ok=True)
        for f in (run_file, demo / f'stop-{key}', demo / f'viola-{key}.txt'):
            f.unlink(missing_ok=True)
        try:
            demo.rmdir()
        except OSError:
            pass

    print('')
    print('三位都收工了。' if not interrupted else '演示被停下了，三位都已收工。')
    whole = True
    for role, m in run['crew'].items():
        s = stats.get(role) or dict(steps='?', refused=[], status='没回报')
        did = collections.Counter(s.get('did') or {})
        print(f'{m["title"]}（{m["seat"]}，第 {m["job"]} 件）：发了 {s["steps"]} 步命令，拒绝了 {len(s["refused"])} 步；'
              f'调了 {did["find"] + did["look"] + did["measure"] + did["other"]} 次工具（找素材 {did["find"]}、看画面 {did["look"]}、量东西 {did["measure"]}、'
              f'别的 {did["other"]}），抽了 {did["images"]} 张图。' + ('' if s.get('status') == 'done' else f'没做完：{s.get("why") or s.get("status")}'))
        for line in s['refused']:
            print(f'    {line}')
        got = check_record(work / HOME / 'jobs' / str(m['job']))
        k = got['kinds']
        fine = not got['unmatched'] and got['seq_up'] and not got['missing']
        whole = whole and fine
        print(f'    这件活的记录：tool {k.get("tool", 0)} 行、tool_end {k.get("tool_end", 0)} 行、look.evidence {k.get("look.evidence", 0)} 行，'
              f'报的图 {len(got["images"])} 张' + ('；tool 和 tool_end 都对得上，seq 一路往上，图都在。' if fine else
                                                  f'；没对上的 {len(got["unmatched"])} 个，seq {"一路往上" if got["seq_up"] else "有倒回去的"}，找不到的图 {len(got["missing"])} 张。'))
    ok, checked = self_check(work, episode)
    print(f'自检（shell/cut/model.js 的 normalize）：{checked}')
    look(work, episode)
    if desk:
        print(f'注意：软件开着这个项目时，演示用了第 {numbers[0]} 到 {numbers[-1]} 号活。软件开项目时数过一次编号，下一件真活会和这几个号撞上，'
              f'真让 AI 干活前先把软件关掉再打开。')
    return 0 if ok is not False and whole and all((stats.get(r) or {}).get('status') == 'done' for r in ROLES) else 1


REPLAY = '重放一遍给人看：python -B tools/cut_demo.py <项目文件夹> 素材/视频1.mp4 --episode 演示 --pace slow（「演示」已经有了就自动用 演示2、演示3……）'


def options(argv=None):
    """读命令行。--fast 就是 --pace fast。"""
    p = argparse.ArgumentParser(prog='cut_demo', description=FIRST, epilog=REPLAY, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('project', nargs='?', help='项目文件夹')
    p.add_argument('media', nargs='?', help='素材在项目里的相对路径；写项目外面一个视频的完整路径时，先复制一份进项目的 素材/')
    p.add_argument('--episode', default='演示', help='这一集从哪个名字起，默认「演示」；时间线/ 里已经有了就往后编号（演示2、演示3），旧的不动')
    p.add_argument('--pace', choices=sorted(PACES), default='normal',
                   help='每步之间隔多久：slow 隔 3 到 8 秒（给人看），normal 隔 1 到 4 秒（默认），fast 隔 0.1 到 0.3 秒（测试用）')
    p.add_argument('--fast', action='store_true', help='就是 --pace fast')
    p.add_argument('--plain', action='store_true', help='长素材也不排精华，照老的随便排几段')
    p.add_argument('--seats', default='', help='三位成员的内部名，逗号隔开：排主轨、上字幕、配乐音效')
    p.add_argument('--add-seats', action='store_true', help='项目里不够三位时照Viola的 AI 程序和模型补上')
    p.add_argument('--music', default='', help='配乐用的音频，项目里的相对路径')
    p.add_argument('--play', choices=ROLES, help=argparse.SUPPRESS)   # 内部用：扮哪一位
    p.add_argument('--run', help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if a.fast and a.pace not in ('normal', 'fast'):
        p.error(f'--fast 和 --pace {a.pace} 只能选一个')
    if a.fast:
        a.pace = 'fast'
    return p, a


def main(argv=None):
    p, a = options(argv)
    if a.play:
        return play(a.run, a.play)
    if not a.project or not a.media:
        p.error('要写项目文件夹和素材相对路径')
    return viola_main(a)


if __name__ == '__main__':
    sys.exit(main())
