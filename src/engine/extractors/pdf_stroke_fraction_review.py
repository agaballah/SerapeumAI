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



def _similar_digit_shape(a,b,source_mark=False):
    """Same stroke topology under uniform scale and slight source rotation.

    Not a font classifier: the comparison is only to observed same-page
    evidence; all source occurrences and conflicting OCR remain recorded.
    """
    if not a or not b or len(a)!=len(b) or any(x[0]!=y[0] or x[3]!=y[3] for x,y in zip(a,b)):return False
    def normalized(q):
        cx=sum(x[1] for x in q)/len(q);cy=sum(x[2] for x in q)/len(q)
        pts=[(x[1]-cx,x[2]-cy) for x in q];norm=max(math.hypot(*x) for x in pts)
        return [(x/norm,y/norm) for x,y in pts] if norm else []
    A,B=normalized(a),normalized(b)
    if not A or not B:return False
    dot=sum(x*u+y*v for (x,y),(u,v) in zip(A,B));cross=sum(x*v-y*u for (x,y),(u,v) in zip(A,B))
    angle=math.atan2(cross,dot)
    if abs(angle)>.12:return False
    c,s=math.cos(angle),math.sin(angle)
    error=max(math.hypot(c*x-s*y-u,s*x+c*y-v) for (x,y),(u,v) in zip(A,B))
    if not source_mark:return error<=.04
    # For small repeated unit marks, use source-point absolute precision.
    # Do not scale a different-sized mark into an apparent match.
    def radius(q):
        x=sum(z[1] for z in q)/len(q);y=sum(z[2] for z in q)/len(q)
        return max(math.hypot(z[1]-x,z[2]-y) for z in q)
    ra,rb=radius(a),radius(b)
    return abs(ra-rb)<=.12 and error*max(ra,rb)<=.12

