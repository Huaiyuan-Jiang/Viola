# voice：照文稿逐句配音

给一份文稿，逐句出 48 kHz 的 wav，每句都出好时再接成一份整段的 `<文稿名>_整段.wav`（句间留 0.35 秒；同名的已经有了、内容不一样，就在文件名末尾加序号如 `_2`，不盖、不删原来的），另写一份清单（每句的文字、文件、时长）。现在有三家：本机（不写 --provider 时用它）、ElevenLabs 和 MiniMax。

    python {kit}/tool.py voice 合成 稿.txt --voice 女声
    python {kit}/tool.py voice 合成 稿.txt --provider elevenlabs --voice 音色编号 --max-chars 3000
    python {kit}/tool.py voice 音色 --provider minimax
    python {kit}/tool.py voice 额度 --provider elevenlabs

## 为什么有它

漫画解说、有声书、补录个别句子，都要用克隆的声音照文稿出人声。过去出过的事：同一个账号同时发好几条请求把登录弄丢；一集文稿超过了字符额度；别人的专属音色被串用；生僻人名读错。下面每条规矩对着其中一件。

## 命令

- `合成 文稿`：文稿是一行一句的文本文件，或者 `.json` 的字符串列表（也认带 `text` 的对象）。必须带 `--provider`、`--voice`、`--max-chars`。可选 `--model`、`--project`（音色表按它判断，默认用项目文件夹名）、`--out`（项目里的输出文件夹，默认 `配音/文稿名/`）、`--lexicon`（读法表路径）。出的声音在输出文件夹的 `声音/`，清单是 `清单.json`。
- `音色 --provider 服务商`：列出账号里能用的音色。
- `额度 --provider 服务商`：查剩余字符额度。MiniMax 没有公开的额度接口，会明说，请用户去控制台看。

## 规矩

- 缓存：每句按服务商、模型、音色、实际读出的文字算一个指纹，指纹相同的不再请求。改了一句只重出那一句，换音色或模型会全部重出。
- 字符上限：开跑前先算这次要新出多少字符（已缓存的不算），超过 `--max-chars` 就一句都不出，回话里写要多少、上限多少。出完后回话写实际用了多少。ElevenLabs 按字数算；MiniMax 开跑前估算时汉字按 2 个字符算（计费口径拿不准，宁可估多），实际用量取服务商回的数。
- 排队：同一个账号一次只发一条请求，用文件锁挡，多个成员或多个进程同时调也会排队。账号按密钥的指纹区分，不同账号互不等待。失败（限流、5xx、断网）按 3 秒、6 秒的间隔最多试 3 次，超过就停下并照实说。密钥不对、参数不对这类重试没用的错误立即停。已出的句子不会丢，修好后重跑同一条命令即可。
- 文稿、读法表、输出位置都必须在项目文件夹里面（拒绝项目外路径和 `.creator` 内部文件夹）。音色表也可以放在用户文件夹的 `配音/音色表.json`，有它就只认它，成员改不到。
- 音色表：项目里放 `配音/音色表.json`，写成列表，每项 `{"provider": "elevenlabs", "voice_id": "…", "owner": "谁的音色", "projects": ["允许的项目名"]}`，`projects` 里写 `"*"` 表示所有项目。有这份表时，不在表里或不许这个项目用的音色一律不合成，回话里说清。没有这份表就不检查，但回话会提醒没做归属检查。
- 读法表：项目里放 `配音/读法.json`，写成 `{"单于": "禅于"}`，合成前把词替换掉（同一位置取较长的词），清单里 `text` 是原文，`spoken` 是实际读出的。
- 声音统一用 ffmpeg 转成 48 kHz 的 wav，清单里的时长用 ffprobe 量。要求这台电脑的 PATH 里有 ffmpeg 和 ffprobe。

## 云端配音要用户准许

ElevenLabs、MiniMax 花用户账号里的额度。成员来用时，稿子送出去以前软件核对用户的准许，项目开着 voice、成员自己填 `--max-chars` 都不算。两样都行：

- 用户在这件活里答应软件给的那句问话（写明哪家、哪份稿子、字符上限，带一个核对码），问话和按钮要一字不差。一次答应只管那份稿子当时的内容和那么多字符，断了再运行同一条命令接着用；用完了、稿子或声音改了再问。
- 用户预先在偏好文件夹的 `不用问.md` 里写一行，比如 `- 用 ElevenLabs 配音不用问，每次最多 3000 字符`。没写每次多少的、这一行或同一节里带了别的话的、别处又收回的，都还要问。

用户这次点过「先不配」，或者说过「只用本机」「别配了」「不要扣费」，在他又明确答应以前，两样都不算。全部句子都有缓存时不花额度，也不用问。

## 本机配音

