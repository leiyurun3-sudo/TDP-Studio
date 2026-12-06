[CmdletBinding()]
param(
    [ValidateRange(1, 65535)][int]$Port = 9355,
    [string]$Store = (Join-Path $PSScriptRoot 'studio/data_store'),
    [switch]$Setup,
    [switch]$Demo
)

$ErrorActionPreference = 'Stop'
function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Executable exited with $LASTEXITCODE" }
}

$studio = Join-Path $PSScriptRoot 'studio'
$python = Join-Path $studio '.venv/Scripts/python.exe'
$dist = Join-Path $studio 'frontend/dist/index.html'
$env:TDP_STUDIO_STORE = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Store)
Push-Location $PSScriptRoot
try {
    if ($Setup -or !(Test-Path $python) -or !(Test-Path $dist)) {
        $cache = Join-Path $studio '.cache'
        [void](New-Item -ItemType Directory -Force -Path $cache)
        $env:PIP_CACHE_DIR = Join-Path $cache 'pip'
        $env:npm_config_cache = Join-Path $cache 'npm'
        if (!(Test-Path $python)) {
            if (Get-Command py -ErrorAction SilentlyContinue) {
                Invoke-Checked 'py' @('-3', '-m', 'venv', (Join-Path $studio '.venv'))
            } else {
                Invoke-Checked 'python' @('-m', 'venv', (Join-Path $studio '.venv'))
            }
        }
        Invoke-Checked $python @('-m', 'pip', 'install', '-r', 'studio/backend/requirements.txt')
        Push-Location (Join-Path $studio 'frontend')
        try {
            Invoke-Checked 'npm.cmd' @('ci', '--no-fund', '--no-audit')
            Invoke-Checked 'npm.cmd' @('run', 'build')
        } finally { Pop-Location }
    }
    if ($Demo) { Invoke-Checked $python @('-m', 'studio.backend.seed_mock_data') }
    Write-Host "TDP Studio   http://127.0.0.1:$Port/   |   $env:TDP_STUDIO_STORE"
    Invoke-Checked $python @('-m', 'uvicorn', 'studio.serve:app', '--host', '127.0.0.1', '--port', "$Port")
} finally { Pop-Location }
