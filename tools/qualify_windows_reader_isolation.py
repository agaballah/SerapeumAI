"""Source-only Windows AppContainer qualification; no installed app or user ACLs.

A disposable Python runtime, allowed input/output and unrelated sentinel are
created in an isolated test directory; a capability-free AppContainer is
created only on a Windows CI runner and removed on completion. This proves or
rejects feasibility before changing real engineering readers. No network call
beyond a local test listener, no real project data, no public release.
"""
from pathlib import Path
import ctypes as C
from ctypes import wintypes as W
import argparse,hashlib,json,os,shutil,socket,subprocess,sys,tempfile,uuid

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

PROBE=r'''import ctypes, json, pathlib, socket, sys
from ctypes import wintypes as w
allowed, output, private, port = sys.argv[1:]
assert pathlib.Path(allowed).read_text() == "allowed disposable input"
advapi=ctypes.WinDLL("advapi32",use_last_error=True)
kernel=ctypes.WinDLL("kernel32",use_last_error=True)
kernel.GetCurrentProcess.restype=w.HANDLE
advapi.OpenProcessToken.argtypes=[w.HANDLE,w.DWORD,ctypes.POINTER(w.HANDLE)]
advapi.GetTokenInformation.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD)]
tok=w.HANDLE(); flag=w.DWORD(); length=w.DWORD()
assert advapi.OpenProcessToken(kernel.GetCurrentProcess(),8,ctypes.byref(tok))
try:
    assert advapi.GetTokenInformation(tok,29,ctypes.byref(flag),ctypes.sizeof(flag),ctypes.byref(length))
finally: kernel.CloseHandle(tok)
result={"is_appcontainer":bool(flag.value),"allowed_input":True}
try:
    pathlib.Path(private).read_bytes()
    result["private_read_denied"]=False
except (PermissionError,OSError): result["private_read_denied"]=True
try:
    pathlib.Path(private).write_text("should not be written")
    result["private_write_denied"]=False
except (PermissionError,OSError): result["private_write_denied"]=True
try:
    with socket.create_connection(("127.0.0.1",int(port)),timeout=2):pass
    result["loopback_denied"]=False
except OSError: result["loopback_denied"]=True
pathlib.Path(output).write_text(json.dumps(result))
'''

