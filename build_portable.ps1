$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

# Private approved builds must use their disposable interpreter, not a
# workstation's global Python packages. Hosted builds retain the same launcher.
$BuildPython = if ($env:SERAPEUM_BUILD_PYTHON) { (Resolve-Path -LiteralPath $env:SERAPEUM_BUILD_PYTHON).Path } else { "py" }
Write-Host "[SerapeumAI] Portable build starting..."
Write-Host "[SerapeumAI] Repo root: $RepoRoot"

$SpecPath = Join-Path $RepoRoot "SerapeumAI_Portable.spec"
if (-not (Test-Path $SpecPath)) {
    Write-Host "[ERROR] Missing packaging spec: $SpecPath"
    exit 1
}

Write-Host "[SerapeumAI] Checking PyInstaller availability..."
$PyInstallerCheck = & $BuildPython -m PyInstaller --version 2>$null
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

# The build profile is explicit; project files and runtime settings cannot override it.
$PdfBackend = if ($env:SERAPEUM_BUILD_PDF_BACKEND) { $env:SERAPEUM_BUILD_PDF_BACKEND } else { "pymupdf" }
if ($PdfBackend -notin @("pymupdf", "pdfium")) { throw "Unknown build PDF backend." }
if ($PdfBackend -eq "pymupdf") {
    $PdfNotice = Join-Path $RepoRoot "packaging\third_party\PyMuPDF-2.3\COPYING"
    $PdfVersion = & $BuildPython -c "import importlib.metadata; print(importlib.metadata.version('PyMuPDF'))"
    if ($LASTEXITCODE -ne 0 -or "$PdfVersion".Trim() -ne "2.3") {
        throw "Install the pinned PyMuPDF 2.3 build dependency before packaging."
    }
    if (-not (Test-Path -LiteralPath $PdfNotice -PathType Leaf)) {
        throw "Missing pinned upstream PyMuPDF notice."
    }
} else {
    $PdfVersion = & $BuildPython -c "import importlib.metadata; print(importlib.metadata.version('pypdfium2'))"
    if ($LASTEXITCODE -ne 0 -or "$PdfVersion".Trim() -ne "5.15.2") {
        throw "Install the pinned pypdfium2 5.15.2 candidate wheel before packaging."
    }
}

Write-Host "[SerapeumAI] Running PyInstaller..."
& $BuildPython -m PyInstaller --clean --noconfirm $SpecPath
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
& $BuildPython -m scripts.build_ifc_reader
if ($LASTEXITCODE -ne 0) { throw "App-local IFC reader build failed" }

$PackageRoot = Split-Path -Parent $ExePath
foreach ($notice in @("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md")) {
    Copy-Item -LiteralPath (Join-Path $RepoRoot $notice) -Destination (Join-Path $PackageRoot $notice) -Force
}
# Preserve the exact notices for the adapted Apache-2.0 OpenQTO kernel.
$OpenQtoNotices = Join-Path $PackageRoot "third_party\OpenQTO-0.0.1"
New-Item -ItemType Directory -Force -Path $OpenQtoNotices | Out-Null
foreach ($notice in @("OPENQTO_LICENSE.txt", "OPENQTO_NOTICE.txt")) {
    $source = Join-Path $RepoRoot "src\engine\quantity\$notice"
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing adapted OpenQTO notice: $notice" }
    Copy-Item -LiteralPath $source -Destination (Join-Path $OpenQtoNotices $notice) -Force
}
if (-not $env:SERAPEUM_IFC_SOURCE_PACKAGE) {
    $IfcNoticeDir = Join-Path $PackageRoot "third_party\IfcOpenShell-0.8.5"
    New-Item -ItemType Directory -Force -Path $IfcNoticeDir | Out-Null
    foreach ($notice in @("COPYING", "COPYING.LESSER")) {
        $source = Join-Path $RepoRoot "packaging\third_party\IfcOpenShell-0.8.5\$notice"
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            throw "Missing pinned upstream IfcOpenShell notice: $notice"
        }
        Copy-Item -LiteralPath $source -Destination (Join-Path $IfcNoticeDir $notice) -Force
    }
} else {
    $sourceReceipt = Join-Path $PackageRoot "third_party\IfcOpenShell-e1c61d7\source-built-ifc-receipt.json"
    if (-not (Test-Path -LiteralPath $sourceReceipt -PathType Leaf)) { throw "Missing qualified source-built reader receipt" }
}
$Marker = Join-Path $PackageRoot "_internal\serapeum_pdf_backend.txt"
Set-Content -LiteralPath $Marker -Encoding Ascii -Value $PdfBackend
if ($PdfBackend -eq "pymupdf") {
    $PdfNoticeDir = Join-Path $PackageRoot "third_party\PyMuPDF-2.3"
    New-Item -ItemType Directory -Force -Path $PdfNoticeDir | Out-Null
    Copy-Item -LiteralPath $PdfNotice -Destination (Join-Path $PdfNoticeDir "COPYING") -Force
}
# Freeze the trusted reader runtime file list before first launch. A worker
# never copies user-created state from the installed runtime.
& $BuildPython (Join-Path $RepoRoot "scripts\build_document_reader_runtime_manifest.py") $PackageRoot
if ($LASTEXITCODE -ne 0) { throw "Document reader runtime manifest generation failed." }
Write-Host "[SerapeumAI] Portable build complete."
Write-Host "[SerapeumAI] EXE: $ExePath"
Get-Item $ExePath | Select-Object FullName, Length, LastWriteTime
