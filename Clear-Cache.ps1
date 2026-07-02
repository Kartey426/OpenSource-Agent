#Requires -Version 5.1
<#
.SYNOPSIS
    Reset OSS Agent state files.

.DESCRIPTION
    Clears seen_issues.json and/or repo_health_cache.json.
    digest.log is protected -- clearing it requires typing a confirmation phrase.

.PARAMETER Seen
    Reset seen_issues.json (you will re-see all past issues on the next run).

.PARAMETER Health
    Reset repo_health_cache.json (repos will be re-fetched from the GitHub API).

.PARAMETER Log
    Clear digest.log. Requires typing "yes, delete my log" at the prompt.
    Cannot be combined with -All (intentional -- forces a deliberate choice).

.PARAMETER All
    Reset seen_issues.json and repo_health_cache.json. Does NOT touch digest.log.

.EXAMPLE
    .\Clear-Cache.ps1              # interactive menu
    .\Clear-Cache.ps1 -All        # reset both JSON caches, keep log
    .\Clear-Cache.ps1 -Seen       # reset seen issues only
    .\Clear-Cache.ps1 -Health     # reset health cache only
    .\Clear-Cache.ps1 -Log        # clear digest.log (confirmation required)
#>

param(
    [switch]$Seen,
    [switch]$Health,
    [switch]$All,
    [switch]$Log
)

$Root       = $PSScriptRoot
$SeenFile   = Join-Path $Root "seen_issues.json"
$HealthFile = Join-Path $Root "repo_health_cache.json"
$LogFile    = Join-Path $Root "digest.log"

if ($Log -and $All) {
    Write-Host ""
    Write-Host "  Error: -Log and -All cannot be used together." -ForegroundColor Red
    Write-Host "  Run .\Clear-Cache.ps1 -Log separately to clear the digest log." -ForegroundColor Red
    Write-Host ""
    exit 1
}

if (-not $Seen -and -not $Health -and -not $All -and -not $Log) {
    Write-Host ""
    Write-Host "  OSS Agent -- Cache Reset" -ForegroundColor Cyan
    Write-Host "  ---------------------------------------------------------"
    Write-Host "  [1]  seen issues only       seen_issues.json -> []"
    Write-Host "  [2]  repo health cache      repo_health_cache.json -> {}"
    Write-Host "  [3]  both JSON caches       seen + health (digest.log untouched)"
    Write-Host "  [4]  digest log             digest.log cleared (confirmation required)"
    Write-Host "  [Q]  quit"
    Write-Host ""

    $choice = Read-Host "  Choice"

    switch ($choice.Trim().ToUpper()) {
        "1" { $Seen   = $true }
        "2" { $Health = $true }
        "3" { $All    = $true }
        "4" { $Log    = $true }
        "Q" { Write-Host "  Aborted." -ForegroundColor Yellow; exit 0 }
        default {
            Write-Host "  Unknown option '$choice' -- aborted." -ForegroundColor Red
            exit 1
        }
    }
}

Write-Host ""

function Reset-JsonFile {
    param(
        [string]$Path,
        [string]$EmptyValue,
        [string]$Label
    )

    if (Test-Path $Path) {
        $sizeBefore = [math]::Round((Get-Item $Path).Length / 1KB, 1)
        Set-Content -Path $Path -Value $EmptyValue -Encoding UTF8
        Write-Host "  [OK] $Label  ($sizeBefore KB cleared)" -ForegroundColor Green
    } else {
        Set-Content -Path $Path -Value $EmptyValue -Encoding UTF8
        Write-Host "  [OK] $Label  (created -- was missing)" -ForegroundColor Green
    }
}

if ($Seen -or $All) {
    Reset-JsonFile -Path $SeenFile -EmptyValue "[]" -Label "seen_issues.json       reset"
}

if ($Health -or $All) {
    Reset-JsonFile -Path $HealthFile -EmptyValue "{}" -Label "repo_health_cache.json reset"
}

if ($Log) {
    Write-Host "  WARNING: digest.log is your permanent archive." -ForegroundColor Yellow
    Write-Host "  Every digest ever sent is stored here." -ForegroundColor Yellow
    Write-Host "  Once cleared, it cannot be recovered." -ForegroundColor Yellow
    Write-Host ""

    if (Test-Path $LogFile) {
        $lines  = (Get-Content $LogFile | Measure-Object -Line).Lines
        $sizeKB = [math]::Round((Get-Item $LogFile).Length / 1KB, 1)
        Write-Host "  Current digest.log: $lines lines / $sizeKB KB" -ForegroundColor DarkGray
        Write-Host ""
    } else {
        Write-Host "  digest.log does not exist yet -- nothing to clear." -ForegroundColor DarkGray
        Write-Host ""
        exit 0
    }

    $confirm = Read-Host "  Type exactly  yes, delete my log  to confirm"

    if ($confirm -eq "yes, delete my log") {
        Set-Content -Path $LogFile -Value "" -Encoding UTF8
        Write-Host ""
        Write-Host "  [OK] digest.log cleared." -ForegroundColor Green
    } else {
        Write-Host ""
        Write-Host "  Confirmation did not match -- digest.log was NOT changed." -ForegroundColor Yellow
    }
}

Write-Host ""
if (-not $Log) {
    Write-Host "  digest.log untouched -- run .\Clear-Cache.ps1 -Log to clear it." -ForegroundColor DarkGray
}
Write-Host ""