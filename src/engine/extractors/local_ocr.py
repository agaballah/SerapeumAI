"""Local OCR coverage policy shared by PDF and standalone images.

Use the existing Settings / PDF Processing language selection. No silent
English fallback when required language data is unavailable.
"""
import re
import os
import sys
import shutil
import subprocess
import csv
import io
import tempfile
import math
import time
from pathlib import Path
from contextvars import ContextVar
try:
    import pytesseract
except ImportError:
    # The wrapper is only needed to locate the developer-source command.
    # Installed builds use the pinned executable; non-OCR readers must
    # remain available even if the optional source wrapper is missing.
    pytesseract = None
from src.infra.config.configuration_manager import get_config


_worker_languages = ContextVar("document_worker_ocr_languages", default=None)


def validate_languages(value):
    if not isinstance(value,str) or len(value)>128 or not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*",value):
        raise ValueError("Invalid OCR language selection")
    return value


def requested_languages():
    explicit=_worker_languages.get()
    if explicit is not None:return explicit
    return str(get_config().get("pdf_processing.ocr_languages", "eng+ara")).strip()


def _ocr_runtime():
    """Frozen builds may use only the installer-supplied OCR executable and data."""
    if getattr(sys,"frozen",False):
        root=Path(sys.executable).resolve().parent
        directory=root/"optional_tools"/"tesseract"
        executable=directory/"tesseract.exe"
        data=directory/"tessdata"
        if (not executable.is_file() or not data.is_dir()
                or executable.is_symlink() or data.is_symlink()
                or getattr(executable.lstat(),'st_file_attributes',0)&0x400
                or getattr(data.lstat(),'st_file_attributes',0)&0x400
                or not executable.resolve().is_relative_to(root)
                or not data.resolve().is_relative_to(root)):
            raise RuntimeError("App-local OCR executable or language data not installed")
        return executable.resolve(),data.resolve()
    # This path already invokes the CLI directly, rather than using the
    # wrapper. Keep its standard executable default in development only.
    command=str(pytesseract.pytesseract.tesseract_cmd) if pytesseract is not None else "tesseract"
    found=shutil.which(command)
    if not found:
        raise RuntimeError("Local OCR executable not installed")
    executable=Path(found).resolve()
    data=Path(os.environ["TESSDATA_PREFIX"]).resolve() if os.environ.get("TESSDATA_PREFIX") else None
    return executable,data


def _ocr_run(arguments,workspace,timeout=60,check=True,text=False,single_thread=False):
    executable,data=_ocr_runtime()
    from src.infra.services.reader_process_environment import reader_environment
    env=reader_environment(executable,workspace)
    if data is not None:
        env["TESSDATA_PREFIX"]=str(data)
    if single_thread or _worker_languages.get() is not None:
        # Sequential crop lists avoid OpenMP oversubscription on engineer
        # laptops; this changes no model, pixel or recognition parameters.
        env["OMP_THREAD_LIMIT"]="1"
    # Windows AppContainer deliberately denies the NUL device; DEVNULL
    # opens it in the parent before CreateProcessW. An empty anonymous stdin
    # pipe gives the pinned child immediate EOF without opening any device or
    # inheriting the worker's input. The existing captured stdout/stderr use
    # the same bounded process/job and timeout; no shell or extra handles.
    options={"cwd":str(workspace),"env":env,"input":"" if text else b"",
             "capture_output":True,"timeout":timeout,"check":check,
             "close_fds":True,"shell":False}
    if text:
        options.update({"text":True,"encoding":"utf-8"})
    if os.name=="nt":
        options["creationflags"]=subprocess.CREATE_NO_WINDOW
    if os.name=="nt" and getattr(sys,"frozen",False) and _worker_languages.get() is not None:
        # PyInstaller's DLL search path applies to spawned native tools too.
        # Reset it for the explicitly pinned Tesseract process only; the
        # document worker is single-threaded and never shares the GUI process.
        import ctypes
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.SetDllDirectoryW.argtypes=[ctypes.c_wchar_p]
        kernel.SetDllDirectoryW.restype=ctypes.c_int
        if not kernel.SetDllDirectoryW(None):raise ctypes.WinError(ctypes.get_last_error())
        try:return subprocess.run([str(executable),*arguments],**options)
        finally:
            if not kernel.SetDllDirectoryW(sys._MEIPASS):raise ctypes.WinError(ctypes.get_last_error())
    return subprocess.run([str(executable),*arguments],**options)


