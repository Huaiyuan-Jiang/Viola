# 剪映草稿一键安装器（客户双击 bat 时由 bat 调用）。本文件必须是 UTF-8 带 BOM。
# 由小薇的 draftout 插件（--pack）复制进交付包的 _setup\install.ps1，不要在包里单独改。
# 行为：找到剪映草稿目录 -> 确认剪映没开 -> 把包里的草稿文件夹「搬」进去（同盘改名秒完成，跨盘按文件搬，可中断后重跑）-> 中文报告结果。
# 不改草稿里的 json（只有「另装一份」时改 draft_name 一个字段）。不覆盖已有草稿。
# 测试用环境变量：JY_DRAFT_DIR 目标草稿目录、JY_NO_PAUSE=1 不等按键、JY_PROC_NAME 假进程名、
#   JY_ON_EXISTS=new|cancel 同名时的回答、JY_FAKE_FREE=<字节> 假装目标盘剩余空间、JY_PKG_DIR 包的位置。
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
if ([Console]::IsOutputRedirected) { try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {} }
$noPause = [bool]$env:JY_NO_PAUSE

function Say($t, $c) { if ($c) { Write-Host $t -ForegroundColor $c } else { Write-Host $t } }
function GB($b) { '{0:N1}' -f ($b / 1GB) }

