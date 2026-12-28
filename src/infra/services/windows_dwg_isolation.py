"""Capability-free Windows execution of app-owned external engineering readers.

Each file uses a disposable low-integrity work directory and read/execute
runtime copied only from the existing app-owned helper. No reuse of another
project's writable workspace, no unrestricted fallback, no installed ACL edit.
"""
from pathlib import Path
import ctypes as C
from ctypes import wintypes as W
import os
import shutil
import subprocess
import sys
import threading
import uuid
from src.infra.persistence.original_archive import sha256_file

SECURITY_CAPABILITIES_ATTRIBUTE=0x00020009
EXTENDED_STARTUPINFO_PRESENT=0x80000
CREATE_UNICODE_ENVIRONMENT=0x400
CREATE_NO_WINDOW=0x08000000
CREATE_SUSPENDED=0x4
WAIT_TIMEOUT=258
_DLL_LAUNCH_LOCK=threading.Lock()

class SecurityCapabilities(C.Structure):
    _fields_=[('AppContainerSid',C.c_void_p),('Capabilities',C.c_void_p),('CapabilityCount',W.DWORD),('Reserved',W.DWORD)]
class StartupInfo(C.Structure):
    _fields_=[('cb',W.DWORD),('lpReserved',W.LPWSTR),('lpDesktop',W.LPWSTR),('lpTitle',W.LPWSTR),
              ('dwX',W.DWORD),('dwY',W.DWORD),('dwXSize',W.DWORD),('dwYSize',W.DWORD),
              ('dwXCountChars',W.DWORD),('dwYCountChars',W.DWORD),('dwFillAttribute',W.DWORD),
              ('dwFlags',W.DWORD),('wShowWindow',W.WORD),('cbReserved2',W.WORD),
              ('lpReserved2',C.c_void_p),('hStdInput',W.HANDLE),('hStdOutput',W.HANDLE),('hStdError',W.HANDLE)]
class StartupInfoEx(C.Structure):
    _fields_=[('StartupInfo',StartupInfo),('lpAttributeList',C.c_void_p)]
class ProcessInfo(C.Structure):
    _fields_=[('hProcess',W.HANDLE),('hThread',W.HANDLE),('dwProcessId',W.DWORD),('dwThreadId',W.DWORD)]

def run_dwg(helper, source, output, expected_helper_sha, timeout_seconds=120, *, raw=None):
    if os.name != "nt":
        raise RuntimeError("Windows reader isolation requires Windows")
    helper, source, output = map(Path, (helper, source, output))
    work = source.parent.resolve()
    root = work.parent
    if work.name != "work" or not root.name.startswith("native-read-") or output.parent.resolve() != work:
        raise ValueError("DWG isolation requires the disposable reader workspace")
    if source.is_symlink() or not source.is_file() or output.exists():
        raise ValueError("Invalid disposable DWG input/output")
    runtime = root / "runtime"
    runtime.mkdir()
    executable = runtime / "serapeum-dwg-probe.exe"
    shutil.copyfile(helper, executable)
    if sha256_file(executable) != expected_helper_sha:
        raise RuntimeError("Native reader executable changed during staging")
    args=[str(source),str(output)]
    if raw is not None:
        raw=Path(raw)
        if raw.parent.resolve()!=work or raw.suffix.lower()!=".json" or raw.exists():raise ValueError("Invalid disposable DWG native packet output")
        args.append(str(raw))
    _launch(root,work,runtime,executable,args,timeout_seconds,512)


