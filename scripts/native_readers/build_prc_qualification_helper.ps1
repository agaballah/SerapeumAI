# Internal qualification only: independent AGPL CLI, not application packaging.
param([Parameter(Mandatory=$true)][string]$Work,[Parameter(Mandatory=$true)][string]$Output)
$ErrorActionPreference='Stop'
if(Test-Path $Work){throw 'Use an empty isolated qualification directory'}
New-Item -ItemType Directory -Force $Work | Out-Null
$rev='b27448c402b8705c5ecc9bad550fd4cb635318c8'
$zrev='f9dd6009be3ed32415edf1e89d1bc38380ecb95d'
$zip=Join-Path $Work 'nano.tar.gz'
$z=Join-Path $Work 'zlib.tar.gz'
curl.exe -fLsS --max-time 90 "https://codeload.github.com/CascadiaVoxel/nanoPRC/tar.gz/$rev" -o $zip
if($LASTEXITCODE -ne 0 -or (Get-FileHash $zip).Hash -ne '21da01cf6c482f2557752599d8bdc78f2750e0e1077ac03b524296623da8cd3a'){throw 'PRC source hash mismatch'}
curl.exe -fLsS --max-time 90 "https://codeload.github.com/madler/zlib/tar.gz/$zrev" -o $z
if($LASTEXITCODE -ne 0 -or (Get-FileHash $z).Hash -ne 'e622c9f153848cdcaf3ffd8dae056a9ee4b42ae5ce4f0a86b52f08979c336f35'){throw 'zlib source hash mismatch'}
tar.exe -xzf $zip -C $Work
if($LASTEXITCODE -ne 0){throw 'PRC source archive extraction failed'}
$src=Join-Path $Work "nanoPRC-$rev"
$zlib=Join-Path $src 'thirdparty/zlib'
New-Item -ItemType Directory -Force $zlib | Out-Null
tar.exe -xzf $z --strip-components=1 -C $zlib
if($LASTEXITCODE -ne 0){throw 'zlib source archive extraction failed'}
@"
cmake_minimum_required(VERSION 3.16)
project(serapeum_prc_qualification LANGUAGES C CXX)
set(NANOPRC_BUILD_SDL OFF CACHE BOOL "" FORCE)
set(NANOPRC_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(NANOPRC_BUILD_TESTS OFF CACHE BOOL "" FORCE)
add_subdirectory(nanoPRC-$rev vendor)
add_subdirectory(nanoPRC-$rev/demos/json_export export)
"@ | Set-Content -Encoding utf8 (Join-Path $Work 'CMakeLists.txt')
$build=Join-Path $Work build
cmake -S $Work -B $build -A x64
if($LASTEXITCODE -ne 0){throw 'PRC qualification CMake configure failed'}
cmake --build $build --config Release --target nano_prc_json_export --parallel 2
if($LASTEXITCODE -ne 0){throw 'Independent CLI helper compilation failed'}
$exe=@(Get-ChildItem $build -Recurse -File -Filter nano_prc_json_export.exe)
$dll=@(Get-ChildItem $build -Recurse -File -Filter nano_prc.dll)
if($exe.Count -ne 1 -or $dll.Count -ne 1){throw 'Independent PRC helper files not uniquely identified'}
New-Item -ItemType Directory -Force $Output | Out-Null
Copy-Item -LiteralPath $exe[0].FullName,$dll[0].FullName -Destination $Output
# Work and exact upstream source/notice files are retained for review; never
# publish helper binaries or claim redistribution clearance from this test.
