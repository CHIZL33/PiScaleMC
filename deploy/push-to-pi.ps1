<#
.SYNOPSIS
  Push PiScaleMC deployment, benchmark, tools, docs, and optional built plugin JAR to a Raspberry Pi 5 over SSH/SCP.
.DESCRIPTION
  Safe one-command helper using OpenSSH (`ssh` / `scp`) built into Windows 11.
  Supports -DryRun so you can verify exact remote commands before transferring anything.
.EXAMPLE
  .\deploy\push-to-pi.ps1 -PiHost piscalemc.local -PiUser pi -IncludeJar -DryRun
  .\deploy\push-to-pi.ps1 -PiHost 192.168.1.50 -PiUser pi -IncludeJar
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string]$PiHost,

  [string]$PiUser = 'pi',
  [string]$RemoteDir = '~/piscalemc',
  [int]$Port = 22,
  [string]$IdentityFile = '',
  [switch]$IncludeJar,
  [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
$Target = "$PiUser@$PiHost"

function Write-Info([string]$Msg) { Write-Host "[push-to-pi] $Msg" -ForegroundColor Cyan }
function Write-Warn([string]$Msg) { Write-Host "[push-to-pi][WARN] $Msg" -ForegroundColor Yellow }

$sshArgs = @('-p', "$Port")
$scpArgs = @('-P', "$Port", '-r')
if ($IdentityFile) {
  if (-not (Test-Path $IdentityFile)) {
    throw "Identity file not found: $IdentityFile"
  }
  $sshArgs += @('-i', $IdentityFile)
  $scpArgs += @('-i', $IdentityFile)
}

if (-not $DryRun) {
  if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) {
    throw 'OpenSSH client (ssh) not found. Enable it in Windows Optional Features.'
  }
  if (-not (Get-Command scp -ErrorAction SilentlyContinue)) {
    throw 'OpenSSH client (scp) not found. Enable it in Windows Optional Features.'
  }
}

$folders = @('deploy', 'benchmark', 'tools', 'docs')
$existingFolders = @()
foreach ($name in $folders) {
  $full = Join-Path $RepoRoot $name
  if (Test-Path $full) {
    $existingFolders += $full
  } else {
    Write-Warn "Skipping missing folder: $full"
  }
}

if ($existingFolders.Count -eq 0) {
  throw "No project folders found under $RepoRoot"
}

$jarToCopy = $null
if ($IncludeJar) {
  $libsDir = Join-Path $RepoRoot 'plugin\build\libs'
  if (Test-Path $libsDir) {
    $jarObj = Get-ChildItem -Path $libsDir -Filter '*.jar' -ErrorAction SilentlyContinue |
      Where-Object { $_.Name -notmatch '-(sources|javadoc)\.jar$' } |
      Sort-Object LastWriteTime -Descending |
      Select-Object -First 1
    if ($jarObj) {
      $jarToCopy = $jarObj.FullName
    }
  }
  if (-not $jarToCopy) {
    Write-Warn "No built plugin JAR found in $libsDir (continuing without JAR; build on Pi with --build-plugin or run Gradle first)."
  }
}

Write-Info "Target: $Target`:$RemoteDir (port=$Port, dry_run=$DryRun)"

# 1. Ensure remote directory exists
$mkdirCmd = "mkdir -p $RemoteDir"
if ($DryRun) {
  Write-Host "[dry-run] ssh $($sshArgs -join ' ') $Target `"$mkdirCmd`""
} else {
  & ssh @sshArgs $Target $mkdirCmd
  if ($LASTEXITCODE -ne 0) { throw "ssh mkdir failed with exit code $LASTEXITCODE" }
}

# 2. Copy folders
foreach ($folder in $existingFolders) {
  if ($DryRun) {
    Write-Host "[dry-run] scp $($scpArgs -join ' ') `"$folder`" `"$Target`:$RemoteDir/`""
  } else {
    & scp @scpArgs $folder "$Target`:$RemoteDir/"
    if ($LASTEXITCODE -ne 0) { throw "scp failed for $folder (exit code $LASTEXITCODE)" }
  }
}

# 3. Copy built PiScaleMC.jar if requested & found
if ($jarToCopy) {
  $jarScpArgs = @('-P', "$Port")
  if ($IdentityFile) { $jarScpArgs += @('-i', $IdentityFile) }
  if ($DryRun) {
    Write-Host "[dry-run] scp $($jarScpArgs -join ' ') `"$jarToCopy`" `"$Target`:$RemoteDir/PiScaleMC.jar`""
  } else {
    & scp @jarScpArgs $jarToCopy "$Target`:$RemoteDir/PiScaleMC.jar"
    if ($LASTEXITCODE -ne 0) { throw "scp failed for $jarToCopy (exit code $LASTEXITCODE)" }
  }
}

# 4. Fix executable bits on .sh scripts
$chmodCmd = "chmod +x $RemoteDir/deploy/*.sh"
if ($DryRun) {
  Write-Host "[dry-run] ssh $($sshArgs -join ' ') $Target `"$chmodCmd`""
} else {
  & ssh @sshArgs $Target $chmodCmd
  if ($LASTEXITCODE -ne 0) { Write-Warn "chmod returned exit code $LASTEXITCODE" }
}

Write-Info 'Done! Next on the Pi 5:'
Write-Host "  ssh $Target"
Write-Host "  cd $RemoteDir && ./deploy/setup-pi.sh --engine folia --profile vanilla-faithful --dry-run"
