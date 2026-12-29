# Cheap private hosted Windows probe. Uses production NSIS source and exact
# compiler invocation, but tiny synthetic files only. Never launches a model
# or application and never touches a real project or workstation.
param(
    [Parameter(Mandatory=$true)][string]$Compiler,
    [Parameter(Mandatory=$true)][string]$SelectedModelName,
    [Parameter(Mandatory=$true)][string]$SelectedModelSha256,
    [Parameter(Mandatory=$true)][long]$SelectedModelBytes,
    [Parameter(Mandatory=$true)][string]$EvidenceDirectory
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$compile=Join-Path $PSScriptRoot 'compile_offline_setup.ps1'
$root=Join-Path $env:RUNNER_TEMP "serapeum installer syntax's proof"
$tag='offline-setup-preflight'
if (Test-Path -LiteralPath $root) {throw 'Expected fresh synthetic preflight root'}
New-Item -ItemType Directory -Path $root | Out-Null
try {
    $bundle=(New-Item -ItemType Directory -Path (Join-Path $root 'bundle')).FullName
    $app=(New-Item -ItemType Directory -Path (Join-Path $root 'app')).FullName
    $ocr=(New-Item -ItemType Directory -Path (Join-Path $root 'ocr')).FullName
    $runtime=(New-Item -ItemType Directory -Path (Join-Path $root 'runtime')).FullName
    Set-Content -LiteralPath (Join-Path $app 'SerapeumAI.exe') -Value 'synthetic app data, never execute'
    Set-Content -LiteralPath (Join-Path $ocr 'sentinel.txt') -Value 'synthetic OCR data'
    Set-Content -LiteralPath (Join-Path $runtime 'sentinel.txt') -Value 'synthetic runtime data'
    # Exact real model name, SHA and 64-bit byte-count are compiled as
    # independent defines. No actual model file is needed or executed.
    $syntax=Join-Path $bundle 'selected-defines-compile-only.exe'
    & $compile -Compiler $Compiler -AppStage $app -OcrStage $ocr -OutputExe $syntax -PackageTag $tag -RuntimeStage $runtime -ExternalModelName $SelectedModelName -ExternalModelSha256 $SelectedModelSha256 -ExternalModelBytes $SelectedModelBytes -Evidence (Join-Path $EvidenceDirectory 'nsis-selected-defines-probe.json')
    if ((Get-Item -LiteralPath $syntax).Length -gt 5MB) {throw 'Synthetic compile probe exceeded budget'}
    # Separate tiny model-like data fixture for actual installer/refusal and
    # uninstall control. It is NEVER loaded or passed to an inference engine.
    $tiny=Join-Path $bundle 'fixture.gguf'
    [IO.File]::WriteAllBytes($tiny,[byte[]](1,2,3,4,5,6,7,8))
    $hash=(Get-FileHash -LiteralPath $tiny).Hash.ToLowerInvariant()
    $size=(Get-Item -LiteralPath $tiny).Length
    $setup=Join-Path $bundle 'tiny-transport-fixture.exe'
    & $compile -Compiler $Compiler -AppStage $app -OcrStage $ocr -OutputExe $setup -PackageTag $tag -RuntimeStage $runtime -ExternalModelName 'fixture.gguf' -ExternalModelSha256 $hash -ExternalModelBytes $size -Evidence (Join-Path $EvidenceDirectory 'nsis-tiny-transport-compile.json')
    if ((Get-Item -LiteralPath $setup).Length -gt 5MB) {throw 'Tiny transport probe exceeded budget'}
    $dest=Join-Path $root 'installed sample'
    $held=Join-Path $root 'held.gguf'
    Move-Item -LiteralPath $tiny -Destination $held
    $missing=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    if ($missing.ExitCode -ne 4 -or (Test-Path -LiteralPath $dest)) {throw 'Missing tiny fixture did not refuse before installation'}
    [IO.File]::WriteAllBytes($tiny,[byte[]](9,2,3,4,5,6,7,8))
    $bad=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    if ($bad.ExitCode -ne 4 -or (Test-Path -LiteralPath $dest)) {throw 'Same-length changed tiny fixture did not refuse before installation'}
    Remove-Item -LiteralPath $tiny
    Move-Item -LiteralPath $held -Destination $tiny
    $good=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    $copied=Join-Path $dest 'managed_runtime/fixture.gguf'
    if ($good.ExitCode -ne 0 -or (Get-Item -LiteralPath $copied).Length -ne $size -or (Get-FileHash -LiteralPath $copied).Hash -ne $hash -or (Get-FileHash -LiteralPath $tiny).Hash -ne $hash -or !(Test-Path -LiteralPath (Join-Path $dest 'managed-runtime.required'))) {throw 'Tiny synthetic transport failed'}
    $occupied=Start-Process -FilePath $setup -ArgumentList "/S /D=$dest" -Wait -PassThru
    if ($occupied.ExitCode -ne 3 -or (Get-FileHash -LiteralPath $copied).Hash -ne $hash) {throw 'Occupied synthetic target did not refuse'}
    # Same exact scoped uninstall invocation as the real run, with harmless
    # synthetic markers. Never run the dummy SerapeumAI.exe.
    $state=(New-Item -ItemType Directory -Path (Join-Path $dest '.serapeum')).FullName
    $sentinel=Join-Path $state 'state-sentinel.txt'
    Set-Content -LiteralPath $sentinel -Value 'synthetic local state must survive'
    $stateHash=(Get-FileHash -LiteralPath $sentinel).Hash
    $original=Join-Path $root 'project-original.txt'
    Set-Content -LiteralPath $original -Value 'synthetic external original must survive'
    $originalHash=(Get-FileHash -LiteralPath $original).Hash
    $uninstaller=Join-Path $dest 'Uninstall-SerapeumAI.exe'
    $removed=Start-Process -FilePath $uninstaller -ArgumentList "/S _?=$dest" -Wait -PassThru
    if ($removed.ExitCode -ne 0 -or (Test-Path -LiteralPath (Join-Path $dest 'SerapeumAI.exe')) -or (Get-FileHash -LiteralPath $sentinel).Hash -ne $stateHash -or (Get-FileHash -LiteralPath $original).Hash -ne $originalHash) {throw 'Synthetic scoped uninstall failed'}
    [ordered]@{status='PASS';scope='Tiny synthetic setup transport and uninstall only; selected model defines compiled separately; no real app/model execution';selected_model_defines_exact=$true;tiny_model_bytes=$size;missing_refused=$true;same_length_tampered_refused=$true;exact_copy=$true;source_unchanged=$true;occupied_refused=$true;scoped_uninstall=$true;project_and_state_unchanged=$true;path_with_spaces_and_apostrophe=$true} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $EvidenceDirectory 'nsis-tiny-transport-proof.json') -Encoding utf8
} finally {
    $desktop=Join-Path ([Environment]::GetFolderPath('Desktop')) "SerapeumAI-$tag.lnk"
    $menu=Join-Path ([Environment]::GetFolderPath('Programs')) "SerapeumAI/SerapeumAI-$tag.lnk"
    Remove-Item -LiteralPath $desktop,$menu -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}
