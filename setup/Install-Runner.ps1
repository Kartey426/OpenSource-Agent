# setup/Install-Runner.ps1
#
# One-time script to download, configure, and install the GitHub Actions
# self-hosted runner on this Windows machine.
#
# Prerequisites:
#   1. Git installed
#   2. PowerShell 5.1+ (already on Windows)
#   3. Ollama installed: https://ollama.com/download
#   4. CUDA drivers installed for your RTX 3050
#
# Usage:
#   .\setup\Install-Runner.ps1 -RepoUrl "https://github.com/YOUR_USERNAME/YOUR_REPO" -Token "YOUR_RUNNER_TOKEN"
#
# Get your runner token from:
#   GitHub repo → Settings → Actions → Runners → New self-hosted runner → Windows → the --token value

param (
    [Parameter(Mandatory)]
    [string]$RepoUrl,   # e.g. https://github.com/kdubey/oss-agent

    [Parameter(Mandatory)]
    [string]$Token,     # Registration token from GitHub (expires after 1 hour)

    [string]$RunnerDir  = "C:\actions-runner",
    [string]$RunnerName = "$env:COMPUTERNAME-local",
    [string]$RunnerVersion = "2.316.1"   # update to latest from https://github.com/actions/runner/releases
)

# ── 1. Create runner directory ────────────────────────────────────────────────
if (-not (Test-Path $RunnerDir)) {
    New-Item -ItemType Directory -Path $RunnerDir | Out-Null
    Write-Host "Created $RunnerDir"
}

Set-Location $RunnerDir

# ── 2. Download runner package ────────────────────────────────────────────────
$archive = "actions-runner-win-x64-$RunnerVersion.zip"
$downloadUrl = "https://github.com/actions/runner/releases/download/v$RunnerVersion/$archive"

if (-not (Test-Path "$RunnerDir\$archive")) {
    Write-Host "Downloading runner v$RunnerVersion ..."
    Invoke-WebRequest -Uri $downloadUrl -OutFile $archive -UseBasicParsing
} else {
    Write-Host "Runner archive already downloaded, skipping."
}

# ── 3. Extract ────────────────────────────────────────────────────────────────
if (-not (Test-Path "$RunnerDir\config.cmd")) {
    Write-Host "Extracting runner ..."
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory("$RunnerDir\$archive", $RunnerDir)
} else {
    Write-Host "Runner already extracted, skipping."
}

# ── 4. Configure runner ───────────────────────────────────────────────────────
Write-Host "Configuring runner ..."
& "$RunnerDir\config.cmd" `
    --url   $RepoUrl `
    --token $Token `
    --name  $RunnerName `
    --labels "self-hosted,Windows,X64,gpu" `
    --work  "_work" `
    --unattended `
    --replace

# ── 5. Install as Windows service (starts on login automatically) ─────────────
Write-Host "Installing runner as Windows service ..."
& "$RunnerDir\svc.cmd" install
& "$RunnerDir\svc.cmd" start

Write-Host ""
Write-Host "Runner installed and started as a Windows service."
Write-Host "It will auto-start on login and pick up queued jobs whenever your laptop is on."
Write-Host ""
Write-Host "Verify on GitHub: $RepoUrl/settings/actions/runners"
