# usage：各家额度和一次会话的用量（只读）

不启动任何模型，不改各家的配置，不续任何登录令牌，不往工作目录以外写任何东西。三条命令都输出 JSON；参数或记录坏了输出 `{"error": …}` 并退出 2。成功读取但数据未知时退出 0，调用方必须读 `decision`、`status`、`complete`，不能只看退出码。

## 怎么敲

- 在一件活里（干活的 AI）：`python {kit}/tool.py usage status|session|advise 参数`，`{kit}` 由核心填好。
- 在一件活外面（在软件根目录）：`python -B -m plugins.usage 命令 参数`。

## 谁在什么时候用哪条命令

| 命令 | 谁、什么时候 | 对着哪类真事 |
| --- | --- | --- |
| `advise --provider P --model M` | 派活之前：开会话前、开每道题前。返回 `allow` 才派 | 5 小时或每周窗口快满时，排在后面的活不再自动开跑，等重置 |
| `status [--provider P] [--live]` | 想看各家窗口的已用、剩余和重置时间；撞了额度时查重置时间 | 撞了额度时底座只说「任务结束、没有回答」，要翻它自己的日志才知道是额度用完 |
| `session --provider dsh --input 会话目录` | 一件活停了以后，查它到底用了多少、为什么停（额度、限流、余额、内容过滤，还是别的） | 模型背着软件叫了别的模型，花了多少只能靠会话记录算 |

## 列哪几家：只列这位用户自己配了的

`status` 不带 `--provider` 时，只列这台电脑上找得到登录或凭据的家，一家都没配就是空列表，不列一排「读不到」。怎么算配了，只看本机文件和环境变量，不联网。

能看哪几家，插件自己不判断，由起它的那一边告诉它（`ctx` 的 `may`：`'*'` 是都能看，一份底座名单是只看这几家，没给就一家都不看）。窗口和成员那边都照 `core/bases/consent.py`：用户点过头让软件看电脑上的 AI 是都能看，没点头只看他已经在软件里用着的。用户自己在命令行里敲的都能看。窗口和无界面起它时只带 `env.json` 里列的环境变量，别家的密钥进不了这个进程。

| 家 | 算配了的条件 |
| --- | --- |
| `claude` | 软件里的 Claude 成员报过额度（用户文件夹里有 `额度_claude.json`），或者 Claude Code 的目录在（`CLAUDE_CONFIG_DIR` 或 `~/.claude`） |
| `codex` | Codex 的目录在（`--codex-home`、`CODEX_HOME` 或 `~/.codex`） |
| `deepseek-official` | 有 `DEEPSEEK_API_KEY`（环境变量，或者 DeepSeek Harness 的 `.env` 里写了），并且让看 `dsh` 这一家；用户在软件里填过 DeepSeek Key 的，窗口查额度用那一把 |

只有这三家。别的程序的登录文件、密钥和网页 Cookie，这个插件一概不读，也不会连它们的主机。用 `--provider` 点名要一家这里没有的名字，按不认得的名字处理，回一条 `unknown`，不报错。用 `--provider` 点名要上面三家里还没配的一家，照样回这一家，`status` 是 `unknown`，`reason` 写「这台电脑上没找到这一家的登录或凭据」。只配了推理线路、没有只读额度接口的家（比如只用 API Key 的各家模型线路）不列，列出来也只有一句读不到。

## 名字怎么对到额度家

`status --provider`、`advise --provider` 认额度家的本名，也认底座、订阅档位的名字，规则写在 `groups.py`，测试逐条查：

- 大小写、连字符、下划线、空格不分：`claude-code`、`Claude_Code`、`claudecode` 是同一家。
- 以 claude 开头的名字都是 `claude` 这一家：Claude Code 一次只登一个账号，软件读到的就是它报的额度。`anthropic-api` 是 API Key 线路，不并进来。
- `opencode`（底座名）和 `opencode-go` 是同一家。不认得的名字原样处理，不猜成别的家。
- `advise` 输出的 `provider` 仍是调用方写的名字，`quota_group` 写对到的额度家。

Claude 的读数来自软件里的 Claude 成员最后一次干活时 Claude Code 报的额度（`额度_claude.json`），不是联网查询；超过五分钟标 `stale`，不能用来放行。

OpenCode Go 线路没有只读额度接口，`status` 不列它。`advise` 对 `opencode-go` 多给一项 `cost`：模型名带 `[免费]` 或以 `-free` 结尾的标 `{"tier": "free", "label": "[免费]", "basis": "model_name"}`，别的是 `tier: "unknown"`；依据只是名字，不是服务端的账单结论。免费模型没有额度读数时仍是 `unknown`，`reason` 里说明为什么不自动放行。所有输出都过一遍脱敏。

