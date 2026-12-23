"""Capability-free Windows execution of the app-owned standalone DWG reader.

Only a newly-created disposable input/work directory and read/execute copy
of the app-owned executable are accessible. No fallback to an unrestricted
process if any isolation step fails. Other reader types are not qualified
by this module.
"""
from pathlib import Path
import ctypes as C
from ctypes import wintypes as W
import os
import shutil
import subprocess
import uuid
from src.infra.persistence.original_archive import sha256_file

SECURITY_CAPABILITIES_ATTRIBUTE=0x00020009
EXTENDED_STARTUPINFO_PRESENT=0x80000
CREATE_UNICODE_ENVIRONMENT=0x400
CREATE_NO_WINDOW=0x08000000
CREATE_SUSPENDED=0x4
WAIT_TIMEOUT=258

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

def run_dwg(helper, source, output, expected_helper_sha, timeout_seconds=120):
    if os.name != "nt":
        raise RuntimeError("Windows reader isolation requires Windows")
    import win32job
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
    name = "SerapeumDwg" + uuid.uuid4().hex
    sid = C.c_void_p()
    hr = userenv.CreateAppContainerProfile(name,name,"Disposable local DWG reader",None,0,C.byref(sid))
    if hr != 0:
        raise RuntimeError(f"CreateAppContainerProfile HRESULT {hr & 0xffffffff:#010x}")
    sid_text=W.LPWSTR()
    info=ProcessInfo()
    initialized=False
    job=None
    try:
        if not adv.ConvertSidToStringSidW(sid,C.byref(sid_text)):
            raise C.WinError(C.get_last_error())
        system=Path(os.environ["SystemRoot"])
        icacls=system/"System32"/"icacls.exe"
        def grant(path, rights):
            subprocess.run([str(icacls),str(path),"/grant",f"*{sid_text.value}:{rights}"],
                           check=True,capture_output=True,timeout=30,creationflags=CREATE_NO_WINDOW)
        grant(root,"(RX)")
        grant(runtime,"(OI)(CI)(RX)")
        grant(executable,"(RX)")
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
             "PATH":str(runtime)+os.pathsep+str(system/"System32"),
             "HOME":str(work),"USERPROFILE":str(work),"TEMP":str(work),"TMP":str(work),
             # The Windows API requires the actual profile store for creating
             # the lowbox; this does not grant access to the user profile.
             "LOCALAPPDATA":os.environ["LOCALAPPDATA"]}
        block=C.create_unicode_buffer("\0".join(f"{k}={v}" for k,v in sorted(env.items(),key=lambda x:x[0].casefold()))+"\0\0")
        argv=[str(executable),str(source),str(output)]
        cmd=C.create_unicode_buffer(subprocess.list2cmdline(argv))
        flags=EXTENDED_STARTUPINFO_PRESENT|CREATE_UNICODE_ENVIRONMENT|CREATE_NO_WINDOW|CREATE_SUSPENDED
        if not kernel.CreateProcessW(str(executable),cmd,None,None,False,flags,C.cast(block,C.c_void_p),
                                     str(work),C.byref(si),C.byref(info)):
            raise C.WinError(C.get_last_error())
        token=W.HANDLE()
        if not adv.OpenProcessToken(info.hProcess,8,C.byref(token)):
            raise C.WinError(C.get_last_error())
        try:
            flag=W.DWORD()
            length=W.DWORD()
            if not adv.GetTokenInformation(token,29,C.byref(flag),C.sizeof(flag),C.byref(length)) or not flag.value:
                raise RuntimeError("DWG helper lacks required AppContainer token")
        finally:
            kernel.CloseHandle(token)
        job=win32job.CreateJobObject(None,"")
        limits=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"]=(
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY|
            win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS)
        limits["BasicLimitInformation"]["ActiveProcessLimit"]=1
        limits["ProcessMemoryLimit"]=512*1024*1024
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
        if sid_text:
            kernel.LocalFree(C.cast(sid_text,C.c_void_p))
        if sid:
            adv.FreeSid(sid)
        hr=userenv.DeleteAppContainerProfile(name)
        if hr!=0:
            raise RuntimeError(f"DeleteAppContainerProfile HRESULT {hr & 0xffffffff:#010x}")
