"""Disposable worker scratch scope; no AppContainer ACL or profile relaxation."""
import os
import tempfile
from pathlib import Path
import pytest
from src.workers.document_reader_worker import _worker_temp_scope, _inherited_worker_mkdtemp, require_plain_directory


def test_worker_scratch_overrides_cached_and_hostile_temp(tmp_path,monkeypatch):
    work=tmp_path/"work";work.mkdir()
    outside=tmp_path/"profile-temp";outside.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(tempfile,"tempdir",str(outside))
    monkeypatch.setenv("TEMP",str(outside));monkeypatch.setenv("TMP",str(outside));monkeypatch.delenv("TMPDIR",raising=False)
    old_mkdtemp=tempfile.mkdtemp
    with _worker_temp_scope(work) as scratch:
        assert (tempfile.mkdtemp is old_mkdtemp)==(os.name!="nt")
        assert scratch==work/"scratch"
        assert tempfile.gettempdir()==str(scratch)
        assert all(os.environ[k]==str(scratch) for k in ("TEMP","TMP","TMPDIR"))
        for prefix in ("serapeum-ocr-langs-","serapeum-ocr-text-","serapeum-ocr-","serapeum-outline-ocr-"):
            with tempfile.TemporaryDirectory(prefix=prefix) as folder:
                assert Path(folder).parent==scratch
                (Path(folder)/"canary").write_bytes(b"worker scratch")
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            assert Path(f.name).parent==scratch
    assert tempfile.mkdtemp is old_mkdtemp
    assert tempfile.tempdir==str(outside) and os.environ["TEMP"]==os.environ["TMP"]==str(outside) and "TMPDIR" not in os.environ
    assert not list(outside.iterdir())


@pytest.mark.parametrize("kind",["file","directory","link"])
def test_worker_scratch_refuses_existing_path(tmp_path,monkeypatch,kind):
    work=tmp_path/"work";work.mkdir()
    monkeypatch.chdir(work)
    target=work/"scratch"
    outside=tmp_path/"outside";outside.mkdir()
    if kind=="file":target.write_bytes(b"preserve")
    elif kind=="directory":target.mkdir()
    else:
        try:target.symlink_to(outside,target_is_directory=True)
        except OSError:pytest.skip("Symlink unavailable")
    previous=tempfile.tempdir
    with pytest.raises(FileExistsError):
        with _worker_temp_scope(work):raise AssertionError("invalid scratch used")
    assert tempfile.tempdir==previous and not list(outside.iterdir())


def test_worker_scratch_rejects_wrong_work_directory(tmp_path,monkeypatch):
    work=tmp_path/"work";work.mkdir()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError,match="exact disposable"):
        with _worker_temp_scope(work):raise AssertionError("wrong work accepted")
    assert not (work/"scratch").exists()


def test_worker_scratch_refuses_replacement_before_receipt(tmp_path,monkeypatch):
    work=tmp_path/"work";work.mkdir()
    monkeypatch.chdir(work)
    previous=tempfile.tempdir
    with pytest.raises(ValueError,match="scratch identity changed"):
        with _worker_temp_scope(work) as scratch:
            scratch.rename(work/"old-scratch")
            scratch.mkdir()
    assert tempfile.tempdir==previous


def test_inherited_worker_mkdtemp_only_safe_private_children(tmp_path,monkeypatch):
    work=tmp_path/"work";work.mkdir()
    scratch=work/"scratch";scratch.mkdir()
    nested=scratch/"nested";nested.mkdir()
    identity=require_plain_directory(scratch)
    real_mkdir=os.mkdir
    modes=[]
    def capture(path,mode=0o777,*,dir_fd=None):
        modes.append(mode)
        if dir_fd is None:return real_mkdir(path,mode)
        return real_mkdir(path,mode,dir_fd=dir_fd)
    monkeypatch.setattr(os,"mkdir",capture)
    one=Path(_inherited_worker_mkdtemp(scratch,identity,prefix="ocr-"))
    two=Path(_inherited_worker_mkdtemp(scratch,identity,suffix=".tmp",dir=nested))
    assert one.parent==scratch and two.parent==nested and one!=two
    assert modes==[0o777,0o777] # no explicit protected Windows 0700 DACL
    for kw in ({"dir":work},{"dir":scratch/".."},{"prefix":"../escape"},{"suffix":":stream"},{"suffix":"."}):
        with pytest.raises(ValueError):_inherited_worker_mkdtemp(scratch,identity,**kw)
    assert modes==[0o777,0o777]


def test_inherited_worker_mkdtemp_refuses_linked_parent(tmp_path):
    scratch=tmp_path/"scratch";scratch.mkdir()
    elsewhere=tmp_path/"outside";elsewhere.mkdir()
    alias=scratch/"alias"
    try:alias.symlink_to(elsewhere,target_is_directory=True)
    except OSError:pytest.skip("Symlink unavailable")
    with pytest.raises(ValueError,match="linked or replaced"):_inherited_worker_mkdtemp(scratch,require_plain_directory(scratch),dir=alias)
    assert not list(elsewhere.iterdir())


