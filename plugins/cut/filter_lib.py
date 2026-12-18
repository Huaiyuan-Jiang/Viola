"""小薇自己的滤镜库：每一种是一组调色参数（和 cut set 的调色参数同一套算式，grade.py / grade.js），
少数黑白、单色的再加一步「去色后上色」。用的时候烘成项目里的一张 .cube（调色/滤镜/名字.cube），写进片段的 lut，强度是 lut_mix。
全部是这里的配方算出来的，不带任何别家软件的滤镜文件。这里只有数据和纯计算，命令在 filters.py。"""
import hashlib

from . import grade

CUBE_SIZE = 33
VERSION = 1   # 配方改了就加一，文件头里记着，换配方不会悄悄用旧表

CATS = ('人像', '风景', '美食', '复古', '胶片', '黑白', '电影', '日系', '夜景')
CAT_HOW = {
    '人像': '有人脸、人物为主的镜头：提亮肤色、去黄、柔一点，不会把脸调花',
    '风景': '天空、草木、山水、街景：天更蓝、草木更有层次、压住高光',
    '美食': '吃的喝的、暖色东西多的近景：更暖、更鲜、更有食欲',
    '复古': '老照片、怀旧、年代感：褪色、偏暖或偏青、颜色收一点',
    '胶片': '像胶片相机拍的：暗部微微抬起、颜色柔、带一点青或暖',
    '黑白': '去掉颜色：经典、高反差、柔灰、冷调、暖调',
    '电影': '电影感：青橙、低饱和高反差、冷峻、暖金',
    '日系': '清新、通透、空气感：偏亮、偏青、对比低',
    '夜景': '夜里、灯光、霓虹：压暗部噪点感、灯光更有颜色',
}

# 每一种：name 显示名，cat 分类，tags 机器挑的时候看（face 有人脸 bright 亮 dark 暗 warm 暖色多 green 绿多 blue 蓝多 dull 颜色淡 vivid 颜色浓 any 都行），
# desc 写给 AI 看的一句适用说明，p 调色参数（写法同 cut set），mono 去色后上色（weights 去色时三个通道的分量，tone 中间调往哪个颜色带，0.0 到 0.2）
F = {}


def _add(fid, name, cat, tags, desc, p=None, mono=None):
    F[fid] = dict(id=fid, name=name, cat=cat, tags=tuple(tags.split()), desc=desc, p=p or {}, mono=mono)


# ---- 人像 ----
_add('p_clear', '清透', '人像', 'face any', '肤色提亮去黄、暗部抬一点，日常人像最稳，不改变整体色调',
     dict(light=0.1, highlights=-0.15, shadows=0.12, temperature=0.03, hsl='orange:s-0.06,l0.18;yellow:s-0.1'))
_add('p_rosy', '元气', '人像', 'face bright', '脸色红润有气色，适合笑脸、vlog、活泼的人像',
     dict(light=0.12, tint=0.05, saturation=0.06, hsl='red:s0.12,l0.08;orange:l0.18'))
_add('p_soft', '柔肤', '人像', 'face warm', '对比降低、偏暖、轻微褪色，皮肤显得细，适合特写和情绪片',
     dict(contrast=-0.12, fade=0.12, temperature=0.1, highlights=-0.12, hsl='orange:l0.15,s-0.05'))
_add('p_coolwhite', '冷白皮', '人像', 'face bright', '肤色往白、往冷走，背景也偏冷干净，适合白天室内',
     dict(temperature=-0.15, light=0.1, saturation=-0.08, hsl='orange:s-0.22,l0.2;yellow:s-0.2'))
_add('p_sunlit', '暖阳', '人像', 'face warm bright', '像傍晚阳光打在脸上，亮部偏金、暗部抬起，户外人像',
     dict(temperature=0.22, shadows=0.1, wheels='highlights:hue=38,amount=0.25'))
