"""Prepare a private read-only document-worker runtime once per app session.

A build-generated exact file manifest is used so no local configuration,
project data, caches or newly placed files can enter the disposable runtime.
No installed ACL modification or repeated whole-app copy per source.
"""
from __future__ import annotations
import atexit
import hashlib
import json
from pathlib import Path,PurePosixPath
import shutil
import tempfile
import threading

MANIFEST="document_reader_runtime_manifest.json"
SCHEMA="serapeum-document-runtime-v1"
MAX_FILES=50000
MAX_BYTES=4*1024**3
MAX_MANIFEST=16*1024**2
_PRIVATE={".serapeum",".git","__pycache__","working","deliverables","originals","models","logs","cache"}
# Exact existing 5.5.6 native candidate receipt + language pins; no
# mutable installed configuration, no PATH OCR, no copied private state.
OCR_PINS = {
    'libarchive-13.dll': '775b833963988bd105c46135a208b26c234416b1ba887a09a7d4d5a043545ded',
    'libb2-1.dll': '7fd416e76828a2b99efca3d6c3eeab22b1cd2c51df74d813699cc68dd670277f',
    'libbrotlicommon.dll': 'dc9e7708dbc15260e32e676bee2c96dd53a2ed239ed1467ef96a8f171dc7ef4a',
    'libbrotlidec.dll': 'a76142ad2c522f839b21053a14a71725e55f078b2e8e1edeecbecc6da0ec1bd4',
    'libbz2-1.dll': '9423d22ac6e6ea4cedec5f63c194fe9809acbb8e56669e48982551313c69e3ff',
    'libc++.dll': '963d8f45e3c3fbce647187b6a21ea92d1384e9af14731bf5ef0ce59c1a19874b',
    'libcairo-2.dll': '4940a13b5095abb457ed67c597d1470b26c56519d678ee827279838c00a3ed00',
    'libcurl-4.dll': '8775d156f76e95d854949cd607bdf1930088b10c21aea87a76318295d845d4f6',
    'libdatrie-1.dll': 'f2f133c99ce5eedfd7785e66d45d7ced2e01481d49678f7d1ecd27927b4cd561',
    'libdeflate.dll': '48a934dd0603df38599408a17a840208f5eb9caf1f34ab332a21d332b92b424e',
    'libexpat-1.dll': '20efd5815cad8a36d84c69a83dc7618abe6f569d53076c10ef7453bc52502dfc',
    'libffi-8.dll': '0d2a863ca11914336432a091cfab572b72f651b359ea5084ca06431198eea480',
    'libfontconfig-1.dll': 'fa7e84b2d94b92213239ab9016424042c42073837e11761d2a3f1e6e41ca87f7',
    'libfreetype-6.dll': 'c890a2b7cb1465b1b221124276e2e62f3930352ff6103e8f165fc184d68b989f',
    'libfribidi-0.dll': '736b33828a56a7ac29e382c7849ee8feb9bab23c92c45f8e18b2d59855bd8ee8',
    'libgif-7.dll': '6b3305e8cb40c6ae9c8fd01c7220c450f94bba27977744e9e042319a86f1a4c1',
    'libgio-2.0-0.dll': '75a2ebe24637fdef629421fbe9edb9eb9580f01a02bc7c2aa214312019b14adb',
    'libglib-2.0-0.dll': 'e79232dc51d82db0f24b89b32c158e54d0344e95a991f03a32e10b004660b09a',
    'libgmodule-2.0-0.dll': '7c4ede038b6f0a115554ca4f667eaa00143c49e63d39bcb7c36cef0490988e5e',
    'libgobject-2.0-0.dll': 'c36755f319c189589bf53f02bdf0919d6ea50334805f46638e4a1de9faf91336',
    'libgraphite2.dll': '40401e99734dc7f7887dbf7859d499d72c6bf1ff2a9ee4a94cc7d535e42ecf91',
    'libharfbuzz-0.dll': '405bfc8987a0be575c2d233a414892d1d7547321e1f9dd111999355ac33eae6a',
    'libiconv-2.dll': 'de91a00fc21d31a7a672ab04f44cd86db05d8711e07c873a8d5c57cd4a093d7a',
    'libicudt79.dll': '264196c941f886c1aa226fd0b074929b7f5d79c62bb063223229f5662af177e5',
    'libicuin79.dll': '80d3eab493f8d64408dcda0799e7240258033619fafc3b3856ce87058761e356',
    'libicuuc79.dll': '62ab5311ab06da4709c4b898dae42536c03747007b01a33db606e266a5ec83d6',
    'libidn2-0.dll': '8e92dfa1a0cc08cc509f5c2136c9d379da5d29207827233ab3e28d5d1bdbab74',
    'libintl-8.dll': 'b648dfd190711371bedd58f36cf7bf80cc60be0ff78e574e57f3bd81135eeff5',
    'libjpeg-8.dll': 'fd15e68346d1c22aea87353da8806bc19a82c95e3cae59fe1ca81db54627b2f7',
    'libleptonica-6.dll': '0b91c2c8d4b2d01fabd5d72a58f1ec3f18938fb5735ba2034492bd19c38c07d9',
    'liblerc.dll': 'e6a28cef222ee7f37bdf3b4476a55f28b39e3ed100d48c9315258dbf53e8ad68',
    'liblz4.dll': '496f7c6aec7b70791318d415cf9782cc61a5cbdf05895ae3188330714c548ac6',
    'liblzma-5.dll': '36e22b60759fd5e4882b97ce7af2786a1708a9ddb308d31500720b00c9852600',
    'libopenjp2-7.dll': '151d8c8b199e4e4b32abb9acac042513874652f69e35283f3e1d4f5ab0b290d9',
    'libpango-1.0-0.dll': '8cdfa416a394127c4f5fcc0ccbca06ac2f3f952318717c0fad01039d83dabf4c',
    'libpangocairo-1.0-0.dll': '9359b8d6ed1a579ce283b35adbdfc58ff8172bab31a95838331405bb9f5081e7',
    'libpangoft2-1.0-0.dll': '4099a9a9431c53f8f2bcc5f4ed1d3d9d60d03eb3939f2c6ff75f9b6ebb24ff48',
    'libpangowin32-1.0-0.dll': 'f47b548b0781080e877eb81bfd41f1949f98a02f3a298afe0694990974647910',
    'libpcre2-8-0.dll': 'a8092339bf66d3a3e6a4d8a7f6968e5c3f25be27ad70e526a2069eae89912066',
    'libpixman-1-0.dll': '4c5428a02507d443f0f60e6220021f36b4dd0e4288014864891cb5c30526a9a5',
    'libpng16-16.dll': 'b748cb5b162b2b1f2108ab5a0503caeefadb4f22fbee37b151e1b0a91f1fc52c',
    'libpsl-5.dll': 'ba71af8275bb177f14d7a35700a9462ca2e625a3d6e6aefc73ff41a8797dd986',
    'libsharpyuv-0.dll': '1b4ec7243d2e06faa9b1deed557a6f482a216d9825da2417ae550fb6b557b523',
    'libssh2-1.dll': '6d93582afac88cab94e395ea9628b05bbbd28da3a6bad61bbf36f0be81ca1653',
    'libtesseract-5.dll': '93f11cddf761c9d271f7526dad6f9825fb64f78061c41086f616e617ff7dcc8a',
    'libthai-0.dll': 'b5477a13983dbc2bd867ca63b48ff64d5b2eb5ac39c462340ac6a687d05a16ce',
    'libtiff-6.dll': '333fddc8dc6becfac7c64e3a6df1bedd08088156a3fe98b2666e1ec02b1d1e58',
    'libunistring-5.dll': '2b6310e0635b3b8b6f00994420d609bf7bea08ad31caf15741e2ba8d0cdf6a93',
    'libwebp-7.dll': '0fe2e6099115132512997de8132ef133844d11787ab0577b035e26246c1b29bf',
    'libwebpmux-3.dll': '2373fa7cdbd2cace3ababf7d6f4a4a806ca14ef732fd201b008b4dfaf8d5c277',
    'libz-1.dll': 'c648f09bc7ed68cd92ffb300a43ab2be0c63bcb93cc8be9791ccb86c2c482ea6',
    'libzstd.dll': '5270c7497d3f91b4508bd66e4a30b983252dc7f78b9d6e22261782050b0bab66',
    'tessdata/ara.traineddata': 'e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729',
    'tessdata/eng.traineddata': '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2',
    'tesseract.exe': '42ed3dd8b7daabf76e08235377090c002b8991a7febe1c4bd894b6cd467d8253',
    'zlib1.dll': 'a75bf60bb041f9f2eddac798d6ec9efa1780b32d57a5c465221b8e260eb8d35a',
}
_cache=None
_ocr_staged=False
_lock=threading.Lock()

