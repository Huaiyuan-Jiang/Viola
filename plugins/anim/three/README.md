# anim 的 3D 部分（plugins/anim/three/）

成员一句话要一段 3D 动画时用：选一个 `3d-` 模板填几项，或者写一份小的场景说明 JSON，这里校验后生成一场 HyperFrames 场景片段，由 anim 装配、渲染、放进时间线。成员不手写 Three.js 页面，所以不会出现长文件写到一半断掉。要模型时用 Sculta 的脚本建，出 glb 放进场景。

## 命令（都在 `anim 3d` 下面）

- `anim 3d help`：模板、`--text` 能写的键、场景说明的写法。`anim 3d help model`：Sculta 脚本的写法和例子。
- `anim 3d list`：列模板。
- `anim 3d check 动画名 场景/03.json`：只校验场景说明，不出文件。
- `anim 3d model 动画名 模型名 --from 脚本.sculta`：建模，出 `动画/动画名/素材/模型/模型名.glb`。

加场、渲染、放进时间线用 anim 自己的 `add`、`render`、`put`，和 MG 场一样。

## 模板

`3d-转台`（产品转台、镜头环绕）、`3d-推进`（镜头穿过散落的几何体推到主体）、`3d-标题`（立体大字默认升起。加 `--text motion=转入` 会在整场内从侧面转正，反光扫过字面。`--text shine=开` 或 `--text shine=关` 可单独控制反光）、`3d-柱状图`（柱子依次长高）、`3d-场景`（自写场景说明）。模板的画面参数写在 `__init__.py` 的 `tpl_*` 里。

## 画面怎么出来的

`player.js` 随工程拷进 `素材/three-player.js`，在渲染页里读场景说明，用 Three.js 搭场景，HyperFrames 每寻一帧就按时间画一张。不用时钟和随机数（星点用固定种子），同一时间永远同一张图。中文字画成贴图，字体跟装配页走，等字体载入后才画。模型用 GLTFLoader 读，HyperFrames 会等它读完再开始截帧。没有显卡时浏览器退回软件画（慢一些，画面一样）。

## 读工作目录以外的位置

- 本文件夹的 `vendor/`、`player.js`：只读，拷进工程的 `素材/`。
- 软件的动画引擎 `shell/anim_engine.py`（或环境变量 `CREATOR_ANIM_ENGINE` 指的那份）：只在建模时作为子进程运行，由它调 Sculta；Sculta 下载、校验值核对都在引擎里做，这里不碰下载目录。

只写 anim 交进来的工程文件夹（`动画/动画名/` 下的 `场景/`、`素材/`）。

## 第三方

- three.js 0.170.0（MIT，许可原文 `vendor/LICENSE-three.txt`）：`vendor/three.js` 和 `vendor/three-loaders.js` 由白模页同一份脚本（`shell/previs/vendor/make.cjs`）从 npm 包生成，拷过来没改。
- Sculta（sculta-3d 0.4.7，GPL-3.0-or-later）：不在本文件夹里，由软件第一次用时下载并核对校验值。

## 自测

`python -B -m unittest plugins.anim.three.test_three`：不起浏览器、不联网，建模用一个假引擎替身。
