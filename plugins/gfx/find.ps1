# gfx find / gfx mark --find, the reading step: read one image with the Windows built-in text recognizer (Windows.Media.Ocr)
# and write every line with the box of each word (pixels) as UTF-8 JSON.
# Keep this file pure ASCII: Windows PowerShell 5.1 reads a script without a BOM in the system code page (GBK on Chinese Windows).
# Arguments: -Img image file, -Out result file, optional -Lang zh-Hans-CN. Exit 0 read; 3 no usable language; 4 not supported.
param([Parameter(Mandatory = $true)][string]$Img, [Parameter(Mandatory = $true)][string]$Out, [string]$Lang = '')
$ErrorActionPreference = 'Stop'
function Save($obj) { [IO.File]::WriteAllText($Out, (ConvertTo-Json -InputObject $obj -Depth 6 -Compress), [Text.UTF8Encoding]::new($false)) }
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
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Img)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $lines = @($result.Lines | ForEach-Object {
        $words = @($_.Words | ForEach-Object { $b = $_.BoundingRect; @{ text = $_.Text; x = $b.X; y = $b.Y; w = $b.Width; h = $b.Height } })
        @{ text = $_.Text; words = $words }
    })
    Save @{ lang = $engine.RecognizerLanguage.LanguageTag; width = $bitmap.PixelWidth; height = $bitmap.PixelHeight; lines = $lines }
} finally {
    $stream.Dispose()
}
exit 0
