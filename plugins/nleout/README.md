# nleout：时间线出成别的剪辑软件能导入的交换文件

把项目里的 `时间线/集名.json` 出成两份交换文件，默认放 `导出/剪辑软件工程/集名/`：

    python {kit}/tool.py nleout 第1集
    python {kit}/tool.py nleout 第1集 --to 交付/给剪辑师 --only fcpxml

| 文件 | 格式 | 谁能导入 |
| --- | --- | --- |
| `集名.otio` | OpenTimelineIO（Timeline.1） | Premiere Pro（支持 OTIO 的版本，文件，导入）、达芬奇 18.5 起（文件，导入，时间线），以及 Kdenlive、Blender 这类认 OTIO 的软件 |
| `集名.fcpxml` | FCPXML 1.10 | Final Cut Pro（文件，导入，XML）、达芬奇（文件，导入，时间线） |

另出 `怎么打开.txt`，每条文字轨一份 srt。Premiere 老版本要的 FCP7 XML、连素材一起打包，用 `deliver pr`，这里不重复做。

## 怎么摆

- 时间按帧算。帧率是整数时直接用；23.976、29.97、47.952、59.94 这类按 1001 分母的分数帧写（FCPXML 的 `frameDuration` 是 `1001/24000s` 这样的分数）。别的小数帧率表示不了，直接说清。
- 每段片段的起点、长度、素材入点都四舍五入到整帧，前后两段之间不会多出或少掉一帧。
- 同一条轨上叠着的片段挪到紧跟着的新轨上（和剪映草稿那边一样）。
- OTIO：一条轨一个 Track，空处补 Gap；画面轨在前，声音轨在后；标记放在 Stack 上。音量、来源素材的相对路径记在片段的 metadata 里（`creator_interface`）。
- FCPXML：第一条画面轨放进主故事情节，空处补 gap；其余画面轨是接在上面的片段（lane 1、2…），声音轨是 lane -1、-2…；视频文件放在声音轨上的只用它的声音（`srcEnable="audio"`）。音量写成 `adjust-volume`（分贝）。静帧图片的素材格式不带帧率，片段沿用序列的格式，这是 Final Cut Pro 自己的写法。
- 素材写成这台电脑上的完整路径（`file:///…`），不复制。换电脑打开会显示离线，在剪辑软件里重新链接。

## 变速和关键帧

- 变速：OTIO 里片段带一个 `LinearTimeWarp.1` 特效，`time_scalar` 是倍数；片段在轨上的长度（`source_range` 的 duration）仍是时间线上的长度，轨上的位置不会错，素材用掉多少 = 长度 × 倍数，也写在 metadata 的 `source_frames_used`。FCPXML 里是 `timeMap`，两个点：`time=0s value=0s`、`time=片段长度 value=片段长度×倍数`，`start` 管素材从哪里起。倍数按千分之一取分数，所有时间仍是整帧的整数倍。
- 关键帧：FCPXML 写音量（`adjust-volume`，分贝）、不透明度（`adjust-blend`）、缩放（`adjust-transform`）的 `keyframeAnimation`，时间从素材入点起算。曲线（六种内置加 `bezier:a:b`，算式和 `shell/cut/model.js` 一样）在弯的那一段中间补点，烘成更密的直线关键帧；音量里 `in`、`out`、`in_out` 那几段在分贝上走。静态的缩放、不透明度也写（`adjust-transform scale`、`adjust-blend amount`）。变速的片段不写关键帧（两样叠在一起时间要换算，没法核对），说明里写明。
- OTIO 把相接的叠化写成标准转场。画面渐显渐隐和独立声音轨的线性淡入淡出可以和透明空段叠化。与转场重叠的淡变、非线性淡变、视频原声的独立淡变只留数据。
- OTIO 没有通用的运动和音量关键帧写法。片段的 `metadata.creator_interface.keyframes_not_applied` 保存原始关键帧。位置、缩放、旋转、不透明度、音量的静态数值也只作记录，导入后不会自动生效。需要在 Premiere 里继续改动作，请用 `deliver pr`。
- FCPXML 没有写位置、转角、转场和淡变。两种格式都不能还原蒙版、调色、模糊、镜像、裁剪等效果。回话和 `怎么打开.txt` 会列出要补的片段和时间。文字另出 srt。

## 自检和验证

- 写完先在内存里读回来（只用标准库）：每段的起点、长度、素材入点和时间线逐段比对，对不上就不落盘、退出码 1。
- 要另外核对，可以用 OpenTimelineIO 读取库读 `.otio` 看逐段位置、长度和入点，用 Apple 的 FCPXML 1.10 DTD 校验 `.fcpxml` 的结构。OpenTimelineIO 的 FCPXML 读取插件按浮点截断，个别段可能少算一帧。
- 没有在真的 Premiere、达芬奇、Final Cut Pro 里打开过，回话和说明里都照实写了。

## 安全

只读写工作目录里的文件：时间线、输出位置都要是项目里的相对路径，不经符号链接或目录联接，不碰 `.creator`（`.creator/scratch` 除外）。不起任何外部程序。

约 630 行（main.py），测试两份，共 19 条。

## 后期页处理过的画面

用户在后期页处理过、也选了用的那几秒（打码、去水印这类），导出来的是处理好的画面；用到同一份素材别处的，只截用到的那几秒放进去，不带没处理过的。做好的小片在 `时间线/处理过的素材/导工程用/`，下次直接用。有几秒换不上的先退一次，说清第几秒、为什么；看过没问题、或者用户就要原画面，在原来的命令后面加 `--keep-raw "一句原因"` 照导，和 `cut export` 是同一个规矩、同一份记录。换哪几段只由软件自己的程序算（`shell/cut/mended-out.cjs`），插件里的 `mended.py` 只去问。

画面轨静音时，FCPXML 只启用画面，保留其他轨道的声音。OTIO 在片段数据里标明原声静音，导入后请按说明关闭这些片段的原声。