def require_languages(lang):
    validate_languages(lang)
    with tempfile.TemporaryDirectory(prefix="serapeum-ocr-langs-") as tmp:
        result=_ocr_run(["--list-langs"],Path(tmp),timeout=10,check=False,text=True)
    if result.returncode not in (0,1):
        raise RuntimeError("Local OCR language check failed")
    available={line.strip() for line in result.stdout.splitlines()
               if re.fullmatch(r"[A-Za-z0-9_]+",line.strip())}
    missing=sorted(set(lang.split("+"))-available)
    if missing:
        raise RuntimeError("OCR language data not installed: "+", ".join(missing))


def _read_ocr_output(path,max_bytes):
    if (not path.is_file() or path.is_symlink() or
            getattr(path.lstat(),"st_file_attributes",0)&0x400 or path.stat().st_size>max_bytes):
        raise RuntimeError("OCR result missing or beyond output budget")
    return path.read_text(encoding="utf-8")


def recognize(image,lang):
    require_languages(lang)
    with tempfile.TemporaryDirectory(prefix="serapeum-ocr-text-") as tmp:
        directory=Path(tmp)
        source=directory/"input.png"
        output=directory/"result"
        image.save(source,format="PNG")
        _ocr_run([str(source),str(output),"-l",lang,"-c","tessedit_create_txt=1"],directory,timeout=60)
        return _read_ocr_output(output.with_suffix(".txt"),16*1024*1024).strip()


def _recognize_text_and_regions(image, lang, timeout=60, psm=None):
    """Explicit Tesseract output flags; no optional tessdata/configs files."""
    with tempfile.TemporaryDirectory(prefix="serapeum-ocr-") as tmp:
        directory=Path(tmp)
        source=directory/"input.png"
        output=directory/"result"
        image.save(source,format="PNG")
        args=[str(source),str(output),"-l",lang,"-c","tessedit_create_txt=1","-c","tessedit_create_tsv=1"]
        if psm is not None:
            args+=["--psm",str(psm)]
        _ocr_run(args,directory,timeout=timeout)
        return (_read_ocr_output(output.with_suffix(".txt"),16*1024*1024),
                _read_ocr_output(output.with_suffix(".tsv"),64*1024*1024))


def recognize_evidence(image, lang):
    """Text + exact OCR pixel regions; never infer table cells or certified values."""
    coverage={"coordinate_space":"rendered_image_pixels_top_left",
              "width":image.width,"height":image.height,
              "status":"OCR_UNVERIFIED","table_structure":"NOT_INFERRED","words":[]}
    require_languages(lang)
    try:
        # One hidden OCR invocation for text and regions. Avoid the unhidden
        # get_tesseract_version probe inside image_to_data and a second full OCR.
        text, tsv = _recognize_text_and_regions(image, lang, timeout=60)
    except subprocess.TimeoutExpired as exc:
        # A second full-page attempt after a timeout can discard the entire
        # reader result. Return the explicit source-region hold instead.
        coverage.update({"status":"REGIONS_UNAVAILABLE","reason":"PRIMARY_OCR_TIME_BUDGET"})
        return "",coverage
    except Exception as exc:
        text=recognize(image,lang)
        coverage.update({"status":"REGIONS_UNAVAILABLE","reason":str(exc)[:200]})
        return text,coverage
    try:
        coverage["words"]=_parse_regions(tsv,image.width,image.height)
    except Exception as exc:
        coverage.update({"status":"REGIONS_UNAVAILABLE","reason":str(exc)[:200]})
    return text.strip(),coverage


