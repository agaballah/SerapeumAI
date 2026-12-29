"""Owner-only final build adapter for the existing gated Windows recipe.

No CI upload, no external delivery. Requires a dedicated clean commit checkout,
a disposable exact Python venv, an authorized workspace and explicit execute flag.
This adapter has not been executed on Windows until the actual final build gate.
"""
from __future__ import annotations
import argparse,hashlib,json,os,re,shutil,subprocess,sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
WORKFLOW=ROOT/".github/workflows/distribution-installed-candidate.yml"
STEPS=(
"Download and verify immutable source archives",
"Compile pinned dependency sources",
"Configure and build all IFC schemas from source",
"Compare source-built raw reader with incumbent and independent schema oracles",
"Bind qualified IFC package and complete source index",
"Build and inspect the PDFium-only Windows application",
"Bind candidate OCR files to exact upstream setup and recorded test inventory",
"Stage exact app-owned selected Vulkan-capable runtime and model",
"Stage, install and verify the exact candidate notices",
"Verify installed source-built IFC package raw parity",
)
SELECTED_MODEL="Qwen3.5-9B-Q4_K_M.gguf"
SELECTED_SHA="cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13"
ENV_KEYS={"IFC_BUILD_ROOT","IFC_SRC","BOOST_SRC","EIGEN_SRC","ZSTD_SRC","MVD_SRC","SIMPLE_SPF_SRC","IFC_PREFIX_PATH","BOOST_ROOT","IFC_CANDIDATE","SERAPEUM_IFC_SOURCE_PACKAGE","SERAPEUM_IFC_SOURCE_PARITY","SERAPEUM_IFC_SOURCE_NATIVE_INVENTORY","SERAPEUM_IFC_SOURCE_INPUTS","SERAPEUM_IFC_SOURCE_NOTICES"}

def load_steps(path=WORKFLOW):
    import yaml
    definition=yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["distribution"]
    selected=[s for s in definition["steps"] if s.get("name") in STEPS]
    if tuple(s["name"] for s in selected)!=STEPS or not all(s.get("shell")=="pwsh" and isinstance(s.get("run"),str) and "${{" not in s["run"] for s in selected):
        raise ValueError("Existing final distribution recipe differs; review adapter before one build")
    return definition["env"],selected

