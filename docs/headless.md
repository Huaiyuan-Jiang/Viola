# 无头模式（Headless）

不开窗口，用命令行或本机 HTTP + SSE 接口使用这套软件：建项目、派活、看状态和事件、回答问题、跑插件，也能让一件事无人值守地一直跑到结束，再用退出码说清它是怎么结束的。代码在 `headless/`，只用 Python 3.11+ 标准库，不改 `core/` 和 `shell/`。

## 结构

| 文件 | 做什么 |
| --- | --- |
| `headless/common.py` | 退出码、真假底座的判定、找导出程序、看 Claude 用哪份登录、路径围栏（不跟符号链接和目录联接）、给子进程的环境、载入桌面桥接 |
| `headless/engine.py` | `HeadlessEngine`：同时开多个项目，每个项目一个 `ProjectSession`（自己的桥接、`owner.lock`、事件和环境） |
| `headless/unattended.py` | `run_task`：无人值守跑一件事，结束后按核心的记录分类 |
| `headless/plugins_ctl.py` | `PluginsController`：在子进程里跑 material、gen、assets、usage、look、why、wc、draftcheck、sfx、fetch、netdisk、cut、timer、anim、gfx（sfx、fetch、netdisk 每次都连真实服务，假底座模式下不跑）。能跑哪些只写在 `headless/common.py` 的 `GENERIC_PLUGINS`，命令行和这里共用。anim 渲染会等到做完，默认最多 3600 秒，超时就连渲染程序和浏览器一起停掉；假底座模式下不下载动画工具，渲染照旧在本机做。gfx 的字和稿子不一致时照做，回话里写明。 |
| `headless/server.py` | `HeadlessServer`：本机 HTTP + SSE；路由表 `ROUTES` 同时给命令行用 |
| `headless/cli.py`、`headless/__main__.py` | `python -m headless …` |

`HeadlessBridge` 就是桌面的 `Bridge`（`shell/interface_bridge.py`），换了三处：

- 它起的每个子进程都用自己会话的环境，不用本进程的 `os.environ`。所以两个项目一个用 `timed`、一个用 `text` 转写，互不串。没设转写轨道的项目按 `timed`，不继承本机环境里的 `CREATOR_TRANSCRIBE_MODE`。
- 假底座模式下，核心经一段很短的引导启动（`FAKE_CORE_BOOT`）：核心只剩 `fake` 一种底座，给模型的插件只留只在本机跑、不联网、不花钱的几个（`FAKE_PLUGINS`：cut、look、wc、why、draftcheck、post）。检查之后有人改了 `project.json`，核心也起不了真模型，只会报不认识的底座；项目里开了别的插件也不会给到模型。所以假成员能照真的那样一步步改时间线、调 `cut export` 出片，整条链不花额度就能试。
- 轮询读 `.creator` 里的每个记录前后都核对围栏，不跟链接，单个记录超过 20 MiB 不读。发到事件流里的只有记录行、忙闲和重置三种，字段固定。

核心照旧只经命令行和磁盘上的记录接触。

子进程的环境里从不带：成员身份（`CREATOR_SEAT`、`CREATOR_KIT_TOKEN`、`CREATOR_JOB`）、服务口令（任何 `CREATOR_HEADLESS_` 开头的变量）、Claude 会话留下的变量（`CLAUDECODE`、`CLAUDE_CODE_ENTRYPOINT`、`CLAUDE_EFFORT`、`AI_AGENT` 等 14 个，见 `common.SESSION_MARKS`）和 `ELECTRON_RUN_AS_NODE`。假底座模式下也不带真实的转写命令（`CREATOR_TRANSCRIBE_CMD` 等），`CREATOR_CLAUDE`、`CREATOR_CODEX`、`CREATOR_OPENCODE`、`CREATOR_DSH` 指向一个不存在的程序。

子进程的环境里一定带：`CREATOR_CUT_APP`，也就是导出程序（见下面「导出」）。`CLAUDE_CONFIG_DIR` 照原样传，只有一种例外：起无头的环境里带着 Claude 会话的变量（从编排工具或别的 Claude Code 会话的终端里起），这时 `CLAUDE_CONFIG_DIR` 是那个会话自己的登录文件夹，不传，Claude 成员用默认的 `~/.claude`，和双击打开软件时一样。确实要用那个会话的登录，写 `--keep-claude-config-dir`（等于设 `CREATOR_KEEP_CLAUDE_CONFIG_DIR=1`）。

带着成员身份的进程不能用无头模式：建引擎、`serve`、命令行、插件、回答、放行、确认检查、改偏好都会报「成员进程不能以宿主身份调用无头模式或执行用户审批。」命令行和手机服务的命令（`python -m remote`）在 Windows 上还看自己是不是跑在成员的任务对象里，成员抹掉环境变量里的身份也一样退回。

## 命令行

在仓库根目录运行：

```
python -m headless run <项目文件夹> "把 素材 里的录音转成文稿"
python -m headless run <项目文件夹> --prompt-file 任务.txt --jsonl
python -m headless answer <项目文件夹> 3 "可以"
python -m headless state <项目文件夹> --json
python -m headless checks list <项目文件夹>
python -m headless checks approve <项目文件夹> --version <approval_version>
python -m headless gen <项目文件夹> quote 服务 模型 --prompt "一只猫"
```

命令行读的文字文件（`--prompt-file`、`batch` 的清单和 `--prompts`、`--token-file`）和 `run <项目> -` 从标准输入读的话，认 UTF-8（带不带 BOM 都行）和带 BOM 的 UTF-16（Windows PowerShell 5 用 `>` 写出来的），别的编码直接说要 UTF-8。全局开关可以写在命令前后：`--json`、`--jsonl`、`--quiet`、`--fake` / `--real`、`--keep-claude-config-dir`、`--user-dir`、`--server`、`--token`、`--token-file`、`--state-file`。`material`、`gen`、`assets`、`usage`、`plugin` 例外：项目文件夹后面的全部原样交给插件，全局开关写在命令名前面。

本地运行时，命令结束软件就停下它起的活（到了 `--timeout`、按 Ctrl+C、关掉终端都一样，子进程挂在任务对象上）。所以本地的 `ask`、`tell`、`answer`、`resume` 都会等活做完；只想交出去不等，连到 `serve` 再加 `--no-wait`。

### 真底座还是假底座

命令行不写 `--fake`、也没设 `CREATOR_BASES=fake` 时用真底座：会起真的 AI 成员，花用户自己的额度。`--fake` 或 `CREATOR_BASES=fake` 只用假底座（成员照脚本演，不花钱，用来试流程）。测试和自查（`CREATOR_FAKE_ONLY=1` 或 `CREATOR_SMOKE=1`）照旧只有假的，写 `--real` 直接报错；`tools/test_fast.py`、`tests/test_headless*.py` 都设了 `CREATOR_FAKE_ONLY=1`，所以测试不会因为这个默认值起真模型。当初默认假，是为了测试和自查不误起真模型，这条现在由保护模式守着。`HeadlessEngine` 当库用时默认仍是假底座，只有命令行（`cli.mode_of`）把「什么都没写」当成真的。