def test_inherited_worker_mkdtemp_refuses_replaced_scratch(tmp_path):
    scratch=tmp_path/"scratch";scratch.mkdir()
    old=require_plain_directory(scratch)
    scratch.rename(tmp_path/"retired")
    scratch.mkdir()
    with pytest.raises(ValueError,match="scratch identity changed"):_inherited_worker_mkdtemp(scratch,old)
    assert not list(scratch.iterdir())


def test_worker_scope_restores_temp_factory_on_error(tmp_path,monkeypatch):
    work=tmp_path/"work";work.mkdir()
    monkeypatch.chdir(work)
    old_factory=tempfile.mkdtemp
    old_dir=tempfile.tempdir
    with pytest.raises(RuntimeError,match="intentional"):
        with _worker_temp_scope(work):
            raise RuntimeError("intentional")
    assert tempfile.mkdtemp is old_factory and tempfile.tempdir==old_dir


def _denied_windows_normalized_path(winerror=5):
    exc=PermissionError(13,"synthetic Windows normalized path denial")
    exc.winerror=winerror
    return exc


def test_confined_windows_normalized_path_denial_requires_exact_identity(tmp_path,monkeypatch):
    from src.workers.document_reader_worker import _verified_private_temp_path
    scratch=tmp_path/"scratch";scratch.mkdir()
    child=scratch/"nested";child.mkdir()
    identity=require_plain_directory(scratch);expected=(identity,require_plain_directory(child))
    resolve=Path.resolve
    def denied(path,strict=False):
        if path==child and strict:raise _denied_windows_normalized_path()
        return resolve(path,strict=strict)
    monkeypatch.setattr(Path,"resolve",denied)
    with pytest.raises(PermissionError):
        _verified_private_temp_path(scratch,identity,child)
    assert _verified_private_temp_path(scratch,identity,child,windows_access_denied=True)==expected


def test_confined_windows_normalized_path_other_denial_refused(tmp_path,monkeypatch):
    from src.workers.document_reader_worker import _verified_private_temp_path
    scratch=tmp_path/"scratch";scratch.mkdir();child=scratch/"nested";child.mkdir()
    monkeypatch.setattr(Path,"resolve",lambda path,strict=False: (_ for _ in ()).throw(_denied_windows_normalized_path(32)))
    with pytest.raises(PermissionError):
        _verified_private_temp_path(scratch,require_plain_directory(scratch),child,windows_access_denied=True)


def test_confined_windows_denial_missing_identity_refused(tmp_path,monkeypatch):
    from src.workers import document_reader_worker as worker
    scratch=tmp_path/"scratch";scratch.mkdir();child=scratch/"nested";child.mkdir()
    real=worker.require_plain_directory;identity=real(scratch)
    def unavailable(path):
        return (identity[0],0) if path==child else real(path)
    monkeypatch.setattr(worker,"require_plain_directory",unavailable)
    monkeypatch.setattr(Path,"resolve",lambda path,strict=False: (_ for _ in ()).throw(_denied_windows_normalized_path()))
    with pytest.raises(ValueError,match="identity unavailable"):
        worker._verified_private_temp_path(scratch,identity,child,windows_access_denied=True)


def test_confined_windows_denial_canonical_mismatch_refused(tmp_path,monkeypatch):
    from src.workers.document_reader_worker import _verified_private_temp_path
    scratch=tmp_path/"scratch";scratch.mkdir();child=scratch/"nested";child.mkdir()
    outside=tmp_path/"outside";outside.mkdir();(outside/"canary").write_bytes(b"preserve")
    def mismatch(path,strict=False):
        if strict:raise _denied_windows_normalized_path()
        return outside
    monkeypatch.setattr(Path,"resolve",mismatch)
    with pytest.raises(ValueError,match="Linked or replaced"):
        _verified_private_temp_path(scratch,require_plain_directory(scratch),child,windows_access_denied=True)
    assert (outside/"canary").read_bytes()==b"preserve"


def test_confined_windows_denial_replaced_component_refused(tmp_path,monkeypatch):
    from src.workers.document_reader_worker import _verified_private_temp_path
    scratch=tmp_path/"scratch";scratch.mkdir();inner=scratch/"nested";inner.mkdir();child=inner/"child";child.mkdir()
    def replacement(path,strict=False):
        if strict:raise _denied_windows_normalized_path()
        inner.rename(scratch/"retired");inner.mkdir();child.mkdir()
        return path
    monkeypatch.setattr(Path,"resolve",replacement)
    with pytest.raises(ValueError,match="Linked or replaced"):
        _verified_private_temp_path(scratch,require_plain_directory(scratch),child,windows_access_denied=True)


