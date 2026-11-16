<#
.SYNOPSIS
  Download an OpenStreetMap extract and prepare it for OSRM (MLD pipeline, car profile).

.DESCRIPTION
  Steps: download .osm.pbf (resumable, MD5-verified) -> osrm-extract -> osrm-partition -> osrm-customize.
  Settings come from the repo-root .env (falling back to .env.example) and can be overridden
  with parameters. Output goes to infra/osrm/data/, which is git-ignored.

  Each step's log is saved as infra/osrm/data/<region>.<step>.log, and a timing/RAM/disk
  summary as infra/osrm/data/<region>.prepare.json.

.EXAMPLE
  ./infra/osrm/prepare.ps1
  ./infra/osrm/prepare.ps1 -Region india -PbfUrl https://download.geofabrik.de/asia/india-latest.osm.pbf
  ./infra/osrm/prepare.ps1 -Force      # re-download and rebuild from scratch
#>
[CmdletBinding()]
param(
  [string]$Region,
  [string]$PbfUrl,
  [string]$Image,
  [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$DataDir = Join-Path $PSScriptRoot 'data'

function Read-DotEnv([string]$Path) {
  $vars = @{}
  if (Test-Path $Path) {
    foreach ($line in Get-Content $Path) {
      if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { $vars[$Matches[1]] = $Matches[2] }
    }
  }
  return $vars
}

# .env wins over .env.example; parameters win over both.
$envVars = Read-DotEnv (Join-Path $RepoRoot '.env.example')
foreach ($kv in (Read-DotEnv (Join-Path $RepoRoot '.env')).GetEnumerator()) { $envVars[$kv.Key] = $kv.Value }

if (-not $Region) { $Region = $envVars['OSRM_REGION'] }
if (-not $PbfUrl) { $PbfUrl = $envVars['OSRM_PBF_URL'] }
if (-not $Image)  { $Image  = $envVars['OSRM_IMAGE'] }
if (-not $Region -or -not $PbfUrl -or -not $Image) {
  throw 'OSRM_REGION, OSRM_PBF_URL and OSRM_IMAGE must be set in .env / .env.example or passed as parameters.'
}

foreach ($tool in 'docker', 'curl.exe') {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool not found on PATH." }
}
docker info *> $null
if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Start Docker Desktop and try again.' }

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
$pbf = Join-Path $DataDir "$Region.osm.pbf"

Write-Host "Region: $Region"
Write-Host "Source: $PbfUrl"
Write-Host "Image:  $Image"
Write-Host "Data:   $DataDir`n"

if ($Force) {
  Get-ChildItem $DataDir -Filter "$Region.*" | Remove-Item -Force
}

# --- 1. Download -------------------------------------------------------------
if (Test-Path $pbf) {
  Write-Host "[download] $Region.osm.pbf already present, skipping (use -Force to re-download)"
} else {
  $part = "$pbf.part"
  Write-Host "[download] $PbfUrl"
  & curl.exe --fail --location --retry 3 --continue-at - --output $part $PbfUrl
  if ($LASTEXITCODE -ne 0) { throw "Download failed (curl exit $LASTEXITCODE). Re-run to resume." }

  $md5Line = (& curl.exe --fail --silent --location "$PbfUrl.md5")
  if ($LASTEXITCODE -eq 0 -and $md5Line) {
    $expected = ($md5Line -split '\s+')[0].ToLowerInvariant()
    $actual = (Get-FileHash -Algorithm MD5 $part).Hash.ToLowerInvariant()
    if ($expected -ne $actual) {
      Remove-Item $part -Force
      throw "MD5 mismatch (expected $expected, got $actual). Deleted the partial file; re-run to download again."
    }
    Write-Host "[download] MD5 OK"
  } else {
    Write-Warning "No .md5 published at $PbfUrl.md5; skipping checksum verification."
  }
  Move-Item $part $pbf -Force
}

# --- 2-4. extract -> partition -> customize ---------------------------------
function Invoke-OsrmStep([string]$Name, [string[]]$CmdArgs) {
  $log = Join-Path $DataDir "$Region.$Name.log"
  Write-Host "[$Name] running..."
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  & docker run --rm -t -v "${DataDir}:/data" $Image @CmdArgs 2>&1 |
    ForEach-Object { "$_" } |
    Tee-Object -FilePath $log |
    Where-Object { $_ -match 'error|warn|RAM: peak' } |
    ForEach-Object { Write-Host "  $_" }
  $code = $LASTEXITCODE
  $sw.Stop()
  if ($code -ne 0) { throw "$Name failed (exit $code). See $log" }

  $peak = $null
  $m = Select-String -Path $log -Pattern 'RAM: peak bytes used:\s*(\d+)' | Select-Object -Last 1
  if ($m) { $peak = [math]::Round([int64]$m.Matches[0].Groups[1].Value / 1MB) }

  $secs = [math]::Round($sw.Elapsed.TotalSeconds, 1)
  Write-Host ("[{0}] done in {1}s, peak RAM {2} MB" -f $Name, $secs, $peak)
  return [ordered]@{ step = $Name; seconds = $secs; peak_ram_mb = $peak }
}

$steps = @(
  (Invoke-OsrmStep 'extract'   @('osrm-extract', '-p', '/opt/car.lua', "/data/$Region.osm.pbf")),
  (Invoke-OsrmStep 'partition' @('osrm-partition', "/data/$Region.osrm")),
  (Invoke-OsrmStep 'customize' @('osrm-customize', "/data/$Region.osrm"))
)

# --- Summary -----------------------------------------------------------------
$osrmFiles = Get-ChildItem $DataDir -Filter "$Region.osrm*"
$summary = [ordered]@{
  region            = $Region
  source            = $PbfUrl
  image             = $Image
  prepared_at       = (Get-Date).ToString('o')
  pbf_mb            = [math]::Round((Get-Item $pbf).Length / 1MB)
  osrm_files_mb     = [math]::Round(($osrmFiles | Measure-Object Length -Sum).Sum / 1MB)
  total_seconds     = [math]::Round(($steps | ForEach-Object { $_.seconds } | Measure-Object -Sum).Sum, 1)
  max_peak_ram_mb   = ($steps | ForEach-Object { $_.peak_ram_mb } | Measure-Object -Maximum).Maximum
  steps             = $steps
}
$summary | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $DataDir "$Region.prepare.json")

Write-Host "`nPrepared $Region in $($summary.total_seconds)s; peak RAM $($summary.max_peak_ram_mb) MB;"
Write-Host "disk: $($summary.pbf_mb) MB pbf + $($summary.osrm_files_mb) MB OSRM files."
Write-Host "Start it with: pnpm infra:up"
