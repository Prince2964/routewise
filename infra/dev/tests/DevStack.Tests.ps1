# Pester tests for DevStack.psm1 (pnpm dev:up / dev:down): which processes are ours, .env
# parsing, and the phone checks. Pure: no Docker, no processes, no network.
# Run: Invoke-Pester infra/dev/tests

BeforeAll {
  Import-Module (Join-Path $PSScriptRoot '../DevStack.psm1') -Force

  $Root = 'E:\routewise'
  $Venv = 'E:\routewise\api\.venv\Scripts\python.exe'
  $Base = 'C:\Python312\python.exe'

  function P([int]$Id, [int]$Parent, [string]$Name, [string]$Cmd, [string]$Exe = '') {
    [pscustomobject]@{
      ProcessId = $Id; ParentProcessId = $Parent; Name = $Name; CommandLine = $Cmd; ExecutablePath = $Exe
    }
  }

  # What `pnpm dev:up` leaves running on Windows, plus a stale API started by hand, plus
  # processes that aren't ours.
  $Table = @(
    P 1 0 'explorer.exe' 'C:\Windows\explorer.exe' 'C:\Windows\explorer.exe'
    # dev:up's log-writing wrapper (cmd /c ... > log): it exits with its child
    P 9 1 'cmd.exe' "cmd.exe /d /c `"$Venv -m app.worker 1>`"E:\routewise\.dev\logs\worker.log`"`"" 'C:\Windows\system32\cmd.exe'
    # worker: venv launcher -> real interpreter -> a solver process
    P 10 9 'python.exe' "`"$Venv`" -m app.worker" $Venv
    P 11 10 'python.exe' "`"$Base`" -m app.worker" $Base
    P 12 11 'python.exe' "`"$Base`" -c `"from multiprocessing.spawn import spawn_main`"" $Base
    # API on the LAN
    P 20 1 'python.exe' "`"$Venv`" -m app --host 0.0.0.0 --port 8000" $Venv
    P 21 20 'python.exe' "`"$Base`" -m app --host 0.0.0.0 --port 8000" $Base
    # web: cmd wrapper -> pnpm -> next dev -> next server
    P 30 1 'cmd.exe' 'C:\Windows\system32\cmd.exe /c pnpm --filter @routewise/web dev' 'C:\Windows\system32\cmd.exe'
    P 31 30 'node.exe' '"C:\nodejs\node.exe" C:\pnpm\pnpm.cjs --filter @routewise/web dev' 'C:\nodejs\node.exe'
    P 32 31 'node.exe' '"C:\nodejs\node.exe" E:\routewise\apps\web\node_modules\next\dist\bin\next dev' 'C:\nodejs\node.exe'
    P 33 32 'node.exe' '"C:\nodejs\node.exe" E:\routewise\node_modules\.pnpm\next@16\node_modules\next\dist\server\lib\start-server.js' 'C:\nodejs\node.exe'
    # a stale API from yesterday, started by hand from a terminal (parent gone)
    P 40 999 'python.exe' "`"$Venv`" -m app" $Venv
    # not ours
    P 50 1 'python.exe' '"C:\Python312\python.exe" -m app' $Base                       # another project's `-m app`
    P 51 1 'python.exe' "`"$Venv`" -m app.cli seed-demo --publish" $Venv                # a CLI run
    P 52 1 'python.exe' "`"$Venv`" -m application" $Venv
    P 53 1 'node.exe' '"C:\nodejs\node.exe" D:\other\node_modules\next\dist\bin\next dev' 'C:\nodejs\node.exe'
    P 54 1 'node.exe' '"C:\nodejs\node.exe" E:\routewise\node_modules\expo\bin\cli start' 'C:\nodejs\node.exe'
    P 55 1 'python.exe' $null $Base                                                       # no access to its command line
  )
}

Describe 'Select-DevProcesses' {
  It 'finds the API, the worker and the web app, top-most process only' {
    $found = Select-DevProcesses -Processes $Table -RepoRoot $Root
    $found | ForEach-Object { "$($_.Role):$($_.ProcessId)" } |
      Should -Be @('api:20', 'api:40', 'web:30', 'worker:10')
  }

  It 'finds a stale API or worker that was started by hand' {
    (Select-DevProcesses -Processes $Table -RepoRoot $Root | Where-Object ProcessId -eq 40).Role |
      Should -Be 'api'
  }

  It 'leaves CLI runs, Expo, and other projects alone' {
    $ids = (Select-DevProcesses -Processes $Table -RepoRoot $Root).ProcessId
    foreach ($id in 50..55) { $ids | Should -Not -Contain $id }
  }

  It 'leaves a base interpreter alone once nothing ties it to this repo' {
    # Its venv launcher is gone: `-m app.worker` alone could be any project's.
    $orphan = @($Table | Where-Object ProcessId -ne 10)
    Select-DevProcesses -Processes $orphan -RepoRoot $Root |
      Where-Object Role -eq 'worker' | Should -BeNullOrEmpty
  }

  It 'matches the repo path in any case and with either slash' {
    $p = @(P 60 1 'python' '/home/u/routewise/api/.venv/bin/python -m app.worker' '/home/u/routewise/api/.venv/bin/python')
    (Select-DevProcesses -Processes $p -RepoRoot '/home/u/routewise/').Role | Should -Be 'worker'
    $w = @(P 61 1 'python.exe' 'x -m app' 'e:/ROUTEWISE/api/.venv/Scripts/python.exe')
    (Select-DevProcesses -Processes $w -RepoRoot 'E:\routewise').Role | Should -Be 'api'
    $sibling = @(P 62 1 'python.exe' 'x -m app' 'E:\routewise-old\api\.venv\Scripts\python.exe')
    Select-DevProcesses -Processes $sibling -RepoRoot 'E:\routewise' | Should -BeNullOrEmpty
  }

  It 'survives a parent loop and an empty table' {
    $loop = @(
      P 70 71 'python.exe' "`"$Venv`" -m app" $Venv
      P 71 70 'python.exe' "`"$Venv`" -m app.worker" $Venv
    )
    @(Select-DevProcesses -Processes $loop -RepoRoot $Root).Count | Should -BeLessOrEqual 2
    Select-DevProcesses -Processes @() -RepoRoot $Root | Should -BeNullOrEmpty
  }
}

Describe 'Read-DotEnv' {
  It 'reads KEY=VALUE lines, unquotes, and skips the rest' {
    $f = Join-Path ([IO.Path]::GetTempPath()) ("rw-env-" + [guid]::NewGuid())
    Set-Content $f @(
      '# comment', '', 'API_PORT=8000', 'S3_PUBLIC_URL = "http://10.0.0.5:8333" ',
      "NAME='a b'", 'not a line', 'EMPTY='
    )
    try {
      $v = Read-DotEnv $f
      $v['API_PORT'] | Should -Be '8000'
      $v['S3_PUBLIC_URL'] | Should -Be 'http://10.0.0.5:8333'
      $v['NAME'] | Should -Be 'a b'
      $v['EMPTY'] | Should -Be ''
      $v.Count | Should -Be 4
    } finally { Remove-Item $f }
  }

  It 'gives nothing for a missing file' {
    (Read-DotEnv (Join-Path ([IO.Path]::GetTempPath()) 'rw-env-missing')).Count | Should -Be 0
  }
}

Describe 'Get-PhoneEnvWarnings' {
  It 'is quiet when both URLs point at this machine' {
    $w = Get-PhoneEnvWarnings -RootEnv @{ S3_PUBLIC_URL = 'http://10.19.150.17:8333' } `
      -DriverEnv @{ EXPO_PUBLIC_API_URL = 'http://10.19.150.17:8000' } -LanAddresses @('10.19.150.17')
    $w.Count | Should -Be 0
  }

  It 'warns about an old IP or localhost (the phone would never reach it)' {
    $w = Get-PhoneEnvWarnings -RootEnv @{ S3_PUBLIC_URL = 'http://localhost:8333' } `
      -DriverEnv @{ EXPO_PUBLIC_API_URL = 'http://192.168.1.4:8000' } -LanAddresses @('10.19.150.17')
    $w.Count | Should -Be 2
    $w[0] | Should -BeLike 'EXPO_PUBLIC_API_URL=http://192.168.1.4:8000 in apps/driver/.env*10.19.150.17*'
    $w[1] | Should -BeLike 'S3_PUBLIC_URL=http://localhost:8333*'
  }

  It 'warns when a URL is missing' {
    $w = Get-PhoneEnvWarnings -RootEnv @{} -DriverEnv @{} -LanAddresses @('10.19.150.17')
    $w | Should -HaveCount 2
    $w[0] | Should -BeLike 'EXPO_PUBLIC_API_URL is not set*'
  }

  It "doesn't guess when it can't tell this machine's address" {
    $w = Get-PhoneEnvWarnings -RootEnv @{ S3_PUBLIC_URL = 'http://10.0.0.9:8333' } `
      -DriverEnv @{ EXPO_PUBLIC_API_URL = 'http://10.0.0.9:8000' } -LanAddresses @()
    $w.Count | Should -Be 0
  }
}