def sha(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def safe_relative(name):
    if not isinstance(name,str) or not name or "\\" in name or ":" in name or "\x00" in name:return False
    p=PurePosixPath(name)
    if p.is_absolute() or str(p)!=name or any(x in ("",".","..") or x.casefold() in _PRIVATE for x in p.parts):return False
    if p.suffix.lower() in {".sqlite",".sqlite3",".db",".log",".gguf",".env"} or p.name.startswith("."):return False
    return name=="SerapeumAI.exe" or (len(p.parts)>1 and p.parts[0]=="_internal")

def checked_file(root,relative):
    root=Path(root).resolve();p=root
    for part in PurePosixPath(relative).parts:
        p=p/part;st=p.lstat()
        if p.is_symlink() or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("Reader runtime contains a linked/reparse entry")
    if not p.is_file() or not p.resolve().is_relative_to(root):raise ValueError("Reader runtime member is not a regular file")
    return p

def build_manifest(root):
    root=Path(root).resolve();internal=root/"_internal"
    if not internal.is_dir() or internal.is_symlink():raise ValueError("Expected pristine onedir runtime")
    entries=[];total=0
    for p in [root/"SerapeumAI.exe",*sorted(internal.rglob("*"))]:
        rel=p.relative_to(root).as_posix()
        if p.is_symlink() or getattr(p.lstat(),"st_file_attributes",0)&0x400:raise ValueError("Linked build runtime entry")
        if p.is_dir():continue
        if not safe_relative(rel):raise ValueError("Unexpected private/unsupported build runtime member: "+rel)
        size=p.stat().st_size;total+=size
        if len(entries)>=MAX_FILES or total>MAX_BYTES:raise ValueError("Build reader runtime exceeds budget")
        entries.append({"path":rel,"bytes":size,"sha256":sha(p)})
    if not any(i["path"]=="SerapeumAI.exe" for i in entries) or not any(i["path"].startswith("_internal/") for i in entries):raise ValueError("Incomplete build runtime")
    manifest={"schema":SCHEMA,"entries":entries,"bytes":total}
    out=root/MANIFEST
    with out.open("x",encoding="utf-8") as stream:json.dump(manifest,stream,ensure_ascii=False,separators=(",",":"))
    return manifest

def _stage(root,dest):
    root=Path(root).resolve();dest=Path(dest)
    f=checked_file(root,MANIFEST)
    if f.stat().st_size>MAX_MANIFEST:raise ValueError("Runtime manifest budget exceeded")
    m=json.loads(f.read_text(encoding="utf-8"))
    if m.get("schema")!=SCHEMA or not isinstance(m.get("entries"),list) or not 1<=len(m["entries"])<=MAX_FILES:raise ValueError("Invalid runtime manifest")
    seen=set();total=0
    for e in m["entries"]:
        if set(e)!={"path","bytes","sha256"} or not safe_relative(e["path"]) or e["path"].casefold() in seen or type(e["bytes"]) is not int or e["bytes"]<0:
            raise ValueError("Invalid runtime member receipt")
        seen.add(e["path"].casefold());total+=e["bytes"]
        if total>MAX_BYTES:raise ValueError("Runtime staging budget exceeded")
        source=checked_file(root,e["path"])
        if source.stat().st_size!=e["bytes"]:raise ValueError("Runtime member size mismatch")
        target=dest.joinpath(*PurePosixPath(e["path"]).parts);target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,target)
        if sha(target)!=e["sha256"]:raise ValueError("Runtime member digest mismatch")
    if total!=m["bytes"] or "serapeumai.exe" not in seen or not any(p.startswith("_internal/") for p in seen):
        raise ValueError("Incomplete runtime manifest")
    return dest/"SerapeumAI.exe"

