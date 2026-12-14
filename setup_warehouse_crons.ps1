param(
    [string]$Profile = "warehouse-agent",
    [string]$Deliver = "local",
    [switch]$ForceUpdate
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRootSlash = $ProjectRoot.Replace("\", "/")
$PyExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PyExe)) {
    throw "Local venv not found at $PyExe. Run setup_new_pc.bat first."
}

$HermesBin = Join-Path $env:LOCALAPPDATA "hermes\bin"
if (Test-Path $HermesBin) {
    $env:Path = "$HermesBin;C:\Windows\System32\WindowsPowerShell\v1.0;C:\Windows\System32;$env:Path"
}
if (-not (Get-Command hermes -ErrorAction SilentlyContinue)) {
    throw "hermes CLI not found on PATH. Install Hermes Agent first."
}

$ProfileRoot = Join-Path $env:LOCALAPPDATA "hermes\profiles\$Profile"
$ScriptsDir = Join-Path $ProfileRoot "scripts"
$SkillDst = Join-Path $ProfileRoot "skills\warehouse-sourcing"
New-Item -ItemType Directory -Force -Path $ScriptsDir | Out-Null
New-Item -ItemType Directory -Force -Path $SkillDst | Out-Null

# 0. Ensure Hermes profile config.yaml, .env, and bundled SKILL.md exist on new PCs
$ProfileConfig = Join-Path $ProfileRoot "config.yaml"
if (-not (Test-Path $ProfileConfig)) {
    $CfgBody = @"
model:
  default: qwen3.8-flash
  provider: alibaba-token-plan
  base_url: https://dashscope-intl.aliyuncs.com/compatible-mode/v1
  api_mode: chat_completions
terminal:
  cwd: $ProjectRootSlash
"@
    Set-Content -Path $ProfileConfig -Value $CfgBody -Encoding UTF8
    Write-Host "Initialized Hermes profile config at $ProfileConfig" -ForegroundColor Cyan
}

$RepoEnv = Join-Path $ProjectRoot ".env"
$ProfileEnv = Join-Path $ProfileRoot ".env"
if ((Test-Path $RepoEnv) -and (-not (Test-Path $ProfileEnv))) {
    Copy-Item -Path $RepoEnv -Destination $ProfileEnv
    Write-Host "Copied project .env to $ProfileEnv" -ForegroundColor Cyan
}

$BundledSkill = Join-Path $ProjectRoot "hermes_skill\warehouse-sourcing\SKILL.md"
$SkillTargetFile = Join-Path $SkillDst "SKILL.md"
if ((Test-Path $BundledSkill) -and (-not (Test-Path $SkillTargetFile))) {
    Copy-Item -Path $BundledSkill -Destination $SkillTargetFile
    Write-Host "Installed warehouse-sourcing skill to $SkillTargetFile" -ForegroundColor Cyan
}

# 1. Sync thin Python shim scripts into profiles/warehouse-agent/scripts/
$SimpleShims = @{
    "warehouse_watch_job.py"       = @("watch", "--limit", "15", "--max-replies", "6", "--backend", "qwen", "--send")
    "warehouse_watchdog_job.py"    = @("watchdog")
    "warehouse_harness_opt_job.py" = @("harness-opt", "--proposer", "agy", "--probe-backend", "qwen", "--stage")
}

