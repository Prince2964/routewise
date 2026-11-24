# Helpers for `pnpm dev:up` / `pnpm dev:down` (up.ps1, down.ps1). The pure parts (which
# processes are ours, .env parsing, the phone checks) are tested in tests/DevStack.Tests.ps1.

Set-StrictMode -Version Latest

function ConvertTo-PathKey([string]$Path) {
  # Case-insensitive, forward slashes, no trailing slash: for "is this under the repo?".
  if (-not $Path) { return '' }
  return $Path.Replace('\', '/').TrimEnd('/').ToLowerInvariant()
}

function Test-UnderRoot([string]$Path, [string]$RepoRoot) {
  $p = ConvertTo-PathKey $Path
  $r = ConvertTo-PathKey $RepoRoot
  return [bool]($p -and $r -and ($p -eq $r -or $p.StartsWith("$r/")))
}

function Get-DevRole {
  <#
  .SYNOPSIS
  'api', 'worker' or 'web' when the process is one of this repo's dev processes, else $null.
  .DESCRIPTION
  Python: `-m app` (the API) or `-m app.worker`, run by an interpreter in this repo (its venv)
  or whose parent is (the venv launcher starts the real interpreter as a child). Web: a node
  process running this repo's Next.js, or the pnpm wrapper that started it. Matching by command
  line (not only by what dev:up started) also finds processes started by hand: an old API or
  worker left running is how #16's delivery codes went missing.
  #>
  param(
    [Parameter(Mandatory)] $Process,
    [Parameter(Mandatory)] [hashtable] $ById,
    [Parameter(Mandatory)] [string] $RepoRoot
  )
  $cmd = [string]$Process.CommandLine
  if (-not $cmd) { return $null }
  $name = ([string]$Process.Name).ToLowerInvariant()

  if ($name -like 'python*') {
    $role = if ($cmd -match '(^|\s)-m\s+app\.worker(\s|$)') { 'worker' }
            elseif ($cmd -match '(^|\s)-m\s+app(\s|$)') { 'api' }
            else { $null }
    if (-not $role) { return $null }
    if (Test-UnderRoot $Process.ExecutablePath $RepoRoot) { return $role }
    $parent = $ById[[int]$Process.ParentProcessId]
    if ($parent -and (Test-UnderRoot $parent.ExecutablePath $RepoRoot)) { return $role }
    return $null
  }

  $inRepo = (ConvertTo-PathKey $cmd).Contains((ConvertTo-PathKey $RepoRoot))
  if ($name -like 'node*' -and $inRepo -and (ConvertTo-PathKey $cmd) -match '/next/') { return 'web' }
  if ($cmd -match '--filter\s+@routewise/web\s+dev(\s|$)') { return 'web' }
  return $null
}

function Select-DevProcesses {
  <#
  .SYNOPSIS
  This repo's dev processes, top-most only: stopping each with its tree stops the rest.
  .PARAMETER Processes
  Objects with ProcessId, ParentProcessId, Name, CommandLine, ExecutablePath.
  #>
  param(
    [Parameter(Mandatory)] [AllowEmptyCollection()] [object[]] $Processes,
    [Parameter(Mandatory)] [string] $RepoRoot
  )
  $byId = @{}
  foreach ($p in $Processes) { $byId[[int]$p.ProcessId] = $p }
  $ours = @{}
  foreach ($p in $Processes) {
    $role = Get-DevRole -Process $p -ById $byId -RepoRoot $RepoRoot
    if ($role) { $ours[[int]$p.ProcessId] = $role }
  }
  $out = foreach ($id in $ours.Keys) {
    # Skip it when any ancestor is ours too (walk up; a cycle or a gone parent ends the walk).
    $seen = @{}
    $up = [int]$byId[$id].ParentProcessId
    $covered = $false
    while ($up -and $byId.ContainsKey($up) -and -not $seen.ContainsKey($up)) {
      if ($ours.ContainsKey($up)) { $covered = $true; break }
      $seen[$up] = $true
      $up = [int]$byId[$up].ParentProcessId
    }
    if (-not $covered) {
      [pscustomobject]@{ Role = $ours[$id]; ProcessId = $id; CommandLine = $byId[$id].CommandLine }
    }
  }
  return @($out | Sort-Object Role, ProcessId)
}

function Get-ProcessTable {
  # Every process, in the shape Select-DevProcesses takes.
  if ($IsWindows) {
    return @(Get-CimInstance Win32_Process |
      Select-Object ProcessId, ParentProcessId, Name, CommandLine, ExecutablePath)
  }
  return @(Get-Process | ForEach-Object {
    [pscustomobject]@{
      ProcessId = $_.Id; ParentProcessId = if ($_.Parent) { $_.Parent.Id } else { 0 }
      Name = $_.ProcessName; CommandLine = $_.CommandLine; ExecutablePath = $_.Path
    }
  })
}

function Stop-DevProcesses {
  # Stops this repo's API, worker and web processes (with their child processes). Returns them.
  param([Parameter(Mandatory)] [string] $RepoRoot)
  $found = Select-DevProcesses -Processes (Get-ProcessTable) -RepoRoot $RepoRoot
  foreach ($p in $found) {
    if ($IsWindows) {
      & taskkill.exe /PID $p.ProcessId /T /F *> $null
    } else {
      Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
  }
  return $found
}

function Read-DotEnv {
  # KEY=VALUE lines into a hashtable; comments, blanks and malformed lines are skipped.
  param([Parameter(Mandatory)] [string] $Path)
  $vars = @{}
  if (-not (Test-Path -LiteralPath $Path)) { return $vars }
  foreach ($line in Get-Content -LiteralPath $Path) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
      $value = $Matches[2]
      if ($value.Length -ge 2 -and $value[0] -eq $value[-1] -and $value[0] -in '"', "'") {
        $value = $value.Substring(1, $value.Length - 2)
      }
      $vars[$Matches[1]] = $value
    }
  }
  return $vars
}