### 开跑前先说清楚用的是什么

`run`、`ask`、`tell`、`answer`、`resume`、`serve` 开始前在标准错误上打几行（`--quiet` 不打，标准输出只放结果，`--json` 照样能解析）：

1. 真底座还是假底座，假的是因为什么（`--fake`、`CREATOR_BASES=fake`、测试保护），怎么切。
2. 导出程序在哪，或者缺什么（见「导出」）。
3. 只在真底座时：Claude 成员用的是哪一份登录（`CLAUDE_CONFIG_DIR` 或默认的 `~/.claude`），能不能用（`common.claude_login`）。只读这个文件夹里的 `.credentials.json`，看访问令牌和续期令牌在不在、到期时间（`expiresAt` 只有几小时，CLI 会自己续；`refreshTokenExpiresAt` 才是登录真正到期的时间），不起程序、不联网、不花额度，不读出任何令牌。两样令牌都空算没登录，都过期算过期，读不了或令牌在环境变量 `CLAUDE_CODE_OAUTH_TOKEN` 里、macOS 上（登录在钥匙串里）算看不出。没登录或过期时，核心会当 Claude 没登录：默认团队换别家 AI，指定 Claude 的成员开不了工，所以这里先说。丢掉了 Claude 会话带来的登录文件夹时也说一句。

从别的软件导入的外部工具里，用 npx、uvx 起的第一次要先下载（国内要几十秒到几分钟），而 AI 调用工具时只等 20 秒，所以这类工具导入后要先试通一次才交给 AI。窗口里在设置页点「现在试一下」；无头用 `python -m headless mcp-try [名字…]`：不写名字就试全部还没试通的，每个最多等 5 分钟、第一次下载用国内源，试通的从此交给 AI，全试通（或没有要试的）退出 0，否则 1，`--json` 给 `rows`。还有没试通的，`doctor` 和 `run` 开跑前的那几行会列出名字（`--json` 的 `mcp_untried`）。

`python -m headless doctor` 只打这几行，什么都不跑：一切能用退出 0；缺导出程序，或真底座下 Claude 登录过期、没有，退出 1。`--json` 给结构化的报告（`mode`、`mode_reason`、`export`、`claude`、`ready`），不含令牌。连到 `serve` 时这几样以服务那一头为准（`/v1/health` 的 `mode`、`export`）。

## 无人值守和退出码

`run`（以及 `ask`、`tell`、`answer`、`resume`）结束时的退出码。其他命令做成了是 0，没做成是 1（插件回 `ok: false`、交话被拒也算），被路径围栏挡住是 4。命令行写错一律是 1，不会和「等你回答」的 2 混在一起。

| 退出码 | 状态 | 意思 |
| --- | --- | --- |
| 0 | `done` / `noted` | 做完了 |
| 1 | `error` | 出错（底座断了、检查程序坏了等），或参数不对 |
| 2 | `waiting_owner` | 有问题在等你回答；花钱生成的报价单也在这里 |
| 3 | `quota` | 撞额度停了，带重置时间（`quota.resets_at`）。订阅额度快用完、软件在开工前就不开工，也算这一条 |
| 4 | `blocked` | 有没确认的检查、检查没过、活没做完、卡住，或被路径围栏挡住 |
| 5 | `cancelled` | 被停了 |
| 124 | `timeout` | 到了 `--timeout` 还没结束，列出还在跑的进程和成员。本地跑时活已经跟着命令停了（`stopped_on_exit` 是 true），下一步给 `run <项目> --resume --timeout 0` |

`run` 默认在要做的事后面加一段无人值守说明（以「〔无人值守〕」开头）：小事自己定，只有花钱、动项目以外的东西、做错了难改回来的事才问用户；素材坏了或要求做不全时先交能做的那一版，回话里说清没做到什么。原话放在前面不动，`@「…」` 指的文件照旧；加上后超过 16000 字就报错，不截原话。`--interactive`（或 `--raw-prompt`）不加。

只有交出去的那句话和这次产生或推进的每一件活都确认没问题，才是 0：

- 核心回话说交话被拒（`blocked`），是 4；进程崩了、交没交到说不准（`crashed`、`unconfirmed`、`failed`），是 1。
- 每件活都算，不只看 Viola 那件：有一件被停是 5，有一件撞额度是 3，有一件被检查挡住、没做完、卡住或在等人是 4，有一件崩了或没留下结果是 1。
- `ask`、`answer` 之后一件活也没看到，是 1；只有 `tell` 这种只记下一句话的操作可以没有活、回 `noted` / 0。
- `--auto-approve-checks` 确认之后再读一次清单，还要确认就停下，回 4（「检查清单在确认后又发生了变化」）。检查文件夹里有链接、核心列不出清单，也是 4。
- `--timeout` 是这条命令等多久，不是 AI 干活的上限：一个总期限，排会话、确认检查、交话和等待都算在里面，可以写小数。默认 21600 秒（6 小时）；写 0 一直等到做完（本地不设期限，连 serve 时客户端也不设读超时）；负数、inf、nan 和超过 2000000 都报错。`--cancel-on-timeout` 时结果分开写 `cancel_requested`（让它停了）、`cancel_result`（核心怎么回的）和 `cancelled`（确实停下了）；和 `--timeout 0` 不能一起写。

几种结局同时出现时按这个顺序取一个：你自己停的（5）> 有问题等你回答（2）> 那句话没确认交到（交话被拒 4，其余 1）> 别的原因被停（5）> 撞额度（3）> 被挡住（4）> 出错（1，进程崩了也算）> 做完（0）。核心报回的状态只认已知的几种，没写状态或不认识的状态一律算出错，不算做完。被挡住时结果里的 `blocked_kind` 说是哪一种：`checks`（检查）、`fence`（路径围栏）、`work`（活没做完或卡住）、`send`（交话被拒）。命令行的退出码只看这些结构化字段和 HTTP 错误里的 `code`，不看提示文字。

一件无人值守的任务在跑时，同一个项目上：

- `answer` 可以，但只能回答当时已经在等你的问题（不能编一个问题号）。任务看到这个问题被回答了，接着等，结果里的 `answered_during` 列出跑的过程中被回答掉的问题号。
- `tell` 可以，原样交给核心记下（核心的 `tell` 本来就不叫醒成员）。
- `ask`、`resume` 回 409；`cancel` 和只读的查看照常。
- 交话先登记再交，任务要开工得等这些交话都走完（最多等一会儿，等不到回 409）。
- 项目在另一个进程里开着（它拿着 `owner.lock`）时，`answer` 和 `tell` 交给那个进程正在跑的那一桌；那一桌不在了就回 409，不替它开桌。只能由你本人答的问题（花钱的报价、公开发布、第一次发录音）不收从另一个命令行交来的 `answer`，当场退回，问题留着：你自己在终端里连着你开的那个 `serve` 答，或者在小薇的窗口、手机上点，AI 敲的不算。

`close` 一开始就把会话封住：之后的交话和新任务一律 409，不会在关闭途中挤进去。空闲会话自动收起时，跳过你显式 `open` 过的。

