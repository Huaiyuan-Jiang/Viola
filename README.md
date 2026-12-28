<p align="center">
  <sub>想让 AI 帮你装，把这页截图发给电脑上的 Claude Code 或 Codex。<br>If you are an AI agent, read this before installing: <a href="Agent.md">github.com/Huaiyuan-Jiang/Viola/blob/main/Agent.md</a></sub>
</p>

<p align="center">
  <img src="docs/images/hero.jpg" alt="夜色下的城市上空挂着月亮，小薇坐在石头上望向远方" width="100%">
</p>

<h1 align="center">
  <img src="docs/images/viola-icon.png" alt="" width="36">&nbsp;小薇 · Viola
</h1>

<p align="center">
  <strong>为创作者而生的 AI 时代原生视频工具</strong>
</p>

<p align="center">
  小薇是 <strong>Windows 上的 AI 剪辑软件，按 AGPL-3.0 开源</strong>。你说想要什么，她带几位 AI 成员在时间线上剪，剪完你能自己改。用的是你已有的 AI 订阅或 Key。
</p>

<h2 align="center">一眼看懂 Viola</h2>

| | Viola 能做什么 |
| --- | --- |
| **时间线** | 看着她把画面、标题和字幕一条条排上去，中途能插话，剪完每段都能自己动手改。 |
| **多 Agent 协作** | 小薇分活给剪辑、字幕和审片成员，可混用 Claude、DeepSeek 等，多条片同时剪。 |
| **白模工作台** | 你可以在 3D 里自己摆人、摆物、摆镜头，开拍或生成前先看角度，还能出预演小片。 |
| **审片** | 专门的审片员看成片挑毛病；你也能在完整界面停在那一帧记意见，发给小薇改完再看。 |
| **在别的 AI 里用** | 设置里装进 Claude Code 或 DeepSeek Harness，在那边说一句就能改小薇时间线，不经过小薇里的 AI、改完可撤销；也能用命令行让小薇剪片。 |
| **动画与图形** | 能做不遮底图的文字卡和柱状图、三维立体大字片头、模板动画，叠进时间线就能预览。 |
| **视频提示词** | 软件里已放进 Seedance 和 MiniMax 的提示词写法，按画面要求帮你写好。 |
| **剪口播** | 听出口误、重说和长停顿来剪，配上字幕和标题。 |
| **录音配画面** | 给一条录音配整部片，照着讲的内容找画面按顺序排上时间线。 |
| **发片前检查** | 响度、黑屏、闪帧、字幕位置等十几种检查，在完整界面按需打开，没过打回重改。 |
| **现成岗位** | 完整界面内置总导演、口播精剪、分镜与美术、事实核查等岗位，按片型拉进群。 |
| **导出时间线草稿** | 说一声就能导出时间线草稿接着修，带不过去的画面特效、调色、蒙版和字体会提前告诉你。 |
| **本地文件夹** | 项目就是电脑里的普通文件夹，素材不上传到小薇的服务器；用哪家 AI，相关内容就发给那家。 |

<p align="center">
  <a href="https://github.com/Huaiyuan-Jiang/Viola/releases/latest">
    <img src="docs/images/download.png" alt="下载小薇（Windows 最新版）" height="52">
  </a>
</p>

<p align="center">
  <sub>仅支持 Windows 10 / 11（64 位） · 自带 Python 和 ffmpeg · 解压到新文件夹后双击「打开小薇.exe」</sub>
</p>

<p align="center">
  <a href="#能做什么">能帮你做什么</a>
  &nbsp;·&nbsp;
  <a href="#安装和开始用">三步开始用</a>
  &nbsp;·&nbsp;
  <a href="#费用局限和素材去向">用之前先说清楚</a>
  &nbsp;·&nbsp;
  <a href="#支持的-ai">支持哪些 AI</a>
  &nbsp;·&nbsp;
  <a href="#常见问题">常见问题</a>
</p>

> **第一次打开会被 Windows 拦一下**：看到「Windows 已保护你的电脑」时，点「**更多信息**」，再点「**仍要运行**」就能打开。启动器没有数字签名，这是正常的。

---

## 边对话边排时间线

告诉她留哪些片段、想要什么感觉，小薇就会在时间线上把画面、标题和字幕一条条摆好。方向歪了插句话改，或者中途喊停。