function Get-JyDraftDir {
    # 剪映「设置 -> 草稿位置」：先看 Config\globalSetting 的 currentCustomDraftPath（客户改过位置会写在这里），再看注册表，最后用默认位置
    $sf = Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Config\globalSetting'
    if (Test-Path -LiteralPath $sf) {
        foreach ($line in [IO.File]::ReadAllLines($sf, [Text.Encoding]::UTF8)) {
            if ($line -match '^\s*currentCustomDraftPath\s*=\s*(.+?)\s*$') {
                $v = $Matches[1].Trim('"').Replace('\\', '\').Replace('/', '\').TrimEnd('\')
                if ($v) { return $v }
            }
        }
    }
    $r = Get-ItemProperty -LiteralPath 'HKCU:\Software\Bytedance\JianyingPro\GlobalSettings\History' -ErrorAction SilentlyContinue
    if ($r -and $r.currentCustomDraftPath) { return $r.currentCustomDraftPath.TrimEnd('\') }
    return (Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Projects\com.lveditor.draft')
}

function Test-JyRunning {
    $n = 'JianyingPro'
    if ($env:JY_PROC_NAME) { $n = $env:JY_PROC_NAME }
    return [bool](Get-Process -Name $n -ErrorAction SilentlyContinue)
}

function Set-DraftName($metaPath, $newName) {
    $t = [IO.File]::ReadAllText($metaPath, $utf8)
    $t2 = [regex]::Replace($t, '("draft_name"\s*:\s*")[^"]*(")', { param($x) $x.Groups[1].Value + $newName + $x.Groups[2].Value })
    Add-Type -AssemblyName System.Web.Extensions
    $js = New-Object System.Web.Script.Serialization.JavaScriptSerializer
    $js.MaxJsonLength = [int]::MaxValue
    $o = $js.DeserializeObject($t2)
    if ($o['draft_name'] -ne $newName) { throw '改草稿名字失败，草稿信息文件结构不对。' }
    [IO.File]::WriteAllText($metaPath, $t2, $utf8)
}

try {
    $pkg = $env:JY_PKG_DIR
    if (-not $pkg) { $pkg = Split-Path -Parent $PSScriptRoot }
    $pkg = $pkg.TrimEnd('\')

    # 1. 找安装包里的草稿文件夹
    $cands = @(Get-ChildItem -LiteralPath $pkg -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'draft_meta_info.json') })
    $marker = Join-Path $pkg '_setup\installed.txt'
    if ($cands.Count -eq 0) {
        if (Test-Path -LiteralPath $marker) {
            $info = (Get-Content -LiteralPath $marker -Encoding UTF8) -join "`n"
            throw "这个安装包里的草稿已经装进剪映了，包里不再有草稿文件。`n$info`n如果想重新装一份，请重新下载安装包。"
        }
        throw '在这个文件夹里找不到草稿文件夹。请先把下载的压缩包完整解压，再双击里面的「双击安装剪映草稿.bat」，不要把 bat 单独拷到别处，也不要在压缩包里直接运行。'
    }
    if ($cands.Count -gt 1) { throw "这个文件夹里有 $($cands.Count) 份草稿，不知道装哪一份。请只留一份草稿文件夹。" }
    $draftName = $cands[0].Name
    $src = $cands[0].FullName

    Say ''
    Say "剪映草稿安装：$draftName"
    Say ''

    # 2. 找剪映草稿目录（不存在就报错，绝不新建）
    if ($env:JY_DRAFT_DIR) { $dstRoot = $env:JY_DRAFT_DIR.TrimEnd('\') } else { $dstRoot = Get-JyDraftDir }
    Say "剪映的草稿位置：$dstRoot" 'Cyan'
    if (-not (Test-Path -LiteralPath $dstRoot -PathType Container)) {
        throw "找不到剪映的草稿文件夹：$dstRoot`n请先打开一次剪映再关掉，让它自己建好；如果你在剪映里改过草稿位置，请打开剪映，点右上角「设置」，在「草稿位置」里确认文件夹还在（比如移动硬盘有没有插上），然后重新双击本 bat。"
    }

    # 3. 剪映开着就先关掉（不替客户强杀）
    while (Test-JyRunning) {
        Say ''
        Say '【请先关闭剪映】检测到剪映正在运行。' 'Yellow'
        Say '请关闭剪映的窗口。如果窗口关了还是提示，请在屏幕右下角托盘里右键剪映图标选「退出」，或在任务管理器里结束「剪映专业版」。'
        if ($noPause) { throw '剪映正在运行，没有安装。请先关闭剪映再重新双击。' }
        $a = Read-Host '关好后按回车再检查一次；不想装了就输入 q 再按回车'
        if ($a -match '^[qQ]') { throw '你选择了退出，没有改动任何东西。' }
    }

    # 4. 重名处理：绝不覆盖
    $name = $draftName
    $dst = Join-Path $dstRoot $name
    $mode = 'fresh'
    if (Test-Path -LiteralPath $dst) {
        if (Test-Path -LiteralPath (Join-Path $dst 'draft_meta_info.json')) {
            Say ''
            Say "剪映里已经有一个叫「$draftName」的草稿了（可能是上次装好的，也可能你已经在里面改过内容）。" 'Yellow'
            Say '为了不弄丢你的修改，不会覆盖它。'
            Say "  输入 2 再按回车：另外装一份新的，名字叫「${draftName}_2」"
            Say '  直接按回车：取消，什么都不改'
            if ($noPause) { $a = if ($env:JY_ON_EXISTS -eq 'new') { '2' } else { '' } } else { $a = Read-Host '你的选择' }
            if ($a.Trim() -ne '2') {
                Say ''
                Say '已取消，没有改动任何东西。' 'Green'
                exit 3
            }
            $name = $null
            for ($i = 2; $i -lt 100; $i++) {
                $n = "${draftName}_$i"
                $p = Join-Path $dstRoot $n
                if (-not (Test-Path -LiteralPath $p)) { $name = $n; $mode = 'fresh'; break }
                if (-not (Test-Path -LiteralPath (Join-Path $p 'draft_meta_info.json'))) { $name = $n; $mode = 'resume'; break }
            }
            if (-not $name) { throw '同名草稿太多了，请先在剪映里删掉不要的。' }
            $dst = Join-Path $dstRoot $name
        } else {
            $mode = 'resume'   # 上次搬到一半被打断：目录在、但草稿信息文件还没搬过去
        }
    }
    if ($mode -eq 'resume') { Say '发现上次没装完，这次接着装。' 'Yellow' }

    # 5. 记下要搬的文件，搬完逐个核对大小
    $files = @(Get-ChildItem -LiteralPath $src -Recurse -File -Force)
    $expect = @{}
    $total = 0
    foreach ($f in $files) { $expect[$f.FullName.Substring($src.Length + 1)] = $f.Length; $total += $f.Length }
    $sameVol = ([IO.Path]::GetPathRoot($src) -ieq [IO.Path]::GetPathRoot($dstRoot))

    Say ''
    if ($mode -eq 'fresh' -and $sameVol) {
        Say "正在把草稿放进剪映（和安装包在同一个盘，瞬间完成，不占额外空间）……"
        [IO.Directory]::Move($src, $dst)
        if ($name -ne $draftName) { Set-DraftName (Join-Path $dst 'draft_meta_info.json') $name; $expect['draft_meta_info.json'] = (Get-Item -LiteralPath (Join-Path $dst 'draft_meta_info.json')).Length }
    } else {
        # 跨盘（或接着上次）：先看目标盘空位，再按文件搬（搬完一个删一个源文件，被打断后重跑会接着搬）
        $free = $null
        if ($env:JY_FAKE_FREE) { $free = [int64]$env:JY_FAKE_FREE }
        else { try { $free = (New-Object System.IO.DriveInfo ([IO.Path]::GetPathRoot($dstRoot))).AvailableFreeSpace } catch {} }
        $need = $total + 200MB
        if ($null -ne $free -and $free -lt $need) {
            throw ("目标盘空间不够：草稿还需要约 {0} GB，现在只剩 {1} GB。`n请先清理一些文件（比如回收站、不用的视频），然后重新双击本 bat。已经搬过去的部分不会丢，也不会重来。" -f (GB $total), (GB $free))
        }
        Say ("正在把草稿搬进剪映（约 {0} GB，需要几分钟，请不要关这个窗口）……" -f (GB $total))
        $metaSrc = Join-Path $src 'draft_meta_info.json'
        & robocopy.exe $src $dst /E /MOVE /XF $metaSrc /R:3 /W:3 /NFL /NDL /NJH /NJS
        if ($LASTEXITCODE -ge 8) {
            throw "搬运没有全部完成（错误码 $LASTEXITCODE）。可能是目标盘满了，或有文件被别的程序占用。解决后重新双击本 bat，会接着搬，不会重来。"
        }
        # 草稿信息文件最后搬：它一到位，剪映才认这是一份完整草稿
        $metaDst = Join-Path $dst 'draft_meta_info.json'
        if ($name -ne $draftName) {
            [IO.File]::Copy($metaSrc, $metaDst, $true)
            Set-DraftName $metaDst $name
            $expect['draft_meta_info.json'] = (Get-Item -LiteralPath $metaDst).Length
            Remove-Item -LiteralPath $metaSrc -Force
        } else {
            Move-Item -LiteralPath $metaSrc -Destination $metaDst -Force
        }
        if ((Test-Path -LiteralPath $src) -and -not (Get-ChildItem -LiteralPath $src -Force)) { Remove-Item -LiteralPath $src -Force }
    }

    # 6. 核对：每个文件都在、大小一致
    $bad = 0
    foreach ($k in $expect.Keys) {
        $p = Join-Path $dst $k
        if (-not (Test-Path -LiteralPath $p -PathType Leaf) -or (Get-Item -LiteralPath $p -Force).Length -ne $expect[$k]) { Say "文件不对：$k" 'Red'; $bad++ }
    }
    if ($bad -gt 0) { throw "核对没通过，有 $bad 个文件缺失或大小不对。请重新下载安装包再试。" }

    [IO.File]::WriteAllText($marker, "草稿「$name」已经装进剪映：$dstRoot", $utf8)
    Say ''
    Say "安装成功！草稿「$name」已经放进剪映的草稿位置，共 $($expect.Count) 个文件，已核对无误。" 'Green'
    Say '现在打开剪映，首页第一个草稿就是它，双击打开即可。' 'Green'
    exit 0
} catch {
    Say ''
    Say ('安装没有完成：' + $_.Exception.Message) 'Red'
    exit 1
}