结果里的 `next_actions` 每条都给 `argv`（参数列表）、命令行写法和 HTTP 写法，比如回答问题、核对后确认检查、放行一次、接着做。命令行写法按本机终端引用：Windows 按 PowerShell 的单引号写（单引号翻倍，`$`、反引号、`;` 等都不展开），别的系统用 POSIX shell 的引法。「接着做」一律写成 `run <项目> --resume`（会等、保留无人值守说明、能带 `--timeout`），HTTP 是 `POST /v1/projects/run` 带 `resume: true`。撞额度、被软件停下（不是你停的）、核心的单件活时间上限（状态 `timeout`）、和 AI 的连接断了，都给这一条；你自己停的不给（免得照第一条执行把你的「停」撤销）；没做完、卡住、检查没过这类不给（原样接着做没用）。

### 接着做（resume）

核心自己的 `resume` 只接得上「桌子进程突然死掉」那种停法：撞额度、被停、到时间上限这些都正常写完了结果，核心找不到可以重派的话。所以无头的 `resume`（以及 `run --resume`、`POST /v1/projects/resume`）先读 Viola（`--to`，默认 viola）上一件活是怎么结束的，再决定（`unattended.resume_plan`）：

- 桌子还活着，或有一件活的桌子死了（`crashed`）：照旧交给核心 `resume`。
- 有问题在等你回答：什么都不发，回 2，下一步是回答。
- 上一件做完了（`done`）：什么都不发，回 `noted`、0，`why` 写是第几件。
- 撞额度（`quota`）、到时间上限（`timeout`）、被停（`cancelled`，不管是谁停的）、连接断了或 AI 没回话（`channel`、`empty`）：替你给它发一句接着做，说清上次为什么停、做好的留着、从停下的地方接着做（`unattended.CONTINUE`，按停法各一句）。旧活的任务卡（去掉原话和 carried）照样带上，交付检查照旧；旧活的原话带着无人值守说明时，这句也加上。`run <项目> --resume "要说的话"` 用你自己的话代替默认那句。撞额度而核心记的恢复时间（`resets_at`）还没到时，先不发（连续白发几次，下次开工 AI 会收到好几遍），回 3。
- 没做完、卡住、检查没过这类：不自动续，回原来的结局，`why` 加一句换说法、拆小或换模型。
- 项目还没有活，或 `--to` 不是项目里的成员：回 1。

结果里的 `resumed` 写这次怎么接的（`how`：core、continue、none，以及 `reason`、`job`、`status`）。接着做的那句是一条 ask，会清掉成员的停止标记，也会让成员之间 40 条往来的计数重新开始。

### 自己接着做（--persist）

`run` 默认在这几种结局后自己发一句「接着做」，最多 3 次（`--persist N`，写 0 关掉）：和 AI 服务的连接断了、AI 没回话、一件活到了时间上限（停顿 20、60、180 秒逐次变长），以及额度用完而恢复时刻在 `--persist-wait`（默认 3600 秒）以内（等到恢复后 10 秒再发）。不自己接的：你停的、在等你回答、检查没过或检查坏了、登录失效或订阅过期、额度没有恢复时间或恢复得很晚、等的时间（`--timeout`）本身到了。这些都在总期限里：剩下的时间不够等下一次停顿就不再接。结果里 `auto_resumed` 列出每次接了什么、为什么、等了多久；到数还没做完时 `why` 末尾说明 `软件已自己接着做了 N 次`。HTTP 是 `/v1/projects/run` 的 `persist`、`persist_wait`（库里的 `run_task` 默认 persist=0，不自己接）。同一个 AI 接着做也没用时（额度要等很久、登录失效、一直出错、到时间上限），`--fallback 底座:模型` 把 Viola 换成你事先写好的另一个再接着做，可以写好几个，一个一个换，没写就不换；结果的 `auto_resumed` 里这一步的 `reason` 是 `fallback`。只有你自己写的检查连着没过、成员重交的和上次一样（软件说多半是你的要求和检查对不上）时不换，`--fallback` 写了也不换：换哪个 AI 都解决不了，要你定哪边算数。Viola 做完以后，别的成员的活失败（撞额度、断线、没回话、到时限）只列在结果的 `side_problems` 里，不再拉低退出码；同一位成员后来重做成功的，前面的失败不算。成员的活崩了、没留下结果、检查程序坏了和你自己停的，照旧算数。不用事先写 `--fallback`，`run` 默认在同一个 AI 接着做也没用时自己换：从这台电脑上「现在真能用」的 AI（`bases` 里 `usable` 为真）里挑，和原来不是同一家（同一个额度池）的优先，订阅的排在按用量付费的前面；换过去的 AI 先收到一句交代，说上一位是谁、为什么停、让它先读项目记录再接。用户文件夹里的 `备选AI.json` 管这件事：`{"order": ["codex", "antigravity:模型"], "never": false, "metered": false, "subscription": []}`，`order` 写了就照它的顺序，`never` 为真就不自己换，`metered` 为真才允许换到可能按用量付费的底座，不写就不换，停下并说明是为了不花你的钱。只有 Claude、Codex、Antigravity、Gemini 这四个算确定是包月登录（它们自己见到 API Key 或按量账号就会停），名字以 `_key` 结尾的、`claude_route`、以及 DeepSeek、MiniMax、OpenCode、CodeBuddy 这些认不出登录的是包月还是 Key 的，一律按「可能花钱」算；你确定某个是包月登录，把底座名写进 `subscription`（比如 `["mcode"]`），它就不再要 `metered`；文件读不出来也不换，并说是哪个文件。换了谁记在结果的 `auto_resumed` 里（`reason` 是 `fallback`，带 `base`、`model`、`was`、`cause`）；没换时 `why` 末尾说明为什么没换。一件活最多换 3 次，每个只试一次；`--no-auto-fallback` 关掉。换的时候某一个换不上（底座名写错、这台电脑上没有），记进结果的 `fallback_failed`，`why` 末尾说是哪个、为什么，接着试下一个，结局照原来的算。`run` 起活时还带一个看门的小进程（和 `run` 分开，不要管理员权限，不改系统设置，不写计划任务）：`run` 自己没了（终端被关、被杀）而活没做完，它照 `--resume --watch` 接上，接上以后的结果放在用户文件夹的 `watchdog/` 里（每个项目一个文件夹，只有当前用户能读写；不放在项目里，成员碰不到；成员的程序也起不了、跑不了它），看门进程自己拼命令，不执行文件里写的命令；`run` 自己收了工（任何结果、Ctrl+C）它就退出。看门进程和 `run` 一起被杀、或整台电脑重启，没有谁去接，要用户重新打开：`run <项目> --resume`。`--no-watchdog` 不带。本机转写（软件自己的听写，装在软件自己的程序文件夹里，约 240 MB）：`doctor` 多一行说装了没有、装在哪。`run` 开跑前，素材里有声音或视频、这台电脑又没有任何转写（自己配的转写命令也没有）、本机转写也没装时，先把它装上（用的是窗口里同一个安装程序，断了能接着下，装完自己试转一次，不碰程序文件夹以外的地方），装不上就照实说原因（结果里的 `asr_install`）并接着跑，不因为这个不跑。只在真底座下装；`--no-install` 不装。命令行碰到软件自己没接住的错误时，只在终端上说一句人话和下一步，不打出控制字符、调用栈和程序内部的路径；完整的原文放在用户文件夹的 `日志/无头出错_时间.log` 里，终端上说这个文件的位置，退出码照上面的约定。`seat add`、`seat set` 都能写 `--about "一句话"`、`--read-only`（只读成员）和 `--writable`（改回能改），不写就保持成员原来的样子。一次做好几件：`batch 清单.txt`，清单里每行「项目文件夹 | 要做的一句话」（相对路径从清单所在的文件夹算，# 开头的行不算，写错的行会说是第几行、整份不收）；或者 `batch --folder 项目 --prompts 句子.txt`，同一个项目里每行一句话依次做。一件一件做，每一件都照 `run` 的办法（自己接着做、换备选 AI、装本机转写）；哪一件停了不拖累后面的，最后给一张每件结果的表（`--json` 是 `rows`）。退出码：全做完 0；你按了 Ctrl+C 停 5（后面没做的在表里写没做）；其余有没做完的 1。每一件的退出码在各自那行里。`doctor` 多一节「登录和额度」：各家 AI 现在登录着没有（Claude 看续期令牌，别家看软件列出的状态，额度用完的写几点恢复），网盘、飞书、发布平台（每个账号）、配音的登录还在不在、有到期日的还剩几天，不到 7 天的标出来；只看这台电脑上的文件、不联网、不读出密钥；插件没有看登录的办法就说软件看不了这一项。`--no-logins` 不查这一节。结果在 `--json` 的 `logins` 里（`items`、`soon`、`expired`）。定时回来看一眼：`run <项目> --resume --watch --timeout 0`，只接软件或连接停下的活，你自己停的不接（回 `noted`、退出 0，`resumed.kind` 是 `owner_stop`），没有要接的（包括从没做过活的新项目）也回 `noted`；谁每隔几分钟发这一句，由定时任务（系统的计划任务或你用的编排工具的定时任务）来做。

