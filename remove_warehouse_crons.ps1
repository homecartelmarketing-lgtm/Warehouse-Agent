param(
    [string]$Profile = "warehouse-agent"
)

$ErrorActionPreference = "Stop"
$HermesBin = Join-Path $env:LOCALAPPDATA "hermes\bin"
if (Test-Path $HermesBin) {
    $env:Path = "$HermesBin;C:\Windows\System32\WindowsPowerShell\v1.0;C:\Windows\System32;$env:Path"
}

$ProfileRoot = Join-Path $env:LOCALAPPDATA "hermes\profiles\$Profile"
$JobsJsonPath = Join-Path $ProfileRoot "cron\jobs.json"
if (-not (Test-Path $JobsJsonPath)) {
    Write-Host "No cron jobs file found at $JobsJsonPath." -ForegroundColor Yellow
    exit 0
}

$TargetNames = @(
    "warehouse-autopilot",
    "warehouse-harvest",
    "warehouse-rfq-send",
    "warehouse-inbox-watch",
    "warehouse-health-watchdog",
    "warehouse-harness2-optimize",
    "warehouse-daily-learning"
)

$Parsed = Get-Content -Path $JobsJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($j in ($Parsed.jobs)) {
    if ($TargetNames -contains $j.name) {
        Write-Host "Removing cron job: $($j.name) ($($j.id))" -ForegroundColor Yellow
        & hermes -p $Profile cron remove $j.id
    }
}
& hermes -p $Profile cron list