def digest(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()

def execute(work,commit,workflow_sha,model):
    if os.name!="nt" or sys.version_info[:3]!=(3,12,10) or sys.prefix==sys.base_prefix:
        raise RuntimeError("Exact Windows Python 3.12.10 disposable virtual environment required")
    if git("rev-parse","HEAD")!=commit or git("status","--porcelain"):
        raise RuntimeError("Use a dedicated clean checkout at the authorized exact commit")
    if digest(WORKFLOW)!=workflow_sha:raise RuntimeError("Final distribution recipe SHA differs")
    if work.exists() or work.is_relative_to(ROOT) or ROOT.is_relative_to(work):
        raise RuntimeError("Choose a new private work directory separate from the disposable checkout")
    for name in ("build","dist","evidence","detached","staging-runtime","pdfium-candidate.zip","pdfium-wheel"):
        if (ROOT/name).exists():raise RuntimeError("Disposable checkout already contains build outputs")
    if ROOT.drive.casefold()!=work.drive.casefold() or shutil.disk_usage(work.parent).free<80*1024**3:raise RuntimeError("Use the same authorized drive for checkout and private workspace with 80 GiB conservative floor")
    for exe in ("pwsh","python","cmake","rustup","swig","git"):
        if not shutil.which(exe):raise RuntimeError("Required existing build tool absent: "+exe)
    for exe in (Path(r"C:\Program Files\7-Zip\7z.exe"),Path(r"C:\Program Files (x86)\NSIS\makensis.exe")):
        if not exe.is_file():raise RuntimeError("Required existing build tool absent: "+str(exe))
    if "SWIG Version 4.3.1" not in subprocess.check_output(["swig","-version"],text=True):raise RuntimeError("Exact SWIG 4.3.1 required")
    nsis=Path("C:/Program Files (x86)/NSIS/makensis.exe")
    if subprocess.check_output([str(nsis),"/VERSION"],text=True).strip().lstrip("v")!="3.11":raise RuntimeError("Exact NSIS 3.11 required")
    vswhere=Path("C:/Program Files (x86)/Microsoft Visual Studio/Installer/vswhere.exe")
    if not vswhere.is_file() or not subprocess.check_output([str(vswhere),"-version","[17.0,18.0)","-products","*","-requires","Microsoft.VisualStudio.Component.VC.Tools.x86.x64","-property","installationPath"],text=True).strip():raise RuntimeError("Visual Studio 2022 x64 C++ toolchain required")
    # Require existing tools; do not let hosted choco fallback install software
    # into the user's computer. Every pip build command uses the disposable venv.
    env,steps=load_steps()
    if env.get("DISTRIBUTION_INPUT_LOCK")!="true" or env.get("COMBINED_MANAGED")!="true" or env.get("SERAPEUM_EXPECT_MANAGED_MODEL")!=SELECTED_MODEL:raise RuntimeError("Wrong final build profile")
    work.mkdir();runtime=work/"temporary";runtime.mkdir();logs=work/"logs";logs.mkdir()
    if model is not None:
        if model.name!=SELECTED_MODEL or digest(model)!=SELECTED_SHA:raise RuntimeError("Existing selected model differs")
        shutil.copyfile(model,runtime/SELECTED_MODEL)
    env={**os.environ,**env,"GITHUB_SHA":commit,"RUNNER_TEMP":str(runtime),"GITHUB_ENV":str(work/"step.env"),
         "SERAPEUM_BUILD_PYTHON":sys.executable,"VIRTUAL_ENV":sys.prefix,
         "PATH":str(Path(sys.executable).parent)+os.pathsep+os.environ["PATH"],
         "RUSTUP_HOME":str(work/"rustup"),"CARGO_HOME":str(work/"cargo")}
    # Existing scripts treat "py -3.12" as the hosted runner interpreter.
    # This private function forwards to the exact isolated interpreter instead.
    prefix=r"""
$ErrorActionPreference='Stop'
function py {
    $forward=@($args)
    if ($forward.Count -gt 0 -and $forward[0] -eq '-3.12') { $forward=@($forward | Select-Object -Skip 1) }
    & $env:SERAPEUM_BUILD_PYTHON @forward
    $global:LASTEXITCODE=$LASTEXITCODE
}
"""
    for i,step in enumerate(steps):
        ep=work/"step.env";ep.write_text("",encoding="utf-8")
        script=work/f"step-{i:02d}.ps1";script.write_text(prefix+"\n"+step["run"],encoding="utf-8")
        with (logs/f"step-{i:02d}.log").open("wb") as out:
            cc=subprocess.run(["pwsh","-NoLogo","-NoProfile","-NonInteractive","-File",str(script)],cwd=ROOT,env={**env,**step.get("env",{})},stdout=out,stderr=subprocess.STDOUT)
        if cc.returncode:raise RuntimeError(f"Existing final recipe step failed: {step['name']}; stop without building again")
        # Exact preset environment receipt, never execute arbitrary shell text.
        for line in ep.read_text(encoding="utf-8-sig").splitlines():
            name,sep,value=line.partition("=")
            if not sep or name not in ENV_KEYS or not value:raise RuntimeError("Unexpected gated workflow environment receipt")
            env[name]=value
    # Only an authorized private local kit, no public Actions artifact.
    private=work/"owner-candidate-not-released";private.mkdir()
    inputs={
        "SerapeumAI-Offline-Owner-Candidate.exe":runtime/"serapeum-ocr-notices-hosted-only.exe",
        SELECTED_MODEL:runtime/SELECTED_MODEL,
        "application-corresponding-sources.zip":runtime/"internal-candidate-sources.zip",
        "dwg-corresponding-sources.zip":runtime/"native-delivery-sources/dwg-corresponding-sources.zip",
        "rvt-mpp-corresponding-sources.zip":runtime/"native-delivery-sources/rvt-mpp-corresponding-sources.zip",
    }
    if digest(inputs[SELECTED_MODEL])!=SELECTED_SHA:raise RuntimeError("Selected model changed before private delivery")
    rows={}
    for name,src in inputs.items():
        dest=private/name;shutil.move(str(src),dest);rows[name]={"bytes":dest.stat().st_size,"sha256":digest(dest)}
    for n in ("combined-managed-payload.json","staged-native-reader-payload.json","installed-native-reader-payload.json","native-dwg-receipt.json","native-rvt-mpp-receipt.json","final-candidate-source-receipt.json"):
        src=ROOT/"evidence"/n;dest=private/n;shutil.copyfile(src,dest);rows[n]={"bytes":dest.stat().st_size,"sha256":digest(dest)}
    for n in ("CLEAN_MACHINE_README.md","INSTALL.md","THIRD_PARTY_NOTICES.md"):
        dest=private/n;shutil.copyfile(ROOT/n,dest);rows[n]={"bytes":dest.stat().st_size,"sha256":digest(dest)}
    (private/"CANDIDATE-MANIFEST.json").write_text(json.dumps({"scope":"OWNER ONLY NOT RELEASED; installed parity on builder is not clean offline/user acceptance","source_commit":commit,"workflow_sha256":workflow_sha,"files":rows},indent=2)+"\n")
    print("Private candidate assembled; clean offline Windows and real engineer acceptance remain pending.")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--work",type=Path,required=True);p.add_argument("--expected-commit",required=True)
    p.add_argument("--workflow-sha256",required=True);p.add_argument("--selected-model",type=Path)
    p.add_argument("--confirm-private-build",action="store_true")
    a=p.parse_args()
    if not a.confirm_private_build:p.error("No build authorized without --confirm-private-build")
    execute(a.work.resolve(),a.expected_commit,a.workflow_sha256,a.selected_model)
