<#
.SYNOPSIS
  Build an OSRM dataset: download OpenStreetMap extracts, optionally cut and merge them to a
  bounding box, then run the OSRM MLD pipeline (car profile).

.DESCRIPTION
  1. Download each source .osm.pbf to infra/osrm/data/sources/ (resumable, MD5-verified, cached).
  2. Build infra/osrm/data/<region>.osm.pbf:
       - with OSRM_BBOX: `osmium extract` each source to the box, then `osmium merge` the cuts
       - without:        use the single source as-is
  3. osrm-extract (car) -> osrm-partition -> osrm-customize.

  Settings come from the repo-root .env.example, overridden by .env, overridden by parameters:
    OSRM_REGION     output name, e.g. delhi-ncr
    OSRM_PBF_URLS   one or more source URLs, separated by commas or whitespace
                    (OSRM_PBF_URL, the older single-URL name, is still accepted)
    OSRM_BBOX       optional "west,south,east,north" in degrees; required for several sources
    OSRM_IMAGE      OSRM Docker image

  Logs: infra/osrm/data/<region>.<step>.log. Summary (time, peak RAM, disk):
  infra/osrm/data/<region>.prepare.json. Everything under infra/osrm/data is git-ignored.

.EXAMPLE
  ./infra/osrm/prepare.ps1                      # use .env
  ./infra/osrm/prepare.ps1 -DryRun              # show resolved settings and planned commands
  ./infra/osrm/prepare.ps1 -Region india -PbfUrls https://download.geofabrik.de/asia/india-latest.osm.pbf -Bbox ''
  ./infra/osrm/prepare.ps1 -Force               # re-download sources and rebuild