def supplement(metadata,projected,im,scale,batch,lang):
    byid={p["source_occurrence"]:p for p in projected["paths"]}
    # Trace repeated unit mark geometry to independent, primary OCR observed
    # integer dimensions in this very page. Do not use an assumed font map.
    quote_examples=[];digit_anchors=[]
    for m in metadata:
        if m["rotation_degrees"]!=0:continue
        raw=m.get("raw_text","")
        if not m["shaft"].get("geometry_class","").startswith("BASE_STOPPED_TRIANGLE") or not re.fullmatch(r'\d+\s*["”]',raw):continue
        ids=m["source_path_occurrences"]
        if len(ids)!=len(re.match(r"\d+",raw)[0])+2:continue
        a,b=(_shape(byid[i]) for i in ids[-2:])
        if _same(a,b):
            quote_examples.append((ids[-2:],a,b,raw))
            for id,digit in zip(ids[:-2],re.match(r"\d+",raw)[0]):
                sh=_shape(byid[id])
                if sh:digit_anchors.append((id,digit,sh,"FULL_LABEL_OCR"))
    crops=[];pending=[]
    for m in metadata:
        if m["rotation_degrees"]!=0 or not m.get("shaft",{}).get("geometry_class","").startswith("BASE_STOPPED_TRIANGLE"):continue
        ids=m["source_path_occurrences"];paths=[byid[i] for i in ids]
        # Require two independent matching source quote pairs from integers.
        if len(paths)<5:continue
        a,b=(_shape(q) for q in paths[-2:])
        quotes=[v for v in quote_examples if (_same(a,v[1]) or _similar_digit_shape(a,v[1],source_mark=True)) and (_same(b,v[2]) or _similar_digit_shape(b,v[2],source_mark=True)) and (_same(a,b) or _similar_digit_shape(a,b,source_mark=True))]
        if len(quotes)<2:continue
        # Exactly one printed rising diagonal between bounded numerator and
        # denominator paths, with source positions in the displayed crop.
        boxes=[g["oriented_crop_bbox_px"] for g in m["glyph_paths"]]
        slashes=[]
        for i,q in enumerate(paths[:-2]):
            seq=q["points"]
            if len(seq)==2 and seq[1][1]==0 and 1<=i<len(paths)-3:
                dx=seq[1][2]-seq[0][2];dy=seq[1][3]-seq[0][3]
                if dx*dy>0 and .3<=abs(dx/dy)<=2.0 and 1<=abs(dx)<=12 and 1<=abs(dy)<=12:slashes.append(i)
        if len(slashes)!=1:continue
        k=slashes[0];slash=boxes[k];px=2*scale
        # Fraction parts are smaller glyphs arranged above and below the
        # source slash midpoint. Whole-number glyphs, if present, precede
        # them at the larger full-height baseline. No assumed digit count.
        def center(g):return [(g[0]+g[2])/2,(g[1]+g[3])/2]
        mid=center(slash);sh=slash[3]-slash[1]
        denominator=boxes[k+1:-2]
        if not 1<=len(denominator)<=3:continue
        if any(center(d)[1]<=mid[1]+.08*sh or d[3]-d[1]>.85*sh or d[3]-d[1]<.35*sh for d in denominator):continue
        if any(abs(center(d)[1]-center(denominator[0])[1])>.22*sh for d in denominator):continue
        if any(center(y)[0]<=center(x)[0] for x,y in zip(denominator,denominator[1:])):continue
        nstart=k
        while nstart>0:
            n=boxes[nstart-1]
            if not (center(n)[1]<mid[1]-.08*sh and .35*sh<=n[3]-n[1]<=.85*sh):break
            nstart-=1
        numerator=boxes[nstart:k]
        if not 1<=len(numerator)<=3:continue
        if any(abs(center(n)[1]-center(numerator[-1])[1])>.22*sh for n in numerator):continue
        if any(center(y)[0]<=center(x)[0] for x,y in zip(numerator,numerator[1:])):continue
        n,d=numerator[-1],denominator[0]
        if not (center(n)[0]<center(d)[0] and n[0]<=slash[0]+px<=n[2]+1.5*px and denominator[-1][2]>=slash[2]-1.5*px):continue
        whole=boxes[:nstart]
        if len(whole)>5 or any(q[2]>=numerator[0][0]+.25*px or q[3]-q[1]<.80*sh for q in whole):continue
        indices=[*range(k),*range(k+1,len(paths)-2)]
        if len(crops)+len(indices)>120:break
        # Individual source glyph pixel crops, no reconstructed typography.
        start=len(crops)
        for j in indices:
            g=boxes[j];bounds=m["source_bbox_px"]
            pbox=[max(0,math.floor(g[0]/2+bounds[0])-2),max(0,math.floor(g[1]/2+bounds[1])-2),
                min(im.width,math.ceil(g[2]/2+bounds[0])+2),min(im.height,math.ceil(g[3]/2+bounds[1])+2)]
            c=im.crop(pbox);c=c.resize((3*c.width,3*c.height),Image.Resampling.BICUBIC)
            crops.append(c)
        # The full-label OCR may have dropped the visible fraction. Do not
        # retain an integer-only candidate when explicit fraction topology
        # is present. A complete competing label must remain an ambiguity.
        primary=m.pop("structured_review_candidate",None)
        if primary:m["primary_structured_review_candidate"]=primary
        pending.append((m,start,len(crops),k,nstart,indices,quotes))
    if not crops:return
    outputs,receipt=batch(crops,lang)
    alternate,alt_receipt=batch(crops,lang,psm=10,digits_only=True)
    # Independent, consistent glyph OCR within a different source label
    # is secondary corroboration; a full literal is a stronger anchor.
    repeated=[]
    for m,start,end,k,nstart,indices,quotes in pending:
        for j,words,alt in zip(indices,outputs[start:end],alternate[start:end]):
            x=" ".join(t["text"] for t in words);y=" ".join(t["text"] for t in alt)
            if x.rstrip(".")==y and re.fullmatch("[0-9]",y):
                id=m["source_path_occurrences"][j];sh=_shape(byid[id])
                if sh:
                    strong={a[1] for a in digit_anchors if a[0]!=id and _similar_digit_shape(sh,a[2])}
                    if not strong or strong=={y}:repeated.append((id,y,sh,m["shaft_index"]))
    for m,start,end,k,nstart,indices,quotes in pending:
        observed=[" ".join(t["text"] for t in words) for words in outputs[start:end]]
        ids=m["source_path_occurrences"]
        alternates=[" ".join(t["text"] for t in words) for words in alternate[start:end]]
        m["fraction_component_ocr"]={"source_occurrences":[ids[j] for j in indices],"raw_components":observed,"tsv_sha256":receipt,"digit_constrained_components":alternates,"digit_constrained_tsv_sha256":alt_receipt,
            "crop_rgb_sha256":[hashlib.sha256(c.tobytes()).hexdigest() for c in crops[start:end]],
            "slash_source_occurrence":ids[k],"repeated_unit_source_occurrences":ids[-2:],
            "unit_comparison_observations":[{"source_occurrences":v[0],"raw_ocr":v[3]} for v in quotes]}
        resolved=[];receipts=[]
        for j,primary,alt in zip(indices,observed,alternates):
            id=ids[j];sh=_shape(byid[id])
            anchors=[v for v in digit_anchors if v[0]!=id and _similar_digit_shape(sh,v[2])]
            matches={q[1] for q in anchors}
            peers=[q for q in repeated if q[3]!=m["shaft_index"] and q[0]!=id and _similar_digit_shape(sh,q[2])]
            peer_values={q[1] for q in peers}
            # Strong full-label source match can disambiguate OCR (including
            # 3/5 confusion); competing strong anchors require HOLD.
            value=None;basis=None
            if len(matches)==1:
                value=next(iter(matches));basis="REPEATED_SOURCE_GLYPH_WITH_FULL_LITERAL"
            elif not matches and primary==alt and re.fullmatch("[0-9]",primary) and (not peer_values or peer_values=={primary}):
                value=primary;basis="CONSISTENT_COMPONENT_OCR"
            elif not matches and len(peer_values)==1:
                v=next(iter(peer_values))
                if v in (primary,alt) or primary.rstrip(".")==v or (len({q[3] for q in peers})>=2 and not re.fullmatch("[0-9]",primary) and not re.fullmatch("[0-9]",alt)):
                    value=v;basis="MATCHING_OTHER_COMPONENT_SOURCE_GLYPH"
            receipts.append({"source_occurrence":id,"primary":primary,"constrained":alt,"resolved":value,"basis":basis,
                "full_literal_source_occurrences":[q[0] for q in anchors],"peer_source_occurrences":[q[0] for q in peers]})
            resolved.append(value)
        m["fraction_component_ocr"]["resolution_review"]=receipts
        if any(x is None for x in resolved):continue
        whole="".join(resolved[:nstart]);num="".join(resolved[nstart:k]);den="".join(resolved[k:])
        if int(den)==0 or int(num)>=int(den):continue
        literal=(whole+" " if whole else "")+num+"/"+den+'"'
        raw=m["raw_text"].strip()
        if whole and re.fullmatch(r"\d+",raw) and len(raw)==len(whole) and raw!=whole:
            m["fraction_review_conflict"]={"primary":raw,"component":literal}
            continue
        primary=m.get("primary_structured_review_candidate") or {}
        if "/" in primary.get("literal","") and primary["literal"]!=literal:
            m["fraction_review_conflict"]={"primary":primary["literal"],"component":literal}
            continue
        if primary and "/" not in primary["literal"] and primary["literal"].rstrip('"').strip()!=whole:
            m["fraction_review_conflict"]={"primary":primary["literal"],"component":literal}
            continue
        m["structured_review_candidate"]={"literal":literal,
            "basis":"SOURCE_SLASH_COMPONENT_OCR_AND_REPEATED_UNIT_MARK_REVIEW","authority":"OCR_REVIEW_ONLY","original_ocr":m["raw_text"]}
