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