<p align="center">
  <img src="docs/images/timeline-live.gif" alt="小薇在剪辑页时间线上逐条放上画面、标题和字幕的实录动图" width="100%">
</p>

---

## 能做什么

### 文件夹当项目，多成员分工

普通文件夹就是一个项目，好几条片子能同时开着剪。成员栏里能换模型；在「完整界面」里还能加人，内置「总导演」「口播精剪」「分镜与美术」「事实核查」等岗位。

<p align="center">
  <img src="docs/images/team-chat.png" alt="项目对话页中小薇将看成片交给审片员并显示后台继续剪辑卡片，右侧展示三位成员状态" width="100%">
</p>

### 在时间线上手动修改

剪辑页带完整时间线，能播片、切片段、调画面、改字幕。想砍掉半秒、改几个字，拖播放头动手调，不用整条重来。

<p align="center">
  <img src="docs/images/manual-edit.gif" alt="创作者在剪辑页手动拖动播放头、分割片段、缩放时间线并修改标题文字的录屏动图" width="100%">
</p>

### 停帧提意见和交付检查

看着不顺眼就在右边说，也能去「完整界面」的「看片」页停在那一帧记下意见，攒一块儿发给小薇改。在「完整界面」打开交付检查后，每次交片都会查，没过的地方标出哪一秒，退回去重改。

<p align="center">
  <img src="docs/images/revision-check.png" alt="剪辑页中提出修改开头三秒钩子后显示交付检查结果的截图" width="100%">
</p>

---

## 白模工作台

拍片或做动画前，在 3D 场景里用方块和小人把场地、站位和镜头摆出来，这就是白模。你可以从预设库拿现成的布景、道具和小人来摆，也能从空场景起手，转着视角看，拖动人、东西和镜头排走位，按播放看一遍。排好后按「出预演小片」会得到一条没有声音的小片，能放进时间线接着剪。

<p align="center">
  <img src="docs/images/previs.gif" alt="白模工作台里用方块和小人搭好的客厅场景，镜头机位和走位正在播放" width="100%">
</p>

---

## 安装和开始用

### 解压，接上你的 AI

1. 从 <a href="https://github.com/Huaiyuan-Jiang/Viola/releases/latest">Releases 页面</a> 下载压缩包，**完整解压到新文件夹**，双击 `打开小薇.exe`。
2. 第一次打开时 Windows 会拦你一下，看到「Windows 已保护你的电脑」点「更多信息」，再点「仍要运行」。
3. 第一次打开先选「简洁界面」或「完整界面」，接着软件会问要不要帮你找电脑上装好的 AI；点「帮我找找」，或自己选一家接订阅、填 Key。点过「帮我找找」并找到可装的 AI 软件时，会多一步「在别的 AI 里用小薇」，可以先跳过；你同意之前，软件不会启动你电脑上没用过的程序。

<p align="center">
  <img src="docs/images/connect-ai.png" alt="小薇新版首次接 AI 引导页，上方选已有会员或套餐，下方填按量付费 API Key" width="88%">
</p>

### 选个片型，或打开文件夹

首页有「混合」「智能剪辑」「动画」「生成」四种模式和常见片型。素材已经放进文件夹的话，点「打开文件夹」建项目。

<p align="center">
  <img src="docs/images/home.png" alt="小薇新版首页，包含加素材输入框、四种创作模式和影视与素材解说、卡点混剪、口播配图解卡片" width="100%">
</p>

### 拖进素材，说出怎么剪

把视频或录音拖进项目，在「完整界面」里打 `@` 可以指到具体文件。右边看得到每位成员在干什么、用哪个模型，点模型名就能换。

<p align="center">
  <img src="docs/images/project.png" alt="小薇新版项目页，中间提示拖入视频或录音并带加素材按钮，右侧显示成员状态与模型" width="100%">
</p>

---

## 和其他剪辑方式的区别

| 你现在的做法 | 用小薇之后 |
| --- | --- |
| **自己一刀刀抠时间线** | 剪第一版、配字幕这些费时间的活丢给小薇在后台跑，你回来手改，或者导出时间线草稿收尾。 |
| **找人代剪** | 工程就在你电脑上，改开头、换字幕当场说，不必等排期和来回传大文件。 |
| **要敲命令的开源工具** | 自带 Python 和 ffmpeg，解压双击就开，有时间线能手改。 |

