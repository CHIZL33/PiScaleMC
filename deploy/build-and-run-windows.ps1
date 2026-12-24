<#
.SYNOPSIS
  PiScaleMC local build & run helper for Windows 11 (targets 15.6GB PCs like i7-1165G7).
.DESCRIPTION
  Checks for JDK 21+ (guides `winget install EclipseAdoptium.Temurin.21.JDK` or WSL Ubuntu build),
  optionally builds the PiScaleMC plugin via Gradle, and launches Paper/Folia locally with a
  safe 10G heap (leaving ~5.6GB headroom for Windows 11, Geyser native buffers, and page cache).
.EXAMPLE
  .\deploy\build-and-run-windows.ps1 -CheckOnly
  .\deploy\build-and-run-windows.ps1 -Build -Run -Engine folia -Profile vanilla-faithful -Gc g1gc
#>
[CmdletBinding()]
param(
  [ValidateSet('folia', 'paper')]
  [string]$Engine = 'folia',

  [ValidateSet('vanilla-faithful', 'extreme')]
  [string]$Profile = 'vanilla-faithful',

  [ValidateSet('auto', 'g1gc', 'zgc')]
  [string]$Gc = 'auto',

  [string]$Heap = 'auto',
  [string]$ServerDir = '',
  [string]$PluginDir = '',
  [string]$ServerJar = 'server.jar',
  [switch]$Build,
  [switch]$Run,
  [switch]$CheckOnly,
  [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
if (-not $PluginDir) { $PluginDir = Join-Path $RepoRoot 'plugin' }
if (-not $ServerDir) { $ServerDir = Join-Path $RepoRoot 'local-server' }

function Write-Info([string]$Msg) { Write-Host "[piscalemc-win] $Msg" -ForegroundColor Cyan }
function Write-Warn([string]$Msg) { Write-Host "[piscalemc-win][WARN] $Msg" -ForegroundColor Yellow }

function Get-TotalRamGB {
  try {
    $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
    return [math]::Round(($cs.TotalPhysicalMemory / 1GB), 1)
  } catch {
    return 15.6
  }
}

function Find-Java21 {
  $candidates = @()
  if ($env:JAVA_HOME) {
    $candidates += (Join-Path $env:JAVA_HOME 'bin\java.exe')
  }
  $cmd = Get-Command java -ErrorAction SilentlyContinue
  if ($cmd) { $candidates += $cmd.Source }

  $searchRoots = @(
    "$env:ProgramFiles\Eclipse Adoptium",
    "$env:ProgramFiles\Microsoft",
    "$env:ProgramFiles\Java",
    "$env:ProgramFiles\AdoptOpenJDK",
    "$env:LOCALAPPDATA\Programs\Eclipse Adoptium"
  )
  foreach ($root in $searchRoots) {
    if (Test-Path $root) {
      Get-ChildItem -Path $root -Filter 'java.exe' -Recurse -ErrorAction SilentlyContinue |
        ForEach-Object { $candidates += $_.FullName }
    }
  }

  $seen = @{}
  foreach ($exe in $candidates) {
    if (-not $exe -or -not (Test-Path $exe) -or $seen.ContainsKey($exe)) { continue }
    $seen[$exe] = $true
    $verOut = (& $exe -version 2>&1 | Out-String)
    if ($verOut -match 'version\s+"(\d+)(?:\.(\d+))?') {
      $major = [int]$Matches[1]
      if ($major -ge 21) {
        return [PSCustomObject]@{ Path = $exe; Major = $major; Banner = ($verOut.Split("`n")[0].Trim()) }
      }
    }
  }
  return $null
}

$ramGb = Get-TotalRamGB
$cores = [Environment]::ProcessorCount
Write-Info "Detected Windows host: cores=$cores RAM=${ramGb}GB engine=$Engine profile=$Profile"

# Auto-size heap safely (10G on ~15.6-16GB PCs leaves OS + Geyser + page cache headroom)
if ($Heap -eq 'auto') {
  if ($ramGb -ge 14.5) {
    $Heap = '10G'
  } elseif ($ramGb -ge 11.0) {
    $Heap = '7G'
  } elseif ($ramGb -ge 7.5) {
    $Heap = '4G'
  } else {
    $Heap = '2G'
  }
}

# Align GC default with docs/ARCHITECTURE.md (G1GC default; GenZGC optional)
if ($Gc -eq 'auto') { $Gc = 'g1gc' }

$java21 = Find-Java21
if (-not $java21) {
  Write-Warn 'Java 21+ was not found on this Windows machine.'
  Write-Host ''
  Write-Host 'Option A (Recommended - native Windows JDK 21):' -ForegroundColor White
  Write-Host '  winget install EclipseAdoptium.Temurin.21.JDK' -ForegroundColor Green
  Write-Host ''
  Write-Host 'Option B (WSL Ubuntu build without installing Windows JDK):' -ForegroundColor White
  Write-Host '  wsl -d Ubuntu -- bash -lc "sudo apt update && sudo apt install -y openjdk-21-jdk-headless gradle"' -ForegroundColor Green
  Write-Host '  wsl -d Ubuntu -- bash -lc "cd \"$(wslpath ''' + $PluginDir + ''')\" && gradle --no-daemon build"' -ForegroundColor Green
  Write-Host ''
  if ($CheckOnly -or $DryRun) {
    exit 0
  }
  exit 1
}

Write-Info "Found JDK $($java21.Major): $($java21.Path)"

if ($CheckOnly) {
  Write-Info "Check complete (heap=$Heap, gc=$Gc). Ready to build/run."
  exit 0
}

if ($Build) {
  Write-Info "Building PiScaleMC plugin in $PluginDir..."
  $gradlew = Join-Path $PluginDir 'gradlew.bat'
  $gradleCmd = $null
  if (Test-Path $gradlew) {
    $gradleCmd = $gradlew
  } else {
    $sysGradle = Get-Command gradle -ErrorAction SilentlyContinue
    if ($sysGradle) { $gradleCmd = $sysGradle.Source }
  }

  if (-not $gradleCmd) {
    Write-Warn 'Neither gradlew.bat nor gradle found in PATH. Install Gradle (winget install Gradle.Gradle) or build inside WSL Ubuntu.'
    exit 1
  }

  if ($DryRun) {
    Write-Info "[dry-run] Would run: $gradleCmd --no-daemon build (in $PluginDir)"
  } else {
    Push-Location $PluginDir
    try {
      & $gradleCmd --no-daemon build
      if ($LASTEXITCODE -ne 0) { throw "Gradle build failed with exit code $LASTEXITCODE" }
    } finally {
      Pop-Location
    }
    $jar = Get-ChildItem -Path (Join-Path $PluginDir 'build\libs') -Filter '*.jar' -ErrorAction SilentlyContinue |
      Where-Object { $_.Name -notmatch '-(sources|javadoc)\.jar$' } |
      Select-Object -First 1
    if ($jar) {
      $pluginsDir = Join-Path $ServerDir 'plugins'
      New-Item -ItemType Directory -Force -Path $pluginsDir | Out-Null
      Copy-Item -Force $jar.FullName (Join-Path $pluginsDir 'PiScaleMC.jar')
      Write-Info "Copied $($jar.Name) -> $pluginsDir\PiScaleMC.jar"
    }
  }
}

if ($Run) {
  $jarPath = if ([System.IO.Path]::IsPathRooted($ServerJar)) { $ServerJar } else { Join-Path $ServerDir $ServerJar }
  if (-not (Test-Path $jarPath) -and -not $DryRun) {
    Write-Warn "Server jar not found at: $jarPath"
    Write-Info "Download $Engine from https://papermc.io/downloads/$Engine and place it at $jarPath"
    Write-Info "Also copy deploy\configs\$Profile\* into $ServerDir and set eula=true in $ServerDir\eula.txt"
    exit 1
  }

  $jvmFlags = @(
    "-Xms$Heap",
    "-Xmx$Heap",
    "-Dpiscalemc.profile=$Profile",
    '-XX:+UnlockExperimentalVMOptions',
    '-XX:+DisableExplicitGC',
    '-XX:+AlwaysPreTouch',
    '-XX:+PerfDisableSharedMem',
    '-XX:+UseStringDeduplication',
    '-Dfile.encoding=UTF-8'
  )

  if ($Gc -eq 'zgc') {
    $jvmFlags += '-XX:+UseZGC'
    if ($java21.Major -lt 24) {
      $jvmFlags += '-XX:+ZGenerational'
    }
    $jvmFlags += @("-XX:SoftMaxHeapSize=$Heap", '-XX:ZCollectionInterval=15', '-XX:ConcGCThreads=1')
  } else {
    $jvmFlags += @(
      '-XX:+UseG1GC',
      '-XX:+ParallelRefProcEnabled',
      '-XX:MaxGCPauseMillis=200',
      '-XX:G1NewSizePercent=30',
      '-XX:G1MaxNewSizePercent=40',
      '-XX:G1HeapRegionSize=8M',
      '-XX:G1ReservePercent=20',
      '-XX:G1HeapWastePercent=5',
      '-XX:G1MixedGCCountTarget=4',
      '-XX:InitiatingHeapOccupancyPercent=15',
      '-XX:G1MixedGCLiveThresholdPercent=90',
      '-XX:G1RSetUpdatingPauseTimePercent=5',
      '-XX:SurvivorRatio=32',
      '-XX:MaxTenuringThreshold=1'
    )
  }

  $cmdDisplay = "`"$($java21.Path)`" $($jvmFlags -join ' ') -jar `"$jarPath`" --nogui"
  if ($DryRun) {
    Write-Info "[dry-run] Would launch: $cmdDisplay"
    exit 0
  }

  New-Item -ItemType Directory -Force -Path $ServerDir | Out-Null
  Write-Info "Launching $Engine ($Profile, gc=$Gc, heap=$Heap) in $ServerDir..."
  Push-Location $ServerDir
  try {
    & $java21.Path @jvmFlags '-jar' $jarPath '--nogui'
  } finally {
    Pop-Location
  }
}

if (-not $Build -and -not $Run) {
  Write-Info "Nothing requested. Use -CheckOnly, -Build, and/or -Run (see Get-Help $MyInvocation.MyCommand.Path)."
}
