# Hosted Windows setup transport test only: no Serapeum application or model.
param([Parameter(Mandatory=$true)][string]$Evidence)
$ErrorActionPreference='Stop'
$nsis='C:\Program Files (x86)\NSIS\makensis.exe'
if (!(Test-Path $nsis)) {
    choco install nsis --version 3.11 --yes --no-progress
    if ($LASTEXITCODE -ne 0) {throw 'NSIS test compiler unavailable'}
}
$projectRoot=Split-Path $PSScriptRoot -Parent
$root=Join-Path $env:RUNNER_TEMP "serapeum model's transport proof"
if (Test-Path -LiteralPath $root) {throw 'Expected fresh transport fixture'}
New-Item -ItemType Directory -Path $root | Out-Null
$tag='external-model-transport-test'
try {
    $bundle=New-Item -ItemType Directory -Path (Join-Path $root 'bundle')
    $app=New-Item -ItemType Directory -Path (Join-Path $root 'app')
    $ocr=New-Item -ItemType Directory -Path (Join-Path $root 'ocr')
    $runtime=New-Item -ItemType Directory -Path (Join-Path $root 'runtime')
    $dest=Join-Path $root 'installed sample'
    # Fixture contents, not an actual app executable.
    Set-Content -LiteralPath (Join-Path $app 'SerapeumAI.exe') -Value 'synthetic transport placeholder, never executed'
    Set-Content -LiteralPath (Join-Path $ocr 'language-sentinel.txt') -Value 'synthetic OCR'
    Set-Content -LiteralPath (Join-Path $runtime 'runtime-sentinel.txt') -Value 'synthetic runtime'
    $model=Join-Path $bundle 'fixture.gguf'
    # Exercise 64-bit file length and a copy above the NSIS embedded limit.
    $size=4GB+257
    $drive=[System.IO.DriveInfo]::new([System.IO.Path]::GetPathRoot($root))
    if ($drive.AvailableFreeSpace -lt 11GB) {throw 'Hosted large-file proof needs 11 GiB temporary space'}
    $stream=[IO.File]::Open($model,[IO.FileMode]::CreateNew)
    try {$stream.SetLength($size)} finally {$stream.Dispose()}
    $hash=(Get-FileHash -LiteralPath $model).Hash
    $setup=Join-Path $bundle 'setup-transport-fixture.exe'
    $nsi=Join-Path $projectRoot 'packaging/SerapeumAI_Offline_Setup.nsi'
    & $nsis "/DAPP_STAGE=$($app.FullName)" "/DOCR_STAGE=$($ocr.FullName)" "/DOUTPUT_EXE=$setup" "/DPACKAGE_TAG=$tag" "/DLOCAL_RUNTIME_STAGE=$($runtime.FullName)" "/DEXTERNAL_MODEL_NAME=fixture.gguf" "/DEXTERNAL_MODEL_SHA256=$hash" "/DEXTERNAL_MODEL_BYTES=$size" "/DEXTERNAL_MODEL_TEST_DIAGNOSTICS=1" $nsi
    if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $setup) -or (Get-Item $setup).Length -gt 5MB) {throw 'External-model setup fixture compile failed or contains data'}
    $held=Join-Path $root 'held.gguf'
    Move-Item -LiteralPath $model -Destination $held
    $missing=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    if ($missing.ExitCode -ne 4 -or (Test-Path -LiteralPath $dest)) {throw "Missing companion did not refuse before install: $($missing.ExitCode)"}
    Set-Content -LiteralPath $model -Value 'tampered'
    $bad=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    if ($bad.ExitCode -ne 4 -or (Test-Path -LiteralPath $dest)) {throw "Tampered companion did not refuse before install: $($bad.ExitCode)"}
    Remove-Item -LiteralPath $model
    Move-Item -LiteralPath $held -Destination $model
    # Prove a same-length companion must still fail the SHA-256 gate.
    $stream=[IO.File]::Open($model,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try {$stream.WriteByte(1)} finally {$stream.Dispose()}
    $sameSizeBad=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    if ($sameSizeBad.ExitCode -ne 4 -or (Test-Path -LiteralPath $dest)) {throw "Same-length changed companion did not refuse: $($sameSizeBad.ExitCode)"}
    $stream=[IO.File]::Open($model,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try {$stream.WriteByte(0)} finally {$stream.Dispose()}
    $good=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    $copied=Join-Path $dest 'managed_runtime/fixture.gguf'
    $diagnostic=Join-Path $bundle "transport-diagnostic.txt"
    if (Test-Path -LiteralPath $diagnostic) {Get-Content -LiteralPath $diagnostic; Copy-Item -LiteralPath $diagnostic -Destination ($Evidence+".diagnostic.txt")}
    if ($good.ExitCode -ne 0 -or (Get-Item -LiteralPath $copied).Length -ne $size -or (Get-FileHash -LiteralPath $copied).Hash -ne $hash -or (Get-FileHash -LiteralPath $model).Hash -ne $hash -or !(Test-Path -LiteralPath (Join-Path $dest 'managed-runtime.required'))) {
        throw "Large-file model transport failed: $($good.ExitCode)"
    }
    $occupied=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    if ($occupied.ExitCode -ne 3 -or (Get-FileHash -LiteralPath $copied).Hash -ne $hash) {throw 'Occupied target refusal failed'}
    [ordered]@{scope='Synthetic external-file setup transport only, not app/model installation'; bytes=$size; model_sha256=$hash; setup_bytes=(Get-Item $setup).Length; missing_refused=$true; tampered_refused=$true; same_length_tampered_refused=$true; large_copy_exact=$true; source_unchanged=$true; occupied_refused=$true; path_with_spaces_and_apostrophe=$true} | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 $Evidence
} finally {
    # Only this disposable test tree and its exact tag shortcuts.
    $desktop=Join-Path ([Environment]::GetFolderPath('Desktop')) "SerapeumAI-$tag.lnk"
    $menu=Join-Path ([Environment]::GetFolderPath('Programs')) "SerapeumAI/SerapeumAI-$tag.lnk"
    Remove-Item -LiteralPath $desktop,$menu -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}
