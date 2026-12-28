"""member_run.py 照着跑的命令清单，从上到下，后面的用得到前面做出来的东西。

一行：group 哪一类，name 做什么，cmd 成员敲的命令；{py} 是软件给的小工具，{v0} {t0} 是时间线上第几个画面、文字片段，{direct} 是不经成员直接叫插件。
made 该留下的文件（正则），want 回话里该有的字，never 回话里不许有的字，film (最短, 最长) 量成片长度，keep 从回话里取个值给后面用，
codes 算成功的退出码，download 要下东西的（写原因，加 --download 才跑），skip_if 回话里有这句就算没试过，direct 不是成员敲的，first 别的都靠它（--only 时也跑），write/text 成员自己写文件。
不放进来的：花钱的、要登录的、要联网下大文件的。"""

SRT = '1\n00:00:00,300 --> 00:00:01,800\n你好这是试片\n\n2\n00:00:02,000 --> 00:00:03,800\n中间这一段剪掉了\n'
WORDS = '句\t开始\t结束\t词\n1\t0.30\t0.70\t你好\n1\t0.70\t1.00\t这是\n1\t1.00\t1.40\t苹果\n1\t1.40\t1.80\t试片\n'

BIG = '''import subprocess
from PIL import Image, ImageDraw, ImageFont
im = Image.new('RGB', (1920, 1080), (40, 70, 60))
pen = ImageDraw.Draw(im)
for y in range(0, 1080, 12):
    pen.line((0, y, 1920, y), fill=(50 + y // 12, 80, 90))
pen.rectangle((560, 900, 1360, 1000), fill=(20, 40, 150))
pen.text((960, 950), 'CALL 138 4567', font=ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 88), fill=(255, 255, 255), anchor='mm')
im.save('素材/号码.png')
subprocess.run(['ffmpeg', '-y', '-v', 'error', '-loop', '1', '-t', '3', '-r', '30', '-i', '素材/号码.png', '-f', 'lavfi', '-t', '3', '-i', 'sine=f=440',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '素材/号码.mp4'], check=True)
'''

FILES = {   # 用户放在项目里的东西
    '素材/画号码.py': BIG,
    '素材/逐词时间.tsv': WORDS,
    '素材/英文.srt': '1\n00:00:00,300 --> 00:00:01,800\nHello, a test clip\n\n2\n00:00:02,000 --> 00:00:03,800\nThe middle part is gone\n',
}
PLUGINS = ['look', 'material', 'assets', 'post', 'sfx', 'fetch', 'draftcheck', 'skills', 'gfx', 'cover', 'captions', 'draftout', 'deliver', 'audiofix', 'panels',
           'metrics', 'timer', 'previs', 'beatcut', 'shotpack', 'clips', 'reel', 'footage',   # 默认项目.json 那一组
           'nleout', 'why', 'wc']   # 默认没开、用户常自己打开的
DEEP = r'\.(jpg|png)$'


def row(group, name, cmd='', **more):
    return dict(group=group, name=name, cmd=cmd, **more)