_add('p_moody', '质感人像', '人像', 'face dark dull', '颜色收、暗部带一点青、对比稍高，适合男生、黑白灰衣服、情绪重的镜头',
     dict(contrast=0.15, saturation=-0.25, highlights=-0.2, hsl='orange:s0.08', wheels='shadows:hue=200,amount=0.2'))

# ---- 风景 ----
_add('l_vivid', '鲜明', '风景', 'green blue dull', '颜色和反差都提一档、压住高光，阴天或灰蒙蒙的风景最有用',
     dict(saturation=0.22, contrast=0.12, highlights=-0.2, hsl='green:s0.18;blue:s0.22'))
_add('l_sky', '晴空', '风景', 'blue bright', '天更蓝、云更白、亮部压住不过曝，大片天空的镜头',
     dict(temperature=-0.05, highlights=-0.25, hsl='blue:s0.35,l-0.12;cyan:s0.25'))
_add('l_forest', '森林', '风景', 'green', '绿色压暗偏青、整体低饱和带一点褪色，安静的树林草地',
     dict(saturation=-0.08, fade=0.1, temperature=0.04, hsl='green:h0.2,s-0.15,l-0.1;yellow:h-0.2,s-0.1'))
_add('l_golden', '日落暖金', '风景', 'warm bright', '整体暖金、暗部微微偏蓝，日出日落、逆光',
     dict(temperature=0.35, tint=0.04, wheels='highlights:hue=35,amount=0.35;shadows:hue=220,amount=0.15'))
_add('l_autumn', '秋色', '风景', 'green warm', '绿叶往黄橙走，像秋天，适合树叶、田野',
     dict(temperature=0.12, hsl='green:h-0.7,s-0.1;yellow:h-0.3,s0.2;orange:s0.2'))
_add('l_mist', '晨雾', '风景', 'bright dull', '对比和颜色降低、带一点冷和褪色，雾、雨、清晨',
     dict(fade=0.28, contrast=-0.2, saturation=-0.2, temperature=-0.1))
_add('l_sea', '海岛', '风景', 'blue bright', '海水更青更透、亮一点，海边、泳池、蓝绿色多的镜头',
     dict(light=0.1, temperature=-0.08, hsl='cyan:s0.3,l0.05;blue:h-0.2,s0.2'))

# ---- 美食 ----
_add('f_fresh', '鲜美', '美食', 'warm vivid any', '红橙黄更鲜、微暖、稍亮，大部分吃的都合适',
     dict(saturation=0.15, temperature=0.12, light=0.06, contrast=0.08, hsl='red:s0.15;orange:s0.18;yellow:s0.12'))
_add('f_warm', '暖胃热食', '美食', 'warm', '偏暖偏金，汤、面、烘焙、火锅这类热乎的',
     dict(temperature=0.28, contrast=0.08, wheels='highlights:hue=40,amount=0.2'))
_add('f_sweet', '甜品', '美食', 'bright', '明亮、粉嫩、轻微褪色，蛋糕甜点和下午茶',
     dict(light=0.18, highlights=-0.1, fade=0.06, tint=0.04, hsl='magenta:l0.1;red:l0.06'))
_add('f_grill', '炭烤', '美食', 'warm dark', '反差高、橙红浓、暗部压一点，烧烤、牛排、炸物',
     dict(contrast=0.22, saturation=0.1, shadows=-0.08, temperature=0.16, hsl='orange:s0.25,l-0.05;red:s0.18'))
_add('f_cafe', '咖啡馆', '美食', 'warm dull', '暖棕、低饱和、轻褪色，咖啡、饮品、木头桌面',
     dict(temperature=0.15, fade=0.12, saturation=-0.15, curves='all:0,0.03/0.5,0.5/1,0.96'))
_add('f_greens', '蔬果', '美食', 'green bright', '绿色和黄色更鲜更亮，沙拉、蔬菜、水果',
     dict(light=0.06, hsl='green:s0.28,l0.05;yellow:s0.2'))

# ---- 复古 ----
_add('r_70s', '七十年代', '复古', 'warm any', '暖黄、褪色、绿色偏黄、暗部发蓝灰，老电视那种年代感',
     dict(temperature=0.28, fade=0.2, saturation=-0.1, hsl='green:h-0.3', curves='b:0,0.08/1,0.9'))
