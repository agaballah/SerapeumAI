"""Bounded primary OCR recovery: evidence candidates only, never complete pages.

The isolated worker sees no project DB/cache paths. The parent copies exact
source-scoped receipts into its private workspace, and independently accepts
bounded nonce-bound output receipts. The worker rerenders and checks current
pixels, OCR runtime and languages before reusing any primary recognition.
"""
from __future__ import annotations
import hashlib,hmac,json,math,os,re,secrets,shutil,uuid
from pathlib import Path
from src.workers.document_reader_worker import encode,strict_json,require_plain_file,require_plain_directory
from src.infra.persistence.original_archive import sha256_file

SCHEMA="serapeum.pdf-primary-ocr-recovery/v1"
MAX_RECEIPT=2*1024*1024
MAX_SOURCE_CACHE=48*1024*1024
MAX_PROJECT_CACHE=128*1024*1024
PAGE_NAME=re.compile(r"[0-9]{4}\.json")
SHA=re.compile(r"[0-9a-f]{64}")

def digest(body):
    return hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()

def _read(path,limit=MAX_RECEIPT):
    require_plain_file(path,limit)
    with path.open("rb") as f:raw=f.read(limit+1)
    if len(raw)>limit:raise ValueError("OCR recovery receipt exceeds budget")
    return strict_json(raw)

