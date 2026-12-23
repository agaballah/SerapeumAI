"""Minimal environment for app-owned native document reader processes.

This reduces inherited credentials, runtime-option injection and user/plugin
search paths. It is not an OS filesystem, process or network sandbox. The
caller must still verify the helper path, disposable input and output bounds.
"""
import os
from pathlib import Path


def reader_environment(executable, workspace):
    home=Path(workspace).resolve()
    helper=Path(executable).resolve()
    env={"HOME":str(home),"TEMP":str(home),"TMP":str(home),"TMPDIR":str(home)}
    if os.name=="nt":
        # Windows needs SystemRoot for subprocess startup. Do not inherit
        # search paths, JAVA_TOOL_OPTIONS, PYTHONPATH, proxies or credentials.
        system=Path(os.environ.get("SystemRoot",r"C:\Windows"))
        env.update({"SystemRoot":str(system),"WINDIR":str(system),
                    "PATH":os.pathsep.join((str(helper.parent),str(system/"System32"),str(system))),
                    "USERPROFILE":str(home),"APPDATA":str(home/"appdata"),
                    "LOCALAPPDATA":str(home/"localappdata")})
        (home/"appdata").mkdir(exist_ok=True)
        (home/"localappdata").mkdir(exist_ok=True)
    else:
        env.update({"PATH":os.pathsep.join((str(helper.parent),"/usr/bin","/bin")),"LANG":"C.UTF-8","LC_ALL":"C.UTF-8"})
    return env
