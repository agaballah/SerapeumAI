"""Local, content-addressed preservation of exact ingested source bytes.

Originals live beside the project database. The registry stores only a
relative path so project folders can be moved together. Files are never
overwritten; an existing blob must match its digest.
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import os
import re
import shutil
import tempfile
from src.infra.persistence.windows_paths import io_path


def sha256_file(path):
    digest = hashlib.sha256()
    with open(io_path(path), "rb") as stream:
        while data := stream.read(1024 * 1024):
            digest.update(data)
    return digest.hexdigest()


def relative_path(digest):
    if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        raise ValueError("Invalid source SHA-256")
    return f"originals/sha256/{digest[:2]}/{digest}"


def resolve_archive(root, digest, stored_relative=None):
    rel = relative_path(digest)
    if stored_relative is not None and stored_relative.replace("\\", "/") != rel:
        raise ValueError("Archive path does not match source digest")
    base = Path(root).resolve()
    target = (base / rel).resolve()
    if not target.is_relative_to(base):
        raise ValueError("Archive path escapes the database root")
    return target


def fingerprint(stat):
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def capture_original(source, root, hash_file=sha256_file, expected_sha=None):
    """Capture a stable copy, verify its identity, and publish a unique blob."""
    source = Path(source)
    base = Path(root).resolve()
    staging = (base / "originals" / "sha256").resolve()
    if not staging.is_relative_to(base):
        raise ValueError("Archive staging escapes database root")
    if source.resolve().is_relative_to(staging):
        raise ValueError("Internal original archive is not an ingestion source")
    staging.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=staging, prefix=".capture-", delete=False) as out:
            temp = Path(out.name)
            with open(io_path(source), "rb") as inp:
                # On Windows path stat and handle fstat can disagree on
                # identity attributes, especially after a replacement. Compare
                # observations from the same open handle, not different APIs.
                before = os.fstat(inp.fileno())
                shutil.copyfileobj(inp, out, length=1024 * 1024)
                if fingerprint(os.fstat(inp.fileno())) != fingerprint(before):
                    raise RuntimeError("Source changed during capture")
            out.flush()
            os.fsync(out.fileno())
        if temp.stat().st_size != before.st_size:
            raise RuntimeError("Source changed during capture")
        digest = hash_file(str(temp))
        # Re-open the named path and check its actual bytes against the captured
        # copy. This detects replacement during capture even when Windows reports
        # different path/handle stat identities, or timestamps were restored.
        with open(io_path(source), "rb") as observed:
            verify_before = os.fstat(observed.fileno())
            verification = hashlib.sha256()
            while chunk := observed.read(1024 * 1024):
                verification.update(chunk)
            if (fingerprint(os.fstat(observed.fileno())) != fingerprint(verify_before)
                    or verification.hexdigest() != digest):
                raise RuntimeError("Source changed during capture")
        if verify_before.st_size != before.st_size:
            raise RuntimeError("Source changed during capture")
        if expected_sha is not None and digest != expected_sha:
            raise RuntimeError("Source bytes no longer match the registered version")
        target = resolve_archive(base, digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if sha256_file(target) != digest:
                raise RuntimeError("Existing original archive is corrupt")
        else:
            # Same-digest concurrent captures carry identical content. The
            # replacement is atomic and never publishes a partially copied file.
            os.replace(temp, target)
        if not target.is_file() or sha256_file(target) != digest:
            raise RuntimeError("Original archive verification failed")
        return digest, relative_path(digest), before.st_size, before.st_mtime
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@contextmanager
def extraction_copy(root, digest, stored_relative, original_filename):
    """Use a disposable copy with the original filename, never the live file."""
    archived = resolve_archive(root, digest, stored_relative)
    if not archived.is_file() or sha256_file(archived) != digest:
        raise RuntimeError("Original archive missing or failed SHA-256 verification")
    with tempfile.TemporaryDirectory(prefix=".extract-", dir=root) as tmp:
        dest = Path(tmp) / Path(original_filename).name
        shutil.copyfile(archived, dest)
        if sha256_file(dest) != digest:
            raise RuntimeError("Extraction copy failed SHA-256 verification")
        yield str(dest)
        if sha256_file(dest) != digest:
            raise RuntimeError("Extractor changed its input bytes")


def current_mounted_source_matches(db_root,source_path,digest):
    """The archived version stays inspectable, but must not represent a live
    mounted project after its original changed before the next intake scan.

    Non-mounted repository/reference stores have separate authority contracts.
    """
    root=Path(db_root).resolve()
    if root.name!=".serapeum":
        return True
    try:
        # Same authorized path/link boundary used by the intake service.
        from src.application.services.project_intake import authorized_source
        path=authorized_source(root.parent,source_path)
        before=os.stat(io_path(path))
        actual=sha256_file(path)
        after=os.stat(io_path(path))
        def identity(s):return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        return actual==digest and identity(before)==identity(after)
    except (OSError,ValueError,TypeError):
        return False