_add('r_hk', '港风', '复古', 'any dark', '红更浓、绿偏青、暗部带青亮部带暖、反差稍高，九十年代港片味道',
     dict(contrast=0.15, hsl='red:h0.1,s0.2;green:h0.3,s-0.1', wheels='shadows:hue=180,amount=0.25;highlights:hue=30,amount=0.2'))
_add('r_instant', '即时相纸', '复古', 'bright', '暗部抬起偏青、亮部偏暖、整体褪色，像即时成像相纸',
     dict(fade=0.22, temperature=0.08, saturation=-0.08, wheels='shadows:hue=190,amount=0.2', curves='all:0,0.06/0.5,0.52/1,0.95'))
_add('r_faded', '旧照片', '复古', 'any', '颜色大幅褪掉、发黄，像放了很多年的照片',
     dict(fade=0.38, saturation=-0.35, temperature=0.15))
_add('r_sepia', '怀旧棕', '复古', 'any', '去色后整体染成棕色，回忆、旧时光、历史讲解',
     dict(contrast=0.05), mono=dict(weights=(0.3, 0.59, 0.11), tone=(0.16, 0.06, -0.1)))
_add('r_dream', '梦境', '复古', 'bright', '高光发柔、偏粉紫、对比低，回忆和梦的段落',
     dict(fade=0.15, contrast=-0.15, tint=0.12, highlights=0.1, wheels='highlights:hue=300,amount=0.15'))

# ---- 胶片 ----
_add('m_warm', '暖调胶片', '胶片', 'any warm', '暖黄、暗部微微发青、颜色柔，最通用的胶片味',
     dict(temperature=0.22, curves='all:0,0.04/0.25,0.24/0.75,0.78/1,0.97', hsl='yellow:s0.1;green:h-0.15,s-0.1', wheels='shadows:hue=190,amount=0.08'))
_add('m_green', '青绿胶片', '胶片', 'green any', '整体偏青绿、亮部微暖，街拍和自然光',
     dict(tint=-0.08, hsl='green:h0.15,s-0.05', wheels='shadows:hue=170,amount=0.2;highlights:hue=50,amount=0.1',
          curves='all:0,0.03/0.5,0.5/1,0.97'))
_add('m_portrait', '人像胶片', '胶片', 'face', '肤色柔和偏暖、颜色不跳、轻褪色，胶片感的人像',
     dict(temperature=0.1, fade=0.1, contrast=-0.05, hsl='orange:l0.1,s-0.05'))
_add('m_expired', '过期胶片', '胶片', 'any bright', '偏洋红、褪色、蓝通道压低，偶然感强的胶片色',
     dict(tint=0.14, fade=0.22, saturation=-0.1, curves='b:0,0.02/1,0.85'))
_add('m_cross', '撞色胶片', '胶片', 'vivid bright', '红黄更跳、暗部偏蓝、对比高，夏天、街头、潮流',
     dict(saturation=0.2, curves='r:0,0/0.25,0.2/0.75,0.85/1,1;b:0,0.12/1,0.85', contrast=0.1))
_add('m_lofi', '淡彩随拍', '胶片', 'any', '颜色淡、对比低、偏一点洋红，手机拍的随手感',
     dict(fade=0.2, contrast=-0.1, saturation=-0.2, tint=0.05))
_add('m_cool', '冷调胶片', '胶片', 'blue any', '整体偏冷偏青、高光干净，城市、建筑、雨天',
     dict(temperature=-0.15, fade=0.08, wheels='shadows:hue=200,amount=0.2', hsl='blue:s-0.1'))

# ---- 黑白 ----
_add('b_classic', '经典黑白', '黑白', 'any', '标准去色、反差略提，什么画面都能用',
     dict(contrast=0.08), mono=dict(weights=(0.2126, 0.7152, 0.0722)))