foreach ($name in $SimpleShims.Keys) {
    $argList = ($SimpleShims[$name] | ForEach-Object { "`"$_`"" }) -join ", "
    $shimBody = @"
import subprocess, sys
cmd = [sys.executable, r"$ProjectRoot\warehouse_jobs.py", $argList]
raise SystemExit(subprocess.call(cmd, cwd=r"$ProjectRoot"))
"@
    Set-Content -Path (Join-Path $ScriptsDir $name) -Value $shimBody -Encoding UTF8
}

$DriveShimBody = @"
import json, os, subprocess, sys

PROJECT = r"$ProjectRoot"
VENV_PY = os.path.join(PROJECT, ".venv", "Scripts", "python.exe")
PY = VENV_PY if os.path.exists(VENV_PY) else sys.executable
cmd = [
    PY,
    os.path.join(PROJECT, "warehouse_jobs.py"),
    "drive",
    "--send",
    "--min-pending", "8",
    "--batch", "2",
    "--daily-cap", "5",
    "--delay", "45",
    "--harvest-pages", "1",
    "--harvest-profiles", "6",
    "--backend", "qwen",
]
state_path = os.path.join(PROJECT, "data", "drive_status.json")
try:
    os.remove(state_path)
except OSError:
    pass
proc = subprocess.run(cmd, cwd=PROJECT, stdout=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
try:
    with open(state_path, encoding="utf-8") as fh:
        snap = json.load(fh)
    if snap.get("skipped"):
        print(f"Warehouse autopilot: skipped cycle ({snap.get('stop', 'paused')})")
    elif snap.get("sent_now") or snap.get("harvested") or snap.get("stop"):
        print(
            f"Warehouse autopilot: sent {snap.get('sent_now', 0)} new RFQ (drawing attached), "
            f"harvested {snap.get('harvested', 0)} new factories, "
            f"pending {snap.get('pending_after', '?')}"
            + (f", STOP GATE: {snap['stop']}" if snap.get("stop") else "")
        )
except Exception:
    pass
raise SystemExit(proc.returncode)
"@
Set-Content -Path (Join-Path $ScriptsDir "warehouse_drive_job.py") -Value $DriveShimBody -Encoding UTF8
Write-Host "Synced 4 active shim scripts to $ScriptsDir" -ForegroundColor Cyan

# 2. Check existing cron jobs to stay idempotent (or replace when -ForceUpdate is passed)
$JobsJsonPath = Join-Path $ProfileRoot "cron\jobs.json"
$ExistingJobsByName = @{}
if (Test-Path $JobsJsonPath) {
    try {
        $Parsed = Get-Content -Path $JobsJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($j in ($Parsed.jobs)) {
            if ($j.name) { $ExistingJobsByName[$j.name] = $j.id }
        }
    } catch {}
}

$NoAgentJobs = @(
    @{ Name = "warehouse-autopilot";         Schedule = "0 9-19 * * *";  Script = "warehouse_drive_job.py" }
    @{ Name = "warehouse-inbox-watch";       Schedule = "*/20 9-20 * * *"; Script = "warehouse_watch_job.py" }
    @{ Name = "warehouse-health-watchdog";   Schedule = "*/15 * * * *";    Script = "warehouse_watchdog_job.py" }
    @{ Name = "warehouse-harness2-optimize"; Schedule = "30 18 * * *";     Script = "warehouse_harness_opt_job.py" }
)

foreach ($job in $NoAgentJobs) {
    if ($ExistingJobsByName.ContainsKey($job.Name)) {
        if ($ForceUpdate) {
            Write-Host "  [UPDATE] Removing existing $($job.Name) to apply new schedule ($($job.Schedule))" -ForegroundColor Cyan
            & hermes -p $Profile cron remove $ExistingJobsByName[$job.Name]
        } else {
            Write-Host "  [SKIP] $($job.Name) already exists (pass -ForceUpdate to refresh schedule)." -ForegroundColor Yellow
            continue
        }
    }
    Write-Host "  [ADD]  $($job.Name) ($($job.Schedule))" -ForegroundColor Green
    & hermes -p $Profile cron create $job.Schedule `
        --name $job.Name `
        --no-agent `
        --script $job.Script `
        --interpreter $PyExe `
        --workdir $ProjectRoot `
        --deliver $Deliver `
        --failure-deliver $Deliver
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create cron job '$($job.Name)' (exit $LASTEXITCODE)."
    }
}

# 3. Daily Hermes Learning Agent cron (runs on qwen3.8-flash with --continuity to update MEMORY.md + daily digest)
$LearningName = "warehouse-daily-learning"
if ($ExistingJobsByName.ContainsKey($LearningName) -and (-not $ForceUpdate)) {
    Write-Host "  [SKIP] $LearningName already exists (pass -ForceUpdate to refresh)." -ForegroundColor Yellow
} else {
    if ($ExistingJobsByName.ContainsKey($LearningName)) {
        Write-Host "  [UPDATE] Removing existing $LearningName..." -ForegroundColor Cyan
        & hermes -p $Profile cron remove $ExistingJobsByName[$LearningName]
    }
    Write-Host "  [ADD]  $LearningName (0 19 * * * - Hermes agent daily learning)" -ForegroundColor Green
    $LearningPrompt = @"
Run the daily Warehouse Agent learning and memory review in $ProjectRootSlash (READ-ONLY on Alibaba - do NOT send any messages):
1. Inspect data/watchdog_status.json, tail of data/warehouse_live.log, suppliers_shortlist.csv, data/warehouse_state.json (needs_human + transcripts), and the newest report under data/harness_runs/.
2. Update your persistent memory (MEMORY.md) with concrete lessons learned today: responsive factories, common supplier drawing questions, quote pricing patterns vs internal benchmark (never leak externally), and recurring errors/CAPTCHAs.
3. Write a concise daily summary markdown report to data/daily_digests/YYYY-MM-DD.md listing: new suppliers qualified, RFQs sent, quotes captured, needs_human items awaiting manual review, and any Harness2 proposals staged in docs/learned_playbook.md under Pending Human Review.
"@
    & hermes -p $Profile cron create "0 19 * * *" $LearningPrompt `
        --name $LearningName `
        --skill warehouse-sourcing `
        --workdir $ProjectRoot `
        --continuity `
        --deliver $Deliver `
        --failure-deliver $Deliver
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create cron job '$LearningName' (exit $LASTEXITCODE)."
    }
}

Write-Host ""
Write-Host "Current Hermes cron schedule for '$Profile':" -ForegroundColor Cyan
& hermes -p $Profile cron list
