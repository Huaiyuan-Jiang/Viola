# sfx：自带音效，加上 Freesound

先给自带的合成音效，不联网、不要密钥。用户配了 Freesound 密钥，再多搜一份实录音效，只收 CC0 和 CC-BY（署名），按下载量从多到少排。取到的都放进工作目录的 `素材/音效/`。

    python {kit}/tool.py sfx search 转场
    python {kit}/tool.py sfx search whoosh --license cc0 -n 12
    python {kit}/tool.py sfx list 撞击
    python {kit}/tool.py sfx get sfx:whoosh-mid --ep 精华30秒 --at 12.5
    python {kit}/tool.py sfx get fs:123 fs:456

## 为什么有它

只靠 Freesound 的话，用户得自己申请密钥；没配密钥时这个插件给不出任何音效。漫画解说这类片子通常每条都要音效（翻页、撞击、转场），所以插件先带一包自带的，没密钥也能用。

另一面的老规矩没变：客户片的音效要用实录，不用程序合成的噪声顶替。所以自带的这包每次取的时候都会写明「是合成的，不是实录」，交付说明里照实写；客户要实录时，配好密钥搜 Freesound。

## 自带的音效

31 个，每个有编号、中文名、关键词、时长。`sfx list` 看全部，`sfx list 类别` 只看一类。

- 转场：`whoosh-short` `whoosh-mid` `whoosh-long`（呼啸短中长），`whoosh-up` `whoosh-down`（上扫、下扫）。
- 撞击：`hit-boom`（重击低沉）、`hit-punch`（短促撞击）、`hit-metal`（金属）、`hit-wood`（木头）、`impact-cinematic`（电影重击）。
- 弹出点击：`pop` `click` `tap-soft` `ui-switch`。
- 翻页：`page-flip` `page-flip-fast`。
- 提示音：`ding` `notify-two-tone` `success-chime` `error-buzz`。
- 打字：`typing`（连续）、`key-single`（单键）。
- 上升下坠：`riser`（上升铺垫）、`fall-drop`（下坠）。
- 铺底：`drone-low`（低沉）、`tension-pad`（紧张）。
- 心跳时钟：`heartbeat`、`clock-tick`。
- 恐怖：`stinger`（惊吓刺音，几根挨得很近的高音一下子拉响，跳脸用）、`screech`（刺耳尖啸）、`creak`（门轴吱呀）。低沉铺底、紧张铺底、心跳、电影重击、上升铺垫的关键词里也有「恐怖」，搜「恐怖」时恐怖这一类排在前面。起因是原来「恐怖」「跳脸」「惊吓」「刺耳」一个都搜不到。

## 来历和版权

全部由 `synth.py` 用 numpy 现场合成，不从任何地方下载现成音效，也不带任何音频文件：噪声加扫动的滤波和包络（呼啸、翻页）、正弦扫频（弹出、下坠、上升）、敲击的衰减谐波（金属、木头、铃、重击）、随机间隔的短敲击（打字）。随机数用编号做种子，同一个编号每次生成逐样本相同。这些声音归这个软件自己，没有第三方版权。

选择现场合成而不是随插件带小文件：二十八个文件加起来约 4 MB，放进发布包没有必要，而且每个文件都要有人审版权；用到才生成，生成一遍不到一秒，放进项目素材里的 wav 就是成片要用的那份。

输出是 48 kHz、16 位、单声道的 wav。每个音效按目录里写的峰值对齐（最响的也不过 -2 dBFS，要求不过 -1 dB），头尾有短的渐入渐出，没有咔哒。

## 怎么用

- `search 关键词`：先搜自带的（中文或英文都行，也认「转场呼啸」这样一整句），再搜 Freesound。没配密钥时只回自带的，并明说「没配密钥，只有自带的这些，不用再去别处找」。`--license cc0` 只要 CC0；默认 CC0 和 CC-BY 都要。Freesound 的关键词要写英文，写中文时只搜自带的。搜过的 Freesound 结果记在 `素材/音效/.freesound.json`，`get` 凭编号找下载地址。
- `get sfx:编号`：现场合成，放进 `素材/音效/sfx_编号.wav`，回一条能照抄的 `cut add` 命令。回话里写这个音效的响度（照 BS.1770 量的 LUFS，和 `look listen` 量的一致），以及垫在口播（约 -15 LUFS）下面先用多大音量：铺底和心跳时钟压到约 -33 LUFS，撞击、刺音这类点缀到约 -21 LUFS，算好的 `volume=` 直接写进那条 `cut add`。起因是模型原来取了十几个音效以后逐个 `look listen` 量响度定音量，花了好几分钟。`--dur 秒` 只给铺底（`drone-low`、`tension-pad`）、心跳、时钟：照要的长度现做一条（1 到 600 秒，文件名带秒数，铺底头尾各两秒起落、中间一直是满的，心跳和时钟一直敲到结尾），一条铺满整片，不用把 6 秒的一段段接起来。取的时候写了 `--ep 集名` 和 `--at 秒`，会读这一集的时间线，给每个音效挑那段时间空着的音效轨（口播、音乐那几条不算）写进 `cut add` 命令里；都占着就先给一条加轨的命令。起因是原来跳脸时叠着响的几个音效都往同一条轨放、重叠被拒，模型一段段加轨挪轨。`--ep 集名` 把集名填进命令，`--at 秒` 写放在时间线第几秒，不写就接在那条轨最后。同一个编号再取一次，文件不变。
- `get fs:编号`：下 Freesound 公开的高质量 MP3 试听版（不要登录），文件名 `fs_编号_标题.mp3`，CC-BY 的署名追加进 `素材/音效/署名.txt`。一次调用最多下 100 秒，没下完的会回一句 `later @sfx get 编号…`，用小工具的 `later` 命令在后台接着下（`plugin.json` 的 `later` 指向 `later.py`，不设期限）。
- 两种编号可以写在同一条 `get` 里。
- 没装 numpy 的电脑上，`search` 和 `list` 照常，`get sfx:…` 会说明缺 numpy。
- 下载量只说明很多人用过，不说明合适：先看时长和描述，必要时用 `look listen` 量一下能量在哪、起音陡不陡。

## 读工作目录以外的位置

- `用户文件夹/插件密钥/freesound.txt`：读用户自己申请的 Freesound API 密钥（一行），搜 Freesound 要带它；用户文件夹由软件写在 `CREATOR_USER_DIR` 里。只读，不改、不续任何登录。没有这个文件就只搜自带的。
- `https://freesound.org/apiv2/search/text/` 和 Freesound 的试听文件地址：搜索和下载；搜索带上面的密钥，下载不带。自带音效的部分一个网络请求也不发。

密钥由用户自己在 freesound.org 免费申请，写进上面的文件。密钥不会出现在给模型的文字里。软件的假底座（测试）模式下，无头模式不跑这个插件。

## 大小

`synth.py` 约 600 行（31 个音效、量数和类型检查），`freesound.py` 约 200 行，`main.py` 约 170 行，`later.py` 20 行，`test_main.py` 约 300 行。numpy 以外只用标准库；测试把网络换成假的，不联网、不要真密钥。