def _stage_ocr(root,dest):
    dest=Path(dest)/"optional_tools"/"tesseract"
    if dest.exists():raise ValueError("OCR runtime already staged")
    temporary=dest.with_name("tesseract-staging")
    try:
        total=0
        for relative,expected in OCR_PINS.items():
            original=checked_file(root,"optional_tools/tesseract/"+relative)
            total+=original.stat().st_size
            if total>512*1024**2:raise ValueError("OCR runtime exceeds staging budget")
            target=temporary.joinpath(*PurePosixPath(relative).parts)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(original,target)
            if sha(target)!=expected:raise ValueError("OCR pinned runtime member digest mismatch: "+relative)
        temporary.rename(dest)
    except BaseException:
        shutil.rmtree(temporary,ignore_errors=True)
        raise

def staged_runtime(app_exe,internal,*,ocr=False):
    global _cache,_ocr_staged
    app_exe=Path(app_exe).resolve();internal=Path(internal).resolve()
    if app_exe.name!="SerapeumAI.exe" or internal!=app_exe.parent/"_internal":raise ValueError("Unexpected packaged document runtime layout")
    with _lock:
        if _cache is None:
            td=tempfile.TemporaryDirectory(prefix="serapeum-document-runtime-")
            base=Path(td.name);runtime=base/"runtime";runtime.mkdir()
            try:exe=_stage(app_exe.parent,runtime)
            except BaseException:td.cleanup();raise
            if sha(exe)!=sha(app_exe):td.cleanup();raise ValueError("Staged executable differs from running application")
            _cache=(td,app_exe,base,runtime,exe)
            atexit.register(td.cleanup)
        if _cache[1]!=app_exe:raise ValueError("Reader runtime cannot switch installed executable")
        if ocr and not _ocr_staged:
            # Vector PDFs remain readable when OCR is not installed; the
            # unchanged reader explicitly holds scanned content. Tampered
            # present assets are never staged or executed.
            if ocr!="optional" or (app_exe.parent/"optional_tools"/"tesseract").exists():
                _stage_ocr(app_exe.parent,_cache[3])
                _ocr_staged=True
        return _cache[2:]