def _safe_runtime_copy(original, runtime):
    """Stage only regular local files; refuse reparse points/links and excess."""
    original=Path(original).resolve()
    if runtime.exists() or not original.is_dir():
        raise ValueError("Reader runtime staging unavailable")
    runtime.mkdir()
    count=total=0
    for parent,dirs,files in os.walk(original,followlinks=False):
        parent=Path(parent)
        target=runtime/parent.relative_to(original)
        for name in dirs+files:
            item=parent/name
            info=item.lstat()
            if item.is_symlink() or getattr(info,"st_file_attributes",0)&0x400:
                raise ValueError("Reader runtime contains a reparse point")
        for name in dirs:
            (target/name).mkdir()
        for name in files:
            item=parent/name
            if not item.is_file():
                raise ValueError("Nonregular file in reader runtime")
            count+=1
            total+=item.stat().st_size
            if count>20000 or total>512*1024*1024:
                raise ValueError("Reader runtime exceeds disposable staging budget")
            shutil.copyfile(item,target/name)


def _validate_work(source,outputs,prefix):
    source=Path(source)
    work=source.parent.resolve()
    root=work.parent
    if work.name!="work" or not root.name.startswith(prefix) or not source.is_file() or source.is_symlink():
        raise ValueError("Reader requires a disposable input workspace")
    for output in outputs:
        output=Path(output)
        if output.parent.resolve()!=work or output.exists():
            raise ValueError("Reader output must be absent in disposable workspace")
    return root,work


def run_rvt(helper,source,output,raw,expected_helper_sha,timeout_seconds=120):
    helper=Path(helper).resolve()
    if helper.name!="serapeum-rvt-reader.exe" or helper.parent.name!="serapeum-rvt-reader":
        raise ValueError("Unexpected app-owned RVT runtime layout")
    root,work=_validate_work(source,[output,raw],"native-read-")
    runtime=root/"runtime"
    _safe_runtime_copy(helper.parent,runtime)
    exe=runtime/helper.name
    if sha256_file(exe)!=expected_helper_sha:
        raise RuntimeError("RVT reader executable changed during staging")
    _launch(root,work,runtime,exe,[str(source),str(output),str(raw)],timeout_seconds,1024)


def run_mpp(java,classes,lib,source,output,expected_helper_sha,timeout_seconds=120):
    java,classes,lib=map(lambda p:Path(p).resolve(),(java,classes,lib))
    original=java.parents[2]
    if java.relative_to(original).as_posix()!="runtime/bin/java.exe" or classes!=original/"classes" or lib!=original/"lib" or original.name!="mpp":
        raise ValueError("Unexpected app-owned MPP runtime layout")
    root,work=_validate_work(source,[output,work_cache(source)],"mpp-read-")
    runtime=root/"runtime"
    _safe_runtime_copy(original,runtime)
    exe=runtime/"runtime"/"bin"/"java.exe"
    if sha256_file(exe)!=expected_helper_sha:
        raise RuntimeError("MPP reader executable changed during staging")
    cp=os.pathsep.join((str(runtime/"classes"),str(runtime/"lib"/"*")))
    _launch(root,work,runtime,exe,["-Xmx512m","-Djava.io.tmpdir="+str(work),"-Duser.home="+str(work),
             "-cp",cp,"MppReader",str(source),str(output)],timeout_seconds,1024)


def run_ifc(python,runner,source,output,expected_helper_sha,timeout_seconds=120,*,rvt_material_limit=None):
    python,runner=Path(python).resolve(),Path(runner).resolve()
    original=python.parent
    if python.name!="python.exe" or original.name!="ifc" or runner!=original/"read_ifc.py":
        raise ValueError("Unexpected app-owned IFC runtime layout")
    root,work=_validate_work(source,[output],"ifc-read-")
    runtime=root/"runtime"
    _safe_runtime_copy(original,runtime)
    exe=runtime/"python.exe"
    if sha256_file(exe)!=expected_helper_sha or sha256_file(runtime/"read_ifc.py")!=sha256_file(runner):
        raise RuntimeError("IFC reader interpreter or entry point changed during staging")
    args=["-I",str(runtime/"read_ifc.py"),str(source),str(output)]
    if rvt_material_limit is not None:
        if type(rvt_material_limit) is not int or not 0<=rvt_material_limit<=50000:raise ValueError("Invalid material association limit")
        args.extend(("--rvt-materials",str(rvt_material_limit)))
    _launch(root,work,runtime,exe,args,timeout_seconds,1024)