Describe 'Find-LogLine' {
  It 'finds the first JSON line with the event and skips other output' {
    $f = Join-Path ([IO.Path]::GetTempPath()) ("rw-log-" + [guid]::NewGuid())
    Set-Content $f @(
      'Traceback-free plain text',
      '{"event": "something else"}',
      '{broken json',
      '{"env": "dev", "commit": "78f5d21", "event": "worker startup"}',
      '{"commit": "later", "event": "worker startup"}'
    )
    try {
      (Find-LogLine $f 'worker startup').commit | Should -Be '78f5d21'
      Find-LogLine $f 'startup' | Should -BeNullOrEmpty
    } finally { Remove-Item $f }
  }

  It 'is $null before the log exists' {
    Find-LogLine (Join-Path ([IO.Path]::GetTempPath()) 'rw-log-missing') 'startup' | Should -BeNullOrEmpty
  }
}

Describe 'up.ps1' {
  It 'tells you an Expo command that exists' {
    $repo = Join-Path $PSScriptRoot '../../..'
    $hint = Select-String -Path (Join-Path $repo 'infra/dev/up.ps1') -Pattern "pnpm --filter @routewise/driver (\w+)"
    $hint | Should -Not -BeNullOrEmpty
    $script = $hint.Matches[0].Groups[1].Value
    $pkg = Get-Content (Join-Path $repo 'apps/driver/package.json') -Raw | ConvertFrom-Json
    $pkg.scripts.PSObject.Properties.Name | Should -Contain $script
  }
}

Describe '.gitignore' {
  It 'ignores .dev/ (its logs hold OTPs and delivery codes)' {
    $repo = Join-Path $PSScriptRoot '../../..'
    Get-Content (Join-Path $repo '.gitignore') | Should -Contain '.dev/'
  }
}
