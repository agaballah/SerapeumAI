# Build/installer-owned offline companion copy. No network or provider setup.
param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$Destination,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$ExpectedSha256,
    [Parameter(Mandatory=$true)][long]$ExpectedBytes
)
$ErrorActionPreference='Stop'
# Use the framework directly: Windows PowerShell module discovery is not
# guaranteed in the 32-bit installer process, including Get-FileHash.
function Get-LocalSha256([string]$Path) {
    $stream=[System.IO.File]::OpenRead($Path)
    $sha=$null
    try {
        $sha=[System.Security.Cryptography.SHA256]::Create()
        return [System.BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','')
    } finally {
        if ($sha) {$sha.Dispose()}
        $stream.Dispose()
    }
}
$created=$false
$partial=$Destination+'.partial'
try {
    $sourceItem=Get-Item -LiteralPath $Source -ErrorAction Stop
    if ($ExpectedBytes -lt 1 -or $sourceItem.PSIsContainer -or $sourceItem.Length -ne $ExpectedBytes -or
        (Get-LocalSha256 $Source) -ne $ExpectedSha256) {
        throw 'Supplied offline model is not the exact expected asset.'
    }
    if ((Test-Path -LiteralPath $Destination) -or (Test-Path -LiteralPath $partial)) {
        throw 'Refuse to overwrite any existing model or temporary file.'
    }
    $directory=[System.IO.Path]::GetDirectoryName($Destination)
    $drive=[System.IO.DriveInfo]::new([System.IO.Path]::GetPathRoot($directory))
    if ($drive.AvailableFreeSpace -lt ($ExpectedBytes+2GB)) {
        throw 'Insufficient free disk space for the model and application.'
    }
    [System.IO.Directory]::CreateDirectory($directory) | Out-Null
    $srcStream=$null
    $dstStream=$null
    try {
        $srcStream=[System.IO.File]::Open($Source,[System.IO.FileMode]::Open,[System.IO.FileAccess]::Read,[System.IO.FileShare]::Read)
        $dstStream=[System.IO.File]::Open($partial,[System.IO.FileMode]::CreateNew,[System.IO.FileAccess]::Write,[System.IO.FileShare]::None)
        $created=$true
        $srcStream.CopyTo($dstStream,8MB)
        $dstStream.Flush()
    } finally {
        if ($dstStream) {$dstStream.Dispose()}
        if ($srcStream) {$srcStream.Dispose()}
    }
    if ((Get-Item -LiteralPath $partial).Length -ne $ExpectedBytes -or
        (Get-LocalSha256 $partial) -ne $ExpectedSha256) {
        throw 'Copied model failed exact size or SHA-256 verification.'
    }
    [System.IO.File]::Move($partial,$Destination)
    $created=$false
    Write-Output "Verified offline model companion: $ExpectedBytes bytes."
    exit 0
} catch {
    if ($created -and (Test-Path -LiteralPath $partial)) {
        Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
    }
    Write-Output "Offline model setup failed: $($_.Exception.Message)"
    exit 4
}
