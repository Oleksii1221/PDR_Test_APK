param(
    [switch]$Demo,
    [string]$DatasetPath,
    [ValidateRange(1, 65535)][int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Install the site dependencies in .venv first; see README.md.'
}
if ($Demo -and $DatasetPath) {
    throw 'Choose either -Demo or -DatasetPath.'
}
if (-not $Demo -and -not $DatasetPath) {
    throw 'Provide -DatasetPath for reviewed content, or -Demo for synthetic preview content.'
}

Push-Location $projectRoot
try {
    if ($Demo) {
        & $python tools\create_demo_dataset.py
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the demo dataset.' }
        $DatasetPath = Join-Path $projectRoot 'data\demo\dataset.json'
        Write-Host 'Synthetic preview only. These are not official PDR questions.'
    }
    $env:PDR_DATASET_PATH = (Resolve-Path -LiteralPath $DatasetPath).Path
    $env:PDR_DATABASE_PATH = Join-Path $projectRoot 'data\preview.sqlite3'
    $env:PDR_COOKIE_SECURE = '0'
    Write-Host "Open http://127.0.0.1:$Port ; press Ctrl+C to stop."
    & $python -m uvicorn pdr_web.app:app --host 127.0.0.1 --port $Port
} finally {
    Pop-Location
}
