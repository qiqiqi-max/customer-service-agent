$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root ".venv"
$python = Join-Path $venv "Scripts\python.exe"

# Both Windows launchers run this checkout's .venv, even from another active shell.
if (Get-Command uv -CommandType Application -ErrorAction SilentlyContinue) {
    $previousEnvironment = $env:UV_PROJECT_ENVIRONMENT
    try {
        $env:UV_PROJECT_ENVIRONMENT = $venv
        $options = @("sync", "--project", $root, "--frozen", "--inexact")
        if (-not (Test-Path $python)) { $options += @("--python", "3.10") }
        & uv @options
        if ($LASTEXITCODE -ne 0) { throw "Failed to install backend dependencies from uv.lock." }
    } finally {
        $env:UV_PROJECT_ENVIRONMENT = $previousEnvironment
    }
}

if (-not (Test-Path $python)) {
    throw "Install uv with 'python -m pip install uv', then rerun this script."
}
Push-Location -LiteralPath $root
try {
    & $python -c "from backend.main import create_server"
    if ($LASTEXITCODE -ne 0) {
        throw "Backend import failed in $python. Check the error above and run 'uv sync --frozen' from the project root."
    }
} finally {
    Pop-Location
}
