# anim：会动的画面

成员一句话做一段动画（开场标题、要点、数字、金句、柱状图；3D 走 `anim 3d`），渲成 mp4，放进时间线。渲染用软件带的 HyperFrames（软件的 `shell/anim_engine.py`），动画库是随插件带的 anime.js v4。

## 命令

- `anim make 名字 模板 --title … [--like 集名]`：没有这个动画就建，加一场，接着渲。最省事的一条。
- `anim list`：模板和每个要写的字段。
- `anim new 名字 [--like 集名 | --size 1080x1920] [--fps 30]`、`anim add 名字 模板 …`、`anim set 名字 场号 …`、`anim rm 名字 场号`：一场一场排。
- `anim check 名字`：装配并检查，不渲。`anim status 名字`：每场好没好、渲到哪。
- `anim render 名字 [--full] [--download]`：渲。不加 `--full` 出草稿（`动画/名字/草稿.mp4`，15 帧/秒、draft 质量，只给成员自己看）；加 `--full` 出全规格（分镜的帧率、标准质量，出到 `时间线/处理过的素材/动画/名字_vN.mp4`）。前台最多等 90 秒，没渲完回一条 `later '@anim' wait 名字`，软件接着等。第一次要下载渲染组件时不加 `--download` 不开始，回话写明要下什么、多大，让成员先告诉用户。
- 分场渲（`pieces.py`）：一场普通的场加叠在它上面的叠层算一段，按段算指纹（场景文件、时长和叠放、画幅、帧率、质量、外壳页面、`素材/` 里的文件），渲好的段存在 `动画/名字/.片段/`。要渲两段以上（第一次渲、改了共用的东西）时整页一次渲，编码时在每段开头放关键帧（软件 `render --keyframes-at`），渲完用软件 `split` 按段切开存好（只复制码流，切点、帧数核过才存；切不开不耽误这次的成片；只在 N 卡上切，英特尔、AMD 保证不了切点是 IDR，每次整页渲）；有手写场的动画不分段（手写场的样式、脚本可能管到别的场）；软件 `concat` 先核几段的编码参数和码流头，对不上就清掉存的段、整页重渲；以后只差一段时只渲那一段（单独装一页 `段_指纹.html`，软件 `render --composition`），再用软件 `concat` 接起来（只复制码流）。回话先说这次要渲哪几场、复用几段、估计多久；渲多快记在 `动画/.渲染速度.json`。
- `anim put 名字 集名 [--at 秒|end] [--track 轨]`：把全规格交给 `cut add` 放进时间线（plugin.json 的 hands）。全规格和现在的样子对不上（`.全规格.json` 里记的每段指纹）就先补渲，只渲改过的段；还在渲就回话让成员渲好再 put 一次。`anim make` 直接出全规格。
- `anim prepare [--browser] [--download]`：单独下动画工具。能渲 MG 但缺 3D 建模工具（Sculta）、或者 Edge 起不来要备用浏览器时用；不加 `--download` 只说缺什么、多大。也能交给 later：`later '@anim' prepare --wait`。

## 用户看得见、停得下

- 进度：前台等的时候 `emit('progress', text=…)`；交给 later 后，等着的那个进程把同一句写进软件给的 `CREATOR_LATER_PROGRESS` 文件，软件读了显示成成员状态那一行（「在导出动画视频 45%」「在下载动画工具 3/22 MB」）。开始下载时 `emit('downloading', what=…, mb=…)`，对话里说一句要下什么、多大。
- 停：用户点停时，前台等着的会写 `.停下`；交给 later 后，等着的进程号记在 `动画/<名字>/.等着的`，软件停掉它时后台那一步看见它没了，就叫渲染程序停下（浏览器、ffmpeg 一起），十秒还没停就按进程号连子进程一起停。

## 工程长什么样