def _parse_regions(tsv,width,height,*,include_page=False):
    words=[]
    # Tesseract TSV is tab-delimited literal text, not quoted CSV.
    # A standalone inch mark (") must never consume subsequent rows.
    reader=csv.DictReader(io.StringIO(tsv),delimiter="\t",quoting=csv.QUOTE_NONE)
    required={"level","page_num","block_num","par_num","line_num","word_num","left","top","width","height","conf","text"}
    if not reader.fieldnames or set(reader.fieldnames)!=required:
        raise ValueError("Unexpected OCR TSV header")
    for row in reader:
        if None in row or any(row.get(k) is None for k in required):
            raise ValueError("Malformed OCR TSV row")
        raw=row["text"]
        if "\n" in raw or "\r" in raw or "\t" in raw:
            raise ValueError("OCR word spans multiple source rows")
        if not str(raw).strip():
            continue
        if row["level"]!="5":
            raise ValueError("OCR non-word row unexpectedly contains text")
        x,y,w,h=(int(row[k]) for k in ("left","top","width","height"))
        if x<0 or y<0 or w<=0 or h<=0 or x+w>width or y+h>height:
            raise ValueError("Invalid OCR word region")
        words.append({"text":str(raw),"bbox_px":[x,y,x+w,y+h],
                      "confidence_raw":float(row["conf"]),
                      "block":int(row["block_num"]),"paragraph":int(row["par_num"]),
                      "line":int(row["line_num"]),"word":int(row["word_num"]),
                      **({"page_num":int(row["page_num"])} if include_page else {})})
        if len(words)>10000:
            raise ValueError("OCR word region budget exceeded")
    if not words:
        raise ValueError("No OCR word regions")
    return words


def _map_candidate_box(box,original_size,scaled_size,rotated_size,angle):
    """Inverse rotate about the image center; return a source-pixel polygon."""
    ow,oh=original_size
    sw,sh=scaled_size
    rw,rh=rotated_size
    c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
    points=[]
    for x,y in ((box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])):
        u,v=x-rw/2,y-rh/2
        X=(c*u-s*v+sw/2)*ow/sw
        Y=(s*u+c*v+sh/2)*oh/sh
        points.append([round(X,3),round(Y,3)])
    # Rotation adds white canvas. Do not assert words wholly outside the source.
    x0,y0=max(0.,min(p[0] for p in points)),max(0.,min(p[1] for p in points))
    x1,y1=min(float(ow),max(p[0] for p in points)),min(float(oh),max(p[1] for p in points))
    if x1<=x0 or y1<=y0:
        return None
    return [round(x0,3),round(y0,3),round(x1,3),round(y1,3)],points


