# Daily video robot on this laptop (Windows Task Scheduler).
# Runs build_videos.py, then commits and pushes videos.json when it changed.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$log = Join-Path $repo 'robot\run_local.log'
Start-Transcript -Path $log -Force | Out-Null
try {
    git pull --rebase --autostash
    python robot\build_videos.py
    git add videos.json
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) {
        git commit -m 'videos.json: daily update'
        git push
    } else {
        'no change'
    }
} finally {
    Stop-Transcript | Out-Null
}
