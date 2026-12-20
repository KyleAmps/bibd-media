$ErrorActionPreference = 'Stop'

$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $projectRoot

$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$gui = Join-Path $projectRoot '.venv\Scripts\bibd-media-gui.exe'

if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'The project virtual environment is missing.' -ForegroundColor Yellow
    Write-Host 'Create it and install project dependencies with:'
    Write-Host '  py -3.11 -m venv .venv'
    Write-Host '  .\.venv\Scripts\python.exe -m pip install -e ".[dev]"'
    return
}

if (-not (Test-Path -LiteralPath $gui)) {
    Write-Host 'The bibd-media GUI launcher is missing.' -ForegroundColor Yellow
    Write-Host 'From the project folder run:'
    Write-Host '  .\.venv\Scripts\python.exe -m pip install -e ".[dev]"'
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
& $gui
if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0) {
    Write-Warning ('GUI exited with status {0}.' -f $LASTEXITCODE)
}