#>
[CmdletBinding()]
param(
  [string]$Region,
  [Alias('PbfUrl')]
  [string[]]$PbfUrls,
  # Empty string = no bounding box (overrides .env). $null = use .env.
  [AllowEmptyString()]
  [string]$Bbox,
  [string]$Image,
  [switch]$Force,
  [switch]$DryRun,
  # For tests: where to read .env/.env.example from and write data to.
  [string]$RepoRoot = (Join-Path $PSScriptRoot '../..')
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$OsmiumImage = 'routewise/osmium:1.15'
$RepoRoot = [System.IO.Path]::GetFullPath($RepoRoot)
$DataDir = Join-Path $RepoRoot 'infra/osrm/data'
$SourceDir = Join-Path $DataDir 'sources'
$WorkDir = Join-Path $DataDir 'work'

# --------------------------------------------------------------------------- config

function Read-DotEnv([string]$Path) {
  $vars = @{}
  if (Test-Path $Path) {
    foreach ($line in Get-Content $Path) {
      if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { $vars[$Matches[1]] = $Matches[2] }
    }
  }
  # Accept the older single-URL name, per file, so an old .env still overrides .env.example.
  if ($vars.ContainsKey('OSRM_PBF_URL') -and -not $vars.ContainsKey('OSRM_PBF_URLS')) {
    $vars['OSRM_PBF_URLS'] = $vars['OSRM_PBF_URL']
  }
  return $vars
}

function Split-Urls([string[]]$Values) {
  @($Values | ForEach-Object { $_ -split '[,\s]+' } | Where-Object { $_ })
}

function ConvertTo-Bbox([string]$Text) {
  if (-not $Text) { return $null }
  $parts = $Text -split '\s*,\s*'
  $inv = [System.Globalization.CultureInfo]::InvariantCulture
  $nums = foreach ($p in $parts) {
    $n = 0.0
    if (-not [double]::TryParse($p, [System.Globalization.NumberStyles]::Float, $inv, [ref]$n)) {
      throw "OSRM_BBOX must be 'west,south,east,north' in degrees; '$p' is not a number."
    }
    $n
  }
  if (@($nums).Count -ne 4) { throw "OSRM_BBOX must have 4 numbers (west,south,east,north); got $(@($nums).Count)." }
  $w, $s, $e, $n = $nums
  if ($w -lt -180 -or $e -gt 180 -or $s -lt -90 -or $n -gt 90) { throw "OSRM_BBOX '$Text' is outside valid coordinates." }
  if ($w -ge $e) { throw "OSRM_BBOX west ($w) must be less than east ($e)." }
  if ($s -ge $n) { throw "OSRM_BBOX south ($s) must be less than north ($n)." }
  return ,@($w, $s, $e, $n)
}

$envVars = Read-DotEnv (Join-Path $RepoRoot '.env.example')
foreach ($kv in (Read-DotEnv (Join-Path $RepoRoot '.env')).GetEnumerator()) { $envVars[$kv.Key] = $kv.Value }

if (-not $Region) { $Region = $envVars['OSRM_REGION'] }
if (-not $PbfUrls) { $PbfUrls = @($envVars['OSRM_PBF_URLS']) }
if (-not $PSBoundParameters.ContainsKey('Bbox')) { $Bbox = $envVars['OSRM_BBOX'] }
if (-not $Image) { $Image = $envVars['OSRM_IMAGE'] }

$urls = @(Split-Urls $PbfUrls)
$box = ConvertTo-Bbox $Bbox

if (-not $Region) { throw 'OSRM_REGION is not set (.env / .env.example / -Region).' }
if ($Region -notmatch '^[A-Za-z0-9._-]+$') { throw "OSRM_REGION '$Region' may only contain letters, digits, '.', '_' and '-'." }
if ($urls.Count -eq 0) { throw 'OSRM_PBF_URLS is not set (.env / .env.example / -PbfUrls).' }
if (-not $Image) { throw 'OSRM_IMAGE is not set (.env / .env.example / -Image).' }
if ($urls.Count -gt 1 -and -not $box) {
  throw 'Several OSRM_PBF_URLS need an OSRM_BBOX: overlapping extracts are only merged after cutting them to a box.'
}

$sources = @(foreach ($u in $urls) {
  $name = [System.IO.Path]::GetFileName(([uri]$u).AbsolutePath)
  if ($name -notmatch '\.osm\.pbf$') { throw "Source URL must point to a .osm.pbf file: $u" }
  [pscustomobject]@{ Url = $u; File = $name }
})
$dupes = $sources | Group-Object File | Where-Object Count -gt 1
if ($dupes) { throw "Two source URLs share the file name '$($dupes[0].Name)'." }

$regionPbf = "$Region.osm.pbf"
$bboxArg = if ($box) { ($box | ForEach-Object { $_.ToString([System.Globalization.CultureInfo]::InvariantCulture) }) -join ',' }

# Planned container commands: name, image, args. Paths are inside the container (/data = DataDir).
$plan = [System.Collections.Generic.List[object]]::new()
if ($box) {
  if ($sources.Count -eq 1) {
    $plan.Add(@{ step = 'cut'; image = $OsmiumImage; args = @('osmium', 'extract', '--bbox', $bboxArg, '--strategy', 'complete_ways', '--set-bounds', '--overwrite', '-o', "/data/$regionPbf", "/data/sources/$($sources[0].File)") })
  } else {
    $parts = @()
    for ($i = 0; $i -lt $sources.Count; $i++) {
      $part = "/data/work/$Region.part$i.osm.pbf"
      $parts += $part
      $plan.Add(@{ step = "cut$i"; image = $OsmiumImage; args = @('osmium', 'extract', '--bbox', $bboxArg, '--strategy', 'complete_ways', '--set-bounds', '--overwrite', '-o', $part, "/data/sources/$($sources[$i].File)") })
    }
    $plan.Add(@{ step = 'merge'; image = $OsmiumImage; args = @('osmium', 'merge', '--overwrite', '-o', "/data/$regionPbf") + $parts })
  }
}
$plan.Add(@{ step = 'extract'; image = $Image; args = @('osrm-extract', '-p', '/opt/car.lua', "/data/$regionPbf") })
$plan.Add(@{ step = 'partition'; image = $Image; args = @('osrm-partition', "/data/$Region.osrm") })
$plan.Add(@{ step = 'customize'; image = $Image; args = @('osrm-customize', "/data/$Region.osrm") })

if ($DryRun) {
  return [pscustomobject]@{
    Region      = $Region
    Sources     = @($sources)
    Bbox        = $box
    Image       = $Image
    OsmiumImage = $OsmiumImage
    RegionPbf   = $regionPbf
    Steps       = @($plan | ForEach-Object { [pscustomobject]@{ Step = $_.step; Image = $_.image; Command = $_.args -join ' ' } })
  }
}

# --------------------------------------------------------------------------- run

foreach ($tool in 'docker', 'curl.exe') {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool not found on PATH." }
}
docker info *> $null
if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Start Docker Desktop and try again.' }

New-Item -ItemType Directory -Force -Path $DataDir, $SourceDir | Out-Null

Write-Host "Region:  $Region"
Write-Host "Sources: $($urls -join ', ')"
Write-Host "BBox:    $(if ($box) { $bboxArg } else { '(none)' })"
Write-Host "Image:   $Image"
Write-Host "Data:    $DataDir`n"

if ($Force) {
  Get-ChildItem $DataDir -File -Filter "$Region.*" | Remove-Item -Force
  foreach ($s in $sources) { Remove-Item (Join-Path $SourceDir $s.File) -Force -ErrorAction SilentlyContinue }
}

# --- 1. Download sources (cached) ---------------------------------------------------
$downloadSecs = 0.0
foreach ($s in $sources) {
  $dest = Join-Path $SourceDir $s.File
  if (Test-Path $dest) {
    Write-Host "[download] $($s.File) already present, skipping (use -Force to re-download)"
    continue
  }
  $part = "$dest.part"
  Write-Host "[download] $($s.Url)"
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  & curl.exe --fail --location --retry 3 --continue-at - --output $part $s.Url
  if ($LASTEXITCODE -ne 0) { throw "Download failed (curl exit $LASTEXITCODE). Re-run to resume." }
  $md5Line = (& curl.exe --fail --silent --location "$($s.Url).md5")
  if ($LASTEXITCODE -eq 0 -and $md5Line) {
    $expected = ($md5Line -split '\s+')[0].ToLowerInvariant()
    $actual = (Get-FileHash -Algorithm MD5 $part).Hash.ToLowerInvariant()
    if ($expected -ne $actual) {
      Remove-Item $part -Force
      throw "MD5 mismatch for $($s.File) (expected $expected, got $actual). Deleted it; re-run to download again."
    }
    Write-Host "[download] MD5 OK"
  } else {
    Write-Warning "No .md5 published at $($s.Url).md5; skipping checksum verification."
  }
  Move-Item $part $dest -Force
  $downloadSecs += $sw.Elapsed.TotalSeconds
}

# --- 2. Region .osm.pbf ---------------------------------------------------------------
if (-not $box) {
  $target = Join-Path $DataDir $regionPbf
  Remove-Item $target -Force -ErrorAction SilentlyContinue
  try { New-Item -ItemType HardLink -Path $target -Target (Join-Path $SourceDir $sources[0].File) | Out-Null }
  catch { Copy-Item (Join-Path $SourceDir $sources[0].File) $target }
} else {
  docker image inspect $OsmiumImage *> $null
  if ($LASTEXITCODE -ne 0) {
    Write-Host "[osmium] building $OsmiumImage"
    docker build -q -t $OsmiumImage -f (Join-Path $PSScriptRoot 'osmium.Dockerfile') $PSScriptRoot | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Building $OsmiumImage failed." }
  }
  New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
}

function Invoke-Step($Entry) {
  $name = $Entry.step
  $log = Join-Path $DataDir "$Region.$name.log"
  $cmd = @($Entry.args)
  # osmium doesn't report memory itself; GNU time does (-v prints "Maximum resident set size").
  if ($Entry.image -eq $OsmiumImage) { $cmd = @('/usr/bin/time', '-v') + $cmd }
  Write-Host "[$name] running..."
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  & docker run --rm -t -v "${DataDir}:/data" $Entry.image @cmd 2>&1 |
    ForEach-Object { "$_" } |
    Tee-Object -FilePath $log |
    Where-Object { $_ -match '\berror\b|RAM: peak|Maximum resident' } |
    ForEach-Object { Write-Host "  $_" }
  $code = $LASTEXITCODE
  $sw.Stop()
  if ($code -ne 0) { throw "$name failed (exit $code). See $log" }

  $peak = $null
  $m = Select-String -Path $log -Pattern 'RAM: peak bytes used:\s*(\d+)' | Select-Object -Last 1
  if ($m) { $peak = [math]::Round([int64]$m.Matches[0].Groups[1].Value / 1MB) }
  $m = Select-String -Path $log -Pattern 'Maximum resident set size \(kbytes\):\s*(\d+)' | Select-Object -Last 1
  if ($m) { $peak = [math]::Round([int64]$m.Matches[0].Groups[1].Value / 1KB) }

  $secs = [math]::Round($sw.Elapsed.TotalSeconds, 1)
  Write-Host ("[{0}] done in {1}s, peak RAM {2} MB" -f $name, $secs, $peak)
  return [ordered]@{ step = $name; seconds = $secs; peak_ram_mb = $peak }
}

# --- 3. osmium (if any) + OSRM ------------------------------------------------------------
$steps = @(foreach ($entry in $plan) { Invoke-Step $entry })
Remove-Item $WorkDir -Recurse -Force -ErrorAction SilentlyContinue

# --- Summary ------------------------------------------------------------------------------
$osrmFiles = Get-ChildItem $DataDir -File -Filter "$Region.osrm*"
$summary = [ordered]@{
  region           = $Region
  sources          = @($urls)
  bbox             = $bboxArg
  image            = $Image
  prepared_at      = (Get-Date).ToString('o')
  download_seconds = [math]::Round($downloadSecs, 1)
  sources_mb       = [math]::Round(($sources | ForEach-Object { (Get-Item (Join-Path $SourceDir $_.File)).Length } | Measure-Object -Sum).Sum / 1MB)
  region_pbf_mb    = [math]::Round((Get-Item (Join-Path $DataDir $regionPbf)).Length / 1MB, 1)
  osrm_files_mb    = [math]::Round(($osrmFiles | Measure-Object Length -Sum).Sum / 1MB)
  total_seconds    = [math]::Round(($steps | ForEach-Object { $_.seconds } | Measure-Object -Sum).Sum, 1)
  max_peak_ram_mb  = ($steps | ForEach-Object { $_.peak_ram_mb } | Measure-Object -Maximum).Maximum
  steps            = $steps
}
$summary | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $DataDir "$Region.prepare.json")

Write-Host "`nPrepared $Region in $($summary.total_seconds)s (excluding downloads); peak RAM $($summary.max_peak_ram_mb) MB."
Write-Host "Disk: $($summary.region_pbf_mb) MB region pbf + $($summary.osrm_files_mb) MB OSRM files (sources: $($summary.sources_mb) MB)."
Write-Host 'Start it with: pnpm infra:up'
