# look ocr, the reading step: read every png in a folder with the Windows built-in text recognizer (Windows.Media.Ocr), write UTF-8 JSON.
# Keep this file pure ASCII: Windows PowerShell 5.1 reads a script without a BOM in the system code page (GBK on Chinese Windows),
# and one multi-byte character in a comment can swallow the next line break (on a Chinese Windows machine param() can end up commented out).
# Arguments: -Dir folder of images, -Out result file, optional -Lang zh-Hans-CN. Exit 0 read; 3 no usable language; 4 not supported.
param([Parameter(Mandatory = $true)][string]$Dir, [Parameter(Mandatory = $true)][string]$Out, [string]$Lang = '')
$ErrorActionPreference = 'Stop'
function Save($obj) { [IO.File]::WriteAllText($Out, (ConvertTo-Json -InputObject $obj -Depth 5 -Compress), [Text.UTF8Encoding]::new($false)) }
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
} catch {
    Save @{ error = 'unsupported'; detail = "$_" }
    exit 4
}
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Await($op, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $null = $task.Wait(-1)
    $task.Result
}
$have = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag })
$engine = $null
if ($Lang) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($Lang))
} else {
    foreach ($tag in @('zh-Hans-CN', 'zh-Hans', 'zh-CN')) {
        if ($have -contains $tag) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($tag)); break }
    }
    if ($null -eq $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
}
if ($null -eq $engine) {
    Save @{ error = 'nolang'; have = $have }
    exit 3
}
$rows = New-Object System.Collections.ArrayList
foreach ($f in (Get-ChildItem -LiteralPath $Dir -Filter '*.png' | Sort-Object Name)) {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f.FullName)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = @($result.Lines | ForEach-Object {
            $r = @($_.Words | ForEach-Object { $_.BoundingRect })
            $left = ($r | Measure-Object -Property X -Minimum).Minimum
            $right = ($r | ForEach-Object { $_.X + $_.Width } | Measure-Object -Maximum).Maximum
            @{ text = $_.Text; left = $left; right = $right }
        })
        $null = $rows.Add(@{ name = $f.Name; width = $bitmap.PixelWidth; lines = $lines })
    } finally {
        $stream.Dispose()
    }
}
Save @{ lang = $engine.RecognizerLanguage.LanguageTag; rows = $rows.ToArray() }
exit 0
