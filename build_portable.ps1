$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

Write-Host "[SerapeumAI] Portable build starting..."
Write-Host "[SerapeumAI] Repo root: $RepoRoot"

$SpecPath = Join-Path $RepoRoot "SerapeumAI_Portable.spec"
if (-not (Test-Path $SpecPath)) {
    Write-Host "[ERROR] Missing packaging spec: $SpecPath"
    exit 1
}

Write-Host "[SerapeumAI] Checking PyInstaller availability..."
$PyInstallerCheck = py -m PyInstaller --version 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] PyInstaller is not available in the current Python environment."
    Write-Host "Install it in your build environment, then rerun this script. No dependency install is performed by this script."
    exit 1
}
Write-Host "[SerapeumAI] PyInstaller: $PyInstallerCheck"

Write-Host "[SerapeumAI] Removing old local build outputs..."
if (Test-Path (Join-Path $RepoRoot "build")) { Remove-Item (Join-Path $RepoRoot "build") -Recurse -Force }
if (Test-Path (Join-Path $RepoRoot "dist")) { Remove-Item (Join-Path $RepoRoot "dist") -Recurse -Force }
# .serapeum can contain local application state; it is not build output.

# The packaged dependency and the upstream notice must describe the same version.
$PdfNotice = Join-Path $RepoRoot "packaging\third_party\PyMuPDF-2.3\COPYING"
$PdfVersion = py -c "import importlib.metadata; print(importlib.metadata.version('PyMuPDF'))"
if ($LASTEXITCODE -ne 0 -or "$PdfVersion".Trim() -ne "2.3") {
    throw "Install the pinned PyMuPDF 2.3 build dependency before packaging."
}
if (-not (Test-Path -LiteralPath $PdfNotice -PathType Leaf)) {
    throw "Missing pinned upstream PyMuPDF notice."
}

Write-Host "[SerapeumAI] Running PyInstaller..."
py -m PyInstaller --clean --noconfirm $SpecPath
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] PyInstaller build failed."
    exit $LASTEXITCODE
}

$ExePath = Join-Path $RepoRoot "dist\SerapeumAI_Portable\SerapeumAI.exe"
if (-not (Test-Path $ExePath)) {
    Write-Host "[ERROR] Expected EXE was not produced: $ExePath"
    exit 1
}

Write-Host "[SerapeumAI] Building independent IFC reader..."
py -m scripts.build_ifc_reader
if ($LASTEXITCODE -ne 0) { throw "App-local IFC reader build failed" }

$PackageRoot = Split-Path -Parent $ExePath
foreach ($notice in @("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md")) {
    Copy-Item -LiteralPath (Join-Path $RepoRoot $notice) -Destination (Join-Path $PackageRoot $notice) -Force
}
$IfcNoticeDir = Join-Path $PackageRoot "third_party\IfcOpenShell-0.8.5"
New-Item -ItemType Directory -Force -Path $IfcNoticeDir | Out-Null
foreach ($notice in @("COPYING", "COPYING.LESSER")) {
    $source = Join-Path $RepoRoot "packaging\third_party\IfcOpenShell-0.8.5\$notice"
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        throw "Missing pinned upstream IfcOpenShell notice: $notice"
    }
    Copy-Item -LiteralPath $source -Destination (Join-Path $IfcNoticeDir $notice) -Force
}
$PdfNoticeDir = Join-Path $PackageRoot "third_party\PyMuPDF-2.3"
New-Item -ItemType Directory -Force -Path $PdfNoticeDir | Out-Null
Copy-Item -LiteralPath $PdfNotice -Destination (Join-Path $PdfNoticeDir "COPYING") -Force
Write-Host "[SerapeumAI] Portable build complete."
Write-Host "[SerapeumAI] EXE: $ExePath"
Get-Item $ExePath | Select-Object FullName, Length, LastWriteTime