```
动画/<名字>/分镜.json      画面大小、帧率、每场（模板、时长、字）
动画/<名字>/场景/01.html   一场一个小文件
动画/<名字>/素材/          anime.js、three.js、图、模型
动画/<名字>/index.html     装配出来的，渲它
时间线/处理过的素材/动画/<名字>_v<N>.mp4   成品，每渲一次加一版，旧的不盖掉
```

## 「写到一半断」怎么解决的

原来的规矩不让成员手写动画，因为一个网页动画工程一次写几百行，连接常断在半路，文件留半截，重写又断。现在：

1. 多数时候不用写：模板几个参数就出一场。
2. 要手写时一场一个小文件，插件替你装配。超过 9000 字提醒拆，超过 40000 字不收。
3. 检查逐场点名：标签开了没关（断在半路的样子）、用了 GSAP 或 anime v3 写法、联网、随机数、定时器、引用的文件不在、没登记 `scene()`。只重写点到的那一场。
4. 插件写文件都是先写临时文件再换名，不会留半截。

## 做法上的取舍

- 只出不透明的整屏 mp4（h264、yuv420p、bt709），放在上面一条画面轨当插画面。透明叠加层要 VP9 或 ProRes 4444，多半只能用处理器编码，这一版不做。
- 只用显卡编码；没有能用的显卡编码时直接说渲不了，不退回处理器。
- 每场的时间从 0 算：装配页的 `scene(对象, "场号")`（场号一定要写，渲染时内联脚本会被挪位置）把全局时间减掉本场起点再交给 anime 时间线（或任何有 `seek(毫秒)` 的对象，3D 用这个）。登记时先走到末尾再退回 0，还没开始的元素先摆到起始样子。
- 渲到 `动画/<名字>/.出片/`，成了再挪进成品文件夹；软件的进度、结果文件读完就删，素材里只出现成品。
- 「图形动画」模板（`lottie.py`）：成员写一份图形说明 JSON（和剪辑页时间线同一套写法），翻成 Lottie，交给 ThorVG 网页版（gl 版，WebGL）画。线条一笔画出来用修剪路径，字一个一个出来用逐行蒙版（ThorVG 1.1.4 的文字范围选择器不按字分开）。中文字体只能嵌进 Lottie，随插件带截成常用字的 Noto Sans SC。
- 渲染浏览器加 `--force_high_performance_gpu`（`shell/anim_offline.cjs`）：笔记本上有核显又有独立显卡时，不加 WebGL、WebGPU 都落在核显上。

## 读工作目录以外的位置

- `shell/anim_engine.py`（程序文件夹里，或环境变量 `CREATOR_ANIM_ENGINE` 指的那一份）：运行它来检查、下载、渲染。下载的东西由它写进软件自己的程序数据目录，按签过名的清单核 sha256，对不上不运行；插件自己不写那里。
- 本插件文件夹里的 `vendor/anime.umd.min.js`、`vendor/thorvg/`：只读，拷进工程的 `素材/`（图形动画只拷用到的那份字体）。

## 依赖和许可

- anime.js 4.5.0（MIT，`vendor/LICENSE-animejs.md`），随插件带，渲染时不联网。
- ThorVG 网页版 1.1.4（MIT，`vendor/thorvg/LICENSE-thorvg.txt`；wasm 里带 JerryScript，Apache-2.0，`vendor/thorvg/LICENSE-jerryscript-Apache-2.0.txt`）、lottie-player.js 里打包的 Lit（BSD-3-Clause，`vendor/thorvg/LICENSE-lit.txt`）和 Noto Sans SC（OFL 1.1，`vendor/thorvg/LICENSE-NotoSansSC-OFL.txt`，用 `tools/make_anim_fonts.py` 截成常用字，另出一份字宽表），随插件带。
- HyperFrames（Apache-2.0）、渲染浏览器、Sculta（GPL-3.0）由软件第一次用时下载，许可放在「关于」里。

## 测试

`python -B -m unittest plugins.anim.test_main plugins.anim.test_lottie`：用一个假的渲染程序走完检查、下载、渲染、校验对不上、没有显卡编码、交给 later、放进时间线，不联网、不花额度，不真渲。