## 读工作目录以外的位置

只读，不写、不改、不删。需要的原因逐条写在这里：

- `~/.dsh/.env`（或环境变量 `DSH_HOME` 指的目录里的 `.env`，`--env-file` 可换）：只取 `DEEPSEEK_API_KEY` 这一项，用来查 DeepSeek 余额，也用它的值把输出里的密钥抹掉。同名的环境变量优先。这个文件里别的名字不取。
- `~/.codex/sessions/*/*/*/*.jsonl`：只检查最新二十个文件中的额度事件，用事件时间标记快照；只解析额度事件，不输出会话正文。`CODEX_HOME` 或 `--codex-home` 可换根目录。超过五分钟标 stale，不能当成当前额度。
- 用户文件夹里的 `额度_claude.json`：软件里的 Claude 成员最后一次报的额度。
- `--input` 指的会话目录或文件，通常在 `~/.dsh/sessions/` 下：`session` 命令只读它们来统计。
- `--snapshot` 指的上次 `status` 保存下来的 JSON：`advise` 离线判断时读。
- 网络：只向固定主机发只读的额度查询，即 DeepSeek 的 `/user/balance`（`api.deepseek.com`），不跟随重定向，不重试，不调用任何推理接口。Claude 和 Codex 只读本地文件，不联网。`status` 查 DeepSeek 要加 `--live`；`--offline` 关掉所有网络，优先于 `--live`。

每家的输出统一为 `provider/plan/status/reason/source/observed_at/windows/appears_after`，缺失值是 `null`，不是 0。`appears_after` 是 `"work"` 时，表示读不到只是因为还没有记录，等它干过一次活就有（Claude 还没有 `额度_claude.json`、Codex 最近的会话里还没有额度事件），额度页照这个告诉用户什么时候会有；别的情形都是 `null`。每一格（`windows` 里的一项）带 `minutes`，是这一格多久一轮的分钟数，记录里写了才有（现在只有 Codex 的会话记录写 `window_minutes`），没写就是 `null`；额度页靠它分出 5 小时那份和一周那份。所有时间有 Unix 秒、本机带时区时间、北京时间。缺少余额或积分字段、401、格式变化都保留 `unknown` 和空 `windows`；有效余额 0 才是数值 0。余额窗口的 `used_percent`、`remaining_percent`、`limit` 都是 `null`，`remaining` 是实际余额，`unit` 是币种；积分有可靠上限和已用量时才算百分比。`advise` 不把只有余额的窗口推断成 allow，不估算能跑多久。

## 可选的库

读 dsh 压缩的会话（`session.v4.jsonl.zstd`）要 zstd：Python 3.14 以上标准库自带，更旧的版本可以装 `zstandard`（BSD-3-Clause）。都没有时，`session` 会明确说「此 Python 没有 zstd 支持」并让你传已解压的 JSONL，其余命令和不压缩的记录不受影响。这两个名字写在 `plugin.json` 的 `needs` 里。

## 测试

```powershell
python -B -m unittest plugins.usage.test_main
```

全用假记录、假凭据、模拟的响应；所有请求都被拦住，家目录、用户文件夹指到临时目录，这台电脑自己的登录和密钥变量在测试期间拿掉，不花额度。含名字对应、只列配了的家、OpenCode 免费标注和脱敏，以及四种情形的闸门测试、停线边界、令牌过期、快照过期、「没有 zstd」的说明，和故意改坏检查再确认测试会失败的反向测试。

其中一组专门盯着「别的程序的东西不许碰」：在假家目录里摆好 Cursor 等其他程序的登录文件，设好小米 MiMo、火山、MiniMax 的假密钥，再跑 `status --live`，测试断言这些文件没被打开、没有请求发往它们的主机、这些值没出现在任何请求和输出里。把其中任何一家加回 `ADAPTERS`，或者让读环境变量的地方放开，这组测试就会失败，测试里有这样的反向用例。

## 要加一家

在本目录加一个带 `PROVIDERS`、`configured(provider, env, options)` 和 `query(env, options)`（或 `query_account`）的文件，再把它加进 `service.py` 顶上的 `ADAPTERS`。`configured` 只看本机有没有这一家的登录或凭据，不联网；`query` 只许固定主机的只读额度接口。只加软件真会让成员用的 AI 程序；跟干活无关的程序，或者用户在软件里从来不会去配的凭据，不要加。加了以后，上面那组「别的程序的东西不许碰」的测试和 `KEPT` 名单要一起改，并且在这份说明里写清读什么、连哪里。
