# Read-only preflight. No install, download, file write or model launch.
param([Parameter(Mandatory=$true)][string]$WorkParent,[string]$ModelPath="")
$ErrorActionPreference='Stop'
$tools=[ordered]@{}
foreach($name in @('git','py','pwsh','cmake','rustup','swig','nvidia-smi')){
    $cmd=Get-Command $name -ErrorAction SilentlyContinue
    $tools[$name]=[bool]$cmd
}
$tools['7zip']=Test-Path 'C:\Program Files\7-Zip\7z.exe'
$tools['nsis']=Test-Path 'C:\Program Files (x86)\NSIS\makensis.exe'
$vswhere='C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe'
$tools['vs2022_cxx']=$false
if(Test-Path $vswhere){
    $found=@(& $vswhere -version '[17.0,18.0)' -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
    $tools['vs2022_cxx']=($found.Count -gt 0)
}
$swigVersion=$null;$nsisVersion=$null
if($tools["swig"]){$swigVersion=(& swig -version | Out-String).Trim()}
if($tools["nsis"]){$nsisVersion=(& 'C:/Program Files (x86)/NSIS/makensis.exe' /VERSION | Out-String).Trim()}
$pythonVersion=$null
if($tools['py']){ $pythonVersion=(& py -3.12 -c "import platform;print(platform.python_version()+' '+platform.architecture()[0])" 2>$null | Out-String).Trim() }
$os=Get-CimInstance Win32_OperatingSystem
$memory=Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
$free=[math]::Round([double]$memory.AvailableBytes/1GB,2)
$driveRoot=[System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($WorkParent))
$drive=[System.IO.DriveInfo]::new($driveRoot)
$gpu=$null
if($tools['nvidia-smi']){ $gpu=(& nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader,nounits 2>$null | Out-String).Trim() }
$model=[ordered]@{supplied=$false;exact=$false;bytes=$null}
if($ModelPath -and (Test-Path -LiteralPath $ModelPath -PathType Leaf)){
    $item=Get-Item -LiteralPath $ModelPath
    $model.supplied=$true;$model.bytes=$item.Length
    $model.exact=($item.Name -ceq 'Qwen3.5-9B-Q4_K_M.gguf' -and (Get-FileHash -LiteralPath $ModelPath -Algorithm SHA256).Hash.ToLowerInvariant() -eq 'cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13')
}
[ordered]@{
    scope='Read-only prerequisite check; no build, model launch, or installed acceptance'
    windows=$os.Caption
    architecture=$os.OSArchitecture
    python=$pythonVersion
    tools=$tools
    swig_version=$swigVersion
    nsis_version=$nsisVersion
    available_ram_gib=$free
    cpu_only_model_startup_floor_gib=11
    live_model_memory_eligible=($free -ge 11)
    nvidia_status_mib=$gpu
    gpu_path_qualified=$false
    selected_model=$model
    free_workspace_gib=[math]::Round($drive.AvailableFreeSpace/1GB,2)
    planning_workspace_floor_gib=80
    workspace_capacity_eligible=($drive.AvailableFreeSpace -ge 80GB)
} | ConvertTo-Json -Depth 5
