<#
.SYNOPSIS
`pnpm dev:down`: stop the dev stack started by `pnpm dev:up`.

.DESCRIPTION
Stops every API, worker and web process of this repo (also ones started by hand), then the
Compose services. Data stays in the Docker volumes.

.PARAMETER KeepInfra
Leave the Docker services running.
#>
[CmdletBinding()]
param(
  [switch] $KeepInfra,
  [string] $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
)

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'DevStack.psm1') -Force

$stopped = Stop-DevProcesses -RepoRoot $RepoRoot
if ($stopped) { $stopped | ForEach-Object { Write-Host "stopped $($_.Role) (pid $($_.ProcessId))" } }
else { Write-Host 'no api, worker or web process running' }

# Anything still there (it ignored the kill, or a new one raced in) is reported, not hidden.
$left = Select-DevProcesses -Processes (Get-ProcessTable) -RepoRoot $RepoRoot
if ($left) {
  $left | ForEach-Object { Write-Warning "still running: $($_.Role) (pid $($_.ProcessId))" }
}

if (-not $KeepInfra) {
  docker compose --env-file (Join-Path $RepoRoot '.env') -f (Join-Path $RepoRoot 'infra/docker-compose.yml') down
  if ($LASTEXITCODE -ne 0) { throw 'docker compose down failed' }
}
if ($left) { exit 1 }