_add('b_hard', '高反差黑白', '黑白', 'any bright', '黑更黑白更白，硬朗、街拍、建筑',
     dict(curves='all:0,0/0.25,0.15/0.75,0.88/1,1'), mono=dict(weights=(0.2126, 0.7152, 0.0722)))
_add('b_soft', '柔灰', '黑白', 'any face', '低反差、暗部发灰，安静、温柔的黑白',
     dict(fade=0.18, contrast=-0.1), mono=dict(weights=(0.2126, 0.7152, 0.0722)))
_add('b_red', '层次黑白', '黑白', 'blue face', '像加了红色滤镜拍黑白：天空压暗、皮肤变白，风景和人像都更有层次',
     dict(contrast=0.08), mono=dict(weights=(0.6, 0.32, 0.08)))
_add('b_cold', '冷调黑白', '黑白', 'any', '去色后中间调带一点蓝，冷静、科技、雨夜',
     dict(contrast=0.08), mono=dict(weights=(0.2126, 0.7152, 0.0722), tone=(-0.05, 0.0, 0.08)))

# ---- 电影 ----
_add('c_tealorange', '青橙色调', '电影', 'face any', '暗部偏青、亮部和肤色偏橙，最常见的电影调，人物镜头尤其合适',
     dict(contrast=0.1, hsl='orange:s0.1', wheels='shadows:hue=190,amount=0.35;highlights:hue=30,amount=0.3'))
_add('c_bleach', '硬派纪实', '电影', 'any dark', '颜色大幅降、反差高，战争片、纪录片那种粗粝',
     dict(saturation=-0.45, contrast=0.3, curves='all:0,0/0.3,0.25/0.7,0.78/1,1'))
_add('c_noir', '冷峻', '电影', 'dark any', '偏冷、低饱和、暗部压下去，悬疑、犯罪、夜里',
     dict(temperature=-0.25, saturation=-0.3, contrast=0.18, shadows=-0.1))
_add('c_digital', '科幻冷绿', '电影', 'dark', '整体偏绿、低饱和、高反差，科幻和赛博感的冷绿色',
     dict(tint=-0.25, saturation=-0.2, contrast=0.18, wheels='midtones:hue=120,amount=0.2'))
_add('c_desert', '沙漠', '电影', 'warm bright', '暖金、蓝色压淡，大漠、荒野、热浪',
     dict(temperature=0.32, saturation=-0.08, contrast=0.1, hsl='orange:s0.2;blue:s-0.4'))
_add('c_epic', '大片', '电影', 'any', '高反差、亮部压住、颜色略提，预告片和高燃段落',
     dict(contrast=0.25, saturation=0.08, highlights=-0.2, shadows=-0.05, wheels='shadows:hue=210,amount=0.15'))

# ---- 日系 ----
_add('j_airy', '空气感', '日系', 'bright any', '偏亮、低对比、轻微偏青、颜色淡，通透干净',
     dict(light=0.22, contrast=-0.18, fade=0.1, saturation=-0.15, temperature=-0.08, hsl='green:h0.2,l0.1'))
_add('j_summer', '夏日', '日系', 'blue green bright', '青蓝色更透、绿色偏青、亮部压住，夏天、海边、校园',
     dict(light=0.12, temperature=-0.06, highlights=-0.1, hsl='cyan:s0.2;blue:s0.1;green:h0.2,s-0.1'))
_add('j_cream', '奶油', '日系', 'bright face', '奶白、低饱和、微暖，室内、咖啡、居家',
     dict(light=0.18, fade=0.18, saturation=-0.2, temperature=0.05, tint=0.03))
_add('j_film', '日系胶片', '日系', 'green any', '绿色偏青、轻褪色、偏一点青，生活记录',
     dict(light=0.12, contrast=-0.12, tint=-0.05, fade=0.14, hsl='green:h0.25,s-0.1', wheels='shadows:hue=180,amount=0.15'))

# ---- 夜景 ----
_add('n_neon', '霓虹', '夜景', 'dark vivid', '蓝紫和洋红更浓、反差稍高，城市夜景、霓虹灯',
     dict(tint=0.08, contrast=0.12, shadows=-0.05, hsl='blue:s0.3;magenta:s0.3;purple:s0.2'))
