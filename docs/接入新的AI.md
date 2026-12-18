# 把一个新的 AI 接进小薇

这份说明写给想让自己的 AI 程序或模型服务在小薇里当成员的人。软件里叫这类程序「底座」：成员的话交给它，它自己调模型、读写文件、跑命令，软件看它的输出、把关、记账。

接进来有三条路，按要写的东西从少到多排：

| 你手上有什么 | 要加什么 | 改不改软件代码 |
| --- | --- | --- |
| 一个会说 ACP（Agent Client Protocol）的程序 | 一张接入单（JSON） | 不改 |
| 一个模型服务，接口兼容 OpenAI 或 Anthropic | 一份线路预设（JSON） | 不改 |
| 一个有无界面输出、但不会说 ACP 的程序 | 一个底座文件（Python），或者先给它写一个 ACP 转接 | 加一个文件和一行登记 |

市面上哪些 AI 已经接好、验到哪一步，见仓库外的兼容表（数据在 `presets/ai_support.json`）。

## 第一条路：会说 ACP 的程序，写一张接入单

ACP 是 Zed 发起的开放协议（https://agentclientprotocol.com ，协议版本 1）。程序作为子进程运行，用标准输入输出收发一行一个的 JSON-RPC 消息。Gemini CLI、OpenCode、Kimi Code、MiniMax Code、Qwen Code、GitHub Copilot CLI、Goose 这些都自带 ACP；Claude Code 和 Codex 有官方维护的转接包。

### 接入单写什么

```json
{
  "version": 1,
  "id": "qwen",
  "title": "Qwen Code",
  "program": "qwen",
  "args": ["--acp"],
  "env": {"OPENAI_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
  "secrets": {"OPENAI_API_KEY": "阿里云百炼的 API Key"},
  "models": [{"id": "qwen3-coder-plus", "title": "Qwen3 Coder Plus"}],
  "images": true,
  "auth_method": "",
  "homepage": "https://github.com/QwenLM/qwen-code",
  "install": "npm install -g @qwen-code/qwen-code"
}
```

- `id`：小写字母、数字和横线，最多 40 个。成员的底座名是 `acp-<id>`。
- `title`：用户看到的名字。
- `program`、`args`：启动它的命令。`program` 写命令名（在 PATH 上找）或完整路径；npm 装的 `.cmd` 包装会被解开成真正的程序再启动。
- `env`：要交给它的环境变量，只放不是秘密的值。
- `secrets`：要用户填的秘密，只写变量名和问用户时说的话。值存在 Windows 凭据管理器里，每轮只交给这一轮的进程，不写进任何文件。
- `models`：可选，列出来让用户挑。程序在 ACP 里给了模型选项（configOptions 里 category 是 model 的那一项）时，软件按用户挑的设；没给就用它自己默认的，并告诉用户。
- `images`：这个程序的模型能不能看图，不知道就不写。
- `auth_method`：程序要求先 `authenticate` 时用哪一种（它在 initialize 的 authMethods 里列的 id）。用自己的网页登录的程序不用写，先在它自己的命令行里登录好。
- `homepage`、`install`：给用户看的官网和安装说明。软件从不执行 `install` 这一句。

### 放在哪

- 用户自己加：在软件设置里填表，软件写到用户文件夹的 `接入的AI/<id>.json`。
- 随软件发：提交到仓库 `presets/acp/<id>.json`。这台电脑上找不到 `program` 时它不出现在成员列表里。

两边同一个 `id` 时用户的那张为准。

程序本身（`program` 找到的那个文件，`.cmd` 包装解开以后的真程序，参数里写到的文件）不能放在任何一个被软件当过项目的文件夹下面：软件从程序所在位置往上找，哪一层有 `.creator` 文件夹就不起它，因为成员能改项目里的文件。自己写的程序放在项目以外的地方，比如自己的工具文件夹。环境变量里也不能写会换掉程序或家目录的名字（`PATH`、`PYTHON` 开头、`NODE_OPTIONS`、`CREATOR_` 开头这类）。

### 用户要做的事

1. 看一眼完整的启动命令，点「确认运行」。软件把命令行、参数和变量的指纹记进凭据管理器；接入单改了、程序换了位置、参数多了一个，都要重新确认，否则不启动。
2. 有 `secrets` 的，填进去。
3. 点「试一下」：软件启动它，只问 `initialize`，记下它报的名字、版本、会不会接着上次的对话，然后关掉。不开对话，不调模型。

### 软件这一头做了什么

每一轮，软件起一个转接进程（`core/bases/acp_bridge.py`），转接进程再起你的程序，按顺序发：

1. `initialize`：协议版本 1；告诉程序文件可以交给软件读写（`fs.readTextFile`、`fs.writeTextFile`），不提供终端。
2. 需要时 `authenticate`。
3. 有上一轮的对话编号时，程序支持 `session/resume` 就用它，支持 `session/load` 就用它（回放的旧消息不算这一轮的话），都不支持就 `session/new` 开新对话，软件下一轮重新交代开场的话。没有上一轮时直接 `session/new`，`cwd` 是项目文件夹，用户在软件里接好的外部工具（MCP）按 stdio 一并交给它。
4. 用户挑了模型时设模型。
5. `session/prompt`。

程序推来的 `session/update` 里，`agent_message_chunk` 是它说的话，`tool_call` 和 `tool_call_update` 是它用的工具，`usage_update` 是上下文用了多少。程序请示 `session/request_permission` 时，软件用和别家底座同一个把关程序（`core/gate/before.py`）判，改项目外的文件一律不让。程序请软件读写文件（`fs/read_text_file`、`fs/write_text_file`）时，只认项目文件夹里的文件：不经过符号链接或目录联接，不写 `.creator/` 里软件自己的记录（`.creator/scratch/` 除外），不碰用户的设置文件夹，路径里不许有备用数据流的冒号。

