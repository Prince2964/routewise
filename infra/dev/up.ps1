<#
.SYNOPSIS
`pnpm dev:up`: start the whole dev stack fresh, ready for the driver app on a phone.

.DESCRIPTION
1. Stops any API, worker or web process of this repo that is already running, including
   ones started by hand, so no old code keeps serving or taking jobs.
2. Starts Docker if needed, then the Compose services (Postgres, Redis, OSRM, S3).
3. Migrates the database and creates the photo bucket.
4. Starts the worker, the API (on 0.0.0.0, so a phone on the LAN can reach it) and the web app.
   Logs go to .dev/logs/.
5. Checks that the API (/health) and the worker (its startup line) run this checkout's commit.
6. Runs `seed-demo --publish --if-no-plan`: today gets a published demo plan unless it has one.

Stop everything with `pnpm dev:down`.

.PARAMETER NoSeed
Skip step 6.

.PARAMETER NoWeb
Don't start the web app.
#>
[CmdletBinding()]
param(
  [switch] $NoSeed,
  [switch] $NoWeb,
  [string] $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
)

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'DevStack.psm1') -Force

$Api = Join-Path $RepoRoot 'api'
$Logs = Join-Path $RepoRoot '.dev/logs'
$Py = @('.venv/Scripts/python.exe', '.venv/bin/python') |
  ForEach-Object { Join-Path $Api $_ } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Py) { throw "no Python venv in api/.venv: see docs/DEVELOPMENT.md (pip install -e '.[dev]')" }
$Env_ = Read-DotEnv (Join-Path $RepoRoot '.env')
$ApiPort = if ($Env_['API_PORT']) { [int]$Env_['API_PORT'] } else { 8000 }

function Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

function Show-LogTail([string]$Role) {
  foreach ($f in "$Logs/$Role.log", "$Logs/$Role.err") {
    if (Test-Path $f) { Write-Host "--- $f"; Get-Content $f -Tail 15 | Write-Host }
  }
}

function Wait-Until([string]$What, [int]$Seconds, [scriptblock]$Ready, [string]$Role) {
  $deadline = (Get-Date).AddSeconds($Seconds)
  while ((Get-Date) -lt $deadline) {
    $r = & $Ready
    if ($r) { return $r }
    Start-Sleep -Milliseconds 500
  }
  if ($Role) { Show-LogTail $Role }
  throw "$What not ready after $Seconds s"
}