ROWS = [
    row('环境', '敲 python、ffmpeg 用的是软件自带的', 'command -v python python3 ffmpeg ffprobe; python --version; python -c "import cv2, numpy, PIL, onnxruntime, docx, openpyxl; print(\'库都在\')"', want='库都在'),
    row('环境', '自己敲 ffmpeg 抽出声音', 'ffmpeg -y -v error -i {clip} -vn -ac 1 -ar 48000 素材/口播.wav', made=r'素材/口播\.wav$', first=True),
    row('环境', '在项目里写一份字幕', write='文稿/字幕.srt', text=SRT, first=True),
    row('环境', '在项目里写一份文稿', write='文稿/文稿.md', text='# 试片\n\n大家好，这是一段试片。\n\n- 第一点：能打开\n- 第二点：能导出\n'),

    row('看片', '量一份素材（look probe）', '{py} look probe {clip}', want=r'1920'),
    row('看片', '抽帧拼图（look frames）', '{py} look frames {clip} --at 1.5,4,9 --sheet', made=DEEP),
    row('看片', '整片总览图（look overview）', '{py} look overview {clip} --every 2', made=DEEP),
    row('看片', '示波器（look scope）', '{py} look scope {clip} --at 3', made=DEEP),
    row('看片', '听声音、看波形（look listen）', '{py} look listen {clip} --range 0..10', made=r'\.(png|jpg|wav)$'),
    row('看片', '找镜头切点（look shots）', '{py} look shots {clip}'),
    row('看片', '找拍点（look beats）', '{py} look beats 素材/口播.wav'),

    row('剪辑', '新建一集（cut new）', '{py} cut new {ep} --from {clip}', made=r'时间线/苹果试剪\.json$', first=True),
    row('剪辑', '放上素材（cut add）', '{py} cut add {ep} {clip} --at 0 --in 0 --dur 12', made=r'时间线/苹果试剪\.json$', first=True),
    row('剪辑', '切开（cut split）', '{py} cut split {ep} {v0} --at 4', made=r'苹果试剪\.json$', first=True),
    row('剪辑', '再切一刀', '{py} cut split {ep} {v1} --at 8', made=r'苹果试剪\.json$', first=True),
    row('剪辑', '删掉中间一段（cut rm）', '{py} cut rm {ep} {v1} --ripple --why 用户要去掉中间', made=r'苹果试剪\.json$', first=True),
    row('剪辑', '看时间线（cut show）', '{py} cut show {ep}', want='试片'),
    row('剪辑', '加一条字（cut text）', '{py} cut text {ep} 苹果版试剪 --at 4.5 --dur 2', made=r'苹果试剪\.json$'),
    row('剪辑', '放字幕（cut subs）', '{py} cut subs {ep} 文稿/字幕.srt --new-track', made=r'苹果试剪\.json$'),
    row('剪辑', '转场（cut transition）', '{py} cut transition {ep} 叠化 --dur 0.4', made=r'苹果试剪\.json$'),
    row('剪辑', '变速（cut set speed）', '{py} cut set {ep} {v1} speed=1.25 --why 用户要快一点', made=r'苹果试剪\.json$'),
    row('剪辑', '定格（cut freeze）', '{py} cut freeze {ep} {v0} --at 1.5 --dur 0.5 --linked --why 用户要停一下', made=r'苹果试剪\.json$'),
    row('剪辑', '撤回（cut undo）', '{py} cut undo {ep}', made=r'苹果试剪\.json$'),
    row('剪辑', '套滤镜（cut filter）', '{py} cut filter {ep} auto {v0}', made=r'苹果试剪\.json$'),
    row('剪辑', '一键调色（cut color auto）', '{py} cut color {ep} auto {v0}', made=r'苹果试剪\.json$'),
    row('剪辑', '贴纸（cut sticker）', '{py} cut sticker {ep} mark-ring --at 1 --dur 1 --pos 右上', made=r'贴纸/[^/]+\.png$'),
    row('剪辑', '本机字体（cut fonts）', '{py} cut fonts --for 中文', want='PingFang|苹方|Hiragino|冬青|Songti|宋|黑'),
    row('剪辑', '看静帧（cut still）', '{py} cut still {ep} --at 1,5', made=DEEP),
    row('剪辑', '导出 MP4（cut export）', '{py} cut export {ep} --name 成片 --height 720', made=r'导出/成片[^/]*\.mp4$', film=(6.0, 8.5)),
    row('剪辑', '只出声音（cut export --audio）', '{py} cut export {ep} --name 只要声音 --audio wav', made=r'导出/只要声音[^/]*\.wav$'),
    row('剪辑', '查响度（cut mix）', '{py} cut mix {ep} --voice v1', codes=(0, 1), want='响度|LUFS'),
    row('剪辑', '版本记录（cut history）', '{py} cut history list {ep}', want='版'),

    row('看片', '认硬字幕（look ocr）', '{py} look ocr 导出/成片.mp4 --range 0..4 --every 0.5', want='苹果|剪掉'),
    row('看片', '时间线缩略图带（look timeline）', '{py} look timeline {ep}', made=DEEP),
    row('看片', '查字有没有出画面（look layout）', '{py} look layout {ep}', codes=(0, 1), made=DEEP),

    row('字幕', '逐字高亮（captions words）', '{py} captions words 素材/逐词时间.tsv --size 1280x720', made=r'处理过的素材/[^/]+\.mov$'),
    row('字幕', '双语字幕（captions bilingual）', '{py} captions bilingual 文稿/字幕.srt 素材/英文.srt --size 1280x720', made=r'处理过的素材/[^/]+\.mov$'),
    row('字幕', '点睛字（captions focus）', '{py} captions focus 苹果 --kind pop --size 1280x720', made=r'处理过的素材/[^/]+\.mov$'),
    row('字卡和图解', '说明卡（gfx card）', '{py} gfx card 说明 "苹果版试剪\\n第二行字" --size 1280x720 --name 字卡', made=r'处理过的素材/字卡[^/]*\.png$'),
    row('字卡和图解', '在图上找字（gfx find）', '{py} gfx find 时间线/处理过的素材/字卡.png 苹果', made=DEEP),
    row('字卡和图解', '柱状图（gfx chart）', '{py} gfx chart bars --item 甲=3 --item 乙=5 --title 两家对比 --size 1280x720', made=r'处理过的素材/[^/]+\.png$'),
    row('字卡和图解', '圈和箭头（gfx mark）', '{py} gfx mark {clip} --frame 30 --box 20,20,240,240 --text 300,60,看这里', made=r'处理过的素材/[^/]+\.png$'),
    row('字卡和图解', '逐帧演示（gfx frames）', '{py} gfx frames {clip} --from 30 --to 41 --slow 2', made=r'处理过的素材/[^/]+\.(mp4|mov)$'),
    row('字卡和图解', '左右对比（gfx pair）', '{py} gfx pair {clip} {clip} --left-from 0 --right-from 60 --frames 30', made=r'处理过的素材/[^/]+\.(mp4|mov)$'),
    row('封面', '挑底图裁横竖（cover base）', '{py} cover base 时间线/处理过的素材/字卡.png --size 1300x731,1080x1440', made=DEEP),
    row('封面', '做封面（cover make）', '{py} cover make {clip} "苹果版\\n第一次试剪" --at 5 --sizes 1300x731,1080x1440 --highlight 试剪 --style gold --out 封面/试剪.jpg', made=r'封面/[^/]+\.jpg$'),

    row('声音', '查录音（audiofix check）', '{py} audiofix check 素材/口播.wav', codes=(0, 1), want='LUFS|响度'),
    row('声音', '降噪加压限（audiofix clean）', '{py} audiofix clean 素材/口播.wav --level light --compress', made=r'录音处理/[^/]+\.wav$'),
    row('声音', '调到标准响度（audiofix loudness）', '{py} audiofix loudness 素材/口播.wav --target -16', made=r'录音处理/[^/]+\.wav$'),
    row('声音', '搜自带音效（sfx search）', '{py} sfx search 转场', want='sfx:'),
    row('声音', '取一个音效放上（sfx get）', '{py} sfx get sfx:whoosh-mid --ep {ep} --at 3.5', made=r'\.(wav|mp3|m4a|flac|ogg)$'),

    row('检查和交付', '整片检查（draftcheck --ep）', '{py} draftcheck --ep {ep}', codes=(0, 1), want='时间线|轨'),
    row('检查和交付', '交活前检查（check）', '{py} check', codes=(0, 2)),
    row('检查和交付', '导剪映草稿（draftout）', '{py} draftout {ep}', made=r'draft_content\.json$'),
    row('检查和交付', '查剪映草稿（draftcheck）', '{py} draftcheck 导出/剪映草稿/{ep}'),
    row('检查和交付', '导 FCPXML 和 OTIO（nleout）', '{py} nleout {ep}', made=r'\.(otio|fcpxml)$'),
    row('检查和交付', '导 Premiere 工程（deliver pr）', '{py} deliver pr {ep}', made=r'\.xml$'),
    row('检查和交付', '出 Word（deliver doc）', '{py} deliver doc 文稿/文稿.md', made=r'\.docx$'),
    row('检查和交付', '打 zip（deliver pack）', '{py} deliver pack 导出/成片.mp4 --out 交付/包.zip', made=r'\.zip$'),

    row('素材管理', '建索引（assets scan）', '{py} assets scan'),
    row('素材管理', '找素材（assets find）', '{py} assets find 苹果', want='试片'),
    row('素材管理', '看一份素材的来历（assets info）', '{py} assets info {clip}', want='1920'),
    row('素材管理', '改名，时间线跟着改（assets rename）', '{py} assets rename 素材/口播.wav 原声.wav', made=r'素材/原声\.wav$'),
    row('素材管理', '切一段（clips）', '{py} clips {clip} --range 2..4 --name 切一段', made=r'\.mp4$'),

    row('后期', '固定打码（post 打码）', '{py} post 打码 {clip} --box 20,20,240,240 --from 0 --to 2', made=r'\.mp4$', keep={'job': r'后期/(\d{3})'}),
    row('后期', '成片核对（post check）', '{py} post check {job}', codes=(0, 1, 2), want='时长|画面|过'),
    row('后期', '后期清单（post list）', '{py} post list'),
    row('打码盖不盖得住', '画一段有大号码的片子', 'python 素材/画号码.py', made=r'素材/号码\.mp4$'),
    row('打码盖不盖得住', '打码以前读得出来', '{py} look ocr 素材/号码.mp4 --range 0..2 --every 1', want='4567'),
    row('打码盖不盖得住', '打模糊，不写多大', '{py} post 打码 素材/号码.mp4 --box 560,900,800,100 --style 模糊 --from 0 --to 2 --name 糊号码', made=r'后期/[^/]+/成片\.mp4$', keep={'softjob': r'后期/(\d{3})_糊'}),
    row('打码盖不盖得住', '模糊以后再读', '{py} look ocr 后期/{softjob}_糊号码/成片.mp4 --range 0..2 --every 1', codes=(0, 1), never='138|4567|CALL'),
    row('打码盖不盖得住', '一大一小两个框一起打马赛克，不写多大', '{py} post 打码 素材/号码.mp4 --box 560,900,800,100 --box 60,40,60,36 --from 0 --to 2 --name 大小框', made=r'后期/[^/]+/成片\.mp4$', keep={'mixjob': r'后期/(\d{3})_大'}),
    row('打码盖不盖得住', '大框里的号码再读', '{py} look ocr 后期/{mixjob}_大小框/成片.mp4 --range 0..2 --every 1', codes=(0, 1), never='138|4567|CALL'),

    row('动画', '下渲染组件（anim prepare）', '{py} anim prepare --download', want='.', download='要先下几十兆到一百多兆的渲染组件'),
    row('动画', '等组件下好（anim prepare --wait）', '{py} anim prepare --wait', want='.', download='跟着上一条走'),
    row('动画', '做一段两秒标题（anim make）', '{py} anim make 片头 标题 --title 苹果版试剪 --dur 2 --size 1280x720', made=r'\.(mp4|mov)$', skip_if='要先下载渲染组件：[^。]*'),
    row('转写', '本机有哪些转写来源（material sources）', '{py} material sources', want='.'),
    row('转写', '本机转写（material）', '{py} material {clip}', want='试片|颜色|clip|test', download='要先下几百兆模型，自动任务里默认不下'),
    row('查电脑', '看电脑忙不忙（why state）', '{py} why state', want='.'),
    row('查电脑', '重活会不会被拦（why check）', '{py} why check --command "ffmpeg -i a.mp4 b.mp4"', codes=(0, 1, 2), want='.'),
    row('预演', '白模预演（previs，先收起了，成员叫不到，这里直接试）', '{direct} previs quick 客厅聊天 --where 客厅 --cast 小王,小李 --shots 2 --dur 1 --size 640x360', direct=True, made=r'白模/.+\.(mp4|png|jpg)$'),
    row('杂项', '数字数（wc）', '{py} wc 文稿/文稿.md', want=r'\d'),
]