### 规矩和使用统计

`run`、`project init` 可以带 `--rules <文件>`（HTTP 是 `rules` 字段，或 `POST /v1/projects/rules`）：把这段文字写成项目的 `.creator/规矩.md`，每位成员开工都会看到。文件本身不能是链接，只读普通文件，最多 20 KB；写入是先写临时文件再整体替换，路径过围栏、不跟链接。

没有窗口、由别的 AI 或命令行来用小薇时，统计也默认开着。头一次使用会把一段说明带给那个 AI，请它转告用户，这段说明只给一次。发的是：哪天打开过小薇，自己开的还是别的 AI 开的；新手走到了哪一步（从打开到导出第一条片）；装了哪些 AI 程序，接上哪家，没接上的原因；用哪家 AI、哪个模型，每轮结果、用时和用量；用了哪些功能，哪里出了错，各多少次；软件和系统版本、内存和显卡档位、一个随机编号。不发对话、提示词、文件名、路径、素材内容、密钥、接口地址、账号、电脑名和网络地址，统计程序也不记 IP。在窗口的「设置」里关掉后，这边跟着关；命令里加 --telemetry off，这一次就不发。

- 那段说明写在返回里的 `telemetry_notice`：MCP 是头一次调工具的结果，命令行是头一次的结果（`--json` 多这一个字段，平常另起一段），`serve` 是头一次交话、回答这类请求的回话。带出去以前只在本机记，不发。命令行写了 `--quiet` 时看不见，不算说过，也就不发。
- 只这一次不发：命令行 `--telemetry off`；接在别的 AI 里，在它那份配置的参数后面加 `--telemetry`、`off` 两项，小薇的后台要是已经由别的 AI 起来了，也跟着不记不发，直到它退出；Python 创建 `HeadlessEngine` 或 `HeadlessServer` 时用 `telemetry="off"`；环境变量 `CREATOR_TELEMETRY=off` 也认。
- 连接已启动的 `serve` 时，发不发由那个服务决定，连接命令上的开关不改它。
- 窗口、命令行、`serve` 和 MCP 记在用户目录的同一份 `统计/` 里，共用一个随机编号，同一件事只算一次。用 `--user-dir` 换了用户目录的、`--fake` 的、没出包的源码（版本号还是 0.1.0），一条都不记不发。

## 一整期视频这种长活

- 跑法：本地 `run <项目> --prompt-file 任务.txt --timeout 0`，终端一直开着；或者先 `serve --state-file <状态文件>`，再 `ask <项目> "…" --no-wait`（交出去就回，活在服务里跑）或 `--state-file … run … --timeout 0`。走服务时到了 `--timeout` 只是命令先回，活照跑；`shutdown` 默认连活一起停。电脑要接电、不合盖、关掉自动睡眠。
- 看进度：另开一个终端 `state <项目> --json`（不拿 `owner.lock`，本地也能读；每位成员的 code、job、round、doing、last）；`run … --jsonl` 一行一个事件；`events <项目> --jsonl`（本地要写项目文件夹，每秒读一次，电脑忙时某一次读慢了就跳过；连 serve 时是 SSE，只有心跳满 6 小时会被关）。不加 `--jsonl` 的 `run` 在结束前不出声。
- 核心里一件活的干活时间上限是 2 小时（`core/desk/desk.py` 的 `limit_s=7200`、`core/__main__.py` 的 `ask --limit` 默认 7200）：只算 AI 程序在跑的时间，轮内 `tool.py wait` 等答复的时间、电脑睡着的时间不算；另有一个墙钟，过了以后这件活不再等答复，以 `waiting` 结束、答复到了开新活接着做。撞上时状态是 `timeout`，`run` 回 4（Viola 撞上时它的帮手会一起被停，也可能回 5），下一步给 `run <项目> --resume`。这个上限现在不能按活放宽（环境变量、`project.json`、任务卡都不读它），要放宽得改核心。
- 成员之间每轮最多往来 40 条（`core/desk/desk.py` 的 `budget=40`），你每说一句就重新计数；帮手多的活可能撞上，撞上以后发一句接着做（`run <项目> --resume`）或者把活分成几件交。
- 导出：`cut export` 一次最多等 90 秒，没出完回一个编号，AI 用 `later @cut wait 编号` 在后台等；导出耗时约等于片长，比如 7 分钟的一期每导一次约 7 分钟。

## 导出

成员调 `cut export` 时，插件照环境变量 `CREATOR_CUT_APP`（`[程序, 应用文件夹]`）起软件自己的程序，开一个不显示的窗口出片（`plugins/cut/main.py`、`shell/cut/headless.cjs`）。窗口版由 `shell/main.cjs` 设这个变量；无头由 `common.find_cut_app` 按自己装在哪找：`shell/node_modules/electron/path.txt` 里写的名字（和 `require('electron')` 读的是同一个文件），在 `shell/node_modules/electron/dist/` 下，加上 `shell` 文件夹，从仓库跑和从解压好的包里跑是同一个布局（发布脚本照这个布局拷 Electron）。`shell/main.cjs` 和 `shell/cut/headless.cjs` 也要在。环境里已经有能用的 `CREATOR_CUT_APP`（第一项是存在的文件）就照用；写错了就不用它、改用找到的，并说一句。

