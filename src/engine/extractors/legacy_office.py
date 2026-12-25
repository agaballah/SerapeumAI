"""Optional offline conversion of binary Office files, never a verified source.

Run a bounded headless LibreOffice conversion in an isolated temporary user
profile. Retain both original and converted bytes. Never execute or expose
recalculated values as authoritative evidence.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager


LEGACY_FORMATS={".doc":("odt","writer8"),".xls":("xlsx","Calc MS Excel 2007 XML"),
                ".ppt":("pptx","Impress MS PowerPoint 2007 XML")}


def _windows_executable():
    """Never pick a project/CWD/PATH-provided executable on Windows."""
    for base in (os.environ.get("ProgramFiles"),os.environ.get("ProgramFiles(x86)")):
        if not base or not Path(base).is_absolute():
            continue
        root=Path(base).resolve()
        path=root/"LibreOffice"/"program"/"soffice.com"
        if (path.is_file() and not path.is_symlink() and path.resolve()==path
                and not (getattr(path.lstat(),"st_file_attributes",0)&0x400)):
            return str(path)
    return None


def conversion_hold_reason():
    if getattr(sys,"frozen",False):
        return "Binary Office conversion held: no vetted AppContainer-compatible local LibreOffice runtime is packaged; original and native source evidence retained"
    return "Local LibreOffice not installed; binary Office conversion unavailable"


def executable():
    # A private profile does NOT constitute process isolation. Never launch
    # an external user-installed converter from the packaged application.
    if getattr(sys,"frozen",False):return None
    if os.name=="nt":
        return _windows_executable()
    for name in ("soffice","libreoffice"):
        found=shutil.which(name)
        if found:
            return str(Path(found).resolve())
    return None

@contextmanager
def convert(path, target, filter_name):
    if getattr(sys,"frozen",False):raise RuntimeError(conversion_hold_reason())
    exe=executable()
    if not exe:raise RuntimeError(conversion_hold_reason())
    path=Path(path).resolve()
    with TemporaryDirectory(prefix="serapeum-lo-") as temp:
        tmp=Path(temp)
        from src.infra.persistence.original_archive import sha256_file
        digest=sha256_file(path)
        private_input=tmp/"input";private_input.mkdir()
        disposable=private_input/path.name;shutil.copyfile(path,disposable)
        if sha256_file(disposable)!=digest:raise RuntimeError("Local converter input changed")
        profile=tmp/"profile"
        user=profile/"user"
        user.mkdir(parents=True)
        # Isolated profile: disable every macro language and block updates
        # from untrusted referers. Registry values follow LibreOffice's
        # Common.xcs, Writer.xcs and Calc.xcs (Writer Never=2, Calc Never=1).
        # This is a configuration guard, not an OS-level network sandbox.
        (user/"registrymodifications.xcu").write_text(
            '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
            '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>'
            '<prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>'
            '</oor:items>',encoding="utf-8")
        out=tmp/"out"
        out.mkdir()
        cmd=[exe,f"-env:UserInstallation={profile.as_uri()}","--headless","--nologo","--nodefault","--norestore",
             "--convert-to",target+":"+filter_name,"--outdir",str(out),str(disposable)]
        from src.infra.services.reader_process_environment import reader_environment
        env=reader_environment(exe,tmp)
        proc=subprocess.run(cmd,cwd=tmp,env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=90,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        output=out/(path.stem+"."+target)
        if (proc.returncode or sha256_file(disposable)!=digest or sha256_file(path)!=digest or not output.is_file() or output.is_symlink()
                or getattr(output.lstat(),"st_file_attributes",0)&0x400
                or not 0<output.stat().st_size<=256*1024*1024):
            raise RuntimeError("Local Office conversion failed; original preserved")
        version=subprocess.run([exe,"--version"],cwd=tmp,env=env,capture_output=True,timeout=10,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).stdout.decode(errors="replace").strip()
        yield output,version
        if sha256_file(disposable)!=digest or sha256_file(path)!=digest:raise RuntimeError("Local converter original changed")
