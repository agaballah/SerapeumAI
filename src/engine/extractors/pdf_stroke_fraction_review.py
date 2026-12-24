"""Bounded review of visible slash fractions from actual stroke glyph regions.

The primary OCR result stays unchanged. Component OCR and reused quote-shaped
source paths are separate review evidence, never native text or numeric facts.
"""
import math
import hashlib
import re
from PIL import Image


def _shape(path):
    seq=path["points"]
    if len(seq)<3 or len(seq)>80 or not path.get("stroke") or path.get("fill_mode"):return None
    x=min(q[2] for q in seq);y=min(q[3] for q in seq)
    return [(q[1],q[2]-x,q[3]-y,bool(q[4])) for q in seq]


def _same(a,b):
    return bool(a and b and len(a)==len(b) and all(x[0]==y[0] and x[3]==y[3] and math.dist(x[1:3],y[1:3])<=.12 for x,y in zip(a,b)))


def supplement(metadata,projected,im,scale,batch,lang):
    byid={p["source_occurrence"]:p for p in projected["paths"]}
    # Trace repeated unit mark geometry to independent, primary OCR observed
    # integer dimensions in this very page. Do not use an assumed font map.
    quote_examples=[]
    for m in metadata:
        if m["rotation_degrees"]!=0:continue
        raw=m.get("raw_text","")
        if not m["shaft"].get("geometry_class","").startswith("BASE_STOPPED_TRIANGLE") or not re.fullmatch(r'\d+\s*["”]',raw):continue
        ids=m["source_path_occurrences"]
        if len(ids)!=len(re.match(r"\d+",raw)[0])+2:continue
        a,b=(_shape(byid[i]) for i in ids[-2:])
        if _same(a,b):quote_examples.append((ids[-2:],a,b,raw))
    crops=[];pending=[]
    for m in metadata:
        if m["rotation_degrees"]!=0 or not m.get("shaft",{}).get("geometry_class","").startswith("BASE_STOPPED_TRIANGLE"):continue
        ids=m["source_path_occurrences"];paths=[byid[i] for i in ids]
        # Require two independent matching source quote pairs from integers.
        if len(paths)<6:continue
        a,b=(_shape(q) for q in paths[-2:])
        quotes=[v for v in quote_examples if _same(a,v[1]) and _same(b,v[2])]
        if len(quotes)<2:continue
        # Exactly one printed rising diagonal between bounded numerator and
        # denominator paths, with source positions in the displayed crop.
        boxes=[g["oriented_crop_bbox_px"] for g in m["glyph_paths"]]
        slashes=[]
        for i,q in enumerate(paths[:-2]):
            seq=q["points"]
            if len(seq)==2 and seq[1][1]==0 and i>=2 and i==len(paths)-4:
                dx=seq[1][2]-seq[0][2];dy=seq[1][3]-seq[0][3]
                if dx*dy>0 and .3<=abs(dx/dy)<=2.0 and 1<=abs(dx)<=12 and 1<=abs(dy)<=12:slashes.append(i)
        if len(slashes)!=1:continue
        k=slashes[0];n,d=boxes[k-1],boxes[k+1];slash=boxes[k]
        px=2*scale
        if not (n[0]<d[0] and (n[1]+n[3])/2<(d[1]+d[3])/2 and
                n[0]<=slash[0]+px<=n[2]+1.5*px and d[2]>=slash[2]-1.5*px):continue
        whole=boxes[:k-1]
        if not whole or any(q[2]>=n[0]+.25*px for q in whole):continue
        if len(crops)+k+1>120:break
        # Individual source glyph pixel crops, no reconstructed typography.
        start=len(crops)
        for j in [*range(k-1),k-1,k+1]:
            g=boxes[j];bounds=m["source_bbox_px"]
            px=[max(0,math.floor(g[0]/2+bounds[0])-2),max(0,math.floor(g[1]/2+bounds[1])-2),
                min(im.width,math.ceil(g[2]/2+bounds[0])+2),min(im.height,math.ceil(g[3]/2+bounds[1])+2)]
            c=im.crop(px);c=c.resize((3*c.width,3*c.height),Image.Resampling.BICUBIC)
            crops.append(c)
        # The full-label OCR may have dropped the visible fraction. Do not
        # retain an integer-only candidate when explicit fraction topology
        # is present. A complete competing label must remain an ambiguity.
        primary=m.pop("structured_review_candidate",None)
        if primary:m["primary_structured_review_candidate"]=primary
        pending.append((m,start,len(crops),k,quotes))
    if not crops:return
    outputs,receipt=batch(crops,lang)
    for m,start,end,k,quotes in pending:
        observed=[" ".join(t["text"] for t in words) for words in outputs[start:end]]
        ids=m["source_path_occurrences"]
        m["fraction_component_ocr"]={"source_occurrences":[*ids[:k],ids[k+1]],"raw_components":observed,"tsv_sha256":receipt,
            "crop_rgb_sha256":[hashlib.sha256(c.tobytes()).hexdigest() for c in crops[start:end]],
            "slash_source_occurrence":ids[k],"repeated_unit_source_occurrences":ids[-2:],
            "unit_comparison_observations":[{"source_occurrences":v[0],"raw_ocr":v[3]} for v in quotes]}
        if not all(re.fullmatch("[0-9]",v) for v in observed):continue
        num,den=observed[-2:]
        if int(den)==0 or int(num)>=int(den):continue
        literal="".join(observed[:-2])+" "+num+"/"+den+'"'
        primary=m.get("primary_structured_review_candidate") or {}
        if "/" in primary.get("literal","") and primary["literal"]!=literal:
            m["fraction_review_conflict"]={"primary":primary["literal"],"component":literal}
            continue
        if primary and "/" not in primary["literal"] and primary["literal"].rstrip('"').strip()!="".join(observed[:-2]):
            m["fraction_review_conflict"]={"primary":primary["literal"],"component":literal}
            continue
        m["structured_review_candidate"]={"literal":literal,
            "basis":"SOURCE_SLASH_COMPONENT_OCR_AND_REPEATED_UNIT_MARK_REVIEW","authority":"OCR_REVIEW_ONLY","original_ocr":m["raw_text"]}