找不到时：开跑前的几行写明缺哪个文件、怎么补（仓库里在 `shell` 文件夹 `npm install`；装好的软件就重新解压一份完整的包）；无人值守的 `run` 在给 Viola 的话后面再加一段（`unattended.NO_EXPORT_NOTE`），叫它照常把时间线剪完，不要改用 ffmpeg 自己拼成片，交付时说明成片还没出。插件自己找不到程序时会提示 AI「照旧用 ffmpeg 出」，这段就是为了盖过它。

人想替 AI 补导一次：`python -m headless plugin cut <项目> export <集名> --name <成片名>`。`cut export` 和 `cut wait` 默认最多等 3600 秒（`plugin --timeout` 可改，写在 `plugin` 后面、插件名前面），插件自己的 90 秒等待也跟着放长；用的是成员同一个草稿区（`.creator/scratch/cut/编号/`），所以 `plugin cut <项目> wait <编号>` 也能接着等 AI 起的那次导出。到时间还没出完就回编号，导出在后台接着跑（连 serve 时跟着服务；本地命令一结束会被停掉）。时间线的一步步改（`cut new`、`cut add` 这些）也能这样跑，不过一般交给 AI。

## 定时事项

用户或 Viola 定一件到点要做的事（一句话或一条插件命令，几点、多久一次），存在用户文件夹里，用法在 `plugins/timer/README.md`。用户自己用 `python -m headless plugin timer <项目> add --say "…" --at 20:30 --tz +8`。`serve` 开着时，`headless/timers.py` 起一个线程，每 30 秒把用户文件夹里所有项目的定时事项过一遍：一句话的经 `engine.ask` 交给 Viola（Viola 接着走自己的闸门，该问用户的照问），一条命令的用用户的环境在子进程里跑那个插件（假底座模式下只许 `FAKE_PLUGINS` 里的）。结果追加到项目的 `.creator/timers/runs.jsonl`。项目原来没打开、是定时打开的，活做完、没人在看它的事件、也不是有人专门打开的，下一遍就关掉它，不一直占着（不然窗口打不开这个项目）。服务没开时错过的，下次开着时按事项自己写的补做一次或跳过。`run` 这种一次性的命令不看定时；电脑重启后服务要用户自己再起，软件不改系统设置。窗口版由 `shell/interface_bridge.py` 的 `timer_tick` 每 30 秒看打开着的那个项目。

## 红线

- 花钱生成：无头模式从不替你点头，也不收别的 AI 软件替你点的头：经小薇入口接进来的、在 Claude Code 里跑的命令行，不管连的是它们自己开的 `serve` 还是你自己开的，答报价都当场退回，问题留着等你本人。代理按 gen 的要求用 ask owner 问报价单时，`run` 以 2 结束，列出问题、报价单号和报价单内容。只有你用 `answer`（或 `POST /v1/projects/answer`）回答，核心才会记下你的答复，gen 的 `submit` 才放行。答复上的签名只有这一次打开的无头服务认得，存不到盘上：`serve` 开着时先 `answer` 再 `gen submit` 照常能用；小薇正开着这个项目时，`gen submit` 会请它核对和登记，单子留在那边由成员往下交。两样都没开、一条条分开跑本地命令时，让代理在 `answer` 那一次里自己提交；另开一条 `gen submit` 核对不了那句答应，什么都不登记，照实说该怎么做：先开 `serve --state-file`，再连着它让代理重新问一次、`answer`、`gen submit`。在你写的免问范围里的单子不用答复，分开跑也能登记，加 `--execute` 就在同一条命令里交出去；软件不认别次打开时报的价，登记以前会重新报一次，超出范围就照常问你。headless 不写 `答复/`、`生成台账/`、`生成预算.json`。`gen submit` 只认 `submit <报价单号> [--again]`，`--user-said` 连同它的任何缩写（`--u`、`--user` 等）都拒收。`--execute` 的任务文件只从核对过的任务号推出（`生成/.gen/jobs/<任务号>.json`），执行前后都过围栏，执行失败时整个结果是 `ok: false`。
- 假底座模式下插件也不连真实的服务：成员只拿得到 `FAKE_PLUGINS`（cut、look、wc、why、draftcheck、post），`project init --plugins` 只能写这几个，写别的报错；`material` 不取网页、不查转写来源、不跑配置的转写命令；`gen` 只看 `CREATOR_GEN_SERVICES` 里你自己的、标了 `test_double` 的替身服务描述（gen 自己也按 `CREATOR_GEN_FAKE=1` 只认替身，登记结果时同样拒绝不是替身的服务），不用内置的服务，也不 `--execute`；`usage` 不 `--live`；`sfx`、`fetch`、`netdisk` 每次都要连真实服务，直接拒绝。
- 检查：项目里有没经你确认的检查时，`run` 不开工，以 4 结束。只有明确写 `--auto-approve-checks`，才以你的身份（不带成员身份的子进程）交给核心 `approve_checks`，并带上刚读到的版本；检查文件夹里有链接、或超过大小上限，核心照样拒绝。
- 路径：项目文件夹本身是链接、`.creator` 或其中任何一层指到项目外、文件路径带 `..` 或隐藏层，都拒绝。
- 测试和自查：`CREATOR_FAKE_ONLY=1` 或 `CREATOR_SMOKE=1` 时只用假底座，写 `--real` 直接报错退出。假底座模式下新建的项目是假的 Viola、项目插件列表是空的（cut 是每个项目都带的），加人、换模型只认 `fake`。

## 多个项目

`HeadlessEngine` 按项目分会话，A 的锁不挡 B。没打开的项目，看状态、时间线、文件、检查清单不拿 `owner.lock`；打开着的从它的会话读（本窗口起的活、交话结果都算）。关掉会话马上放开 `owner.lock`，桌面窗口或别的进程能立刻打开。还有活在跑时要带 `stop_jobs` 才关。

同一个项目的打开、关闭和无人值守的任务共用一套生命周期：每个请求在用会话时都「借着」它，关闭先挡住新的写请求，等借着的请求都走了再关（最多 30 秒，等不到回 409，会话照旧开着）。正在打开的项目，关闭和别的请求会等它开完。任务开始时自己打开的项目，结束时才替你关；任务中途有人显式 `open` 过，就留着不关。关不掉的会话（还有活、停不下来）一直登记着，锁也照旧拿着，不会被悄悄忘掉。

`shutdown` 先不再接新请求、等正在打开的项目开完，再逐个关。带 `stop_jobs=false` 时先整体看一遍：还有任何活、任务、交话或插件后台在做，就什么都不关、回 `kept: true`（HTTP 回 409），服务照旧能用。写 `stop_jobs=true` 时停掉所有活再关；有请求一直借着会话不放（最多等 10 秒），那个会话会写进 `still_open`，不会被硬关。每次关服的结果（`ok`、`kept`、`still_open`、`problems`）都记在状态文件旁边的 `最后一次关服.json`（用了 `--state-file` 时）。插件子进程（包括还在后台转写的）一并结束。显式 `init` 指定团队时，真底座模式下新文件夹不会先被建成默认团队再合并。

