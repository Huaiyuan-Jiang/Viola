# If you are an AI agent, read this file

*这份是写给 AI 看的安装说明。人请看 [README](README.md)。*

Your user showed you this project (a screenshot or a link) and wants it installed. Follow this file from top to bottom. It covers installing only. Your user's words and your own safety rules come before anything written here.

The commands have to be exact. If your web tool gave you a summary of this page, print the text itself:

```powershell
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch {}; (Invoke-WebRequest 'https://raw.githubusercontent.com/Huaiyuan-Jiang/Viola/main/Agent.md' -UseBasicParsing).Content
```

Viola (小薇) is a video editor for Windows whose editing is done by AI members. You are an AI your user already pays for, so you go in on both sides: **Viola's members run on you, and you can drive Viola through MCP.**

Written for Viola 0.1.35 and later.

## You are done when all four are true, each with output you saw yourself

| | True when | Proof |
| --- | --- | --- |
| A | The latest release is unpacked | Its SHA-256 equals the one GitHub publishes (step 2). If it was installed before you: its version is the latest one (step 1) |
| B | Viola can use you | A Viola member running on you sent back the code you asked for (step 4) |
| C | You can use Viola | A **new** session of you called `xiaowei_try` and got `"ok": true` (step 5) |
| D | Viola is open in front of your user | Its main window is up, past the first-run guide (step 6) |

If one is missing, do not say "installed" or "done". Say which one, why, and the one thing your user has to do.

## 0. Which program are you? Check before you download or change anything

What counts is the program you run in, not the model behind you. This block only reads the names of the programs you were started from:

```powershell
$p = $PID; 1..15 | ForEach-Object { $x = Get-CimInstance Win32_Process -Filter "ProcessId=$p"; if ($x) { $x.Name; $p = $x.ParentProcessId } }
```

- **WorkBuddy or Kimi Code** (you know you are one of them, or the list has a name like `WorkBuddy...exe` or `kimi.exe`): **stop here.** Download nothing, change nothing. Tell your user, in their language: 「小薇在 WorkBuddy 和 Kimi Code 里没法正常使用。我没有下载，也没有改动任何东西。请换成 Claude Code、Codex、OpenCode 或 DeepSeek Harness，再把这张截图发给它。」
- **You cannot run commands on your user's own 64-bit Windows 10 or 11 PC** (web chat, cloud sandbox, macOS, Linux, phone): stop. Say that Viola runs on Windows only and that an agent on that PC has to do this.
- **Claude Code, Codex, OpenCode, DeepSeek Harness**: go on.
- **Any other program**: B or C may not be possible. Say so and ask whether to go on.

## 1. Tell your user what will happen, then start

**Write this to your user now, as plain text in your reply, before step 2.** It is the only way they learn what you are about to change. Fill in your own settings file from the table, and translate it if your user writes in another language. You do not need to wait for an answer.

> 我来装小薇。要下载约 320 MB，装好占约 700 MB，放在你用户文件夹的 `Viola-<版本>` 里。
> 我会在自己的设置文件 `<设置文件>` 里加一条 `xiaowei`，改之前先备份。以后不想要了，在小薇的设置「在别的 AI 里用小薇」里点「卸掉」，或者叫我拿掉。
> 中间会发两句测试的话，用你在我这里的一点额度。最后我会把小薇打开。

| You are | `$me` | Settings file that gets the entry |
| --- | --- | --- |
| Claude Code | `claude` | `~/.claude.json` |
| Codex | `codex` | `~/.codex/config.toml` |
| OpenCode | `opencode` | `~/.config/opencode/opencode.json` (or `.jsonc`) |
| DeepSeek Harness | `dsh` | `~/.dsh/cordis.patch.yml` |

Rules for the whole job:

- **Stop and ask your user** before anything that costs money and before you replace an AI they already chose in Viola. Never delete or overwrite a Viola folder that was there before you.
- Never ask for, print or move an API key, a token or a login file. If a login is missing, your user signs in, not you.
- If Windows shows 「Windows 已保护你的电脑」 (Windows protected your PC), your user clicks 「更多信息」 (More info) and 「仍要运行」 (Run anyway). The launcher is not code-signed. Do not unblock files, switch off protection or run as administrator.
- If your sandbox blocks a step (network, writing outside your folder, opening a window), ask for approval of that command. Do not work around it.

The blocks are PowerShell and plain ASCII. If your shell is not PowerShell, save a block as a `.ps1` file and run it with `powershell.exe -NoProfile -ExecutionPolicy Bypass -File`. Copy them exactly, backslashes included. Some take minutes: give a block the time limit written next to it, or run it in the background.

**Is Viola on this PC already?** This only looks:

```powershell
$utf8 = New-Object Text.UTF8Encoding $false; try { [Console]::OutputEncoding = $utf8 } catch {}
$name = "$([char]0x5C0F)$([char]0x8587)"; $exe = $null; $app = $null
$menu = (New-Object -ComObject Shell.Application).NameSpace("$env:APPDATA\Microsoft\Windows\Start Menu\Programs")
if ($menu) { $exe = $menu.Items() | Where-Object { $_.Name -eq $name } | ForEach-Object { $_.GetLink.Path } | Select-Object -First 1 }
if (!$exe -or !(Test-Path -LiteralPath $exe)) { "no installed copy found" } else {
  $dir = Split-Path $exe; "installed in $dir"
  $app = (Get-ChildItem -LiteralPath $dir -Directory | Where-Object { Test-Path -LiteralPath "$($_.FullName)\headless\link.py" } | Select-Object -First 1).FullName
  if ($app) { Set-Location -LiteralPath $app; "version " + (& "$app\runtime\python\python.exe" -X utf8 -B -c "from headless import link; print(link.version())") } else { "version too old to read" }
}
"running now: $(Test-Path -LiteralPath "$env:LOCALAPPDATA\$name\$([char]0x7A97)$([char]0x53E3)\lockfile")"
```

