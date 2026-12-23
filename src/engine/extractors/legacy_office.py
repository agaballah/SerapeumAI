"""Optional offline conversion of binary Office files, never a verified source.

Run a bounded headless LibreOffice conversion in an isolated temporary user
profile. Retain both original and converted bytes. Never execute or expose
recalculated values as authoritative evidence.
"""
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager


LEGACY_FORMATS={".doc":("odt","writer8"),".xls":("xlsx","Calc MS Excel 2007 XML"),
                ".ppt":("pptx","Impress MS PowerPoint 2007 XML")}


def executable():
    for name in ("soffice.com","soffice","libreoffice"):
        found=shutil.which(name)
        if found:
            return found
    for base in (os.environ.get("ProgramFiles"),os.environ.get("ProgramFiles(x86)")):
        if base:
            path=Path(base)/"LibreOffice"/"program"/"soffice.com"
            if path.is_file():
                return str(path)
    return None


@contextmanager
def convert(path, target, filter_name):
    exe=executable()
    if not exe:
        raise RuntimeError("Local LibreOffice not installed; binary Office conversion unavailable")
    path=Path(path).resolve()
    with TemporaryDirectory(prefix="serapeum-lo-") as temp:
        tmp=Path(temp)
        profile=tmp/"profile"
        user=profile/"user"
        user.mkdir(parents=True)
        # Very high macro security; no trusted locations in isolated profile.
        (user/"registrymodifications.xcu").write_text(
            '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
            '</oor:items>',encoding="utf-8")
        out=tmp/"out"
        out.mkdir()
        cmd=[exe,f"-env:UserInstallation={profile.as_uri()}","--headless","--nologo","--nodefault","--norestore",
             "--convert-to",target+":"+filter_name,"--outdir",str(out),str(path)]
        proc=subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,timeout=90,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        output=out/(path.stem+"."+target)
        if proc.returncode or not output.is_file() or not output.stat().st_size:
            raise RuntimeError("Local Office conversion failed; original preserved")
        version=subprocess.run([exe,"--version"],capture_output=True,timeout=10,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).stdout.decode(errors="replace").strip()
        yield output,version