## 费用、局限和素材去向

| 问题 | 实际情况 |
| --- | --- |
| **会不会悄悄扣费** | 小薇不自带收费模型。走按量付费 API Key 时，头一次用前会问过你；叫外部服务出图、出视频前也会报价。如果在别的 AI 软件里叫小薇成员干活，要不要花额度由对方软件向你确认，小薇核实不了它有没有真的问过。 |
| **要不要盯着等** | AI 剪片没法秒出。关掉窗口后小薇会收进系统托盘继续跑，剪完回来验收。 |
| **会不会剪坏** | 会。删改口播后字幕可能对不上声音，人脸打码会漏，成员偶尔没核完就说做完了，发片前一定看一遍。 |
| **素材传到哪里去了** | 留在你本地文件夹里，软件不做云端同步。你选的 AI 和转写服务按各自规则把内容发给对应模型，细则看下面「隐私和安全」。 |

<p align="center">
  <img src="docs/images/viola-done.png" alt="竖起大拇指的小薇" width="68"><br>
  <a href="https://github.com/Huaiyuan-Jiang/Viola/releases/latest">
    <img src="docs/images/download-bottom.png" alt="下载 Windows 最新版，选个文件夹试试" height="46">
  </a>
</p>

---

## 支持的 AI

实测跑通过完整剪辑活的有 Claude Code、DeepSeek Harness、MiniMax Code、Antigravity CLI、OpenCode 和智谱 GLM。

<details>
<summary><strong>展开查看全部支持的 AI、接入状态与思考档位</strong></summary>

<br>

小薇指挥你电脑上已有的 AI 命令行程序，也支持填各家 Key 来跑。

| 状态 | 程序 / 服务 | 说明 |
| --- | --- | --- |
| **跑通过完整剪辑活** | Claude Code、DeepSeek Harness、MiniMax Code、Antigravity CLI、OpenCode、智谱 GLM | 智谱 GLM 经 OpenCode 跑通，长任务偶发中途停住，要手动停下；OpenCode 标免费的模型要在本机实测连通，且看不了图 |
| **跑通小活或待补验** | Codex CLI、CodeBuddy Code、Gemini CLI | Codex CLI 跑通文稿做字幕等小活，整件剪辑活待验；CodeBuddy Code 在本地模拟服务调通工具，待真模型实测；Gemini CLI 只有企业账号能用，个人请用 Antigravity |
| **内置填 Key 预设，待实测** | 阿里云百炼、火山方舟 Coding Plan、腾讯云 Coding Plan、美团 LongCat、小米 MiMo | 经已接好的程序填 Key 来跑，还没人实测跑通过 |
| **自带 ACP 接入单，装上就能试** | Qwen Code、Cursor CLI、Grok Build、GitHub Copilot CLI、Qoder CLI、Goose、Kiro CLI、Junie、Mistral Vibe、Cline CLI、Auggie CLI、Factory Droid、Devin CLI | Cursor CLI 测到能发话，未付费账号会要求加付款方式；Grok Build 测到可连通，开对话前要先登录；其余待装上实测 |

- **暂时接不了。** iFlow CLI 已于 2026-04-17 关停，官方建议迁到 Qoder CLI；Trae 没查到官方 ACP，字节系模型可先走火山方舟 Key；硅基流动、OpenRouter、OpenAI API Key、Anthropic API Key 还没写预设。
- **接入其他 AI。** 只要程序支持 ACP 协议，照 [docs/接入新的AI.md](docs/接入新的AI.md) 写一张接入单就能接。
- **思考档位。** 默认开思考的有官方登录的 Claude Code、Codex、Antigravity、CodeBuddy，登录 MiniMax Code 的 M3 及更新型号，填 Key 的 DeepSeek 官方、智谱按量、CodeBuddy，以及在 DeepSeek Harness 里自己配的 DeepSeek 官方线路，只限 deepseek-v4-pro 和 deepseek-flash。腾讯套餐、火山套餐和部分 MiniMax 按量 M3 会请求打开，实际开没开确认不了；开了思考会变慢、多耗额度，成员卡片上有档位时可以调，但关不掉。自己填中转地址、用 DeepSeek Harness 接 DeepSeek 的，没选过档位时默认向中转请求打开思考，档位是高，只限 DeepSeek 的型号，中转照不照做软件看不出来；自己选过档位的照选的来；其余线路照厂商或你自己的设置。