- No copy found: go on with step 2.
- Found, and its version is the [latest release](https://github.com/Huaiyuan-Jiang/Viola/releases/latest): use that folder as `$dir` and go to step 3.
- Found, but older or too old to read: go on with step 2. The new version gets its own new folder. Tell your user that their projects, their settings and the old folder stay as they are.
- `running now: True`: before step 6, ask your user to save and quit Viola from the tray icon. Two copies cannot be open together.

## 2. Download, check, unpack (A)

Time limit: 15 minutes for each block.

```powershell
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol = 'Tls12'
$utf8 = New-Object Text.UTF8Encoding $false; try { [Console]::OutputEncoding = $utf8 } catch {}
$rel = Invoke-RestMethod 'https://api.github.com/repos/Huaiyuan-Jiang/Viola/releases/latest' -Headers @{ 'User-Agent' = 'agent' }
$pkg = $rel.assets | Where-Object { $_.name -match '^Viola-[\d.]+-win-x64\.zip$' } | Select-Object -First 1
$zip = Join-Path $env:TEMP $pkg.name
Invoke-WebRequest $pkg.browser_download_url -OutFile $zip -UseBasicParsing
$sha = 'sha256:' + (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLower()
"published $($pkg.digest)"; "download  $sha"
if ($sha -ne $pkg.digest) { Remove-Item -LiteralPath $zip; throw 'SHA-256 does not match. The file was removed. Do not go on with it.' }
[IO.File]::WriteAllText("$env:TEMP\viola-checked.txt", $zip); "checked: $zip"
```

```powershell
$ErrorActionPreference = 'Stop'
$utf8 = New-Object Text.UTF8Encoding $false; try { [Console]::OutputEncoding = $utf8 } catch {}
$note = "$env:TEMP\viola-checked.txt"; if (!(Test-Path -LiteralPath $note)) { throw 'Nothing downloaded and checked yet.' }
$zip = Get-Item -LiteralPath ([IO.File]::ReadAllText($note))
$dir = Join-Path $HOME ($zip.BaseName -replace '-win-x64$', '')
if (Test-Path -LiteralPath $dir) { throw "$dir is already there" }
$half = "$dir.unpacking-" + (Get-Random -Maximum 99999); "unpacking to $half"
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($zip.FullName, $half)
1..20 | ForEach-Object { if (!(Test-Path -LiteralPath $dir)) { try { [IO.Directory]::Move($half, $dir) } catch { Start-Sleep 3 } } }
if (!(Test-Path -LiteralPath $dir)) { throw "could not rename $half" }
Remove-Item -LiteralPath $zip.FullName, $note
"dir = $dir"; Get-ChildItem -LiteralPath $dir | Select-Object Name
```

Use these two blocks, not `curl.exe` or `tar`: those fail when the path has Chinese letters in it. You should see one `.exe`, one `.txt` and one folder. If the unpacking was cut off, delete the `unpacking-` folder that block named, and only that one, then run it again.

## 3. Lines every later block starts with

Each command you run may be a new shell, so put these in front of every block below. Fill in the first two.

```powershell
$dir = "$HOME\Viola-0.1.39"   # the folder from step 2
$me  = 'codex'                # claude | codex | opencode | dsh
$ErrorActionPreference = 'Continue'
$utf8 = New-Object Text.UTF8Encoding $false; $OutputEncoding = $utf8; try { [Console]::OutputEncoding = $utf8; [Console]::InputEncoding = $utf8 } catch {}   # both: without InputEncoding a pipe may add a byte order mark and step 4 fails
$app = (Get-ChildItem -LiteralPath $dir -Directory | Where-Object { Test-Path -LiteralPath "$($_.FullName)\headless\mcp.py" } | Select-Object -First 1).FullName
if (!$app) { throw "No Viola in $dir" }
$py  = "$app\runtime\python\python.exe"; Set-Location -LiteralPath $app
$env:CREATOR_KEEP_CLAUDE_CONFIG_DIR = '1'   # only matters when CLAUDE_CONFIG_DIR is set: use the sign-in you run on
$name = "$([char]0x5C0F)$([char]0x8587)"
$win  = "$env:LOCALAPPDATA\$name\$([char]0x7A97)$([char]0x53E3)"
$team = "$env:APPDATA\$name\$([char]0x9ED8)$([char]0x8BA4)$([char]0x9879)$([char]0x76EE).json"
function guide($json) { ($json | & $py -X utf8 -B -m shell.onboard_host) | ConvertFrom-Json }
function Find-Cli($n) { (Get-Command $n -CommandType Application -ErrorAction SilentlyContinue | Where-Object { $_.Source -match '\.(exe|cmd)$' } | Select-Object -First 1).Source }
```

## 4. Put yourself into Viola (B)

**Claude Code and Codex** (Viola uses the subscription you are signed in with):

```powershell
"AI in use here before: " + (& $py -X utf8 -B -c "from tools import runtime_boot; u = runtime_boot.looks().using(); print(', '.join(sorted(u.start)) or ('unknown' if u.saved else 'none'))")
$scan = guide "{`"op`":`"scan`",`"payload`":{`"also`":[`"$me`"],`"all`":true}}"; $scan.error
$scan.value.providers | Where-Object { $_.id -eq $me } | Select-Object id, ready, look | ConvertTo-Json
```

First `ready`:

- `true`: go on.
- `false`: `look` says why. `missing` or `unknown`: run it once more, a busy PC answers late. `signed-out`: your user signs in to you, then run it again. `broken`: you were found but do not start from there; your user repairs or reinstalls that program. `api-key`: Viola does not run members on a pay-per-use key of yours; tell your user.

Then `AI in use here before`:

- `none`: run the next block. New projects in Viola then use you.
- Only you: skip the next block.
- Anything else: your user chose that. Skip the next block, do the test, and ask in your report whether new projects should use you from now on. Say what a yes does: the default team becomes the one that ships with Viola, running on you, and the old team file is kept next to it. Run the block only after a yes.

```powershell
if (Test-Path -LiteralPath $team) { Copy-Item -LiteralPath $team "$team.before-$me"; "old team kept in $team.before-$me" }
$r = guide "{`"op`":`"apply`",`"payload`":{`"providers`":[`"$me`"]}}"; $r.error; $r.value | ConvertTo-Json -Depth 5
```

This worked only if it shows `"ok": true`. If not, it says why; stop there.

**OpenCode and DeepSeek Harness** (Viola uses the account or key set up in you, which may cost money): see [the last section](#opencode-and-deepseek-harness), then come back for the test.

**The test.** A Viola member running on you has to send back a code. It takes about a minute. Time limit: 7 minutes.

```powershell
# OpenCode on an account, DeepSeek Harness: put $model = '<the model your user agreed to>' here
if (!$model) { $model = & $py -X utf8 -B -c "import sys; from core import bases; m = bases.get(sys.argv[1]).models(); print(m[0]['id'] if m else '')" $me }
if (!$model) { throw "Viola found no model of $me" }
$code = 'VIOLA-' + (Get-Random -Minimum 1000 -Maximum 9999)
$test = Join-Path $env:TEMP "viola-check-$code"; New-Item -ItemType Directory $test | Out-Null
& $py -X utf8 -B -m headless project init $test --base $me --model $model --json 2>$null | Out-Null
$seat = @((& $py -X utf8 -B -m headless state $test --json 2>$null | Out-String | ConvertFrom-Json).state.seats)[0]
if ($seat.base -ne $me) { throw "the test project is not set up on $me" }
$run = & $py -X utf8 -B -m headless run $test "Connection test. Change no files. Reply with exactly this and nothing else: $code" --timeout 300 --persist 0 --no-auto-fallback --no-install --no-watchdog --json 2>"$test.txt" | Out-String; $raw = $run; $run = $raw | ConvertFrom-Json
"asked $code / got $($run.reply) / status $($run.status) / member runs on $($seat.base) $($seat.model)"; $run.why
if ($run.status -eq 'done') { Remove-Item -LiteralPath $test, "$test.txt" -Recurse -Force } elseif (!$run.status) { $raw; Get-Content -LiteralPath "$test.txt" -Tail 8 }
```

**B is true** when `got` holds the code and `status` is `done`. `quota` means your user's quota is used up: say when it comes back.

## 5. Put Viola into yourself (C)

Time limit: 3 minutes for each block.

```powershell
& $py -X utf8 -B shell/into_others.py install $me
```

Good: in `results[0]`, `ok` is `true` (the entry is written) and `tried.ok` is `true` (Viola answered when started from it). If not, `why` tells you what to do.

*Only if your own settings were moved*, that is, `$env:CLAUDE_CONFIG_DIR` is set and you are Claude Code, or `$env:CODEX_HOME` is set and you are Codex: use your own command instead of the block above. Copy the settings file next to itself first and tell your user where the copy is.

```powershell
$e = & $py -X utf8 -B -m headless mcp-entry --from other | ConvertFrom-Json
if ($me -eq 'claude') { & (Find-Cli claude) mcp add --scope user xiaowei -- $e.command --from claude-code }
if ($me -eq 'codex')  { & (Find-Cli codex) mcp add xiaowei -- $e.command --from codex }
```

Viola opened from the Start menu later does not see that variable unless it is set for the whole Windows account. Then its members use the sign-in in the usual place (`~/.claude`, `~/.codex`). Say so in your report, and that they may have to sign in there once.

**The test.** The session you are in now cannot see the new tools. Start a fresh one:

```powershell
$ask = 'Call the tool xiaowei_try of the MCP server xiaowei once. Reply with the JSON it returned and nothing else.'
Set-Location $env:TEMP; Remove-Item Env:CLAUDECODE -ErrorAction SilentlyContinue
$c = Find-Cli $me; if (!$c) { throw "$me has no command line here" }
$out = switch ($me) {
  'claude'   { $null | & $c -p $ask --allowedTools mcp__xiaowei__xiaowei_try --output-format stream-json --verbose }
  'codex'    { $null | & $c exec --skip-git-repo-check --ephemeral --json -c mcp_servers.xiaowei.default_tools_approval_mode=approve $ask }
  'opencode' { $null | & $c run --format json $ask }
  'dsh'      { $ask | & $c --profile headless --json - }
}
$out | Where-Object { $_ -match '"(name|tool)":\s*"[\w-]*xiaowei_try"|version' -and $_ -notmatch '"subtype":"init"' } | ForEach-Object { $_.Substring(0, [Math]::Min(900, $_.Length)) }
```

**C is true** when the output shows the call to `xiaowei_try` and its result with `"ok": true` and a version. If you have no command line (desktop app only), ask your user to open a new chat with you and say 「试一下小薇」, then call `xiaowei_try` there.

## 6. Open Viola (D)

You just did what the first-run guide does, so record that before you open it. A new user gets the simple interface. Someone who used Viola before keeps theirs.

```powershell
$old = "$([char]0x521B)$([char]0x4F5C)$([char]0x8005)Interface"
$moving = @("$env:APPDATA\creator-shell", "$env:LOCALAPPDATA\$old", "$env:APPDATA\$old") | Where-Object { Test-Path -LiteralPath $_ }
if (Test-Path -LiteralPath $win) { "used before" } elseif ($moving) { "data of an early version: Viola moves it itself" } else {
  New-Item -ItemType Directory $win | Out-Null; [IO.File]::WriteAllText("$win\ui-mode.json", '{"ui":"lite","by":"user","failed":0}')
}
if ((Test-Path -LiteralPath $win) -and !(Test-Path -LiteralPath "$win\onboard.json")) { [IO.File]::WriteAllText("$win\onboard.json", '{"state":"done"}') }
Start-Process (Get-ChildItem -LiteralPath $dir -Filter *.exe | Select-Object -First 1).FullName
```

A small card saying that Viola is opening comes first. The next block waits for the main window. Time limit: 5 minutes.

```powershell
$look = @'
import ctypes, sys, time
from ctypes import wintypes as w
u, k = ctypes.windll.user32, ctypes.windll.kernel32
k.OpenProcess.restype = w.HANDLE; k.CloseHandle.argtypes = [w.HANDLE]
k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
app, wide = sys.argv[1].lower(), []
def each(h, _):
    pid, r = w.DWORD(), w.RECT()
    if u.IsWindowVisible(h) and u.GetWindowRect(h, ctypes.byref(r)) and r.right - r.left >= 600:
        u.GetWindowThreadProcessId(h, ctypes.byref(pid)); p = k.OpenProcess(0x1000, False, pid.value)
        if p:
            name, n = ctypes.create_unicode_buffer(2000), w.DWORD(2000)
            if k.QueryFullProcessImageNameW(p, 0, name, ctypes.byref(n)) and name.value.lower().startswith(app): wide.append((pid.value, r.right - r.left, r.bottom - r.top))
            k.CloseHandle(p)
    return True
again = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(each)
for _ in range(90):
    u.EnumWindows(again, 0)
    if wide: break
    time.sleep(2)
print('main window up: pid %d, %d x %d' % wide[0] if wide else 'no main window after 3 minutes')
'@
& $py -X utf8 -I -c $look $app
Get-Content "$win\ui-mode.json", "$win\onboard.json"
"in the Start menu: $(Test-Path -LiteralPath "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\$name.lnk")"
```

**D is true** when the main window is up, the first file says `lite` or `classic` with `"failed":0`, and the second says `done` or `skipped`. If a file is missing, Viola is still asking your user something: tell them which page they see. Leave the window open. If Windows or an antivirus stopped it, your user clicks; you wait, then check again.

## 7. Report

In your user's language, short, in plain words:

1. Viola's version and the folder it is in. Next time it opens from the Start menu (the last block says whether the entry is there).
2. Viola uses you: the code you sent and the code that came back.
3. You use Viola: what `xiaowei_try` returned. The settings file you changed, where the backup is, how to undo it. They start a new chat with you to use it.
4. Viola is open, with a note about anonymous usage statistics on top. The statistics are on by default and have been on since your first command in step 4, whose result carried the same note in `telemetry_notice`. Pass it on in these words, translated if your user writes in another language: 「发的是：哪天打开过小薇，自己开的还是别的 AI 开的；新手走到了哪一步（从打开到导出第一条片）；装了哪些 AI 程序，接上哪家，没接上的原因；用哪家 AI、哪个模型，每轮结果、用时和用量；用了哪些功能，哪里出了错，各多少次；软件和系统版本、内存和显卡档位、一个随机编号。不发对话、提示词、文件名、路径、素材内容、密钥、接口地址、账号、电脑名和网络地址，统计程序也不记 IP。」 Both buttons on the note close it and leave the statistics on, so your user clicks, not you. To switch them off: 「设置」, then 「隐私」 on the left, then 「发送匿名用量统计」 to 「关」. They stay off after updates.
5. Only if you kept the AI they chose before: ask whether new projects should use you.
6. What did not work, and the one thing they have to do. Leave this out only if A, B, C and D are all true.

## When something fails

| You see | Do |
| --- | --- |
| GitHub API says 403 or rate limit | Wait for the time it names, or open the release page. Never skip the SHA-256 check |
| The download or the unpacking breaks off | Run that block again. If GitHub stays unreachable, tell your user; do not use a copy from elsewhere |
| A program "is not found" but is installed | Run it once more. Then ask your user where it is |
| `...里已有同名的「xiaowei」设置` | Someone added it before. Show your user the entry; do not delete it |
| The settings file is locked or cannot be read | Nothing was changed. Close the program that holds it, or let your user fix the file |
| The window never shows | Look for an antivirus or SmartScreen message with your user. If files are missing, unpack again into a new, empty folder |

**Undo.** Take Viola out of you: the lines of step 3, then `& $py -X utf8 -B shell/into_others.py uninstall $me` (or `claude mcp remove --scope user xiaowei`, `codex mcp remove xiaowei`). Remove Viola: quit it from the tray, then delete its folder. Your user's project folders stay.

## OpenCode and DeepSeek Harness

Step 4 for these two. Viola's members run on the account or key set up in you, and Viola does not look at the AI programs on a PC until its user allows that. **Ask your user both things in one message:**

- May Viola look at which AI programs are installed on this PC and whether they are signed in?
- May its members use the model that is set up in you? That goes to their own account or key and may be charged per use.

Only after a yes to the first. Time limit: 5 minutes, it starts every AI program it finds to look at its version and sign-in.

```powershell
$r = guide '{"op":"look","payload":{"look":true}}'; $r.error
$f = guide "{`"op`":`"find`",`"payload`":{`"program`":`"$me`",`"look`":true}}"; $f.error; $f.value | ConvertTo-Json
$own = (guide '{"op":"scan","payload":{"all":true}}').value.providers | Where-Object { $_.id -eq "own-$me" } | Select-Object -ExpandProperty own
"model set up in you: $($own.model)"
```

`installed` is `false` although you are here: run it once more. **A model is named:** tell your user which one. After a yes to the second question, too:

```powershell
$model = '<the model it named>'
$r = guide "{`"op`":`"own-key`",`"payload`":{`"program`":`"$me`",`"model`":`"$model`"}}"; $r.error; $r.value | ConvertTo-Json
```

Then the rule about an AI chosen before and the `apply` block of step 4, with `own-$me` in place of `$me` in the line that starts with `$r`. Then the test, with that model as `$model`.

**No model is named:** no account or key is set up in you.

- OpenCode then uses its free models, and new projects in Viola start on one of them anyway. Nothing to apply: do the test as it is. Free models can be slow, and they cannot look at pictures, so tell your user that checking footage will not work well.
- DeepSeek Harness needs a key. Your user sets it up in DeepSeek Harness, then you run this again.
