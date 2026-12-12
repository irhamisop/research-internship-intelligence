<#
.SYNOPSIS
    Launch Research Internship Intelligence (RII) locally on Windows PowerShell.
.DESCRIPTION
    Verifies the local virtual environment, ensures database migrations are applied,
    resolves an ephemeral development JWT secret if RII_JWT_SECRET is unset (never hardcoded),
    and starts the FastAPI + Web UI server.
#>
param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment not found at $PythonExe. Run 'python -m venv .venv' and '.\.venv\Scripts\pip install -r requirements.txt' first."
    exit 1
}

# Load .env variables into process scope if .env exists
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $key = $parts[0].Trim()
            $val = $parts[1].Trim().Trim('"').Trim("'")
            if ($key -and -not (Test-Path "Env:$key")) {
                Set-Item -Path "Env:$key" -Value $val
            }
        }
    }
}

$CurrentEnv = if ($env:RII_ENV) { $env:RII_ENV } else { "development" }
if (-not $env:RII_JWT_SECRET -or $env:RII_JWT_SECRET.Length -lt 32) {
    if ($CurrentEnv -eq "production") {
        Write-Error "RII_JWT_SECRET (at least 32 characters) must be set when RII_ENV=production."
        exit 1
    }
    $env:RII_JWT_SECRET = & $PythonExe -c "import secrets; print(secrets.token_urlsafe(48))"
    Write-Host "Generated ephemeral RII_JWT_SECRET for this local $CurrentEnv session." -ForegroundColor Yellow
}

Write-Host "Applying database migrations..." -ForegroundColor Cyan
& $PythonExe -m src.main init-db
if ($LASTEXITCODE -ne 0) {
    Write-Error "Database initialization failed with exit code $LASTEXITCODE."
    exit $LASTEXITCODE
}

Write-Host "Starting Research Internship Intelligence at http://${BindHost}:${Port}/ ..." -ForegroundColor Green
& $PythonExe -m uvicorn src.api.main:app --host $BindHost --port $Port