def run_document(executable,internal,work,timeout_seconds=180,*,ocr=False):
    from src.infra.services.document_reader_runtime import staged_runtime
    work=Path(work).resolve();root=work.parent
    if work.name!="work" or not root.name.startswith("document-read-") or not (work/"request.json").is_file():
        raise ValueError("Document reader requires a disposable request workspace")
    if any((work/name).exists() for name in ("manifest.json","records.ndjson")):
        raise ValueError("Document reader output must be absent")
    shared,runtime,exe=staged_runtime(executable,internal,ocr=ocr) if ocr else staged_runtime(executable,internal)
    # Shared runtime cache holds only pristine manifest members. Each source
    # receives a disposable lowbox profile and private writable directory.
    _launch(root,work,runtime,exe,["--document-reader-worker",str(work)],timeout_seconds,2048,shared_runtime_root=shared,**({"active_process_limit":2} if ocr else {}))


def work_cache(source):
    return Path(source).parent/"schedule.cached.json"


def _launch(root,work,runtime,executable,arguments,timeout_seconds,memory_mib,*,shared_runtime_root=None,active_process_limit=1):
    if os.name!="nt":
        raise RuntimeError("Windows reader isolation requires Windows")
    import win32job
    kernel=C.WinDLL('kernel32',use_last_error=True); adv=C.WinDLL('advapi32',use_last_error=True); userenv=C.WinDLL('userenv',use_last_error=True)
    userenv.CreateAppContainerProfile.argtypes=[W.LPCWSTR,W.LPCWSTR,W.LPCWSTR,C.c_void_p,W.DWORD,C.POINTER(C.c_void_p)]
    userenv.CreateAppContainerProfile.restype=C.c_long
    userenv.DeleteAppContainerProfile.argtypes=[W.LPCWSTR];userenv.DeleteAppContainerProfile.restype=C.c_long
    adv.ConvertSidToStringSidW.argtypes=[C.c_void_p,C.POINTER(W.LPWSTR)];adv.ConvertSidToStringSidW.restype=W.BOOL
    adv.FreeSid.argtypes=[C.c_void_p];adv.FreeSid.restype=C.c_void_p
    kernel.LocalFree.argtypes=[C.c_void_p];kernel.LocalFree.restype=C.c_void_p
    kernel.InitializeProcThreadAttributeList.argtypes=[C.c_void_p,W.DWORD,W.DWORD,C.POINTER(C.c_size_t)];kernel.InitializeProcThreadAttributeList.restype=W.BOOL
    kernel.UpdateProcThreadAttribute.argtypes=[C.c_void_p,W.DWORD,C.c_size_t,C.c_void_p,C.c_size_t,C.c_void_p,C.c_void_p];kernel.UpdateProcThreadAttribute.restype=W.BOOL
    kernel.DeleteProcThreadAttributeList.argtypes=[C.c_void_p]
    kernel.CreateProcessW.argtypes=[W.LPCWSTR,W.LPWSTR,C.c_void_p,C.c_void_p,W.BOOL,W.DWORD,C.c_void_p,W.LPCWSTR,C.POINTER(StartupInfoEx),C.POINTER(ProcessInfo)];kernel.CreateProcessW.restype=W.BOOL
    kernel.ResumeThread.argtypes=[W.HANDLE];kernel.ResumeThread.restype=W.DWORD
    kernel.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD];kernel.WaitForSingleObject.restype=W.DWORD
    kernel.GetExitCodeProcess.argtypes=[W.HANDLE,C.POINTER(W.DWORD)];kernel.GetExitCodeProcess.restype=W.BOOL
    kernel.TerminateProcess.argtypes=[W.HANDLE,W.UINT];kernel.TerminateProcess.restype=W.BOOL
    kernel.CloseHandle.argtypes=[W.HANDLE];kernel.CloseHandle.restype=W.BOOL
    adv.OpenProcessToken.argtypes=[W.HANDLE,W.DWORD,C.POINTER(W.HANDLE)]
    adv.OpenProcessToken.restype=W.BOOL
    adv.GetTokenInformation.argtypes=[W.HANDLE,C.c_int,C.c_void_p,W.DWORD,C.POINTER(W.DWORD)]
    adv.GetTokenInformation.restype=W.BOOL
    name = "SerapeumReader" + uuid.uuid4().hex
    sid = C.c_void_p()
    hr = userenv.CreateAppContainerProfile(name,name,"Disposable local engineering reader",None,0,C.byref(sid))
    if hr != 0:
        raise RuntimeError(f"CreateAppContainerProfile HRESULT {hr & 0xffffffff:#010x}")
    sid_text=W.LPWSTR()
    info=ProcessInfo()
    initialized=False
    job=None
    shared_grants=[]
    try:
        if not adv.ConvertSidToStringSidW(sid,C.byref(sid_text)):
            raise C.WinError(C.get_last_error())
        system=Path(os.environ["SystemRoot"])
        icacls=system/"System32"/"icacls.exe"
        def grant(path, rights):
            subprocess.run([str(icacls),str(path),"/grant",f"*{sid_text.value}:{rights}"],
                           check=True,capture_output=True,timeout=30,creationflags=CREATE_NO_WINDOW)
        grant(root,"(RX)")
        if shared_runtime_root is not None:
            grant(shared_runtime_root,"(RX)");shared_grants.append(shared_runtime_root)
        grant(runtime,"(OI)(CI)(RX)")
        if shared_runtime_root is not None:shared_grants.append(runtime)
        grant(executable,"(RX)")
        if shared_runtime_root is not None:shared_grants.append(executable)
        grant(work,"(OI)(CI)(M)")
        subprocess.run([str(icacls),str(work),"/setintegritylevel","(OI)(CI)L"],
                       check=True,capture_output=True,timeout=30,creationflags=CREATE_NO_WINDOW)
        caps=SecurityCapabilities(sid,None,0,0)
        count=C.c_size_t()
        kernel.InitializeProcThreadAttributeList(None,1,0,C.byref(count))
        if not count.value:
            raise C.WinError(C.get_last_error())
        attributes=C.create_string_buffer(count.value)
        if not kernel.InitializeProcThreadAttributeList(C.cast(attributes,C.c_void_p),1,0,C.byref(count)):
            raise C.WinError(C.get_last_error())
        initialized=True
        if not kernel.UpdateProcThreadAttribute(C.cast(attributes,C.c_void_p),0,SECURITY_CAPABILITIES_ATTRIBUTE,
                                                C.byref(caps),C.sizeof(caps),None,None):
            raise C.WinError(C.get_last_error())
        si=StartupInfoEx()
        si.StartupInfo.cb=C.sizeof(si)
        si.lpAttributeList=C.cast(attributes,C.c_void_p)
        env={"SystemRoot":str(system),"WINDIR":str(system),
             "PATH":str(executable.parent)+os.pathsep+str(system/"System32"),
             "HOME":str(work),"USERPROFILE":str(work),"TEMP":str(work),"TMP":str(work),
             # The Windows API requires the actual profile store for creating
             # the lowbox; this does not grant access to the user profile.
             "LOCALAPPDATA":os.environ["LOCALAPPDATA"]}
        block=C.create_unicode_buffer("\0".join(f"{k}={v}" for k,v in sorted(env.items(),key=lambda x:x[0].casefold()))+"\0\0")
        argv=[str(executable),*arguments]
        cmd=C.create_unicode_buffer(subprocess.list2cmdline(argv))
        flags=EXTENDED_STARTUPINFO_PRESENT|CREATE_UNICODE_ENVIRONMENT|CREATE_NO_WINDOW|CREATE_SUSPENDED
        # PyInstaller sets a process-wide DLL directory. A child must not
        # inherit the frozen GUI's native libraries; restore it immediately.
        with _DLL_LAUNCH_LOCK:
            frozen=getattr(sys,"frozen",False)
            kernel.SetDllDirectoryW.argtypes=[W.LPCWSTR]
            kernel.SetDllDirectoryW.restype=W.BOOL
            if frozen and not kernel.SetDllDirectoryW(None):
                raise C.WinError(C.get_last_error())
            try:
                if not kernel.CreateProcessW(str(executable),cmd,None,None,False,flags,C.cast(block,C.c_void_p),
                                             str(work),C.byref(si),C.byref(info)):
                    raise C.WinError(C.get_last_error())
            finally:
                if frozen and getattr(sys,"_MEIPASS",None):
                    if not kernel.SetDllDirectoryW(sys._MEIPASS):
                        raise C.WinError(C.get_last_error())
        token=W.HANDLE()
        if not adv.OpenProcessToken(info.hProcess,8,C.byref(token)):
            raise C.WinError(C.get_last_error())
        try:
            flag=W.DWORD()
            length=W.DWORD()
            if not adv.GetTokenInformation(token,29,C.byref(flag),C.sizeof(flag),C.byref(length)) or not flag.value:
                raise RuntimeError("Reader helper lacks required AppContainer token")
        finally:
            kernel.CloseHandle(token)
        job=win32job.CreateJobObject(None,"")
        limits=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"]=(
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY|
            win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS|win32job.JOB_OBJECT_LIMIT_JOB_MEMORY)
        limits["BasicLimitInformation"]["ActiveProcessLimit"]=active_process_limit
        limits["ProcessMemoryLimit"]=memory_mib*1024*1024
        limits["JobMemoryLimit"]=memory_mib*1024*1024
        win32job.SetInformationJobObject(job,win32job.JobObjectExtendedLimitInformation,limits)
        win32job.AssignProcessToJobObject(job,info.hProcess)
        if kernel.ResumeThread(info.hThread)==0xffffffff:
            raise C.WinError(C.get_last_error())
        wait=kernel.WaitForSingleObject(info.hProcess,int(timeout_seconds*1000))
        if wait==WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired(argv,timeout_seconds)
        if wait!=0:
            raise C.WinError(C.get_last_error())
        code=W.DWORD()
        if not kernel.GetExitCodeProcess(info.hProcess,C.byref(code)):
            raise C.WinError(C.get_last_error())
        if code.value:
            raise subprocess.CalledProcessError(code.value,argv)
    finally:
        if info.hProcess:
            if kernel.WaitForSingleObject(info.hProcess,0)==WAIT_TIMEOUT:
                kernel.TerminateProcess(info.hProcess,1)
                kernel.WaitForSingleObject(info.hProcess,5000)
            kernel.CloseHandle(info.hProcess)
        if info.hThread:
            kernel.CloseHandle(info.hThread)
        if job is not None:
            job.Close()
        if initialized:
            kernel.DeleteProcThreadAttributeList(C.cast(attributes,C.c_void_p))
        cleanup_error=None
        if sid_text:
            # A new AppContainer SID is used per reader run. Remove the
            # grants from the shared *staged* runtime to avoid accumulating
            # persistent access or ACL entries. Never modify installed ACLs.
            for path in reversed(shared_grants):
                try:
                    subprocess.run([str(icacls),str(path),"/remove:g",f"*{sid_text.value}"],
                                   check=True,capture_output=True,timeout=30,creationflags=CREATE_NO_WINDOW)
                except Exception as exc:cleanup_error=exc
            kernel.LocalFree(C.cast(sid_text,C.c_void_p))
        if sid:
            adv.FreeSid(sid)
        hr=userenv.DeleteAppContainerProfile(name)
        if hr!=0:
            raise RuntimeError(f"DeleteAppContainerProfile HRESULT {hr & 0xffffffff:#010x}")
        if cleanup_error is not None:raise RuntimeError("Shared document reader runtime ACL cleanup failed") from cleanup_error