在这台电脑上念：sherpa-onnx 的运行库加 Kokoro v1.1-zh 模型（中文女声 55 种、男声 45 种、英文女声 3 种），不联网、不花钱、不要 Key，项目里没开 voice 也能用（plugin.json 写了 on_call）。程序和模型不随安装包带（约 150 MB），第一次用时回话叫成员运行 `get 本机配音`，软件从官方地址（运行库从 PyPI 上 sherpa-onnx 的发布下；模型先下小薇自己 GitHub 发布页的那份，下不到或对不上改下 sherpa-onnx 的模型发布页，再不行改下同一作者在 HuggingFace 上钉死那一版的逐个文件）下好、核对 SHA256，装在代装程序文件夹的 `voice-local/` 里，登记在 `shell/installables.json`。

- 音色写 `女声`（zf_001）、`男声`（zm_009），或者 `zf_001`、`zm_009` 这类名字，或者 0 到 102 的编号；`voice 音色` 列出全部。
- 不用 `--max-chars`，也不查音色表（本机的音色是模型自带的，不是谁的克隆声音）。缓存规矩和别家一样。
- 念的是 `tts_local.py`，在子进程里跑，一批句子只载入一次模型。一条命令最多念 100 秒，没念完的回话会说，再运行同一条命令接着念，念好的不重念。这件活被停下时它也停。
- 许可：sherpa-onnx Apache-2.0，ONNX Runtime MIT，Kokoro-82M-v1.1-zh Apache-2.0（模型卡写明中文数据由 LongMaoData 授权给模型作者）。

## 克隆声音要用户自己做

这个插件不克隆声音，用别人的声音要先得到本人同意。要用克隆的声音，请先在 ElevenLabs、MiniMax 做好。这两家克隆可能要花钱，动手前先看清，费用以网站当时显示的为准。MiniMax 做的时候不扣费，第一次用这个音色配音时才扣克隆费，容易让人意外。做好后，用 `音色` 命令确认账号里有了，再登记进音色表。

不想用这两家，可以用两个允许商用的开源工具。VoxCPM2 不用安装，在魔搭试用页就能做：https://modelscope.cn/studios/OpenBMB/VoxCPM2-Demo 。要登录魔搭账号，录音会传到魔搭。不想上传录音，就在电脑上装 GPT-SoVITS：https://github.com/bilibili/GPT-SoVITS 。它有 Windows 整合包，约 10 GB，下载方法见教程 https://www.yuque.com/baicaigongchang1145haoyuangong/ib3g1e/dkxgpiy9zb96hob4 。

用这两个工具做好旁白后，下载成音频放进项目就行。这两个工具做的声音不能登记进音色表。

## 两家各需要什么

- ElevenLabs：一个 API Key，写进用户文件夹的 `插件密钥/elevenlabs.txt`（只写一行）。账号要有文字转语音权限，`音色` 和 `额度` 用的接口也要放行读取音色和订阅信息。接口是官方 `https://api.elevenlabs.io`（`/v1/text-to-speech/{voice_id}`、`/v2/voices`、`/v1/user/subscription`），默认模型 `eleven_multilingual_v2`。
- MiniMax：一个 API Key，写进 `插件密钥/minimax.txt`（只写一行）。接口是官方 `https://api.minimax.io/v1/t2a_v2` 和 `/v1/get_voice`，默认模型 `speech-2.8-hd`。国内站的地址不同，换区域时用环境变量 `CREATOR_VOICE_MINIMAX_BASE` 指过去（必须是 https）。MiniMax 的克隆音色要至少合成用过一次才会出现在 `音色` 里。

## 加一家服务商

在本文件夹新建 `p_名字.py`，写 `NAME`、`KEY_FILE`、`DEFAULT_MODEL`、`MAX_TEXT`、`estimate`、`voices`、`quota`、`synth`，写法照 `p_elevenlabs.py`。不用改别的文件，它会被自动认出来。

## 读工作目录以外的位置

- `用户文件夹/插件密钥/elevenlabs.txt` 和 `minimax.txt`：读用户自己的服务商 API Key（一行）。用户文件夹由软件写在 `CREATOR_USER_DIR` 里。只读，密钥不会出现在回话、清单和任何文件里。
- `用户文件夹/答复/` 和偏好文件夹里的 `不用问.md`：读用户准许过没有，只读；答复要带着软件的签名才算，没有签名的「好」当它没有。`用户文件夹/配音_用掉的字数.json`：记每次准许用掉了多少字符。
- `https://api.elevenlabs.io` 和 `https://api.minimax.io`：合成、列音色、查额度；密钥只放在请求头里。
- 代装程序文件夹（核心放在 `CREATOR_PROGRAMS_DIR`）下的 `voice-local/`：本机配音的运行库和模型，只读。可用 `CREATOR_LOCAL_TTS_DIR` 改位置。
- 系统临时文件夹下的 `creator-voice-locks/`：存放排队用的锁文件（只有一个字节，不含密钥，文件名里只有密钥的哈希前缀）。可用 `CREATOR_VOICE_LOCK_DIR` 改位置。

两家的接口写法都是照官方文档写的，还没对真接口调过，第一次真用时请先用一句短文稿和很小的 `--max-chars` 试。

## 大小

只用标准库。测试在本机起假的 HTTP 服务当两家服务商，不联网、不花钱。
