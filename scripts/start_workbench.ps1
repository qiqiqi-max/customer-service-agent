param([switch]$BackendOnly, [switch]$NoBrowser)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $PSScriptRoot
$frontendDir = Join-Path $scriptDir "frontend"
$pythonExe = Join-Path $scriptDir ".venv\Scripts\python.exe"
$alembicExe = Join-Path $scriptDir ".venv\Scripts\alembic.exe"
$envFile = Join-Path $scriptDir ".env.local"

function Write-Step {
    param([string]$Message)
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Load-EnvFile {
    param([string]$Path)

    Get-Content -Path $Path | ForEach-Object {
        $line = $_.Trim()
        if (-not $line -or $line.StartsWith("#")) {
            return
        }

        $parts = $line -split "=", 2
        if ($parts.Count -ne 2) {
            return
        }

        [System.Environment]::SetEnvironmentVariable(
            $parts[0].Trim(),
            $parts[1].Trim(),
            "Process"
        )
    }
}

function Wait-ForService {
    param(
        [string]$HealthUrl,
        [int]$TimeoutSeconds = 30
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing $HealthUrl -TimeoutSec 3
            if ($response.StatusCode -eq 200) {
                return
            }
        } catch {
            Start-Sleep -Milliseconds 800
        }
    }

    throw "Backend service did not become healthy within $TimeoutSeconds seconds."
}

Set-Location $scriptDir

& (Join-Path $PSScriptRoot "setup_backend.ps1")

if (-not (Test-Path $alembicExe)) {
    throw "Alembic executable not found: $alembicExe"
}

if (-not (Test-Path $envFile)) {
    throw "Missing .env.local. Copy .env.local.example to .env.local first."
}

if (-not $BackendOnly -and -not (Test-Path $frontendDir)) {
    throw "Frontend directory not found: $frontendDir"
}

Write-Step "Loading local environment"
Load-EnvFile -Path $envFile

Write-Step "Applying database migrations"
& $alembicExe -c (Join-Path $scriptDir "alembic.ini") upgrade head
if ($LASTEXITCODE -ne 0) { throw "Database migration failed. Backend startup stopped." }

$port = [System.Environment]::GetEnvironmentVariable("_FAAS_RUNTIME_PORT", "Process")
if (-not $port) {
    $port = "8090"
    $env:_FAAS_RUNTIME_PORT = $port
}
$env:_FAAS_RUNTIME_HOST = "127.0.0.1"

$backendUrl = "http://127.0.0.1:$port"
$workbenchUrl = "http://127.0.0.1:5175"

$backendRunning = $false
try {
    $ping = Invoke-RestMethod "$backendUrl/health" -TimeoutSec 3
    $backendRunning = $ping.service -eq "customer-service-agent"
} catch {
    $backendRunning = $false
}

if (-not $backendRunning) {
    Write-Step "Starting backend"
    Start-Process -FilePath $pythonExe -ArgumentList "-m", "backend.main" -WorkingDirectory $scriptDir -WindowStyle Hidden | Out-Null
}
Wait-ForService -HealthUrl "$backendUrl/ready"
if ($BackendOnly) {
    Write-Step "Backend ready at $backendUrl"
    return
}

if (-not (Test-Path (Join-Path $frontendDir "node_modules"))) {
    Write-Step "Installing frontend dependencies"
    Push-Location $frontendDir
    try {
        npm.cmd install
        if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
    } finally {
        Pop-Location
    }
}

$frontendRunning = $null
try {
    $frontendRunning = Invoke-WebRequest -UseBasicParsing $workbenchUrl -TimeoutSec 3
} catch { }

if (-not $frontendRunning) {
    Write-Step "Starting frontend workbench"
    Start-Process -FilePath "npm.cmd" -ArgumentList "run", "dev" -WorkingDirectory $frontendDir -WindowStyle Hidden | Out-Null
    Wait-ForService -HealthUrl $workbenchUrl
    $frontendRunning = Invoke-WebRequest -UseBasicParsing $workbenchUrl -TimeoutSec 3
}
if ($frontendRunning.Content -notmatch "Customer Service Agent Workbench") {
    throw "Port 5175 is serving another application."
}
Wait-ForService -HealthUrl "$workbenchUrl/ready"

Write-Step "Workbench is ready"
Write-Host ""
Write-Host "Frontend URL: $workbenchUrl" -ForegroundColor Green
Write-Host "Backend URL:  $backendUrl" -ForegroundColor Green
Write-Host ""
if (-not $NoBrowser) { Start-Process $workbenchUrl | Out-Null }