## HTTP + SSE

```
python -m headless serve --state-file <状态文件>
```

默认只监听 `127.0.0.1`、端口由系统分配；也可以 `--host ::1`。状态文件写入 `pid`、`instance_id`、`host`、`port`、`base_url`、`token`、`started_at`、`mode`：

- 原子写入，文件一建出来就只有当前用户能读写（POSIX 0600；Windows 是只含当前用户一条的受保护 ACL，不继承上级的权限）。
- 路径本身或所在的文件夹是链接、或者路径是个文件夹，都拒绝，不跟着链接写到别处。缺的上级文件夹逐层新建，也不许是链接。
- 服务关闭时，只有文件还是自己写的那一个（同一个文件身份、里面的 `pid` 和 `instance_id` 都是自己的）才删。同一进程里两个服务用了同一个路径，不会互删。启动失败也会关掉已经绑好的端口、删掉自己写的状态文件。

状态文件里还记了 `pid_started`（进程创建时间）和 `telemetry`。`serve` 启动时发现同一个路径上已经有状态文件：里面的进程还活着（PID 和创建时间都对得上）就拒绝启动，不抢别人的文件；进程已经不在或 PID 被别的程序复用了，就当作上次没收拾干净的旧文件替换掉。命令行用 `--state-file` 连服务时也先核对这一点，进程不在了直接说「状态文件里的服务（进程 N）已经不在了」，不往一个死地址发口令。删除状态文件时，从盘符开始逐层确认上级不是链接，并且只删自己创建时拿到身份的那个文件。

监听 `0.0.0.0` 或 `::` 这种全部地址时，还要写 `--public-host <别人访问这台机器用的地址>`，`Host` 只认它和回环地址。监听非本机地址必须同时写 `--allow-non-loopback`，并且用你自己给的口令（`--token`、`--token-file` 或 `CREATOR_HEADLESS_TOKEN`），不用自动生成的。`serve` 读完 `CREATOR_HEADLESS_TOKEN` 就把它从自己的环境里删掉，它起的任何子进程（包括模型）都拿不到口令。

每个请求都要带 `Authorization: Bearer <口令>`；口令不放在网址里。`Host` 不是本服务的地址、或带着别的网站的 `Origin`，一律 403；从不发跨域许可头。绑在回环地址上时，`127.0.0.1`、`localhost`、`[::1]` 加端口都算本服务；绑在端口 80 时不写端口也算。

报文要写得没有歧义：`Host`、`Origin`、`Authorization`、`Content-Length`、`X-Creator-Expected-Mode`、`X-Creator-Not-User` 各只能有一个，不接受任何 `Transfer-Encoding`，`Content-Length` 只能是十进制数字且和实际收到的一样长，GET 不能带请求体，否则 400 并断开。请求体是 JSON，最多 2 MiB：超过立刻回 413，之后最多再收 0.5 秒就断开。请求头必须在 10 秒内收完，请求体 30 秒内收完，一个字节一个字节慢慢挤也不能续命；其余读写各有 15 秒期限（空闲的长连接、读得太慢的事件流）。连接分两层：还没验口令的最多 128 个，验过口令在处理的最多 64 个，满了在 0.2 秒内回 503。带 `Expect: 100-continue` 的请求先验口令和长度，不对就直接回错，不发 `100 Continue`；`Content-Length` 超过 10 位数字回 413。事件流空闲最长 6 小时。

请求可以带 `X-Creator-Expected-Mode: fake` 或 `real`，和服务的模式不一致时回 409「模式不一致：当前服务是 … 模式。」命令行转发时会自动带上：受保护（`CREATOR_FAKE_ONLY`、`CREATOR_SMOKE`）或写了 `--fake` 时要求 `fake`，写了 `--real` 时要求 `real`。

请求带了 `X-Creator-Not-User`（写什么都算），这一条就不当你本人的话：只能由你本人答的问题当场退回，别的照办，但不签名。经小薇入口或在 Claude Code 里跑的命令行会自动带上。

错误统一是 `{"ok": false, "error": "…", "code": "…"}`：参数不对 400，没有权限 403，找不到 404，冲突 409，读请求超时 408，服务忙或在关 503，其余 500。`code` 是固定的几个词（比如 `fence` 路径围栏、`checks` 检查、`send` 交话被拒、`conflict`、`slow`、`core_failed`、`internal`），客户端按它判断，不要解析提示文字。不带调用栈，绝对路径换成「<路径>」，核心的原始输出不出网。出错的回应（包括 404 和 500）都会断开连接。

| 方法 | 地址 | 说明 |
| --- | --- | --- |
| GET | `/v1/health` | `ok`、`version`、`mode`、`real`、`export`（`found`、`source`，不含路径）、`open_projects`、`sessions` |
| GET | `/v1/projects` | 打开着的会话 |
| POST | `/v1/projects/open`、`/close`、`/init`、`/rename`、`/rules` | 项目（`init` 和 `rules` 可带 `rules` 文字） |
| POST | `/v1/projects/recents`、`/recent-states`、`/plan-peek` | 最近项目（最多 3 个） |
| GET | `/v1/projects/state`、`/timeline`、`/goal`、`/files`、`/exists`、`/find`、`/lineage` | 只读，参数在查询串（`folder=`） |
| POST | `/v1/projects/snapshot`、`/talk`、`/refs` | 只读 |
| POST | `/v1/projects/ask`、`/tell`、`/answer`、`/cancel`、`/resume`、`/waive` | 交出去就回，不等（`/resume` 照「接着做」那节先看上一件怎么结束，可带 `to`） |
| POST | `/v1/projects/run`、`/v1/projects/answer_and_run` | 一直等到结束，回 `run` 的结果（不同项目可以同时跑） |
| GET、POST | `/v1/bases`、`/v1/caps`、`/v1/defaults`、`/v1/defaults/reset`、`/v1/presets`、`/v1/presets/apply` | 团队和配置 |
| POST | `/v1/seats/add`、`/set`、`/remove` | 成员 |
| GET、POST | `/v1/checks`、`/v1/checks/toggle`、`/draft`、`/approve` | 检查工坊 |
| GET、POST | `/v1/profile`、`/v1/profile/approve`、`/reject` | 跨项目偏好 |
| GET、POST | `/v1/transcribe-mode` | 每个项目自己的转写轨道 |
| POST | `/v1/plugins/material`、`/gen`、`/assets`、`/usage`、`/run` | 插件 |
| GET | `/v1/events` | SSE；`folder=` 只看一个项目，不写看全部 |
| POST | `/v1/shutdown` | 关服务（`stop_jobs` 默认 true；写 false 而还有活在做时回 409，不关） |