def probe(dwg_helper=None,dwg_corpus=None):
    if os.name!='nt':raise RuntimeError('Windows AppContainer qualification requires Windows')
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
    name='SerapeumProbe'+uuid.uuid4().hex
    sid=C.c_void_p(); hr=userenv.CreateAppContainerProfile(name,name,'Disposable local reader security qualification',None,0,C.byref(sid))
    if hr!=0: raise RuntimeError(f'CreateAppContainerProfile HRESULT {hr & 0xffffffff:#010x}')
    sid_text=W.LPWSTR(); info=ProcessInfo(); initialized=False; job=None; scratch=None
    try:
        if not adv.ConvertSidToStringSidW(sid,C.byref(sid_text)): raise C.WinError(C.get_last_error())
        sid_string=sid_text.value
        scratch=tempfile.TemporaryDirectory(prefix='serapeum-appcontainer-probe-')
        with socket.socket() as listener:
            root=Path(scratch.name); runtime=root/'runtime'; work=root/'allowed'; private=root/'private'; runtime.mkdir();work.mkdir();private.mkdir()
            # Copy only Python's executable, runtime DLLs and stdlib; no credentials, site-packages, or user files.
            prefix=Path(sys.base_prefix)
            for f in prefix.glob('*.dll'):shutil.copy2(f,runtime/f.name)
            shutil.copy2(prefix/'python.exe',runtime/'python.exe')
            shutil.copytree(prefix/'DLLs',runtime/'DLLs',ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(prefix/'Lib',runtime/'Lib',ignore=shutil.ignore_patterns('site-packages','__pycache__','test','idlelib','tkinter'))
            script=work/'probe.py';script.write_text(PROBE,encoding='utf-8');source=work/'source.txt';source.write_text('allowed disposable input');output=work/'output.json'
            sentinel=private/'sentinel.txt';sentinel.write_text('unrelated private sentinel')
            listener.bind(('127.0.0.1',0));listener.listen(1);port=listener.getsockname()[1]
            system=Path(os.environ['SystemRoot']);icacls=system/'System32'/'icacls.exe'
            def grant(path,rights):
                subprocess.run([str(icacls),str(path),'/grant',f'*{sid_string}:{rights}'],check=True,capture_output=True,timeout=30)
            # These ACLs affect only the isolated test tree.
            grant(root,'(RX)');grant(runtime,'(OI)(CI)(RX)');grant(work,'(OI)(CI)(M)')
            subprocess.run([str(icacls),str(work),'/setintegritylevel','(OI)(CI)L'],check=True,capture_output=True,timeout=30)
            caps=SecurityCapabilities(sid,None,0,0)
            count=C.c_size_t()
            kernel.InitializeProcThreadAttributeList(None,1,0,C.byref(count))
            if not count.value: raise C.WinError(C.get_last_error())
            attributes=C.create_string_buffer(count.value)
            if not kernel.InitializeProcThreadAttributeList(C.cast(attributes,C.c_void_p),1,0,C.byref(count)):raise C.WinError(C.get_last_error())
            initialized=True
            if not kernel.UpdateProcThreadAttribute(C.cast(attributes,C.c_void_p),0,SECURITY_CAPABILITIES_ATTRIBUTE,C.byref(caps),C.sizeof(caps),None,None):raise C.WinError(C.get_last_error())
            si=StartupInfoEx();si.StartupInfo.cb=C.sizeof(si);si.lpAttributeList=C.cast(attributes,C.c_void_p)
            exe=runtime/'python.exe';argv=[str(exe),'-I',str(script),str(source),str(output),str(sentinel),str(port)]
            env={'SystemRoot':str(system),'WINDIR':str(system),'PATH':str(runtime)+os.pathsep+str(system/'System32'),'HOME':str(work),'USERPROFILE':str(work),'TEMP':str(work),'TMP':str(work),
                 # Windows lowbox creation needs the real profile-store root
                 # to locate its own AppContainer package. This grants no ACL
                 # to unrelated profile data; the capability-free token and
                 # sentinel tests remain unchanged.
                 'LOCALAPPDATA':os.environ['LOCALAPPDATA']}
            block=C.create_unicode_buffer('\0'.join(f'{k}={v}' for k,v in sorted(env.items(),key=lambda x:x[0].casefold()))+'\0\0')
            flags=EXTENDED_STARTUPINFO_PRESENT|CREATE_UNICODE_ENVIRONMENT|CREATE_NO_WINDOW|CREATE_SUSPENDED
            def launch(executable,arguments):
                nonlocal info,job
                info=ProcessInfo()
                cmd=C.create_unicode_buffer(subprocess.list2cmdline(arguments))
                if not kernel.CreateProcessW(str(executable),cmd,None,None,False,flags,C.cast(block,C.c_void_p),str(work),C.byref(si),C.byref(info)):raise C.WinError(C.get_last_error())
                job=win32job.CreateJobObject(None,'')
                try:
                    limits=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
                    limits['BasicLimitInformation']['LimitFlags']=win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
                    limits['ProcessMemoryLimit']=512*1024*1024
                    win32job.SetInformationJobObject(job,win32job.JobObjectExtendedLimitInformation,limits)
                    win32job.AssignProcessToJobObject(job,info.hProcess)
                    if kernel.ResumeThread(info.hThread)==0xffffffff:raise C.WinError(C.get_last_error())
                    wait=kernel.WaitForSingleObject(info.hProcess,30000)
                    if wait==WAIT_TIMEOUT:raise RuntimeError('AppContainer child timed out')
                    if wait!=0:raise C.WinError(C.get_last_error())
                    code=W.DWORD()
                    if not kernel.GetExitCodeProcess(info.hProcess,C.byref(code)):raise C.WinError(C.get_last_error())
                    return code.value
                finally:
                    if info.hProcess:
                        if kernel.WaitForSingleObject(info.hProcess,0)==WAIT_TIMEOUT:kernel.TerminateProcess(info.hProcess,1)
                        kernel.WaitForSingleObject(info.hProcess,5000);kernel.CloseHandle(info.hProcess)
                    if info.hThread:kernel.CloseHandle(info.hThread)
                    info=ProcessInfo()
                    if job is not None:job.Close();job=None
            code=launch(exe,argv)
            if code or not output.is_file():raise RuntimeError(f'AppContainer probe child failed: exit {code:#010x}')
            result=json.loads(output.read_text());result['sentinel_unchanged']=sentinel.read_text()=='unrelated private sentinel'
            print(json.dumps(result,sort_keys=True),flush=True)
            assert result=={'is_appcontainer':True,'allowed_input':True,'private_read_denied':True,'private_write_denied':True,'loopback_denied':True,'sentinel_unchanged':True},result
            if dwg_helper is not None:
                import ezdxf
                sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"/"reader_qualification"))
                from probe import CAD_HASHES,dxf_fingerprint,digest
                local_helper=runtime/'serapeum-dwg-probe.exe'
                shutil.copy2(dwg_helper,local_helper)
                helper_sha=digest(dwg_helper)
                assert digest(local_helper)==helper_sha
                # The new helper is read/execute only from the container.
                grant(local_helper,'(RX)')
                for stem in ('sample-bracket','sample-floorplan'):
                    original=Path(dwg_corpus)/(stem+'.dwg');reference=Path(dwg_corpus)/(stem+'.dxf')
                    assert digest(original)==CAD_HASHES[original.name] and digest(reference)==CAD_HASHES[reference.name]
                    local=work/(stem+'.dwg');derived=work/(stem+'-derived.dxf')
                    shutil.copy2(original,local)
                    code=launch(local_helper,[str(local_helper),str(local),str(derived)])
                    assert code==0 and derived.is_file() and derived.stat().st_size<=64*1024*1024,(stem,code)
                    assert digest(local)==digest(original)==CAD_HASHES[original.name]
                    expected=dxf_fingerprint(ezdxf.readfile(reference));observed=dxf_fingerprint(ezdxf.readfile(derived))
                    assert observed==expected,(stem,observed,expected)
                    assert sentinel.read_text()=='unrelated private sentinel'
                    print(json.dumps({'APP_CONTAINER_DWG_PASS':stem,'native_sha256':digest(original),'derived_sha256':digest(derived),
                          'helper_sha256':helper_sha,'entity_count':sum(observed[0].values()),'geometry_count':sum(observed[1].values()),
                          'review_only':True},sort_keys=True),flush=True)

    finally:
        if info.hProcess:
            if kernel.WaitForSingleObject(info.hProcess,0)==WAIT_TIMEOUT:kernel.TerminateProcess(info.hProcess,1)
            kernel.WaitForSingleObject(info.hProcess,5000);kernel.CloseHandle(info.hProcess)
        if info.hThread:kernel.CloseHandle(info.hThread)
        if job is not None:job.Close()
        if initialized:kernel.DeleteProcThreadAttributeList(C.cast(attributes,C.c_void_p))
        if sid_text:kernel.LocalFree(C.cast(sid_text,C.c_void_p))
        if sid:adv.FreeSid(sid)
        hr=userenv.DeleteAppContainerProfile(name)
        if scratch is not None:scratch.cleanup()
        if hr!=0:raise RuntimeError(f'DeleteAppContainerProfile HRESULT {hr & 0xffffffff:#010x}')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--dwg-helper',type=Path);p.add_argument('--dwg-corpus',type=Path);a=p.parse_args()
    if bool(a.dwg_helper)!=bool(a.dwg_corpus):p.error('Both DWG arguments are required')
    probe(a.dwg_helper,a.dwg_corpus)
