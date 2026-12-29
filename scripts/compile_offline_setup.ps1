# Shared exact compiler invocation for an early synthetic compile probe and
# the actual owner-only installer. No app/model execution or installation.
param(
    [Parameter(Mandatory=$true)][string]$Compiler,
    [Parameter(Mandatory=$true)][string]$AppStage,
    [Parameter(Mandatory=$true)][string]$OcrStage,
    [Parameter(Mandatory=$true)][string]$OutputExe,
    [Parameter(Mandatory=$true)][string]$PackageTag,
    [string]$RuntimeStage,
    [string]$ExternalModelName,
    [string]$ExternalModelSha256,
    [long]$ExternalModelBytes=0,
    [Parameter(Mandatory=$true)][string]$Evidence
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
foreach ($p in @($AppStage,$OcrStage)) { if (!(Test-Path -LiteralPath $p -PathType Container)) { throw 'Missing exact input stage' } }
if (!(Test-Path -LiteralPath $Compiler -PathType Leaf) -or (Test-Path -LiteralPath $OutputExe) -or (Test-Path -LiteralPath $Evidence)) { throw 'Missing compiler or existing output/receipt' }
if ($PackageTag -notmatch '^[A-Za-z0-9-]+$') { throw 'Invalid package tag' }
$nsi=Join-Path (Split-Path $PSScriptRoot -Parent) 'packaging/SerapeumAI_Offline_Setup.nsi'
if ($ExternalModelName) {
    if ($ExternalModelName -notmatch '^[A-Za-z0-9._-]+\.gguf$' -or $ExternalModelSha256 -notmatch '^[a-fA-F0-9]{64}$' -or $ExternalModelBytes -le 0 -or !(Test-Path -LiteralPath $RuntimeStage -PathType Container)) { throw 'Invalid exact external model compiler arguments' }
    # Exactly the individually quoted invocation already proven by EV208.
    # Do not combine + and comma operators in a splatted argument array.
    $lines=& $Compiler "/DAPP_STAGE=$AppStage" "/DOCR_STAGE=$OcrStage" "/DOUTPUT_EXE=$OutputExe" "/DPACKAGE_TAG=$PackageTag" "/DLOCAL_RUNTIME_STAGE=$RuntimeStage" "/DEXTERNAL_MODEL_NAME=$ExternalModelName" "/DEXTERNAL_MODEL_SHA256=$ExternalModelSha256" "/DEXTERNAL_MODEL_BYTES=$ExternalModelBytes" $nsi 2>&1
    $expected=[ordered]@{APP_STAGE=$AppStage;OCR_STAGE=$OcrStage;OUTPUT_EXE=$OutputExe;PACKAGE_TAG=$PackageTag;LOCAL_RUNTIME_STAGE=$RuntimeStage;EXTERNAL_MODEL_NAME=$ExternalModelName;EXTERNAL_MODEL_SHA256=$ExternalModelSha256;EXTERNAL_MODEL_BYTES=[string]$ExternalModelBytes}
} elseif ($RuntimeStage) {
    if ($ExternalModelSha256 -or $ExternalModelBytes -ne 0 -or !(Test-Path -LiteralPath $RuntimeStage -PathType Container)) { throw 'Invalid local runtime compiler arguments' }
    $lines=& $Compiler "/DAPP_STAGE=$AppStage" "/DOCR_STAGE=$OcrStage" "/DOUTPUT_EXE=$OutputExe" "/DPACKAGE_TAG=$PackageTag" "/DLOCAL_RUNTIME_STAGE=$RuntimeStage" $nsi 2>&1
    $expected=[ordered]@{APP_STAGE=$AppStage;OCR_STAGE=$OcrStage;OUTPUT_EXE=$OutputExe;PACKAGE_TAG=$PackageTag;LOCAL_RUNTIME_STAGE=$RuntimeStage}
} else {
    if ($ExternalModelSha256 -or $ExternalModelBytes -ne 0) { throw 'External model requires runtime and name' }
    $lines=& $Compiler "/DAPP_STAGE=$AppStage" "/DOCR_STAGE=$OcrStage" "/DOUTPUT_EXE=$OutputExe" "/DPACKAGE_TAG=$PackageTag" $nsi 2>&1
    $expected=[ordered]@{APP_STAGE=$AppStage;OCR_STAGE=$OcrStage;OUTPUT_EXE=$OutputExe;PACKAGE_TAG=$PackageTag}
}
$compilerExit=$LASTEXITCODE
$actual=@($lines | ForEach-Object { [string]$_ } | Where-Object { $_.StartsWith('Command line defined: "') })
$lines | ForEach-Object { Write-Host $_ }
$want=@($expected.GetEnumerator() | ForEach-Object { 'Command line defined: "'+$_.Key+'='+$_.Value+'"' })
$verified=($actual.Count -eq $want.Count) -and (@($want | Where-Object { $actual -cnotcontains $_ }).Count -eq 0)
$success=$compilerExit -eq 0 -and $verified -and (Test-Path -LiteralPath $OutputExe -PathType Leaf)
$status=if ($success) {'PASS'} else {'HOLD'}
[ordered]@{status=$status;compiler_exit=$compilerExit;expected_define_count=$want.Count;observed_define_count=$actual.Count;exact_individual_defines=$verified;expected=$want;actual=$actual;source_sha256=(Get-FileHash -LiteralPath $nsi).Hash.ToLowerInvariant();script_sha256=(Get-FileHash -LiteralPath $PSCommandPath).Hash.ToLowerInvariant();output_bytes=$(if (Test-Path -LiteralPath $OutputExe -PathType Leaf) {(Get-Item -LiteralPath $OutputExe).Length} else {0});scope='Actual NSIS native compiler argument and compile proof, not installed acceptance'} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $Evidence -Encoding utf8
if (!$success) { throw 'Offline setup compiler/individual define validation failed; inspect exact receipt' }