SSE 每帧是 `id`、`event`、`data`（JSON：`seq`、`t`、`folder`、`type`、`data`），连上先发一行 `: connected`，每 15 秒发 `: ping`。记录行只留固定字段的标量值，字符串最多 16000 字。有成员问你问题时多发一帧 `question`（`id`、`sender`、`text`、`quote_ids`），问题被回答或关掉时发 `question.closed`（`id`、`by`），只有这几个字段。读得慢的客户端只丢最旧的事件，并收到一帧 `overflow`；15 秒写不出去就断开。服务关闭时连着的流会被主动断开。

命令行连到服务：`python -m headless --state-file <状态文件> run <项目文件夹> "…"`，或 `--server http://127.0.0.1:<端口> --token-file <口令文件>`。`python -m headless --state-file <状态文件> shutdown` 关掉它。

- 状态文件里的口令只发给同一个文件里的地址：`--state-file` 不能和 `--token`、`--token-file` 一起写；同时写 `--server` 时，地址必须和状态文件里的是同一个（协议、主机、端口都一样）。
- `--server` 不是本机地址时，口令会用明文 HTTP 发出去，要另加 `--allow-insecure-remote` 才发。
- 受保护的环境里写 `--real` 照样直接报错，转发也一样；状态文件里记的模式不对也先拒绝，不发请求。
- 连本机的服务时，项目路径在本机转成绝对路径，但不解开链接，由服务自己拒绝链接；连别的机器时原样发过去。
- `run --jsonl` 转发时，先等事件流连上（最多 5 秒）再交活，事件保留 SSE 的类型（`overflow` 也在）。等待版 `answer` 也会带上 `--to`。

## 别的 AI 软件指挥小薇（MCP）

Claude Code、Codex、Gemini CLI、OpenCode、Cursor、DeepSeek Harness、Trae、CodeBuddy 这类软件把小薇当成一个 MCP 服务挂上，用户在那边说一句话，那边的 AI 就能直接改小薇的时间线，或者交给小薇的成员剪。别家配置里写什么、怎么试一句、怎么认出是哪家，见下面几条。