_add('n_cyber', '赛博', '夜景', 'dark', '暗部推紫、亮部推粉，强烈的赛博朋克色',
     dict(tint=0.18, saturation=0.12, wheels='shadows:hue=260,amount=0.35;highlights:hue=320,amount=0.25'))
_add('n_lamp', '暖灯', '夜景', 'dark warm', '灯光更暖、暗部稍微抬起、高光压住，夜市、室内暖光',
     dict(temperature=0.22, shadows=0.12, highlights=-0.2))

NAME = {f['name']: fid for fid, f in F.items()}
# 用户看得到的名字改过的，旧叫法照样认
OLD_NAMES = {'金色时刻': 'l_golden', '雾感': 'l_mist', '暖食': 'f_warm', '拍立得': 'r_instant', '负冲': 'm_cross', '低保真': 'm_lofi',
             '红滤黑白': 'b_red', '青橙': 'c_tealorange', '漂白': 'c_bleach', '数码绿': 'c_digital'}


def find(word):
    """滤镜编号或显示名（也认去掉空格、大小写不同）。找不到回 None。"""
    w = str(word).strip()
    if w in F:
        return w
    if w in NAME:
        return NAME[w]
    if w in OLD_NAMES:
        return OLD_NAMES[w]
    low = w.lower().replace(' ', '')
    return next((fid for fid, f in F.items() if low in (fid.lower(), f['name'].lower().replace(' ', ''))), None)


_PARSED = {}


def params(fid):
    """配方换成 grade.apply 要的完整参数表（结构化的写法照 cut set 检查一遍）。"""
    if fid in _PARSED:
        return _PARSED[fid]
    raw = F[fid]['p']
    p = {k: 0.0 for k in grade.KEYS}
    p['lut_mix'] = 1.0
    for k, v in raw.items():
        if k in ('hsl', 'curves', 'wheels'):
            p[k] = grade.check(k, v)
        else:
            lo, hi = grade.KEYRANGE.get(k, (-1, 1))
            if not lo <= v <= hi:
                raise ValueError(f'{fid}.{k}={v} 超出 {lo} 到 {hi}')
            p[k] = float(v)
    for k in ('hsl', 'curves', 'wheels', 'lut', 'sharpen', 'vignette', 'grain'):
        p.setdefault(k, None)
    _PARSED[fid] = p
    return p


def look(fid, rgb):
    """N×3（0 到 1）过这个滤镜（满强度）。"""
    np = grade.np
    out = grade.apply(params(fid), rgb)
    m = F[fid]['mono']
    if m:
        w = np.asarray(m['weights'], float)
        L = np.clip(out @ (w / w.sum()), 0, 1)
        tone = np.asarray(m.get('tone') or (0, 0, 0), float)
        out = np.clip(L[:, None] + tone[None, :] * (4 * L * (1 - L))[:, None], 0, 1)
    return out


def blend(fid, rgb, mix):
    """和 lut_mix 一样：原图和满强度结果按 mix 混。"""
    return rgb + (look(fid, rgb) - rgb) * mix


def cube_text(fid):
    np = grade.np
    n = CUBE_SIZE
    axis = np.linspace(0, 1, n)
    b, g, r = np.meshgrid(axis, axis, axis, indexing='ij')   # .cube 里 r 变得最快
    grid = np.stack([r.ravel(), g.ravel(), b.ravel()], 1)
    out = look(fid, grid)
    f = F[fid]
    head = [f'# 小薇滤镜：{f["cat"]} / {f["name"]}（{fid}，配方第 {VERSION} 版）', f'TITLE "{fid}"', f'LUT_3D_SIZE {n}', 'DOMAIN_MIN 0 0 0', 'DOMAIN_MAX 1 1 1']
    return '\n'.join(head + ['%.6f %.6f %.6f' % tuple(v) for v in out]) + '\n'


def digest(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]
