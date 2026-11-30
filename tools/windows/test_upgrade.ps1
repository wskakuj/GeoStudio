# Run only on a disposable Windows CI runner. No production user or map data.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$Version
)
$ErrorActionPreference = "Stop"
if ($env:GITHUB_ACTIONS -cne "true" -or $env:RUNNER_ENVIRONMENT -cne "github-hosted") {
    throw "Upgrade test is restricted to disposable GitHub-hosted CI."
}
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$installer = & "$PSScriptRoot/check_installer.ps1" -Version $Version
$expected = (Get-Content (Join-Path $root "dist/installer/SHA256SUMS.txt") -Raw).Trim().Split(" ")[0]
if ((Get-FileHash -Algorithm SHA256 $installer.FullName).Hash -ine $expected) {
    throw "Candidate checksum mismatch."
}
$registry = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{A755B3EB-320E-4139-8A44-FA5FB6912C9A}_is1"
if (Test-Path -LiteralPath $registry) { throw "Upgrade runner is not clean." }
$scratch = Join-Path $env:RUNNER_TEMP ("geostudio-upgrade-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $scratch | Out-Null
$folder = Join-Path $scratch "existing installation"
$old = Join-Path $scratch "GeoStudio2-Setup-2.0.110-x64.exe"
# The exact already published 110 asset; check its independently recorded digest.
Invoke-WebRequest -Uri "https://github.com/wskakuj/GeoStudio/releases/download/v2.0.110/GeoStudio2-Setup-2.0.110-x64.exe" -OutFile $old -TimeoutSec 180
if ((Get-FileHash -Algorithm SHA256 $old).Hash -ine "490ecf81b128d5e52d1d7a1225573b3aea9655142c679933b95251ba5d30ea10") {
    throw "The published 110 installer changed; refusing to execute."
}
function Invoke-CheckedProcess {
    param([string]$Path, [string[]]$Arguments, [int]$TimeoutSeconds = 180)
    $proc = Start-Process -FilePath $Path -ArgumentList $Arguments -PassThru
    try {
        if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
            & taskkill.exe /PID $proc.Id /T /F | Out-Null
            throw "Timed out: $Path"
        }
        if ($proc.ExitCode -ne 0) { throw "Process failed: $Path (exit $($proc.ExitCode))" }
    } finally { $proc.Dispose() }
}
function Assert-Installation([string]$ExpectedVersion) {
    $record = Get-ItemProperty -LiteralPath $registry
    if ($record.DisplayVersion -cne $ExpectedVersion) {
        throw "Installed version does not match $ExpectedVersion."
    }
    if ($record.InstallLocation.TrimEnd('\') -ine $folder.TrimEnd('\')) {
        throw "Installer did not preserve the existing directory."
    }
    if (-not (Test-Path (Join-Path $folder "GeoStudio2.exe"))) {
        throw "Installed EXE missing."
    }
}
$silent = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS")
$dirArg = '/DIR="' + $folder + '"'
$oldLog = '/LOG="' + (Join-Path $scratch "old-install.log") + '"'
$newLog = '/LOG="' + (Join-Path $scratch "upgrade.log") + '"'
Invoke-CheckedProcess -Path $old -Arguments ($silent + @($dirArg, $oldLog))
Assert-Installation "2.0.110"
Invoke-CheckedProcess -Path (Join-Path $folder "GeoStudio2.exe") -Arguments @("--selftest-release", "2.0.110")
if (-not $env:GEOSTUDIO_UPDATE_PUBLIC_KEY) { throw "Missing public update key." }
Invoke-CheckedProcess -Path (Join-Path $folder "GeoStudio2.exe") -Arguments @("--selftest-update-key=$env:GEOSTUDIO_UPDATE_PUBLIC_KEY")
# A synthetic untracked work file must survive upgrading the existing folder.
$sentinel = Join-Path $folder "ci-preserve-user-file.txt"
Set-Content -LiteralPath $sentinel -Encoding ascii "geostudio-upgrade-test"
# Preserve an existing legacy default; the installer must not take it over.
$mapKey = "HKCU:\Software\Classes\.map"
New-Item -Path $mapKey -Force | Out-Null
Set-Item -LiteralPath $mapKey -Value "GeoStudio.TestExistingMap"
# Verify that a normal in-place installer upgrade retains the registered directory.
Invoke-CheckedProcess -Path $installer.FullName -Arguments ($silent + @($newLog))
Assert-Installation $Version
if ((Get-Content -LiteralPath $sentinel -Raw).Trim() -cne "geostudio-upgrade-test") {
    throw "An unrelated file was not preserved."
}
$exe = Join-Path $folder "GeoStudio2.exe"
$expectedCommand = '"' + $exe + '" "%1"'
foreach ($key in @(
    "HKCU:\Software\Classes\GeoStudio2.MAP\shell\open\command",
    "HKCU:\Software\Classes\Applications\GeoStudio2.exe\shell\open\command"
)) {
    if ((Get-Item -LiteralPath $key).GetValue("") -cne $expectedCommand) {
        throw "Incorrect MAP shell command: $key"
    }
}
if ((Get-Item -LiteralPath $mapKey).GetValue("") -cne "GeoStudio.TestExistingMap") {
    throw "Installer overwrote a preexisting MAP association."
}
if ((Get-Item -LiteralPath "HKCU:\Software\Classes\.map\OpenWithProgids").GetValueNames() -cnotcontains "GeoStudio2.MAP") {
    throw "Missing MAP Open With registration."
}
if ((Get-Item -LiteralPath "HKCU:\Software\GeoStudio2\Capabilities\FileAssociations").GetValue(".map") -cne "GeoStudio2.MAP") {
    throw "Missing MAP file association capability."
}
if ((Get-Item -LiteralPath "HKCU:\Software\RegisteredApplications").GetValue("GeoStudio 2.0") -cne "Software\GeoStudio2\Capabilities") {
    throw "Missing default app registration."
}
Invoke-CheckedProcess -Path $exe -Arguments @("--selftest-release", $Version)
if (-not $env:GEOSTUDIO_UPDATE_PUBLIC_KEY) { throw "Missing public update key." }
Invoke-CheckedProcess -Path $exe -Arguments @("--selftest-update-key=$env:GEOSTUDIO_UPDATE_PUBLIC_KEY")
Invoke-CheckedProcess -Path $exe -Arguments @("--selftest") -TimeoutSeconds 300
Write-Host "Verified in-place upgrade from 2.0.110 to $Version, with configured login, invitations and offline support."
