"""Reproduce development/holdout full-sheet OCR A/B with frozen selected regions."""
import json,sys,io,re,unicodedata
from pathlib import Path
from PIL import Image
from src.infra.adapters.pdfium_page_reader import PdfiumDocument
from src.engine.extractors import local_ocr
from src.engine.extractors.pdf_resource_limits import guarded_pixmap
import argparse,hashlib
from src.engine.extractors.pdfium_vector_evidence import capture_page,MAX_PAGE_BYTES
from src.application.services.pdfium_path_coordinates import project_verified_page
from tools.experimental_pdf_path_text_candidates import review
def normalize(s):
 s=s.replace("’","'").replace("‘","'").replace("“",'"').replace("”",'"').replace('—','-').replace('–','-').replace('−','-')
 s=s.replace('•','').replace('·','')
 return ' '.join(s.split()).upper()
def score(words,size,spec):
 W,H=size;w,h=spec['image_size'];mapped=[]
 for item in words:
  x,y,X,Y=item['box'];mapped.append({'text':item['text'],'box':[x*w/W,y*h/H,X*w/W,Y*h/H]})
 out=[];extra=[];miss=0
 for region in spec['regions']:
  l,t,r,b=region['bbox'];items=[z for z in mapped if l<=(z['box'][0]+z['box'][2])/2<=r and t<=(z['box'][1]+z['box'][3])/2<=b]
  owned=set()
  for line in region['lines']:
   L,T,R,B=line['bbox'];found=[]
   for i,z in enumerate(items):
    if L<=(z['box'][0]+z['box'][2])/2<=R and T<=(z['box'][1]+z['box'][3])/2<=B:
     if i in owned:raise ValueError('Oracle overlaps')
     owned.add(i);found.append(z)
   observed=' '.join(z['text'] for z in sorted(found,key=lambda q:q['box'][0]))
   out.append({'region':region['id'],'line':line['id'],'expected':line['literal'],'observed':observed,'exact':normalize(observed)==normalize(line['literal'])})
  for i,z in enumerate(items):
   if i not in owned and normalize(z['text']):extra.append({'region':region['id'],**z})
 correct=sum(q['exact'] for q in out);obs=sum(bool(normalize(q['observed'])) for q in out)
 return {'correct':correct,'expected':len(out),'observed_lines':obs,'unexpected_words_in_scoped_regions':len(extra),'recall_pct':100*correct/len(out),'conservative_precision_pct':100*correct/(obs+len(extra)) if obs+len(extra) else None,'checks':out,'extra':extra}
def main(source,oracle,out):
    root=Path(source);o=json.loads(Path(oracle).read_text());results=[]
    for spec in o["sources"]:
        name=spec["file"];p=root/name;digest=hashlib.sha256(p.read_bytes()).hexdigest()
        assert digest==spec["source_sha256"]
        d=PdfiumDocument(p);pg=d[0]
        pix=guarded_pixmap(pg,dpi=300)
        im=Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        _,tsv=local_ocr._recognize_text_and_regions(im,"eng",timeout=25,psm=11)
        raw=local_ocr._parse_regions(tsv,*im.size)
        baseline=score([{"text":x["text"],"box":x["bbox_px"]} for x in raw],im.size,spec)
        m,r,_=capture_page(pg,digest,1,"diagnostic",0,MAX_PAGE_BYTES)
        projected=project_verified_page({"status":m["status"],"manifest":m,"chunks":[q["data"]["raw"] for q in r]})
        c=review(pg,projected,"eng")
        if c["status"]=="OCR_CANDIDATES_UNVERIFIED":
            candidate=score([{"text":w["text"],"box":w["source_render_bbox_px"]} for r in c["observations"] for w in r["words"]],c["render_size"],spec)
        else:
            candidate={"status":"HOLD","reason":c.get("reason")}
        results.append({"file":name,"source_sha256":digest,"baseline":baseline,"candidate":candidate,"experimental_observations":len(c.get("observations",[]))})
        print(name,baseline["correct"],candidate.get("correct"),baseline["expected"],flush=True)
    Path(out).write_text(json.dumps({"scope":o["scope"],"results":results},ensure_ascii=False,indent=2)+"\n")
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("sources");p.add_argument("oracle");p.add_argument("out");a=p.parse_args();main(a.sources,a.oracle,a.out)