def test_confined_windows_denial_reparse_directory_refused(tmp_path,monkeypatch):
    from src.workers.document_reader_worker import _verified_private_temp_path
    scratch=tmp_path/"scratch";scratch.mkdir();outside=tmp_path/"outside";outside.mkdir();(outside/"canary").write_bytes(b"preserve")
    alias=scratch/"linked"
    try:alias.symlink_to(outside,target_is_directory=True)
    except OSError:pytest.skip("Symlink unavailable")
    def unexpected_resolve(path,strict=False):
        raise AssertionError("linked directory must not reach resolution")
    monkeypatch.setattr(Path,"resolve",unexpected_resolve)
    with pytest.raises(ValueError,match="linked or replaced"):
        _verified_private_temp_path(scratch,require_plain_directory(scratch),alias,windows_access_denied=True)
    assert (outside/"canary").read_bytes()==b"preserve"


def test_confined_windows_denial_actual_temp_cleanup(tmp_path,monkeypatch):
    from src.workers import document_reader_worker as worker
    scratch=tmp_path/"scratch";scratch.mkdir();identity=worker.require_plain_directory(scratch)
    outside=tmp_path/"outside";outside.mkdir();sentinel=outside/"sentinel";sentinel.write_bytes(b"preserve")
    resolve=Path.resolve;verify=worker._verified_private_temp_path
    def denied(path,strict=False):
        if strict and path.is_relative_to(scratch):raise _denied_windows_normalized_path()
        return resolve(path,strict=strict)
    def forced(scratch,identity,path,*,windows_access_denied=False):
        return verify(scratch,identity,path,windows_access_denied=True)
    monkeypatch.setattr(Path,"resolve",denied)
    monkeypatch.setattr(worker,"_verified_private_temp_path",forced)
    monkeypatch.setattr(tempfile,"mkdtemp",lambda suffix=None,prefix=None,dir=None: worker._inherited_worker_mkdtemp(scratch,identity,suffix,prefix,dir))
    for prefix in ("serapeum-ocr-langs-","serapeum-ocr-"):
        with tempfile.TemporaryDirectory(prefix=prefix) as name:
            child=Path(name);assert child.parent==scratch
            for folder in ("appdata","localappdata"):(child/folder).mkdir()
            (child/"input.png").write_bytes(b"synthetic")
            (child/"result.txt").write_bytes(b"synthetic")
        assert not list(scratch.iterdir())
    assert sentinel.read_bytes()==b"preserve"


@pytest.mark.parametrize("text",[False,True])
def test_ocr_child_receives_empty_pipe_not_denied_null_device(tmp_path,monkeypatch,text):
    import subprocess
    import sys
    from src.engine.extractors import local_ocr
    # Real harmless subprocess: simulate the AppContainer's denied NUL
    # device without patching CreateProcess, pipes or communication.
    def denied_null(*args,**kwargs):
        raise PermissionError(13,"NUL denied","nul")
    monkeypatch.setattr(subprocess.Popen,"_get_devnull",denied_null)
    monkeypatch.setattr(local_ocr,"_ocr_runtime",lambda:(Path(sys.executable).resolve(),None))
    monkeypatch.setenv("OPENAI_API_KEY","synthetic-not-in-child")
    code=("import os,sys; assert 'OPENAI_API_KEY' not in os.environ; "
          "assert sys.stdin.buffer.read()==b''; print('EOF'); "
          "print('ERR',file=sys.stderr)")
    result=local_ocr._ocr_run(["-c",code],tmp_path,timeout=10,text=text)
    assert result.returncode==0
    assert result.stdout.strip()==("EOF" if text else b"EOF")
    assert result.stderr.strip()==("ERR" if text else b"ERR")


@pytest.mark.parametrize("text",[False,True])
def test_ocr_child_stdio_uses_only_explicit_pipes_and_minimal_environment(tmp_path,monkeypatch,text):
    import subprocess
    from src.engine.extractors import local_ocr
    from types import SimpleNamespace
    helper=tmp_path/"tesseract.exe";helper.touch()
    languages=tmp_path/"tessdata";languages.mkdir()
    monkeypatch.setattr(local_ocr,"_ocr_runtime",lambda:(helper,languages))
    monkeypatch.setenv("HTTPS_PROXY","synthetic-not-in-child")
    invoked=[]
    def run(args,**options):
        invoked.append(args)
        assert args==[str(helper),"--list-langs"]
        assert options["input"]==("" if text else b"") and "stdin" not in options
        assert options["capture_output"] is True and "stdout" not in options and "stderr" not in options
        assert options["close_fds"] is True and options["shell"] is False
        assert options["timeout"]==10 and options["check"] is False
        assert options["env"]["TESSDATA_PREFIX"]==str(languages)
        assert "HTTPS_PROXY" not in options["env"]
        return SimpleNamespace(returncode=0,stdout="eng\n" if text else b"eng\n")
    monkeypatch.setattr(subprocess,"run",run)
    assert local_ocr._ocr_run(["--list-langs"],tmp_path,timeout=10,check=False,text=text).returncode==0
    assert len(invoked)==1