def _publish(path,value):
    data=encode(value)
    if len(data)>MAX_RECEIPT:raise ValueError("OCR recovery receipt exceeds budget")
    temp=path.parent/("."+uuid.uuid4().hex+".tmp")
    try:
        with temp.open("xb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        if temp.exists():temp.unlink()

def _key(value,source,backend,language,page):
    return (isinstance(value,dict) and set(value)=={"source_sha256","backend","language","page","runtime_sha256","pixels_sha256","width","height"}
            and value["source_sha256"]==source and value["backend"]==backend and value["language"]==language
            and type(value["page"]) is int and value["page"]==page and 1<=page<=4096
            and all(isinstance(value[k],str) and SHA.fullmatch(value[k]) for k in ("runtime_sha256","pixels_sha256"))
            and all(type(value[k]) is int and 0<value[k]<=100000 for k in ("width","height"))
            and value["width"]*value["height"]<=100_000_000)

def validate(value,source,backend,language,page):
    if not isinstance(value,dict) or set(value)!={"schema","body","body_sha256"} or value["schema"]!=SCHEMA:
        raise ValueError("OCR recovery receipt schema mismatch")
    body=value["body"]
    if not isinstance(body,dict) or set(body)!={"key","text","regions"} or not _key(body.get("key"),source,backend,language,page) or value["body_sha256"]!=digest(body):
        raise ValueError("OCR recovery receipt identity mismatch")
    text=body["text"];regions=body["regions"];key=body["key"]
    if not isinstance(text,str) or not text.strip() or len(text)>131072 or not isinstance(regions,dict) or set(regions)!={"coordinate_space","width","height","status","table_structure","words"}:
        raise ValueError("OCR recovery receipt incomplete")
    if (regions["status"]!="OCR_UNVERIFIED" or regions["coordinate_space"]!="rendered_image_pixels_top_left" or regions["table_structure"]!="NOT_INFERRED"
        or regions["width"]!=key["width"] or regions["height"]!=key["height"] or not isinstance(regions["words"],list) or not 1<=len(regions["words"])<=10000):
        raise ValueError("OCR recovery coordinate receipt invalid")
    for word in regions["words"]:
        if not isinstance(word,dict) or set(word)!={"text","bbox_px","confidence_raw","block","paragraph","line","word"}:
            raise ValueError("OCR recovery word fields invalid")
        box=word["bbox_px"];conf=word["confidence_raw"]
        if (not isinstance(word["text"],str) or not word["text"].strip() or not isinstance(box,list) or len(box)!=4 or any(type(n) is not int for n in box)
                or not (0<=box[0]<box[2]<=key["width"] and 0<=box[1]<box[3]<=key["height"])
                or type(conf) not in (int,float) or not math.isfinite(conf)
                or any(type(word[k]) is not int or word[k]<0 for k in ("block","paragraph","line","word"))):
            raise ValueError("OCR recovery word bounds invalid")
    return body

def runtime_identity(lang):
    """Require exact executable, trained data, application OCR implementation.
    If development has no explicit data directory, disable reuse, never guess.
    """
    from src.engine.extractors import local_ocr
    import PIL,sys
    try:
        exe,tessdata=local_ocr._ocr_runtime()
        if tessdata is None:return None
        require_plain_file(exe,256*1024*1024);require_plain_directory(tessdata)
        files=[exe]
        for code in lang.split("+"):
            files.append(tessdata/(code+".traineddata"))
        if getattr(sys,"frozen",False):
            files.extend(sorted(exe.parent.glob("*.dll")))
        else:
            files.extend([Path(local_ocr.__file__),Path(__file__)])
        if len(files)>128:return None
        entries=[]
        for p in files:
            require_plain_file(p,256*1024*1024)
            entries.append((p.name,sha256_file(p)))
        # On frozen builds the packaged application itself defines this code.
        # Include executable digest; development also binds source code above.
        if getattr(sys,"frozen",False):
            app=Path(sys.executable);require_plain_file(app,512*1024*1024)
            entries.append((app.name,sha256_file(app)))
        return digest({"schema":SCHEMA,"files":entries,"pillow":PIL.__version__,"python":sys.version,"os":os.name})
    except (OSError,ValueError,RuntimeError,TypeError):
        return None

class WorkerRecovery:
    def __init__(self,work,req):
        self.work=work;self.req=req;self.source=req["context"]["source_sha256"];self.lang=req["ocr_languages"];self.backend=req["pdf_backend"]
        self.runtime=runtime_identity(self.lang)
    def recognize(self,page,img,lang,recognize):
        if not self.runtime or lang!=self.lang or not 1<=page<=4096:return recognize(img,lang)
        key={"source_sha256":self.source,"backend":self.backend,"language":lang,"page":page,"runtime_sha256":self.runtime,
             "pixels_sha256":hashlib.sha256(img.convert("RGB").tobytes()).hexdigest(),"width":img.width,"height":img.height}
        filename=f"{page:04d}.json"
        try:
            value=_read(self.work/"ocr-recovery-in"/filename)
            body=validate(value,self.source,self.backend,self.lang,page)
            if body["key"]==key:
                return body["text"],{**body["regions"],"primary_ocr_recovery":{"status":"REUSED_EXACT_PRIMARY_OCR_CANDIDATE","body_sha256":value["body_sha256"],"can_govern_truth":False}}
        except (OSError,ValueError,TypeError,KeyError):pass
        text,regions=recognize(img,lang)
        try:
            body={"key":key,"text":text,"regions":regions}
            value={"schema":SCHEMA,"body":body,"body_sha256":digest(body)}
            validate(value,self.source,self.backend,self.lang,page)
            _publish(self.work/"ocr-recovery-out"/filename,{"nonce":self.req["nonce"],"receipt":value})
        except (OSError,ValueError,TypeError,KeyError):pass
        return text,regions

def _dir(parent,name,create=False):
    require_plain_directory(parent)
    path=parent/name
    if create:path.mkdir(exist_ok=True)
    require_plain_directory(path)
    return path

def _local_secret(project_root):
    """Parent-only key in the existing app-owned settings directory, not in
    project files or worker input. Untrusted imported cache cannot self-sign."""
    from src.infra.config.configuration_manager import get_config
    app_root=Path(get_config().root_dir).resolve()
    project_root=Path(project_root).resolve()
    if app_root.is_relative_to(project_root.parent):
        raise ValueError("Application authentication directory overlaps project")
    directory=_dir(app_root,".serapeum",True)
    key=directory/"pdf-primary-ocr-recovery.key"
    try:
        fd=os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:pass
    else:
        with os.fdopen(fd,"wb") as stream:
            stream.write(secrets.token_bytes(32));stream.flush();os.fsync(stream.fileno())
    if require_plain_file(key,32)!=32:raise ValueError("OCR recovery key invalid")
    if os.name!="nt" and key.stat().st_mode&0o077:raise ValueError("OCR recovery key permissions invalid")
    data=key.read_bytes()
    if len(data)!=32:raise ValueError("OCR recovery key invalid")
    return data

def _auth(secret,root,receipt):
    return hmac.new(secret,encode({"project_cache_root":str(Path(root).resolve()),"receipt":receipt}),hashlib.sha256).hexdigest()

def _authenticated(envelope,secret,root):
    if not isinstance(envelope,dict) or set(envelope)!={"receipt","auth"} or not isinstance(envelope["auth"],str):
        raise ValueError("OCR recovery authentication missing")
    if not hmac.compare_digest(envelope["auth"],_auth(secret,root,envelope["receipt"])):
        raise ValueError("OCR recovery authentication rejected")
    return envelope["receipt"]

class ParentRecovery:
    """Parent-owned project-local recovery only; no source paths or fact writes."""
    def __init__(self,root,work,req):
        self.root=Path(root);self.work=work;self.req=req;self.source=req["context"]["source_sha256"]
        if not SHA.fullmatch(self.source):raise ValueError("Invalid source hash")
        self.secret=_local_secret(self.root)
        self.cache=_dir(_dir(self.root,"cache",True),"pdf-primary-ocr",True)
        self.path=_dir(self.cache,self.source,True)
        self.identity=require_plain_directory(self.path)
        self.input=_dir(work,"ocr-recovery-in",True);self.output=_dir(work,"ocr-recovery-out",True)
        self.output_identity=require_plain_directory(self.output)
        self.seen=set()
        # Only staged files fitting exact receipt validation and scope.
        self.bytes=0
        for p in sorted(self.path.iterdir()):
            if not PAGE_NAME.fullmatch(p.name):continue
            try:
                value=_authenticated(_read(p),self.secret,self.root);validate(value,self.source,req["pdf_backend"],req["ocr_languages"],int(p.stem))
                size=p.stat().st_size
                if self.bytes+size>MAX_SOURCE_CACHE:break
                _publish(self.input/p.name,value);self.bytes+=size
            except (OSError,ValueError,TypeError,KeyError):continue
    def harvest(self):
        try:
            if require_plain_directory(self.path)!=self.identity or require_plain_directory(self.output)!=self.output_identity:return
            if shutil.disk_usage(self.root).free<256*1024*1024:return
            pending=[p for p in sorted(self.output.iterdir()) if p.name not in self.seen and PAGE_NAME.fullmatch(p.name)]
            if not pending:return
            total=0
            for directory in self.cache.iterdir():
                if not SHA.fullmatch(directory.name):continue
                try:require_plain_directory(directory)
                except (OSError,ValueError):continue
                for f in directory.iterdir():
                    if PAGE_NAME.fullmatch(f.name):
                        try:total+=require_plain_file(f,MAX_RECEIPT)
                        except (OSError,ValueError):continue
                        if total>=MAX_PROJECT_CACHE:return
            for p in pending:
                try:
                    envelope=_read(p);value=envelope["receipt"]
                    if set(envelope)!={"nonce","receipt"} or envelope["nonce"]!=self.req["nonce"]:raise ValueError("Wrong worker nonce")
                    validate(value,self.source,self.req["pdf_backend"],self.req["ocr_languages"],int(p.stem))
                    signed={"receipt":value,"auth":_auth(self.secret,self.root,value)}
                    size=len(encode(signed))
                    if total+size>MAX_PROJECT_CACHE or self.bytes+size>MAX_SOURCE_CACHE:return
                    target=self.path/p.name
                    if target.exists():require_plain_file(target,MAX_RECEIPT)
                    _publish(target,signed);self.bytes+=size;total+=size;self.seen.add(p.name)
                except (OSError,ValueError,TypeError,KeyError):continue
        except (OSError,ValueError):pass

def discard_committed(root,source):
    """After the parent has persisted accepted source records, dispose only
    application-generated recovery receipts in the exact source cache."""
    if not SHA.fullmatch(source):return
    try:
        path=_dir(_dir(_dir(Path(root),"cache"),"pdf-primary-ocr"),source)
        secret=_local_secret(root)
        for p in path.iterdir():
            if PAGE_NAME.fullmatch(p.name):
                require_plain_file(p,MAX_RECEIPT)
                value=_authenticated(_read(p),secret,root);key=value["body"]["key"]
                validate(value,source,key["backend"],key["language"],int(p.stem))
                p.unlink()
        path.rmdir()
    except (OSError,ValueError,KeyError,TypeError):pass
