# Pester tests for prepare.ps1's configuration logic. Uses -DryRun, so no Docker or network.
# Run: Invoke-Pester infra/osrm/tests

# -ForEach data is built during discovery, before BeforeAll runs, so it needs its own copies.
BeforeDiscovery {
  $NZ = 'https://download.geofabrik.de/asia/india/northern-zone-latest.osm.pbf'
  $CZ = 'https://download.geofabrik.de/asia/india/central-zone-latest.osm.pbf'
}

BeforeAll {
  $Script = (Resolve-Path (Join-Path $PSScriptRoot '../prepare.ps1')).Path
  $NZ = 'https://download.geofabrik.de/asia/india/northern-zone-latest.osm.pbf'
  $CZ = 'https://download.geofabrik.de/asia/india/central-zone-latest.osm.pbf'
  $Img = 'ghcr.io/project-osrm/osrm-backend:v6.0.0'

  function New-Repo([string]$Example, [string]$DotEnv) {
    $root = Join-Path ([System.IO.Path]::GetTempPath()) ("rw-prepare-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $root | Out-Null
    if ($null -ne $Example) { Set-Content (Join-Path $root '.env.example') $Example }
    if ($null -ne $DotEnv) { Set-Content (Join-Path $root '.env') $DotEnv }
    return $root
  }

  function Invoke-DryRun([string]$Root, [hashtable]$Params = @{}) {
    & $Script -RepoRoot $Root -DryRun @Params
  }

  $NcrExample = @"
OSRM_IMAGE=$Img
# a comment line: OSRM_REGION=ignored
OSRM_REGION=delhi-ncr
OSRM_PBF_URLS=$NZ,$CZ
OSRM_BBOX=76.75,28.15,77.65,28.95
"@
}

Describe 'prepare.ps1 -DryRun' {
  It 'plans cut, cut, merge, then the OSRM MLD steps for the Delhi NCR setup' {
    $r = Invoke-DryRun (New-Repo $NcrExample $null)

    $r.Region | Should -Be 'delhi-ncr'
    $r.Sources.File | Should -Be @('northern-zone-latest.osm.pbf', 'central-zone-latest.osm.pbf')
    $r.Bbox | Should -Be @(76.75, 28.15, 77.65, 28.95)
    $r.Steps.Step | Should -Be @('cut0', 'cut1', 'merge', 'extract', 'partition', 'customize')

    $r.Steps[0].Command | Should -Be 'osmium extract --bbox 76.75,28.15,77.65,28.95 --strategy complete_ways --set-bounds --overwrite -o /data/work/delhi-ncr.part0.osm.pbf /data/sources/northern-zone-latest.osm.pbf'
    $r.Steps[2].Command | Should -Be 'osmium merge --overwrite -o /data/delhi-ncr.osm.pbf /data/work/delhi-ncr.part0.osm.pbf /data/work/delhi-ncr.part1.osm.pbf'
    $r.Steps[3].Command | Should -Be 'osrm-extract -p /opt/car.lua /data/delhi-ncr.osm.pbf'
    $r.Steps[3].Image | Should -Be $Img
    $r.Steps[5].Command | Should -Be 'osrm-customize /data/delhi-ncr.osrm'
  }

  It 'uses one source as-is when there is no bounding box (old single-URL name still works)' {
    $root = New-Repo "OSRM_IMAGE=$Img`nOSRM_REGION=northern-zone`nOSRM_PBF_URL=$NZ" $null
    $r = Invoke-DryRun $root

    $r.Bbox | Should -BeNullOrEmpty
    $r.Sources.Count | Should -Be 1
    $r.Steps.Step | Should -Be @('extract', 'partition', 'customize')
    $r.Steps[0].Command | Should -Be 'osrm-extract -p /opt/car.lua /data/northern-zone.osm.pbf'
  }

  It 'cuts a single source straight to the region file when a box is set' {
    $root = New-Repo "OSRM_IMAGE=$Img`nOSRM_REGION=nz-cut`nOSRM_PBF_URLS=$NZ`nOSRM_BBOX=77,28,77.5,28.5" $null
    $r = Invoke-DryRun $root

    $r.Steps.Step | Should -Be @('cut', 'extract', 'partition', 'customize')
    $r.Steps[0].Command | Should -BeLike '* -o /data/nz-cut.osm.pbf /data/sources/northern-zone-latest.osm.pbf'
  }

  It '.env overrides .env.example, and an old OSRM_PBF_URL in .env beats OSRM_PBF_URLS in the example' {
    $root = New-Repo $NcrExample "OSRM_REGION=india`nOSRM_PBF_URL=https://download.geofabrik.de/asia/india-latest.osm.pbf`nOSRM_BBOX="
    $r = Invoke-DryRun $root

    $r.Region | Should -Be 'india'
    $r.Sources.File | Should -Be 'india-latest.osm.pbf'
    $r.Bbox | Should -BeNullOrEmpty
    $r.Image | Should -Be $Img  # not overridden, comes from .env.example
  }

  It 'parameters override .env, and -Bbox "" removes the box' {
    $root = New-Repo $NcrExample $null
    $r = Invoke-DryRun $root @{ Region = 'custom'; PbfUrls = @($NZ); Bbox = '' }

    $r.Region | Should -Be 'custom'
    $r.Bbox | Should -BeNullOrEmpty
    $r.Steps.Step | Should -Be @('extract', 'partition', 'customize')
  }

  It 'accepts whitespace-separated URLs' {
    $root = New-Repo "OSRM_IMAGE=$Img`nOSRM_REGION=x`nOSRM_PBF_URLS=$NZ  $CZ`nOSRM_BBOX=77,28,77.5,28.5" $null
    (Invoke-DryRun $root).Sources.Count | Should -Be 2
  }

  Context 'invalid settings' {
    It 'rejects <Case>' -ForEach @(
      @{ Case = 'several sources without a box'; Bbox = ''; Urls = @($NZ, $CZ); Message = '*need an OSRM_BBOX*' }
      @{ Case = 'a box with 3 numbers'; Bbox = '76,28,77'; Urls = @($NZ); Message = '*4 numbers*' }
      @{ Case = 'a non-numeric box'; Bbox = '76,28,east,29'; Urls = @($NZ); Message = "*'east' is not a number*" }
      @{ Case = 'west >= east'; Bbox = '77.6,28,76.7,29'; Urls = @($NZ); Message = '*west*less than east*' }
      @{ Case = 'south >= north'; Bbox = '76,29,77,28'; Urls = @($NZ); Message = '*south*less than north*' }
      @{ Case = 'out-of-range coordinates'; Bbox = '76,28,181,29'; Urls = @($NZ); Message = '*outside valid coordinates*' }
      @{ Case = 'a URL that is not .osm.pbf'; Bbox = ''; Urls = @('https://example.com/map.zip'); Message = '*.osm.pbf*' }
    ) {
      $root = New-Repo "OSRM_IMAGE=$Img`nOSRM_REGION=x" $null
      { Invoke-DryRun $root @{ PbfUrls = $Urls; Bbox = $Bbox } } | Should -Throw -ExpectedMessage $Message
    }

    It 'rejects an unsafe region name' {
      $root = New-Repo $NcrExample $null
      { Invoke-DryRun $root @{ Region = '../evil' } } | Should -Throw -ExpectedMessage '*may only contain*'
    }

    It 'fails clearly when nothing is configured' {
      $root = New-Repo $null $null
      { Invoke-DryRun $root } | Should -Throw -ExpectedMessage '*OSRM_REGION is not set*'
    }
  }

  It 'resolves the real repo .env.example to the Delhi NCR setup' {
    $repo = Resolve-Path (Join-Path $PSScriptRoot '../../..')
    $tmp = New-Repo (Get-Content (Join-Path $repo '.env.example') -Raw) $null
    $r = Invoke-DryRun $tmp

    $r.Region | Should -Be 'delhi-ncr'
    $r.Sources.Count | Should -Be 2
    $r.Steps.Step[0..2] | Should -Be @('cut0', 'cut1', 'merge')
  }
}

AfterAll {
  Get-ChildItem ([System.IO.Path]::GetTempPath()) -Directory -Filter 'rw-prepare-*' |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}
