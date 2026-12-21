# 本机 AI 程序

选 AI 时，小薇在系统搜索路径和软件安装目录里找命令行程序。只装了同名编辑器或桌面聊天软件，不能据此判断能接入。小薇不替你安装下表中的 ACP 程序。

第一次使用时，展开“检查电脑上的 AI 程序”，核对完整命令和环境变量，只确认你信任的命令。换了程序位置、参数或环境变量，需要重新确认。请先在各家的命令行里登录，按服务协议选择允许外部工具调用的账户和模型。不要用阿里云 Coding Plan 套餐运行自动任务，参见[套餐规则](https://help.aliyun.com/zh/model-studio/coding-plan)。

小薇在后台用标准输入输出发送 `initialize`。程序声明支持[查询登录状态](https://agentclientprotocol.com/announcements/auth-status-stabilized)时，还要确认已登录或无需登录。随后在临时目录发送 `session/new`，收到会话编号才显示按钮。检查不发送提示词，不打开你的项目。程序可能会在历史记录中留下空会话。通过检查只说明能建立会话，不能验证剩余额度或模型能否完成工作。

同一窗口最多同时检查两个程序。成功结果保留五分钟，重新检查可以清除缓存。自定义接入单只沿用你在设置中确认并试过的命令，不会自动启动。

## 如何识别和启动

下表第一段是程序名，后面是固定参数。未单列链接的命令及环境变量取自 [ACP 官方登记表](https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json)，对应条目在第三栏。随软件提供的接入单放在 `presets/acp`。

| 程序 | 启动命令 | 官方文档或登记表条目 |
| --- | --- | --- |
| Hermes Agent | `hermes acp` | [程序化接入](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/developer-guide/programmatic-integration.md) |
| OpenClaw | `openclaw acp` | [需要可连接的 Gateway](https://docs.openclaw.ai/cli/acp) |
| TRAE CLI | `traecli acp serve` | [中国版命令行文档](https://docs.trae.cn/cli_agent-client-protocol) |
| GitHub Copilot CLI | `copilot --acp` | [默认使用标准输入输出](https://docs.github.com/en/copilot/reference/copilot-cli-reference/acp-server) |
| Kiro CLI | `kiro-cli acp` | [命令参考](https://kiro.dev/docs/cli/reference/cli-commands/) |
| Junie | `junie --acp=true` | `junie` |
| Qwen Code | `qwen --acp` | `qwen-code` |
| Qoder CLI | `qodercli --acp` | [ACP 文档](https://docs.qoder.com/cli/acp) |
| Cline | `cline --acp` | `cline` |
| Goose | `goose acp` | `goose` |
| Auggie | `auggie --acp` | `auggie` |
| Devin | `devin acp` | `devin` |
| Factory Droid | `droid exec --output-format acp-daemon` | `factory-droid` |
| Mistral Vibe | `vibe-acp` | `mistral-vibe` |
| Grok Build | `grok agent stdio` | `grok-build` |

OpenCode 沿用已有连接方式。小薇运行 [`opencode models`](https://opencode.ai/docs/cli/commands)，只列出配置了外部模型的程序。使用前会请你确认具体模型。DeepSeek Harness 也沿用已有的本机模型和密钥配置检查。

[Cursor 的使用政策](https://cursor.com/acceptable-use-policy)限制自动访问，首页不自动检查它。只有桌面入口、生成图片或视频的专用工具、MCP 工具服务器和单独提供密钥的模型服务不作为通用对话程序列出。
