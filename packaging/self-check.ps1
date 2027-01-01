param(
    [string]$Bundle = (Join-Path $PSScriptRoot '..\dist\SPAS'),
    [switch]$IncludeUpdates,
    [switch]$IncludeTutorialRequest
)

$ErrorActionPreference = 'Stop'
$bundlePath = (Resolve-Path -LiteralPath $Bundle).Path
$root = Join-Path ([IO.Path]::GetTempPath()) ("SPAS 打包自检 " + [Guid]::NewGuid())
$replaced = Join-Path $root '新安装 目录'
$fresh = Join-Path $root '首次运行 数据'
$legacy = Join-Path $root '旧版迁移 数据'
New-Item -ItemType Directory -Path $root | Out-Null
Copy-Item -LiteralPath $bundlePath -Destination $replaced -Recurse

function Invoke-Smoke([string]$Install, [string]$Mode, [string]$Data) {
    $report = Join-Path $root "$Mode.json"
    $application = Join-Path $Install 'SPAS.exe'
    $arguments = "--self-check `"$report`" $Mode `"$Data`""
    $process = Start-Process -FilePath $application -ArgumentList $arguments `
        -WorkingDirectory $root -WindowStyle Hidden -PassThru
    if (-not $process.WaitForExit(45000)) {
        Stop-Process -InputObject $process
        throw "SPAS $Mode self-check timed out."
    }
    if (-not (Test-Path -LiteralPath $report)) {
        throw "SPAS did not write its $Mode report (exit $($process.ExitCode))."
    }
    $result = Get-Content -Raw -Encoding UTF8 -LiteralPath $report | ConvertFrom-Json
    if ($process.ExitCode -ne 0 -or -not $result.ok -or -not $result.frozen) {
        throw ($result | ConvertTo-Json -Depth 5)
    }
    $result | ConvertTo-Json -Depth 5 -Compress
}

$savedPath = $env:Path
$savedPythonPath = $env:PYTHONPATH
$savedPythonHome = $env:PYTHONHOME
$savedPlugins = $env:QT_PLUGIN_PATH
$savedAppData = $env:LOCALAPPDATA
try {
    $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:PYTHONPATH = $null
    $env:PYTHONHOME = $null
    $env:QT_PLUGIN_PATH = $null
    if ($IncludeTutorialRequest) {
        $env:LOCALAPPDATA = Join-Path $root '安装器教程 数据'
        $program = Join-Path $bundlePath 'SPAS.exe'
        $task = Start-Process -FilePath $program -ArgumentList '--prepare-tutorial' `
            -WorkingDirectory $root -WindowStyle Hidden -PassThru
        if (-not $task.WaitForExit(15000)) {
            Stop-Process -InputObject $task
            throw 'SPAS tutorial request timed out.'
        }
        $files = @(Get-ChildItem -LiteralPath $env:LOCALAPPDATA -Recurse -File)
        if ($task.ExitCode -ne 0 -or $files.Count -ne 1 -or $files[0].Name -ne 'tutorial.request') {
            throw 'SPAS tutorial request did not create only the isolated marker.'
        }
        $env:LOCALAPPDATA = $savedAppData
        Write-Output 'Tutorial request helper created only the isolated marker.'
    }
    Invoke-Smoke $bundlePath 'fresh' $fresh
    Invoke-Smoke $bundlePath 'migrate' $legacy
    Invoke-Smoke $replaced 'reopen' $legacy
    Invoke-Smoke $replaced 'diagnostics' (Join-Path $root '诊断 数据')
    Invoke-Smoke $replaced 'native' (Join-Path $root '原生 数据')
    if ($IncludeUpdates) {
        Invoke-Smoke $bundlePath 'updates' 'synthetic'
    }
} finally {
    $env:Path = $savedPath
    $env:PYTHONPATH = $savedPythonPath
    $env:PYTHONHOME = $savedPythonHome
    $env:QT_PLUGIN_PATH = $savedPlugins
    $env:LOCALAPPDATA = $savedAppData
}

$files = Get-ChildItem -LiteralPath $replaced -Recurse -File
foreach ($name in @(
    'qwindows.dll', 'qoffscreen.dll', 'python312.dll', 'spas.ico', 'spas.png',
    'config.default.ini', 'onnxruntime.dll', 'onnxruntime_providers_shared.dll', 'cv2.pyd'
)) {
    if (-not ($files | Where-Object Name -EQ $name)) { throw "Missing from bundle: $name" }
}
if (($files | Where-Object Extension -EQ '.onnx').Count -lt 3) {
    throw 'Missing RapidOCR model files.'
}
if ($files | Where-Object { $_.Name -match '^config\.(ini|invalid-|previous-)|\.(sqlite3?|db|log)$' }) {
    throw 'Found personal data or runtime logs in the bundle.'
}
Write-Output "Reports and isolated data: $root"
