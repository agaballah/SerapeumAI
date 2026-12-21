"""Stage pinned OCR notices for an isolated installer; never grants distribution approval."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tempfile
from urllib.parse import urlsplit

LIMIT = 128 * 1024 * 1024
HOSTS = {"repo.msys2.org", "mirror.msys2.org", "raw.githubusercontent.com"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def normalized(path):
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts or not p.parts or "\\" in path or ":" in path:
        raise ValueError(f"Unexpected notice path: {path}")
    return p


def checked(data, expected):
    if sha(data) != expected:
        raise ValueError(f"Expected SHA-256 {expected}; got {sha(data)}")
    return data


def download(url, digest):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS or parts.username is not None:
        raise ValueError(f"Unexpected source: {url}")
    with tempfile.TemporaryDirectory() as folder:
        dest = Path(folder) / "asset"
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
                        "--max-time", "60", "--max-filesize", str(LIMIT),
                        url, "-o", str(dest)], check=True)
        if dest.stat().st_size > LIMIT:
            raise ValueError("Input download too large")
        return checked(dest.read_bytes(), digest)


def archive(data):
    try:
        import zstandard
    except ImportError:
        data = subprocess.check_output(["zstd", "-dc"], input=data)
    else:
        with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data)) as r:
            data = r.read(512 * 1024 * 1024 + 1)
    if len(data) > 512 * 1024 * 1024:
        raise ValueError("Unpacked archive exceeds size bound")
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:")


def member(tar, path, max_bytes=LIMIT):
    name = normalized(path).as_posix()
    info = tar.getmember(name)
    if not info.isfile() or info.size > max_bytes:
        raise ValueError(f"Invalid archive member: {path}")
    with tar.extractfile(info) as f:
        return f.read()


def stage(inventory, out):
    if out.exists():
        raise ValueError("Notice destination must be new")
    out.mkdir(parents=True)
    todo = []
    for p in inventory["packages"] + inventory.get("static_notice_packages", []):
        if p["notices"]:
            todo.append((p["package"], p["archive"], p["archive_sha256"], p["notices"]))
    for key, p in inventory["source_notice_supplements"].items():
        if p.get("notices"):
            todo.append((key + "-source", p["url"], p["sha256"], p["notices"]))

    def run(item):
        key, url, digest, notices = item
        rows = []
        with archive(download(url, digest)) as outer:
            for n in notices:
                rel = f"{key}/{n['path']}"
                if "archive" in n:
                    rel = f"{key}/{n['archive']}/{n['path']}"
                    with tarfile.open(fileobj=io.BytesIO(member(outer, n["archive"])), mode="r:*") as inner:
                        content = member(inner, n["path"], 2**20)
                else:
                    content = member(outer, n["path"], 2**20)
                checked(content, n["sha256"])
                target = out / normalized(rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as f:
                    f.write(content)
                rows.append({"path": rel, "sha256": n["sha256"], "source": url})
        return rows

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = [row for group in pool.map(run, todo) for row in group]
    entry = inventory["tesseract_pinned_license"]
    url = entry["url"].replace("github.com/", "raw.githubusercontent.com/").replace("/blob/", "/")
    (out / "Tesseract-LICENSE").write_bytes(download(url, entry["sha256"]))
    rows.append({"path": "Tesseract-LICENSE", "sha256": entry["sha256"], "source": url})
    return {"scope": "observed notices only; distribution not cleared",
            "files": sorted(rows, key=lambda item: item["path"]),
            "open": ["Confirm exact final MinGW CRT linked components and applicable distribution obligations",
                     "component-specific source, notice and redistribution obligations",
                     "other application components are outside this OCR audit"]}


def verify(receipt, installed):
    expected = {item["path"]: item["sha256"] for item in receipt["files"]}
    actual = {}
    for p in installed.rglob("*"):
        if p.is_symlink():
            raise ValueError("Unexpected installed symlink")
        if p.is_file():
            actual[p.relative_to(installed).as_posix()] = sha(p.read_bytes())
    if actual != expected:
        raise ValueError(f"Missing {sorted(expected.keys()-actual.keys())}; extra "
                         f"{sorted(actual.keys()-expected.keys())}; changed "
                         f"{sorted(p for p in expected.keys() & actual.keys() if expected[p] != actual[p])}")
    return {"verified_notice_count": len(actual), "scope": receipt["scope"], "open": receipt["open"]}


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("command", choices=["stage", "verify"])
    args.add_argument("input", type=Path)
    args.add_argument("folder", type=Path)
    args.add_argument("receipt", type=Path)
    a = args.parse_args()
    data = json.loads(a.input.read_text(encoding="utf-8"))
    result = stage(data, a.folder) if a.command == "stage" else verify(data, a.folder)
    a.receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(a.command, len(result.get("files", [])) or result.get("verified_notice_count"))
