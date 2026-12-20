$ErrorActionPreference = 'Stop'

$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $projectRoot

$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$pythonw = Join-Path $projectRoot '.venv\Scripts\pythonw.exe'
$gui = Join-Path $projectRoot '.venv\Scripts\bibd-media-gui.exe'

if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'The project virtual environment is missing.' -ForegroundColor Yellow
    Write-Host 'Create it and install project dependencies with:'
    Write-Host '  py -3.11 -m venv .venv'
    Write-Host '  .\.venv\Scripts\python.exe -m pip install -e ".[dev]"'
    Read-Host 'Press Enter to close this window'
    return
}

if (-not (Test-Path -LiteralPath $pythonw)) {
    Write-Host 'The virtual environment Python windowless launcher is missing.' `
        -ForegroundColor Yellow
    Read-Host 'Press Enter to close this window'
    return
}

if (-not (Test-Path -LiteralPath $gui)) {
    Write-Host 'The bibd-media GUI launcher is missing.' -ForegroundColor Yellow
    Write-Host 'From the project folder run:'
    Write-Host '  .\.venv\Scripts\python.exe -m pip install -e ".[dev]"'
    Read-Host 'Press Enter to close this window'
    return
}

$requiredTools = @('ffmpeg', 'ffprobe')
$missingTools = @(
    foreach ($tool in $requiredTools) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            $tool
        }
    }
)
if ($missingTools.Count -gt 0) {
    Write-Warning (
        'Media processing needs these commands on PATH: {0}' -f
        ($missingTools -join ', ')
    )
}

Write-Host ('Project: {0}' -f $projectRoot)
Write-Host 'Starting bibd-media GUI. VLC is loaded only when playback is requested.'
$process = Start-Process `
    -FilePath $pythonw `
    -ArgumentList @('-m', 'bibd_media.gui') `
    -WorkingDirectory $projectRoot `
    -PassThru

$windowReady = $false
for ($attempt = 0; $attempt -lt 120; $attempt++) {
    $process.Refresh()
    if ($process.HasExited) {
        Write-Warning (
            'The GUI exited before its window appeared (status {0}).' -f
            $process.ExitCode
        )
        Read-Host 'Press Enter to close this window'
        return
    }
    if ($process.MainWindowHandle -ne [IntPtr]::Zero) {
        $windowReady = $true
        break
    }
    $children = Get-CimInstance Win32_Process -Filter (
        'ParentProcessId = {0}' -f $process.Id
    )
    foreach ($child in $children) {
        $childProcess = Get-Process -Id $child.ProcessId `
            -ErrorAction SilentlyContinue
        if ($null -ne $childProcess -and
            $childProcess.MainWindowHandle -ne [IntPtr]::Zero) {
            $windowReady = $true
            break
        }
    }
    if ($windowReady) {
        break
    }
    Start-Sleep -Milliseconds 250
}

if (-not $windowReady) {
    Write-Warning 'The GUI process is running but its window did not appear.'
    Read-Host 'Press Enter to close this window'
}