def recognize_image_candidates(image,lang,budget_seconds=75):
    """Supplement sparse/rotated technical labels as unverified candidates.

    Keep the configured-language baseline untouched. When English was selected,
    an English-only alternative reduces cross-script symbol confusion. Never
    convert an alternate recognition to a fact or concatenate it into the
    baseline text. Every result has its own pass and source-pixel coordinates.
    """
    require_languages(lang)
    from PIL import Image
    review_lang="eng" if "eng" in lang.split("+") else lang
    w,h=image.size
    factor=min(2.0 if max(w,h)<=1800 else 1.0, math.sqrt(12_000_000/(w*h)))
    sw,sh=max(1,round(w*factor)),max(1,round(h*factor))
    scaled=image.resize((sw,sh),Image.Resampling.LANCZOS) if (sw,sh)!=(w,h) else image
    result={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"original_image_pixels_top_left",
            "baseline_unchanged":True,"width":w,"height":h,"passes":[]}
    start=time.monotonic()
    modes=[(0,11),(0,3),(90,11),(-90,11),(-30,11),(30,11)]
    for angle,psm in modes:
        remaining=budget_seconds-(time.monotonic()-start)
        info={"angle_degrees":angle,"psm":psm,"languages":review_lang,"scaled_size":[sw,sh],
              "status":"UNVERIFIED","words":[]}
        result["passes"].append(info)
        if remaining<1:
            info.update(status="NOT_RUN",reason="Candidate time budget exhausted")
            continue
        rotated=scaled.rotate(angle,expand=True,fillcolor="white",resample=Image.Resampling.BICUBIC) if angle else scaled
        # PIL expands to accommodate all corners; cap candidate work independently.
        if rotated.width*rotated.height>24_000_000:
            info.update(status="NOT_RUN",reason="Expanded image exceeds candidate pixel budget")
            continue
        try:
            _,tsv=_recognize_text_and_regions(rotated,review_lang,timeout=min(15,remaining),psm=psm)
            for word in _parse_regions(tsv,*rotated.size):
                mapped=_map_candidate_box(word["bbox_px"],(w,h),(sw,sh),rotated.size,angle)
                if mapped is not None:
                    box,polygon=mapped
                    info["words"].append({**word,"bbox_px":box,"source_polygon_px":polygon})
            if not info["words"]:
                info.update(status="NO_WORDS")
        except Exception as exc:
            info.update(status="UNAVAILABLE",reason=str(exc)[:200])
    # Independently localized text line atlas supplements small labels that
    # whole-page OCR missed. It is another unverified candidate surface,
    # never substituted into the baseline or promoted to a project fact.
    for angle in (0,-30,30):
        remaining=budget_seconds-(time.monotonic()-start)
        info={"angle_degrees":angle,"psm":6,"languages":review_lang,"strategy":"SOURCE_LINE_ATLAS",
              "status":"UNVERIFIED","words":[]}
        result["passes"].append(info)
        if remaining<2:
            info.update(status="NOT_RUN",reason="Candidate time budget exhausted")
            continue
        try:
            words,count=_line_atlas_candidates(image,review_lang,angle,min(15,remaining))
            info.update(words=words,source_region_count=count)
            if not words:info.update(status="NO_WORDS")
        except Exception as exc:
            info.update(status="UNAVAILABLE",reason=str(exc)[:200])
    return result


def missing_runtime_hold(info):
    """Retry only an explicit missing OCR prerequisite, not low accuracy,
    unreadable artwork, malformed source, or ordinary review-only OCR."""
    for hold in info.get("ocr_holds",[]):
        reason=str(hold.get("reason","") if isinstance(hold,dict) else hold).casefold()
        if any(marker in reason for marker in ("ocr executable not installed","ocr executable or language data not installed",
                  "ocr language data not installed","ocr python wrapper not installed","ocr python wrapper is unavailable","tesseract not installed","tesseract is not installed","not in your path")):
            return True
    return False


def ready():
    try:
        require_languages(requested_languages())
        return True
    except Exception:
        return False


def _component_runs(mask):
    """4-connected run-length components; bounded image input, no new OCR dependency."""
    import numpy as np
    parents=[];runs=[];prev=[]
    def root(i):
        while parents[i]!=i:
            parents[i]=parents[parents[i]];i=parents[i]
        return i
    for y,row in enumerate(mask):
        edges=np.flatnonzero(np.diff(np.pad(row.astype(np.int8),(1,1))))
        current=[];cursor=0
        for x,X in zip(edges[::2],edges[1::2]):
            x,X=int(x),int(X);i=len(parents);parents.append(i);runs.append((y,x,X))
            while cursor<len(prev) and prev[cursor][1]<=x:cursor+=1
            j=cursor
            while j<len(prev) and prev[j][0]<X:
                if prev[j][1]>x:parents[root(i)]=root(prev[j][2])
                j+=1
            current.append((x,X,i))
            if len(runs)>300000:raise ValueError("OCR component budget exceeded")
        prev=current
    groups={}
    for i,run in enumerate(runs):groups.setdefault(root(i),[]).append(run)
    return groups.values()