function Get-PhoneEnvWarnings {
  <#
  .SYNOPSIS
  What stops a phone on this LAN from using the stack: the driver app's API URL and the photo
  store's public URL must point at this machine's LAN address, not localhost or an old IP.
  #>
  param(
    [hashtable] $RootEnv = @{},
    [hashtable] $DriverEnv = @{},
    [string[]] $LanAddresses = @()
  )
  $warnings = @()
  $checks = @(
    @{ Name = 'EXPO_PUBLIC_API_URL'; File = 'apps/driver/.env'; Value = $DriverEnv['EXPO_PUBLIC_API_URL'] },
    @{ Name = 'S3_PUBLIC_URL'; File = '.env'; Value = $RootEnv['S3_PUBLIC_URL'] }
  )
  foreach ($c in $checks) {
    if (-not $c.Value) {
      $warnings += "$($c.Name) is not set in $($c.File): the phone can't reach this machine"
      continue
    }
    $uriHost = try { ([uri]$c.Value).Host } catch { '' }
    if ($LanAddresses.Count -and $uriHost -notin $LanAddresses) {
      $warnings += "$($c.Name)=$($c.Value) in $($c.File), but this machine is $($LanAddresses -join ' / ')"
    }
  }
  return , $warnings
}

function Get-LanAddresses {
  # IPv4 addresses a phone on the same Wi-Fi/hotspot could use (no loopback, link-local or WSL).
  if ($IsWindows) {
    return @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
      Where-Object { $_.PrefixOrigin -in 'Dhcp', 'Manual' -and $_.IPAddress -notlike '169.254.*' -and
        $_.IPAddress -ne '127.0.0.1' -and $_.InterfaceAlias -notmatch 'vEthernet|WSL|Loopback' } |
      ForEach-Object IPAddress)
  }
  return @()
}

function Get-RepoCommit {
  # The commit `app.build_info` reports for this checkout: short SHA, `-dirty` with changes.
  param([Parameter(Mandatory)] [string] $RepoRoot)
  $sha = (& git -C $RepoRoot rev-parse --short=7 HEAD 2>$null)
  if (-not $sha) { return 'unknown' }
  $dirty = (& git -C $RepoRoot status --porcelain --untracked-files=no 2>$null)
  return $(if ($dirty) { "$sha-dirty" } else { "$sha" })
}

function Find-LogLine {
  # The first JSON log line in $Path with this event, as an object; $null if none (yet).
  param([Parameter(Mandatory)] [string] $Path, [Parameter(Mandatory)] [string] $Event)
  if (-not (Test-Path -LiteralPath $Path)) { return $null }
  foreach ($line in Get-Content -LiteralPath $Path) {
    if (-not $line.StartsWith('{')) { continue }
    $obj = try { $line | ConvertFrom-Json } catch { $null }
    if ($obj -and $obj.PSObject.Properties['event'] -and $obj.event -eq $Event) { return $obj }
  }
  return $null
}

Export-ModuleMember -Function Get-DevRole, Select-DevProcesses, Get-ProcessTable,
  Stop-DevProcesses, Read-DotEnv, Get-PhoneEnvWarnings, Get-LanAddresses, Get-RepoCommit,
  Find-LogLine, Test-UnderRoot