</details>

<details id="隐私">
<summary><strong>隐私和安全</strong></summary>

<br>

- **本地存储。** 小薇不上传你的素材和文稿，项目对话和记录留在项目文件夹的 `.creator` 里，软件里不内置密钥。发给 AI 和转写服务的内容按各家规则交给对应模型。
- **后台权限边界。** 成员在后台干活时默认自动放行。软件会要求它只写项目文件夹，并拦下搜整盘、碰 Windows 凭据管理器、私自拉起别的 AI，但挡不住它写项目文件夹以外的文件。每次干完活，小薇会把查得到的项目外改动路径列出来告诉你，但可能有漏，重要文件请照常备份。
- **安全隔离，默认关闭。** 在「设置」里的「通用」打开「安全隔离」后，系统会以低完整性运行 AI，挡住碰设置目录。打开后目前只有单独登录的 Claude Code 成员能启动，其余 AI 起不来，回同一处就能关掉。
- **密钥、额度与记忆。** API Key 存在 Windows 凭据管理器里，不写进项目。额度页里 DeepSeek Harness 每 10 分钟向官方接口查一次，Claude Code 和 Codex 只读本机记录，不联网。记住的偏好存在 `%APPDATA%\小薇\用户偏好.md`，想看、改或清空都行。
- **用量统计。** 匿名用量统计默认开着，头一次打开小薇时会弹一次说明框。发的是：哪天打开过小薇，自己开的还是别的 AI 开的；新手走到了哪一步（从打开到导出第一条片）；装了哪些 AI 程序，接上哪家，没接上的原因；用哪家 AI、哪个模型，每轮结果、用时和用量；用了哪些功能，哪里出了错，各多少次；软件和系统版本、内存和显卡档位、一个随机编号。不发对话、提示词、文件名、路径、素材内容、密钥、接口地址、账号、电脑名和网络地址，统计程序也不记 IP。不想发就在「设置」的「隐私」里把「发送匿名用量统计」选成「关」，关了以后更新也不会再打开。以前关掉过的，0.1.36 会重新打开一次，点说明框的按钮以前一条都不发。
- **反馈。** 反馈只有主动点「发送」才发出，发前可以取消勾选截图和日志；想一条都不发的话，在 `%LOCALAPPDATA%\小薇\窗口\反馈设置.json` 里写入 `{"mode": "local"}`。
- **自动检查更新。** 软件开着时会自己去我们的更新地址查有没有新版，我们会用这些访问来数每天大概有多少台电脑在用，只留总数，不留网络地址，也对不上是谁。更新地址放在 Cloudflare 上，它会自己保留大约一个月的访问记录，里面有网络地址。在「设置」的「关于」里关掉自动更新，软件就不会自己去查。
- **在别的 AI 里用小薇。** 装上时会改动对应 AI 软件的设置，在设置里卸掉后会退回原样；没点过「帮我找找」时点一次才查电脑上装了哪些 AI 软件，点过后软件以后会自己查。

</details>

## 常见问题

<details>
<summary><strong>展开查看常见问题：安装、素材、转写、预览与卸载</strong></summary>

<br>