function Start-Dev([string]$Role, [string]$File, [string[]]$Arguments, [string]$Cwd) {
  $out = [IO.Path]::GetFullPath("$Logs/$Role.log")
  $err = [IO.Path]::GetFullPath("$Logs/$Role.err")
  foreach ($f in $out, $err) { Set-Content -LiteralPath $f -Value $null }
  if ($IsWindows) {
    # Not Start-Process -RedirectStandardOutput: on Windows that makes the child inherit every
    # handle, including the pipe whoever ran `pnpm dev:up` reads, so that caller never sees
    # the end of the output while the servers run. ShellExecute (Start-Process without
    # redirects) passes no handles; cmd writes the logs.
    $line = (@($File) + $Arguments | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' '
    $p = Start-Process -FilePath 'cmd.exe' -WorkingDirectory $Cwd -WindowStyle Hidden -PassThru `
      -ArgumentList "/d /c `"$line 1>`"$out`" 2>`"$err`"`""
  } else {
    $p = Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $Cwd -PassThru `
      -RedirectStandardOutput $out -RedirectStandardError $err
  }
  Write-Host "    $Role started (pid $($p.Id)), log .dev/logs/$Role.log"
}

# 1. Nothing old left running.
Step 'Stopping running dev processes'
$old = Stop-DevProcesses -RepoRoot $RepoRoot
if ($old) { $old | ForEach-Object { Write-Host "    stopped $($_.Role) (pid $($_.ProcessId))" } }
else { Write-Host '    none running' }
New-Item -ItemType Directory -Force -Path $Logs | Out-Null

# 2. Docker and the Compose services.
Step 'Starting Docker services'
docker info *> $null
if ($LASTEXITCODE -ne 0) {
  $desktop = Join-Path $env:ProgramFiles 'Docker/Docker/Docker Desktop.exe'
  if ($IsWindows -and (Test-Path $desktop)) {
    Write-Host '    starting Docker Desktop'
    Start-Process $desktop
  }
  Wait-Until 'Docker' 180 { docker info *> $null; $LASTEXITCODE -eq 0 } | Out-Null
}
$compose = @('compose', '--env-file', (Join-Path $RepoRoot '.env'), '-f', (Join-Path $RepoRoot 'infra/docker-compose.yml'))
docker @compose up -d
if ($LASTEXITCODE -ne 0) { throw 'docker compose up failed' }
docker @compose up -d --wait postgres redis
if ($LASTEXITCODE -ne 0) { throw 'Postgres or Redis did not become healthy' }

# 3. Database and bucket.
Step 'Migrating the database'
Push-Location $Api
try {
  & $Py -m alembic upgrade head
  if ($LASTEXITCODE -ne 0) { throw 'alembic upgrade head failed' }
  Step 'Creating the photo bucket'
  # SeaweedFS answers a few seconds after its container starts.
  Wait-Until 'object storage' 60 { & $Py -m app.cli storage-bootstrap *> $null; $LASTEXITCODE -eq 0 } | Out-Null
} finally { Pop-Location }

# 4. Worker, API, web.
Step 'Starting the worker, the API and the web app'
$env:LOG_FORMAT = 'json'  # this script's processes only: the checks below read the JSON lines
$env:PYTHONUNBUFFERED = '1'  # a log file is block-buffered otherwise: lines show up late
Start-Dev 'worker' $Py @('-m', 'app.worker') $Api
Start-Dev 'api' $Py @('-m', 'app', '--host', '0.0.0.0', '--port', "$ApiPort") $Api
if (-not $NoWeb) {
  $pnpm = if ($IsWindows) { 'pnpm.cmd' } else { 'pnpm' }
  # The web app reads only its own env: hand it the Try the demo account from the root .env (#119).
  foreach ($k in 'DEMO_CONSOLE_EMAIL', 'DEMO_CONSOLE_PASSWORD') { if ($Env_[$k]) { Set-Item "env:$k" $Env_[$k] } }
  Start-Dev 'web' $pnpm @('--filter', '@routewise/web', 'dev') $RepoRoot
}

# 5. They run this checkout's code.
Step 'Checking they run this checkout'
$commit = Get-RepoCommit -RepoRoot $RepoRoot
$health = Wait-Until 'the API' 60 {
  try { Invoke-RestMethod "http://127.0.0.1:$ApiPort/health" -TimeoutSec 2 } catch { $null }
} 'api'
$worker = Wait-Until 'the worker' 60 { Find-LogLine "$Logs/worker.log" 'worker startup' } 'worker'
foreach ($c in @(@{ Role = 'api'; Got = $health.commit }, @{ Role = 'worker'; Got = $worker.commit })) {
  if ($c.Got -ne $commit) { throw "the $($c.Role) runs commit '$($c.Got)', this checkout is '$commit'" }
}
Write-Host "    api and worker on $commit"
if (-not $NoWeb) {
  Wait-Until 'the web app' 120 {
    try { (Invoke-WebRequest "http://127.0.0.1:3000/login" -TimeoutSec 5).StatusCode -eq 200 } catch { $false }
  } 'web' | Out-Null
}

# 6. A demo plan for today.
if (-not $NoSeed) {
  Step "Today's demo plan"
  Push-Location $Api
  try {
    & $Py -m app.cli seed-demo --publish --if-no-plan
    if ($LASTEXITCODE -ne 0) { throw 'seed-demo failed' }
  } finally { Pop-Location }
}

# Ready.
$lan = @(Get-LanAddresses)
Write-Host ''
Write-Host 'Dev stack is up.' -ForegroundColor Green
Write-Host "  API      http://localhost:$ApiPort  (commit $commit)"
foreach ($ip in $lan) { Write-Host "           http://${ip}:$ApiPort  (phone)" }
if (-not $NoWeb) { Write-Host '  Console  http://localhost:3000' }
Write-Host '  Logs     .dev/logs/  (api, worker, web)'
Write-Host '  Phone    pnpm --filter @routewise/driver dev'
Write-Host '  Stop     pnpm dev:down'
$warnings = Get-PhoneEnvWarnings -RootEnv $Env_ `
  -DriverEnv (Read-DotEnv (Join-Path $RepoRoot 'apps/driver/.env')) -LanAddresses $lan
foreach ($w in $warnings) { Write-Warning $w }
