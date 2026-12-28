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

function Get-PackageDigest($path) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $stream = [IO.File]::OpenRead($path)
        try { return [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '') }
        finally { $stream.Dispose() }
    } finally { $hash.Dispose() }
}

function Test-PointsAway($p) {
    # 云盘同步过的文件和文件夹也带重解析标记，内容还是它自己的。这里只认快捷方式和目录联接。
    if (-not ([IO.File]::GetAttributes($p) -band [IO.FileAttributes]::ReparsePoint)) { return $false }
    return (Get-Item -LiteralPath $p -Force).LinkType -in @('SymbolicLink', 'Junction')
}

function Get-Inside($top) {
    # 里面的每个文件，链接只列出来、不往里走。Get-ChildItem -Recurse 会跳过云盘同步过的文件夹，所以逐层看。
    $todo = New-Object Collections.Stack
    $todo.Push($top)
    while ($todo.Count) {
        foreach ($p in [IO.Directory]::GetFileSystemEntries($todo.Pop())) {
            if ([IO.Directory]::Exists($p) -and -not (Test-PointsAway $p)) { $todo.Push($p) } else { $p }
        }
    }
}

function Assert-PackageFile($p, $k) {
    if (-not [IO.File]::Exists($p) -or (Get-Item -LiteralPath $p -Force).Length -ne $expect[$k]) {
        throw "文件缺失或大小不对：$k。请重新解压安装包。"
    }
    $dir = $p
    while ($dir -and $dir -ne $pkg -and $dir -ne $dstRoot) {
        if (Test-PointsAway $dir) { throw "文件经过链接，没有搬动：$k" }
        $dir = [IO.Path]::GetDirectoryName($dir)
    }
    if ((Get-PackageDigest $p) -ne $hashes[$k]) {
        throw "文件内容已变，没有搬动：$k。请保留改动，另找空文件夹重新解压。"
    }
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

    # 打包时的清单不随搬运进度改变。一次只允许一个安装程序处理这个包。
    $lock = [IO.File]::Open((Join-Path $pkg '_setup\install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    $list = Join-Path $pkg '_setup\files.json'
    if (-not [IO.File]::Exists($list)) { throw '安装包缺少文件清单，请用小薇重新导一份安装包。' }
    $plan = [IO.File]::ReadAllText($list, $utf8) | ConvertFrom-Json
    if ($plan.id -notmatch '^[a-f0-9]{32}$' -or $plan.draft -ne $draftName) { throw '文件清单和草稿不一致，请重新解压。' }
    $expect = @{}
    $hashes = @{}
    foreach ($entry in $plan.files.PSObject.Properties) {
        $rel = $entry.Name.Replace('/', '\')
        if ($rel -match '(^|\\)(\.{0,2})(\\|$)|:' -or $entry.Value -le 0) { throw "清单里的文件不对：$rel" }
        $digest = $plan.sha256.($entry.Name)
        if ($digest -notmatch '^[a-f0-9]{64}$' -or $expect.ContainsKey($rel) -or $rel -match '[. ](\\|$)') {
            throw "清单缺少有效的文件校验信息：$rel。请用小薇重新导一份安装包。"
        }
        $hashes[$rel] = $digest
        $expect[$rel] = [int64]$entry.Value
    }
    if (-not $expect.ContainsKey('draft_meta_info.json') -or -not $expect.ContainsKey('draft_content.json')) { throw '草稿文件清单不完整。' }
    $record = Join-Path $pkg '_setup\moving.json'
    $stage = Join-Path $dstRoot ('.安装中-' + $plan.id)
    $pending = [IO.File]::Exists($record)
    if ($pending) {
        $move = [IO.File]::ReadAllText($record, $utf8) | ConvertFrom-Json
        if ($move.key -notmatch '^[a-f0-9]{32}$') { throw '上次安装记录不完整，请另找空文件夹重新解压。' }
        if ($move.stage -eq "$stage-$($move.key)") { $stage = $move.stage }
        if ($move.stage -ne $stage -or -not [IO.Directory]::Exists($stage) -or
            [IO.File]::ReadAllText((Join-Path $stage 'owner'), $utf8) -ne $move.key) {
            throw '上次安装的位置变了，请恢复原来的草稿位置或重新解压安装包。'
        }
    }

    # 4. 重名处理：绝不覆盖
    $name = $draftName
    $dst = Join-Path $dstRoot $name
    if (Test-Path -LiteralPath $dst) {
        Say "剪映的草稿位置已有同名文件或文件夹「$draftName」，不会覆盖它。" 'Yellow'
        Say '  输入 2 再按回车：另外装一份新的'
        Say '  直接按回车：取消，什么都不改'
        if ($noPause) { $a = if ($env:JY_ON_EXISTS -eq 'new') { '2' } else { '' } } else { $a = Read-Host '你的选择' }
        if ($a.Trim() -ne '2') {
            Say '已取消，没有改动任何东西。' 'Green'
            exit 3
        }
        for ($i = 2; $i -lt 100; $i++) {
            $name = "${draftName}_$i"
            $dst = Join-Path $dstRoot $name
            if (-not (Test-Path -LiteralPath $dst)) { break }
        }
        if ($i -ge 100) { throw '同名草稿太多了，请换个名字再试。' }
    }

    # 5. 每份文件只认清单上的位置和长度。没搬过的核对源文件，已搬的核对暂存文件。
    if (-not $pending) {
        $key = [guid]::NewGuid().ToString('N')
        if ([IO.Directory]::Exists($stage)) { $stage = "$stage-$key" }
    }
    $payload = Join-Path $stage 'draft'
    $meta = 'draft_meta_info.json'
    $total = 0
    foreach ($k in $expect.Keys) {
        $p = Join-Path $src $k
        if ($pending -and $k -ne $meta -and [IO.File]::Exists((Join-Path $payload $k))) {
            $p = Join-Path $payload $k
        } else { $total += $expect[$k] }
        Assert-PackageFile $p $k
    }
    # 主文件与时间线副本都要能在清单里找到它们的素材。
    foreach ($k in $expect.Keys) {
        if ($k -ne 'draft_content.json' -and $k -notlike 'Timelines\*\draft_content.json') { continue }
        $p = Join-Path $src $k
        if ($pending -and [IO.File]::Exists((Join-Path $payload $k))) { $p = Join-Path $payload $k }
        $doc = [IO.File]::ReadAllText($p, $utf8) | ConvertFrom-Json
        foreach ($item in @($doc.materials.videos) + @($doc.materials.audios)) {
            if ($null -eq $item -or $item.type -in @('video_original_sound', 'solid', 'color')) { continue }
            if ($item.path -notmatch '^##_draftpath_placeholder_[0-9a-f-]{36}_##/((video|image|audio)/[^/\\]+)$') {
                throw "草稿素材路径不对：$($item.id)。请用小薇重新导一份安装包。"
            }
            $resource = $Matches[1].Replace('/', '\')
            if (-not $expect.ContainsKey($resource)) { throw "安装清单缺少草稿引用的素材：$resource。请用小薇重新导一份安装包。" }
        }
    }
    $sameVol = ([IO.Path]::GetPathRoot($src) -ieq [IO.Path]::GetPathRoot($dstRoot))
    if ($pending -and (@($stage) + @(Get-Inside $stage) | Where-Object { Test-PointsAway $_ })) { throw '暂存目录含有链接，请重新解压安装包。' }
    if ($pending) {
        # 上次抄到一半的，是这个脚本自己起的名字，不会再用。先收掉再算空间。
        foreach ($f in [IO.Directory]::GetFiles($stage)) {
            if ([IO.Path]::GetFileName($f) -match '^[a-f0-9]{32}\.(part|json)$') { [IO.File]::Delete($f) }
        }
    }
    if ($sameVol -and ($dstRoot -eq $src -or $dstRoot.StartsWith($src + '\', [StringComparison]::OrdinalIgnoreCase))) {
        throw '剪映的草稿位置不能选在要安装的草稿里面。'
    }
    if (-not $sameVol) {
        $free = $null
        if ($env:JY_FAKE_FREE) { $free = [int64]$env:JY_FAKE_FREE }
        else { try { $free = (New-Object System.IO.DriveInfo ([IO.Path]::GetPathRoot($dstRoot))).AvailableFreeSpace } catch {} }
        if ($null -ne $free -and $free -lt $total + 200MB) {
            throw ("目标盘空间不够：草稿还需要约 {0} GB，现在只剩 {1} GB。请腾出空间再双击。" -f (GB $total), (GB $free))
        }
    }
    if (-not $pending) {
        New-Item -ItemType Directory -Path $stage | Out-Null
        [IO.File]::WriteAllText((Join-Path $stage 'owner'), $key, $utf8)
        $temp = "$record.$key"
        [IO.File]::WriteAllText($temp, (@{stage=$stage;key=$key} | ConvertTo-Json), $utf8)
        [IO.File]::Move($temp, $record)
    } else { Say '发现上次没装完，这次接着装。' 'Yellow' }
    Say ("正在把草稿搬进剪映（约 {0} GB，请不要关这个窗口）……" -f (GB $total))
    foreach ($k in $expect.Keys) {
        if ($k -eq $meta) { continue }
        $from = Join-Path $src $k
        $to = Join-Path $payload $k
        if (-not [IO.File]::Exists($to)) {
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($to)) | Out-Null
            if ($sameVol) { [IO.File]::Move($from, $to) }
            else {
                $part = Join-Path $stage ([guid]::NewGuid().ToString('N') + '.part')
                [IO.File]::Copy($from, $part)
                Assert-PackageFile $part $k
                [IO.File]::Move($part, $to)
                Assert-PackageFile $from $k
                [IO.File]::Delete($from)
            }
        }
        if ((Get-Item -LiteralPath $to).Length -ne $expect[$k]) { throw "没有搬完整：$k" }
        # 暂存文件已经在时，原位置后来出现的文件一律保留。
    }
    foreach ($k in $expect.Keys) {
        if ($k -ne $meta) { Assert-PackageFile (Join-Path $payload $k) $k }
    }
    $metaSrc = Join-Path $src $meta
    $metaDst = Join-Path $payload $meta
    Assert-PackageFile $metaSrc $meta
    $ready = Join-Path $stage ([guid]::NewGuid().ToString('N') + '.json')
    [IO.File]::Copy($metaSrc, $ready)
    if ($name -ne $draftName) { Set-DraftName $ready $name }
    if ([IO.File]::Exists($metaDst)) {
        if ((Get-PackageDigest $ready) -ne (Get-PackageDigest $metaDst)) {
            throw '暂存的草稿信息有变，请另找空文件夹重新解压。'
        }
        [IO.File]::Delete($ready)
    } else { [IO.File]::Move($ready, $metaDst) }
    $expect[$meta] = (Get-Item -LiteralPath $metaDst).Length
    foreach ($f in Get-Inside $payload) {
        if (-not $expect.ContainsKey($f.Substring($payload.Length + 1))) { throw "暂存目录多了别的文件，没有搬动：$([IO.Path]::GetFileName($f))" }
    }
    [IO.Directory]::Move($payload, $dst)
    if ((Get-PackageDigest $metaSrc) -eq $hashes[$meta]) { [IO.File]::Delete($metaSrc) }
    [IO.File]::Delete($record)
    [IO.File]::Delete((Join-Path $stage 'owner'))
    if (-not (Get-ChildItem -LiteralPath $stage -Force)) { [IO.Directory]::Delete($stage) }
    # 同盘也只移动清单上的文件。只尝试收起原有清单对应的空目录。
    $dirs = @{}
    foreach ($k in $expect.Keys) {
        $dir = [IO.Path]::GetDirectoryName((Join-Path $src $k))
        while ($dir -and $dir.Length -ge $src.Length) {
            $dirs[$dir] = $true
            $dir = [IO.Path]::GetDirectoryName($dir)
        }
    }
    foreach ($dir in ($dirs.Keys | Sort-Object Length -Descending)) {
        try { [IO.Directory]::Delete($dir) } catch [IO.IOException] {} catch [UnauthorizedAccessException] {}
    }

    # 包里还剩哪些没装：后来放进去的、改过的。和装进去的一样的不说。
    $left = @()
    if ([IO.Directory]::Exists($src)) {
        foreach ($f in Get-Inside $src) {
            $k = $f.Substring($src.Length + 1)
            if ([IO.Path]::GetFileName($f) -in @('desktop.ini', 'Thumbs.db')) { continue }
            $same = $false
            if ($hashes.ContainsKey($k) -and -not (Test-PointsAway $f)) { try { $same = (Get-PackageDigest $f) -eq $hashes[$k] } catch {} }
            if (-not $same) { $left += $k }
        }
    }

    # 6. 核对：每个文件都在、大小一致
    $bad = 0
    foreach ($k in $expect.Keys) {
        $p = Join-Path $dst $k
        if (-not (Test-Path -LiteralPath $p -PathType Leaf) -or (Get-Item -LiteralPath $p -Force).Length -ne $expect[$k]) { Say "文件不对：$k" 'Red'; $bad++ }
    }
    if ($bad -gt 0) { throw "核对没通过，有 $bad 个文件缺失或大小不对。请重新下载安装包再试。" }

    if (-not (Test-Path -LiteralPath $marker)) {
        $doneFile = "$marker.$([guid]::NewGuid().ToString('N'))"
        [IO.File]::WriteAllText($doneFile, "草稿「$name」已经装进剪映：$dstRoot", $utf8)
        [IO.File]::Move($doneFile, $marker)
    }
    Say ''
    Say "安装成功！草稿「$name」已经放进剪映的草稿位置，共 $($expect.Count) 个文件，已核对无误。" 'Green'
    Say '现在打开剪映，首页第一个草稿就是它，双击打开即可。' 'Green'
    if ($left.Count) {
        $names = (@($left | Sort-Object | Select-Object -First 5) -join '、') + $(if ($left.Count -gt 5) { ' 等' } else { '' })
        Say "安装包的「$draftName」文件夹里还有 $($left.Count) 个文件没有装进剪映，是后来放进去的或者改过的：$names。删安装包之前先看一眼要不要留。" 'Yellow'
    }
    # 换一份重新解压的包装好以后，以前没装完的还占着地方。不替客户删，只说在哪。
    foreach ($old in [IO.Directory]::GetDirectories($dstRoot, ".安装中-$($plan.id)*")) {
        $size = 0
        try { foreach ($f in Get-Inside $old) { $size += (Get-Item -LiteralPath $f -Force).Length } } catch { continue }
        Say "以前装到一半留下的文件夹还在$(if ($size -ge 100MB) { "，占 $(GB $size) GB" })：$old。这份草稿已经装好了，没有别的安装窗口开着的话，可以把它删掉。" 'Yellow'
    }
    exit 0
} catch {
    Say ''
    Say ('安装没有完成：' + $_.Exception.Message) 'Red'
    exit 1
}
