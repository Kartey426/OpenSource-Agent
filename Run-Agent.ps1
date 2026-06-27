# Run-Agent.ps1
# Run the OSS digest agent on demand.
# State (seen_issues.json, repo_health_cache.json, digest.log) is written
# to the repo root automatically — no git commit needed.
#
# Usage (from repo root):
#   .\Run-Agent.ps1

$ErrorActionPreference = "Stop"

# Activate venv
$venv = Join-Path $PSScriptRoot ".venv\Scripts\Activate.ps1"
if (Test-Path $venv) {
    . $venv
} else {
    Write-Warning ".venv not found — run: py -3.14 -m venv .venv && pip install -r requirements.txt"
    exit 1
}

# Start Ollama if not already running
$running = Get-Process ollama -ErrorAction SilentlyContinue
if (-not $running) {
    Write-Host "Starting Ollama..."
    Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 3
}

# Run
Write-Host "Running OSS Agent..."
python scripts/agent.py