程序回 `session/prompt` 的停下原因决定这一轮的结论：`end_turn` 正常；`max_tokens` 记成回复太长没说完；`refusal`、`cancelled` 记成被停掉。报错信息里说额度、限流的记成额度用完，说登录、密钥的记成连不上并原话告诉用户。

### 不开窗口时怎么接（开发和自动测试用）

窗口里的那几个按钮背后是同一个后台入口：`python -B -m tools.acp_seats`，标准输入一行 JSON `{"op": ..., "payload": {...}}`，标准输出一行结果。在软件根目录下运行：

```
{"op": "save", "payload": {"sheet": {接入单}}}            存接入单，回的 fingerprint 就是要确认的那条命令
{"op": "confirm", "payload": {"id": "echo", "fingerprint": "..."}}   确认运行
{"op": "set-secret", "payload": {"id": "echo", "name": "变量名", "value": "..."}}   存 API Key
{"op": "try", "payload": {"id": "echo"}}                    试一下
{"op": "list", "payload": {}}                               看现在的样子
{"op": "revoke", "payload": {"id": "echo"}}  /  {"op": "remove", "payload": {"id": "echo"}}   收回确认 / 连接入单和 API Key 一起删
```

接好以后，成员的底座名是 `acp-<id>`，用无头命令行建项目、发一句话：`python -B -m tools.runtime_boot project 项目文件夹 --base acp-echo --model ""`，再 `python -B -m tools.runtime_boot ask 项目文件夹 "要它做的事"`（更多用法见 `docs/headless.md`）。

要注意两件事。第一，环境变量 `CREATOR_USER_DIR` 只换用户文件夹（接入单放的地方），确认记录和 API Key 照样写进这台电脑真的 Windows 凭据管理器（名字是 `creator-route/acp/<id>--…`），用完用 `remove` 或 `revoke` 删掉。第二，AI 成员自己的进程不能调这个入口（软件会拒绝，围栏也拦），接入、确认、存 API Key 只有用户能做。

### 要知道的限制

- 程序不请示就用的工具（比如它自己的命令行），软件只能事后查，不是系统沙箱。想要硬隔离，用软件设置里的「更严的隔离」；这一版开着它时通用接入的成员不启动，会说明原因。
- 程序在自己的家目录里存的登录（网页登录），软件不读也不管。

### 最小的例子

`docs/接入例子/最小ACP程序.py` 是一个只用 Python 标准库、不调模型的 ACP 程序：把用户的话说回去，话里有「写文件 名字 内容」时请软件替它写文件。接入单是：

```json
{"version": 1, "id": "echo", "title": "回声", "program": "python", "args": ["-B", "<最小ACP程序.py 的完整路径>"]}
```

`tests/test_acp_example.py` 用软件自己的接入路把它从头跑到尾，也验了它写不到项目外面。写自己的程序可以从这个文件改起；官方的 SDK 有 Python、TypeScript、Rust、Kotlin 几种，见 ACP 官网。

## 第二条路：模型服务，加一份线路预设

接口兼容 OpenAI Chat Completions 或 Anthropic Messages 的服务，复制 `presets/routes/` 里最像的一份（比如 `aliyun-coding.json`），改 `id`、`title`、`key_page`、每条 `channels` 的 `base_url`、`models` 和它们的 `caps`（text、tools、image）。用户在引导或设置里填 Key 以后，软件用已经接好的程序（OpenCode、DeepSeek Harness、Claude Code 等，看 `channels` 里写了哪几个）跑这家的模型。Key 同样只进凭据管理器和每一轮的进程。

## 第三条路：不会说 ACP 的程序，写一个底座文件

在 `core/bases/` 加一个文件，写一个 `Base` 的子类（`core/bases/base.py`），再在 `core/bases/__init__.py` 的 CLASSES 里加一行。`core/bases/codebuddy.py` 是一个一百行左右的完整例子。一个底座要回答这些问题：

1. 怎么起一轮：`argv(prompt, session, model)` 给出命令行；话是放在命令行里还是标准输入里（`stdin_prompt`）。
2. 输出的每一行是什么：`parse(line)` 把一行变成软件认的事件，说的话 `say`、用工具 `tool`、工具结束 `tool_end`、对话编号 `session`、用量 `usage`。
3. 这一轮成没成：`judge(session, started)` 给出结论（ok、quota、channel、cut、timeout、empty、blocked）和给用户的话。别信退出码，看它自己的结束记录。
4. 在这台电脑上能不能用：`usable()` 只看文件和它自己不连模型的查询，从不调模型。
5. 有哪些模型、能不能看图：`models()`、`sees_images(model)`。
6. 它的工具哪个是读、写图、写文件、跑命令：`canon`，软件靠它把关和记账。
7. 凭据从哪来：`env()` 只交给这一轮的进程，`preflight(model)` 在开工前确认用的是用户自己的订阅或用户点过头的线路。
8. 工具执行前能不能先问软件：能挂 PreToolUse 钩子的设 `judges_first`，钩子命令用 `pre_tool_hook()`。
9. 和别家不一样、要告诉用户的地方：`conditions()`。

测试照 `tests/test_new_programs.py` 写：把真程序对着本地假服务（`tests/fake_vendor.py`）打出来的输出行抄进测试，不用装程序也能跑。

如果程序以后可能会说 ACP，更省事的做法是写一个 ACP 转接程序（像 Claude Code 和 Codex 的官方转接包那样），再走第一条路。
