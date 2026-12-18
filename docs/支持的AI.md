# 小薇支持哪些 AI

这张表由 `presets/ai_support.json` 生成（`python -B -m tools.ai_support`），是「支持哪些 AI」的唯一出处。「验到哪一步」分五级：没验过、装得上、说得了话、调得了工具、做完一件真活。按用的人多少排，国内创作者为主。

没列在这里、但会说 ACP 的程序，写一张接入单就能接，见 `docs/接入新的AI.md`。

## 能当成员的 AI 程序

| 名字 | 哪家 | 国内国外 | 是什么 | 怎么接 | 接上没有 | 验到哪一步 | 依据 | 差什么 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Claude Code | Anthropic | 国外 | Anthropic 的命令行 AI 程序，用 Claude 订阅登录，也能用国内几家兼容 Anthropic 接口的 Key 跑国产模型 | 软件里有专门的底座；底座 `claude`、`claude_route`；ACP 转接包 @agentclientprotocol/claude-agent-acp | 已接 | 做完一件真活 | 能做完整件剪辑活，执行前钩子可用；也能走官方转接包 claude-agent-acp，走转接包时要在转接包里另外登录 |  |
| Codex CLI | OpenAI | 国外 | OpenAI 的命令行 AI 程序，用 ChatGPT 订阅登录 | 软件里有专门的底座；底座 `codex`；ACP 转接包 @agentclientprotocol/codex-acp（用户自己装了就能写接入单走通用接入） | 已接 | 做完一件真活 | 能做把短文稿做成字幕文件这类小活，读写文件正常；专门底座和官方转接包 codex-acp 走通用 ACP 都能用。走 ACP 时它自己的沙箱会挡软件的工具命令，它会换别的办法做完；PreToolUse 钩子在 exec 模式里不被调用，按不能先判处理 | 整件剪辑活还没验证；走 ACP 时它的沙箱调不了软件的工具命令 |
| DeepSeek（DeepSeek Harness） | 深度求索 | 国内 | DeepSeek 官方的命令行 AI 程序 dsh，填 DeepSeek 的 API Key；也能经 OpenCode 跑 | 软件里有专门的底座；底座 `dsh`、`dsh_key`；预设 `deepseek-api`；dsh acp 自带 ACP | 已接 | 做完一件真活 | 能做完整件剪辑活 |  |
| Kimi Code | 月之暗面 | 国内 | Kimi 官方的命令行 AI 程序，Kimi 会员登录或填 API Key | 软件里有专门的底座；底座 `kimi`、`kimi_key`；预设 `kimi-code`、`kimi-api`；kimi acp 自带 ACP | 已接 | 装得上 | 走通用 ACP 接入能建立会话、发话，往下干活要订阅里含 Kimi Code 的账号；专门的底座和完整流程还没验证 | 整件活还没验证 |
| Qwen Code | 阿里巴巴 | 国内 | 通义千问的命令行 AI 程序，通义账号或阿里云百炼的 Key | ACP 接入单（软件自带）；接入单 `presets/acp/qwen-code.json`；预设 `aliyun-coding`、`aliyun-api` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（qwen --acp），还没装上试过 | 还没装上试过，装上并登录后才能验；百炼的 Key 现在经 OpenCode、DeepSeek Harness 能用 |
| MiniMax Code | MiniMax | 国内 | MiniMax 官方的命令行 AI 程序 mcode，M Plan 登录或填 Key | 软件里有专门的底座；底座 `mcode`、`mcode_key`；预设 `minimax-plan`、`minimax-api`；mcode acp 自带 ACP | 已接 | 做完一件真活 | 能做完整件剪辑活；走通用 ACP 接入要先登录 mcode |  |
| Gemini CLI | Google | 国外 | Google 的命令行 AI 程序，Google 账号登录 | 软件里有专门的底座；底座 `gemini`；gemini --acp 自带 ACP | 已接 | 装得上 | 走通用 ACP 接入时，Google 不让个人账号用这个客户端 | Google 已不让个人账号用它，只剩企业账号能接 |
| Antigravity CLI | Google | 国外 | Google 的 agy 命令行，Google 账号登录，跑 Gemini 模型 | 软件里有专门的底座；底座 `antigravity`；agy acp 自带 ACP | 已接 | 做完一件真活 | 能做完整件剪辑活，走通用 ACP 也能用；真底座读文件会被它自己的会话规则拦下 |  |
| Cursor CLI | Cursor | 国外 | Cursor 的命令行程序，用 Cursor 订阅 | ACP 接入单（软件自带）；接入单 `presets/acp/cursor.json` | 有接入单，装上就能用 | 说得了话 | 走通用 ACP 接入能建立会话、发话，没付费的账号会被要求先加付款方式 | 有付费账号时的完整流程还没验证 |
| GitHub Copilot CLI | GitHub（微软） | 国外 | GitHub Copilot 的命令行程序，用 Copilot 订阅 | ACP 接入单（软件自带）；接入单 `presets/acp/github-copilot.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（copilot --acp），还没装上试过 | 还没装上试过 |
| CodeBuddy Code（WorkBuddy 同一家） | 腾讯 | 国内 | 腾讯的命令行 AI 程序，填 CodeBuddy 的 API Key。WorkBuddy 是同一家的桌面软件，不能直接当成员，要装 CodeBuddy Code | 软件里有专门的底座；底座 `codebuddy`、`codebuddy_key`；预设 `codebuddy`、`tencent-coding`；codebuddy --acp 自带 ACP | 已接 | 调得了工具 | 协议适配已对着本地模拟服务验过，还没有对真模型做端到端验证 | 还没有对真模型验证 |
| OpenCode | Anomaly（开源） | 国外 | 开源的命令行 AI 程序，列出几个名字标免费的模型（在这台电脑上真跑通一句才算能用），也能填各家的 Key | 软件里有专门的底座；底座 `opencode`、`opencode_key`；opencode acp 自带 ACP | 已接 | 做完一件真活 | 能做完整件剪辑活；走通用 ACP 接入能建立会话、换模型；标免费的模型不一定连得上（它自己的无界面模式也一样） | 免费那条路要用户自己敲命令装 |
| Qoder CLI | 阿里巴巴 | 国内 | 阿里 Qoder 的命令行程序（iFlow CLI 关停后官方建议迁到它） | ACP 接入单（软件自带）；接入单 `presets/acp/qoder.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（qodercli --acp），还没装上试过 | 还没装上试过 |
| Goose | Block（开源） | 国外 | 开源的 AI 程序，模型和 Key 在它自己的设置里配 | ACP 接入单（软件自带）；接入单 `presets/acp/goose.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（goose acp），还没装上试过 | 还没装上试过 |
| Kiro CLI | 亚马逊 | 国外 | 亚马逊 Kiro 的命令行程序 | ACP 接入单（软件自带）；接入单 `presets/acp/kiro.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（kiro-cli acp），还没装上试过 | 还没装上试过 |
| Grok Build | xAI | 国外 | xAI 的命令行 AI 程序 | ACP 接入单（软件自带）；接入单 `presets/acp/grok-build.json` | 有接入单，装上就能用 | 装得上 | 走通用 ACP 接入能建立连接，开对话要先登录 | 登录后的完整流程还没验证 |
| Junie | JetBrains | 国外 | JetBrains 的 AI 程序 | ACP 接入单（软件自带）；接入单 `presets/acp/junie.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（junie --acp=true），还没装上试过 | 还没装上试过 |
| Mistral Vibe | Mistral | 国外 | Mistral 的命令行 AI 程序 | ACP 接入单（软件自带）；接入单 `presets/acp/mistral-vibe.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（vibe-acp），还没装上试过 | 还没装上试过 |
| Cline CLI | Cline（开源） | 国外 | 开源的 AI 程序 | ACP 接入单（软件自带）；接入单 `presets/acp/cline.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（cline --acp），还没装上试过 | 还没装上试过 |
| Auggie CLI | Augment Code | 国外 | Augment Code 的命令行程序 | ACP 接入单（软件自带）；接入单 `presets/acp/auggie.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（auggie --acp），还没装上试过 | 还没装上试过 |
| Factory Droid | Factory | 国外 | Factory 的命令行 AI 程序 | ACP 接入单（软件自带）；接入单 `presets/acp/factory-droid.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写，还没装上试过 | 还没装上试过 |
| Devin CLI | Cognition | 国外 | Cognition 的命令行 AI 程序 | ACP 接入单（软件自带）；接入单 `presets/acp/devin.json` | 有接入单，装上就能用 | 没验过 | 接入单照 ACP 官方登记表写（devin acp），还没装上试过 | 还没装上试过 |
| iFlow CLI（心流） | 阿里巴巴 | 国内 | 已于 2026-04-17 关停，官方建议迁到 Qoder CLI | 现在接不了 | 没接 | 没验过 | 官方 README 关停公告 | 不接 |
| Trae | 字节跳动 | 国内 | 字节的 AI 编辑器；开源的 trae-agent 命令行没有官方 ACP 和稳定的无界面输出 | 现在接不了 | 没接 | 没验过 | 查官方材料没找到 ACP | 等它出 ACP 或无界面模式；豆包模型先走火山方舟的 Key |
| WorkBuddy | 腾讯 | 国内 | 腾讯的桌面办公软件，服务协议不许别的软件复用它的登录，不能直接当成员 | 现在接不了 | 没接 | 没验过 | shell/onboard_programs.py 的说明 | 用同一家的 CodeBuddy Code |

## 模型服务（填 Key，由已接好的程序来跑）

| 名字 | 哪家 | 国内国外 | 是什么 | 怎么接 | 接上没有 | 验到哪一步 | 依据 | 差什么 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 阿里云百炼 | 阿里巴巴 | 国内 | 通义千问等模型，Coding Plan 或按量付费的 Key | 填 Key（线路预设）；底座 `opencode_key`、`claude_route`、`dsh_key`；预设 `aliyun-coding`、`aliyun-api` | 已接 | 没验过 | 预设已写好，还没有跑通的记录 | 要有 Key 的人跑一次 |
| 智谱 GLM | 智谱 | 国内 | 智谱的 GLM 模型，GLM Coding Plan 或按量付费的 Key，没有自己的命令行程序 | 填 Key（线路预设）；底座 `opencode_key`、`claude_route`、`dsh_key`；预设 `zhipu-coding`、`zhipu-api` | 已接 | 做完一件真活 | 经 OpenCode 能做完整件剪辑活 | 长任务里可能中途停住、回话没收尾，要手动停下 |
| 豆包（火山方舟 Coding Plan） | 字节跳动 | 国内 | 火山方舟的 Coding Plan，豆包等模型，填 Key | 填 Key（线路预设）；底座 `opencode_key`、`claude_route`、`dsh_key`；预设 `volc-coding` | 已接 | 没验过 | 预设已写好，还没有跑通的记录 | 要有 Key 的人跑一次 |
| 腾讯云 Coding Plan | 腾讯 | 国内 | 腾讯混元等模型的 Coding Plan | 填 Key（线路预设）；底座 `opencode_key`、`claude_route`、`codebuddy_key`；预设 `tencent-coding` | 已接 | 没验过 | 预设已写好，还没有跑通的记录 | 要有 Key 的人跑一次 |
| 美团 LongCat | 美团 | 国内 | 美团的 LongCat 模型，按量付费的 Key | 填 Key（线路预设）；预设 `longcat-api` | 已接 | 没验过 | 预设已写好，还没有跑通的记录 | 要有 Key 的人跑一次 |
| 小米 MiMo | 小米 | 国内 | 小米的 MiMo 模型，套餐或按量付费的 Key | 填 Key（线路预设）；预设 `mimo-plan`、`mimo-api` | 已接 | 没验过 | 预设已写好，还没有跑通的记录 | 要有 Key 的人跑一次 |
| 硅基流动 | 硅基流动 | 国内 | 国内常用的模型聚合平台，兼容 OpenAI 接口 | 现在接不了 | 没接 | 没验过 |  | 还没写线路预设（照 docs/接入新的AI.md 第二条路加一份就行） |
| OpenRouter | OpenRouter | 国外 | 国外常用的模型聚合平台，兼容 OpenAI 接口 | 现在接不了 | 没接 | 没验过 |  | 还没写线路预设 |
| OpenAI API Key | OpenAI | 国外 | OpenAI 的按量付费 Key | 现在接不了 | 没接 | 没验过 |  | 还没写线路预设；有订阅的走 Codex |
| Anthropic API Key | Anthropic | 国外 | Anthropic 的按量付费 Key | 现在接不了 | 没接 | 没验过 |  | 还没写线路预设；有订阅的走 Claude Code |