def _run_bounds(runs):
    return min(r[1] for r in runs), min(r[0] for r in runs), max(r[2] for r in runs), max(r[0] for r in runs)+1


def _line_atlas_candidates(image,lang,angle,timeout):
    """Find small connected dark glyphs, group horizontal lines and OCR an atlas.

    Only source pixels are copied. Every recognized word must be entirely
    inside one crop; map it back through that crop and inverse rotation.
    No benchmark coordinates, text lexicon, or guessed label content.
    """
    from PIL import Image
    import numpy as np
    w,h=image.size
    scale=min(1.0,math.sqrt(2_000_000/(w*h)))
    sw,sh=max(1,round(w*scale)),max(1,round(h*scale))
    source=image.resize((sw,sh),Image.Resampling.LANCZOS) if (sw,sh)!=(w,h) else image
    rot=source.rotate(angle,resample=Image.Resampling.BICUBIC,expand=True,fillcolor="white") if angle else source
    gray=np.asarray(rot.convert("L"))
    mask=np.zeros(gray.shape,dtype=bool)
    for runs in _component_runs(gray<130):
        x,y,X,Y=_run_bounds(runs);ww,hh=X-x,Y-y
        if 3<=hh<=45 and 1<=ww<=65 and hh*ww<=1000:
            for yy,xx,XX in runs:mask[yy,xx:XX]=True
    grouped=np.zeros_like(mask)
    # Dilation with a fixed, horizontal 3x11 footprint.
    padded=np.pad(mask,((1,1),(5,5)))
    for dy in range(3):
        for dx in range(11):
            grouped|=padded[dy:dy+rot.height,dx:dx+rot.width]
    rects=[]
    for runs in _component_runs(grouped):
        x,y,X,Y=_run_bounds(runs)
        if 4<=Y-y<=52 and 5<=X-x<=1100 and X-x>0.8*(Y-y):
            rects.append((max(0,x-3),max(0,y-3),min(rot.width,X+3),min(rot.height,Y+3)))
    if not rects:return [],0
    if len(rects)>250:raise ValueError("OCR line region budget exceeded")
    rects.sort(key=lambda q:(q[1],q[0]))
    atlas_w=max(2*(X-x) for x,y,X,Y in rects)+20
    atlas_h=sum(2*(Y-y)+20 for x,y,X,Y in rects)
    if atlas_w*atlas_h>24_000_000:raise ValueError("OCR line atlas pixel budget exceeded")
    atlas=Image.new("RGB",(atlas_w,atlas_h),"white")
    maps=[];row=0
    for x,y,X,Y in rects:
        crop=rot.crop((x,y,X,Y)).resize((2*(X-x),2*(Y-y)),Image.Resampling.LANCZOS)
        atlas.paste(crop,(10,row+10))
        maps.append((x,y,10,row+10,crop.width,crop.height))
        row+=crop.height+20
    _,tsv=_recognize_text_and_regions(atlas,lang,timeout=timeout,psm=6)
    words=[]
    for word in _parse_regions(tsv,*atlas.size):
        box=word["bbox_px"]
        for x,y,ax,ay,aw,ah in maps:
            if ax<=box[0] and ay<=box[1] and box[2]<=ax+aw and box[3]<=ay+ah:
                rotated_box=[x+(box[0]-ax)/2,y+(box[1]-ay)/2,x+(box[2]-ax)/2,y+(box[3]-ay)/2]
                mapped=_map_candidate_box(rotated_box,(w,h),(sw,sh),rot.size,angle)
                if mapped:
                    words.append({**word,"bbox_px":mapped[0],"source_polygon_px":mapped[1]})
                break
    return words,len(rects)