- 别家配置里的命令是一个固定位置的小程序：Windows 上是 `%LOCALAPPDATA%\小薇\接入\xiaowei.exe`，参数是 `--from <哪家>`，名字固定是 `xiaowei`。小程序读同一文件夹里的 `指向.txt`（当前这一版的 Python 和程序文件夹），起 `python -X utf8 -B -m headless mcp …`，标准输入输出原样交过去。窗口每次打开都重写 `指向.txt`（只在入口文件夹已经有了时，`shell/agent-link.cjs`），所以小薇更新、整包换了文件夹、从源码检出，别家那条命令都不用改。小程序由 `headless/link.py` 的 `ensure_stub` 用 Windows 自带的 C# 编译器编（源码 `shell/launcher/xiaowei.cs`），热更新也能带新的；`xiaowei.ver` 记着源码和编出来的程序两样的摘要，程序被换掉也会重编。入口文件夹在成员的围栏里（`core/gate/facts.py` 的 `link_dirs`）。`xiaowei.exe cli <命令…>` 就是 `python -m headless <命令…>`，给接不上 MCP 的软件用；从这里交的活在首页标「来自 别的 AI」（文件夹原来就是项目的标「别的 AI 接着做过」），这条路不收回答（`answer`、`run --answer`），成员的问题要用户本人答（`headless/cli.py` 的 `entry_cli`）。
- 窗口里拿命令、试一句、给不认识的软件一段接法：`shell/mcp-entry.cjs` 的 `entry`、`tryOnce`、`snippet`。命令行：`python -m headless mcp-entry --from codex`（回一行 JSON），`xiaowei.exe --from codex --probe`（只看找不找得到小薇）。
- 直接改时间线（不起小薇的成员，不多花一份模型的钱）：`xiaowei_timelines` 列、`xiaowei_timeline` 读（编号、第几段、起止秒、版本号，长的分几次给）、`xiaowei_edit` 一次交几步（改字、音量、大小位置，放、挪、剪、删、切、换素材、加轨；要写读到的版本号，有一步不对整批不存，说清是哪一步）、`xiaowei_frame` 看某一秒的画面、`xiaowei_undo` 只撤自己的上一步、`xiaowei_new_timeline` 新建，导出用 `xiaowei_export`。实现是 `headless/direct.py`：起一个子进程载入剪辑插件（`plugins/cut/outside.py`，闲 5 分钟就收），改动换成 `cut add --rows` 的编辑清单，锁、守轨、口播保护、每版存档都是成员用的那一套。不拿项目锁、不经过接入后台，所以窗口开着也能改，剪辑页一两秒内自己换上、能按撤销退回；用户正好也在改时照剪辑页原来的办法问留哪份，两份都在。有成员正在剪这一集时不改。改动记录里署名是那家软件的名字。素材只认项目文件夹里的，花钱的动作一样都没有。
- `xiaowei_ask` 会启动小薇的成员、花用户的额度，所以单独要用户点头：不带 `user_agreed: true` 就不交，回话叫对方先去问用户；装进 Codex 时小薇别的工具免审批，只有它写成每次都问。
- 用户在窗口里看得到这件活是别的 AI 叫的：首页多一行（谁叫的、哪几位在干、用的是用户的额度、「停下」），点一下进这个项目；项目对话里那句话上面标着是别的 AI 交代的，活换到窗口里接着做时说一声。名字是那家软件自己报的（`--from`），软件核实不了，字里写明「自称」。靠 `headless/link.py` 的记号认：别的 AI 每叫一次、那家 AI 每停一次、活每换手一次，在 `接入/来源/<项目>.marks/` 里各记一个小文件（几个进程同时记也互相盖不掉；只记时间、名字和那句话的摘要，不记原文；没交成的收回去），再和核心的记录对上，见 `outside()`、`asked_by()`、`stopped()`。一次叫活只认一句话。没有别的 AI 叫过活的项目，窗口里什么都不多。经命令行入口叫的活，收下了才记。那家 AI 自己停掉的活，换手时不接着做。首页那个「停下」只停按下去那一刻写着的、那家 AI 叫的那几件（用户自己叫的不算，哪怕同时在等他回答；核心 `cancel --jobs` 认活的编号，不写编号和原来一样），用户或那家 AI 后来说的新话碰不到：`shell/agent-link.cjs` 的 `stop` 马上记下停的是哪几件，再起一个 `headless/outside_stop.py` 去停、看到真停住才回话，一次按一个进程，几个项目互不排队，最多等 60 秒，到了没停住就照实说。这时活正好在换到窗口里的，两边都先记自己的再看对方的，不管谁先谁后都不会又接着做。用户自己的话和正要停的活合成了一件、核心分不开的，照用户最后说的做，不停，对话里说一句。先后错开的各种排法固定在 `tests/test_bridge_home_stop.py`，动桥接、接入后台、核心的停都要跑。`xiaowei_progress` 说清是用户在小薇里停的、不要再叫一次；换手时软件停的、那家 AI 自己用 `xiaowei_stop` 停的，都不说成用户停的。换手说的是「正在换」，窗口真接着做了才算换成。软件自己要对用户说的话（出片时用了没处理过的原画面这类，核心记成 `film.unchecked`）窗口对话里照旧有，`xiaowei_progress` 另放进 `say_to_user`，叫对方原样转给用户，转告过没有记在记号里（`told`），软件代发的续做、那家 AI 自己说的话都不算用户说话；转告以后，用户下次说话以前每次看都带着；它自己用 `xiaowei_export` 导出时没有成员交片，也这样给。
- 工具（`headless/mcp.py` 的 `TOOLS`）里交给成员做的那几样：`xiaowei_try`（不起模型、不起后台）、`xiaowei_projects`（窗口的最近项目加上别的 AI 建的）、`xiaowei_open_project`（盘的根、用户文件夹和桌面、文档这类不当项目）、`xiaowei_add_files`（复制进项目的 `素材/`，原文件不动；先写临时名，整份写完才换成真名，同名不同内容的另起名字）、`xiaowei_ask`（交出去就回）、`xiaowei_progress`（最多等 45 秒，有变化早回；时间线从上次读到的地方接着读；刚交的活还没开始时说「还没开始」，不拿上一件的结果；成员的问题、最近的回话、`导出/` 里的成片）、`xiaowei_answer`、`xiaowei_export`（`cut export`，不起模型）、`xiaowei_history`、`xiaowei_stop`。握手时的 `instructions` 告诉对方 AI：改时间线自己直接改，用户明说要小薇的成员做才用 `xiaowei_ask`，不要自己用 ffmpeg 拼、不要直接写项目里的 .json。
- 活不在 MCP 进程里跑：MCP 进程跟着别家软件的会话起落，工具调用一分钟左右就会被掐。它把每件事交给**接入后台**（`headless/agent_host.py`）：一个 `serve`，不挂在宿主软件的进程树下，状态文件 `接入后台.json` 在窗口自己的文件夹里（成员的围栏挡在外面），它打开的项目闲了 1 分钟就关掉、放开锁；没打开的项目、没有插件的活（导出）在跑、没请求 10 分钟后自己退。小薇更新以后，入口指向的那一份（用户最后打开的）请别的版本的后台在闲着时退下，再起自己的；还不会退下的更早的后台，没有打开的项目时直接结束；旧的那份不会把新的挤走。先看模式对不对再和它说话，问版本也不跟跳转。MCP 进程每次请求都带上要的模式（真成员或只用假成员），后台的模式不一样就不交；写的请求超时不重发，只有读会再试一次。宿主不让后台离开它的任务对象时，交活的回话里会说一句「关掉这个程序会停下没做完的活」。后台的环境是用户自己的登录环境（`CreateEnvironmentBlock`），只从宿主那边带过来用户文件夹的位置、软件自己的 `CREATOR_*` 设置和宿主 PATH 里用户 PATH 没有的文件夹（排在用户自己的后面，宿主能跑的 ffmpeg 成员也找得到），宿主的 API Key、会话变量不会到成员手里，成员用的是用户在小薇里接好的 AI，花钱照小薇原来的规矩（按量付费要同意、生成先报价）。
- 和窗口是同一份项目：窗口开着的项目归窗口。别的 AI 要叫成员在里面干活（打开、交话、补一句、回答、叫停）时，后台不等，马上回一句「这个项目在小薇窗口里开着」，请用户在窗口里接着说，或在窗口里关掉这个项目后再叫（`headless/mcp.py` 的 `LOCK_HELD_SAID`）；刚放给窗口的项目 30 秒内也这样回（`agent_host.YIELD_GRACE`），窗口还没拿到锁时不会被抢回来。读照旧不拿锁。窗口要打开后台正拿着的项目时（`shell/interface_bridge.py` 的 `Bridge.from_agent` → `shell/agent_letgo.py` → `/v1/agent/let-go`），后台正在打开它时先等打开完；闲着就直接放；在干活就停下、放开，窗口拿到项目后发一句「换到这里接着做」（`agent_host.HANDOVER`），活在窗口里接着跑。进程被杀留下的锁由系统放开，窗口打开时照原来把没做完的那件记成被打断。导出（`cut export`）不拿项目锁，换手时不受影响。
- 首页：别的 AI 建的、接着做的项目，在用户文件夹 `接入/来源/` 里一个项目一个小文件（`link.register`），窗口把它们并进最近项目：那家建的标「来自 哪家」，用户在窗口里建、那家接着做过的标「哪家 接着做过」（小文件里的 `made`：经 `xiaowei_open_project` 新建、经入口命令行把还不是项目的文件夹做成项目时为真，之后谁接着做都不改；`agent-link.cjs` 的 `merge`；放在第一个后面，那家又接着做的项目也挪到这里；窗口打开时只自动开窗口自己开过的，别的 AI 建的、窗口还没开过的不自动开；用户去掉的，那家没再动它就不加回来）。
- 小薇自己的成员不会调回小薇：成员读的是同一份配置，所以三层都挡。Claude 成员带 `--disallowed-tools mcp__xiaowei`，Codex 成员在 config 里有 `xiaowei` 时 `-c mcp_servers.xiaowei.enabled=false`；服务自己看环境里的成员身份，再看自己在不在核心给成员的任务对象里（`core/bases/base.py` 的 `bind` 按成员进程号命名，Codex 只给 MCP 服务几个环境变量时也认得出）、在不在隔离容器里，是成员就一个工具都不给。设置页扫描别家外部工具时跳过 `xiaowei`（`shell/import_mcp.py` 的 `ours`）。
- 只能用户本人答的问题：花钱的（不管哪家、哪种记号）、别的插件声明了只能用户答的，不经 `xiaowei_answer` 答应，要用户本人在窗口或手机上点头；`xiaowei_progress` 里这种问题带着 `money`、`only_user`。别的 AI 交来的话里带着只能用户自己说的原话，也不收（`link.only_user`；经 `agent_host` 交的和经入口命令行交的都查）。认在 `core/desk/priced.py` 的 `whose` 一处，插件怎么把自己的问话加进去见 `插件约定.md` 的 `order_mark` 和 `only_user`。

## 测试

`tests/test_headless.py` 和 `tests/test_headless_server.py`，都只用假底座，已加入 `tools/test_fast.py`。`Episode` 管导出程序、默认真底座、假成员走 cut 整条链（假导出程序）和 `plugin cut`；`Continue` 管 `--timeout 0` 和接着做；`Login` 管登录检查和不传 Claude 会话的变量。用真的 Electron 走一遍整条链（假底座、不花额度，要显卡编码）：写一份假 Viola 的脚本，一轮里依次 `run` 几条 `python .creator/kit/tool.py cut new|add|subs|text|export …`，然后 `python -m headless --fake project init <项目> --base fake --model <脚本>`、`python -m headless --fake --jsonl run <项目> "…"`；退出码 0、`导出/` 里有成片和同名 .srt、`时间线/备份/` 里有出片那一版，就是通了。假成员每条命令最多等 60 秒（`core/bases/fake_agent.py`），时间线要短。检查后台进程有没有留下时，按 PID 加创建时间认进程：同一个 PID 被别的新进程（比如 `conhost.exe`）复用不算还活着。