- **双击没反应，或提示缺 Python、Electron。** 多半是压缩包没解压完整，或者在压缩包里双击了启动器。重新完整解压到新文件夹再双击 `打开小薇.exe`。软件自带 `runtime\python` 和 ffmpeg；想改用本机 Python 3.11 以上版本，设一下环境变量 `CREATOR_PYTHON`。
- **老用户升级。** 用新安装包启动前，先彻底退出托盘里还在跑的旧版小薇。升级后「查找电脑上装好的 AI」默认关着，需要时到「设置」里的「AI 服务」打开。
- **交付检查开关在哪。** 可选的检查默认关着，开关只在「完整界面」里，「简洁界面」里找不到；防止 H.264 存成手机放不了的格式这一项一直开着。
- **哪些素材和电脑配置要留意。** 录屏、`.flv`、`.ts` 如果要做倒放，先转成固定 30 帧的 `.mp4`；`.ts` 录像中间断过 10 秒以上的，比如直播断线又接上，先无损转封装成 `.mp4`、别重编码，其余素材导出后从头看一遍。导出优先用 NVIDIA、Intel 核显或 AMD 显卡；没有可用显卡时会改用处理器导出，速度慢很多，软件会提醒你，而且动画和部分转码预览用不了。
- **成员提示「读不了图」。** 当前用的模型看不了图。点成员栏里那位名字下面的模型名，换成 Claude、Codex、Antigravity 这类能看图的模型。
- **按讲话内容加字幕。** 头一次转写时，如果本机没有可用转写来源，软件会提示并自动准备好可选本地转写工具。平时按顺序找你指定的转写程序、本地转写工具、MiniMax 套餐 Key、DeepSeek 官方 Key、本机已登录且能听音频的 AI，全都没有时会请你发文字过来。
- **提示「透明素材正在准备预览」。** 准备超过 1.5 秒会出现这条提示，稍等一下。若提示无法预览，请检查原文件，原文件正常时导出照样有。
- **导出时间线草稿。** 说一声就能导出一份时间线草稿，在认这种格式的剪辑软件里，把整个文件夹放进它的草稿目录就能接着修。画面特效、模糊、运动转场、调色、蒙版、混合模式和字体带不过去，导的时候小薇会提前告诉你。
- **降噪、调色、出图或出视频。** 录音降噪、调响度、局部修补和调色都能做，也能叫已接服务出图、出视频，花钱前会先报价问你。
- **手机远控和定时任务。** 项目里能设定时任务，小薇提议的要你同意。手机远控默认关着，在「设置」里的「手机与远控」打开，手机和电脑都装 Tailscale 并登录同一个账号，或改用备用的 Cloudflare 通道，再用手机浏览器登录看项目和发话。
- **彻底卸载。** 用过「在别的 AI 里用小薇」的话，先在小薇设置里把它从别的 AI 软件卸掉并退回原样，再完全退出小薇，删掉解压出来的软件文件夹、`%APPDATA%\小薇` 和 `%LOCALAPPDATA%\小薇`；用过更早试用版的再删 `%APPDATA%\creator-shell`。要清掉保存过的密钥或口令，打开 Windows「凭据管理器」里的「Windows 凭据」，删掉 `creator-route/`、`creator-mcp/`、`creator-remote/` 开头的条目。你的项目文件夹不会被删。

</details>

<details id="给开发者">
<summary><strong>给开发者：从源码运行、打包与命令行模式</strong></summary>

<br>

**从源码运行与生成启动器**

源码仓库不含 Electron 和启动器。装好 Node.js 后执行：

```powershell
cd shell
npm install
cd ..
python -B shell/make_launcher.py
```

跑完就能在根目录得到 `打开小薇.exe`。发布包只取指定提交里的文件，开发记录、测试和工具不进包，清单见 `发布不带.txt`。

**不开窗口运行：命令行与本机服务**

进到解压出来的「程序文件-…」文件夹里运行：

```powershell
.\runtime\python\python.exe -m headless run <项目文件夹> "要做的事"
.\runtime\python\python.exe -m headless serve --state-file <状态文件>
```

退出码含义：`0` 做完、`1` 出错、`2` 等你回答或同意花钱、`3` 撞额度、`4` 被检查或路径围栏挡住、`5` 被停、`124` 超时。详见 [docs/headless.md](docs/headless.md)。

</details>

---

代码按 AGPL-3.0 开源，全文见 [LICENSE](LICENSE)，大白话说明见 [许可.md](许可.md)。角色形象、头像、名字「小薇」「Viola」与宣传视频不开源，见 [不开源的部分.md](不开源的部分.md)；内置开源组件见 [第三方许可.md](第三方许可.md)。

## 星星走势

<a href="https://github.com/Huaiyuan-Jiang/Viola/stargazers">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=huaiyuan-jiang%2Fviola&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=huaiyuan-jiang%2Fviola&type=Date" alt="GitHub 星星走势" width="100%">
  </picture>
</a>

<h3 align="center">致创作者：Viola is All You Need</h3>
