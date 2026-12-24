"""Source-pixel ruled-table observations; cell OCR/glyph hypotheses never certify facts."""
from __future__ import annotations
import hashlib
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

ARABIC_MODEL_SHA = 'c1192e632d0baa9146ae5b756a0e635e3dc63c1733737ebfd1629e87144e9295'
FONT_PINS = {
    'DejaVuSans.ttf': '57f73e11f51999432bf7ab22ce55b6f945d5eca1bf824404cfa9ec2e3718c84e',
    'NotoKufiArabic-Regular.ttf': 'befb9d07506942ba2a7e0e85c65a24a76792c937d812bc80f1095d0f660cf330',
    'NotoNaskhArabic-Regular.ttf': '8c67eaa2f0086872628fc3f7f760386f83c8be5c5e9a1ba3a38891237b2ac7cb',
    'NotoSansArabic-Regular.ttf': '504d7407d86875acf7d04dfaa0fd7524d0b8797723bc4aa18022f29db25b0b6e',
}
MAX_CELLS=256
MAX_LINES=1024
MAX_GRID_PIXELS=8_000_000
MAX_LINE_COMPONENTS=8


def _verified_file(path, expected, limit):
    p=Path(path)
    if not p.is_file() or p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&0x400 or p.stat().st_size>limit:
        raise ValueError('Table candidate asset unavailable')
    if hashlib.sha256(p.read_bytes()).hexdigest()!=expected:raise ValueError('Table candidate asset hash mismatch')
    return p.resolve()


def verified_assets(arabic_model,font_dir):
    base=Path(font_dir)
    if not base.is_dir() or base.is_symlink() or getattr(base.lstat(),'st_file_attributes',0)&0x400:raise ValueError('Table font directory unavailable')
    return _verified_file(arabic_model,ARABIC_MODEL_SHA,32*1024*1024),[_verified_file(base/n,d,8*1024*1024) for n,d in FONT_PINS.items()]


def _segments(gray, axis):
    import cv2
    h,w=gray.shape;length=w if axis=='h' else h;close=max(3,min(15,round(length/180)))
    edges=cv2.Canny(gray,8,24)
    k=(close,1) if axis=='h' else (1,close)
    edges=cv2.morphologyEx(edges,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,k))
    k=(max(15,w//10),1) if axis=='h' else (1,max(15,h//16))
    edges=cv2.morphologyEx(edges,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,k))
    _,_,stats,_=cv2.connectedComponentsWithStats(edges,8);raw=[]
    for x,y,ww,hh,_ in stats[1:]:
        if axis=='h' and ww>=w*.14 and hh<=max(8,h*.008):raw.append([int(y),int(y+hh-1),int(x),int(x+ww-1)])
        if axis=='v' and hh>=h*.08 and ww<=max(8,w*.008):raw.append([int(x),int(x+ww-1),int(y),int(y+hh-1)])
    if len(raw)>1024:raise ValueError('Grid segment budget exceeded')
    tol=max(3,int(min(w,h)*.003));bands=[]
    for a,b,c,d in sorted(raw,key=lambda q:(q[0],q[2])):
        # Only co-linear edge fragments with overlapping or nearly adjacent spans.
        q=next((q for q in bands if a<=q[1]+tol and b>=q[0]-tol and c<=q[3]+tol*3 and d>=q[2]-tol*3),None)
        if q is not None:q[:]=[min(q[0],a),max(q[1],b),min(q[2],c),max(q[3],d)]
        else:bands.append([a,b,c,d])
    return bands,tol


def detect_ruled_grids(gray):
    """Keep only contiguous complete rectangular intersection subgrids."""
    if gray.ndim!=2 or gray.size>MAX_GRID_PIXELS:raise ValueError('Grid pixel budget exceeded')
    hs,tol=_segments(gray,'h');vs,_=_segments(gray,'v');adj=defaultdict(set)
    if len(hs)*len(vs)>100_000:raise ValueError('Grid intersection budget exceeded')
    for i,h in enumerate(hs):
        for j,v in enumerate(vs):
            # Physical edge bands, not rounded centres, must intersect.
            if h[2]-tol<=v[1] and v[0]<=h[3]+tol and v[2]-tol<=h[1] and h[0]<=v[3]+tol:
                adj[('h',i)].add(('v',j));adj[('v',j)].add(('h',i))
    seen=set();grids=[];holds=[];cell_count=0
    for node in adj:
        if node in seen:continue
        stack=[node];seen.add(node);group=[]
        while stack:
            a=stack.pop();group.append(a)
            for b in adj[a]:
                if b not in seen:seen.add(b);stack.append(b)
        hids=sorted((i for k,i in group if k=='h'),key=lambda i:hs[i]);vids=[i for k,i in group if k=='v']
        if len(hids)<3 or len(vids)<3:continue
        cols=sorted(vs[i] for i in vids);runs=[];run=[];excluded=[]
        for i in hids:
            if all(('v',j) in adj[('h',i)] for j in vids):run.append(i)
            else:
                if len(run)>=3:runs.append(run)
                else:excluded.extend(run)
                run=[];excluded.append(i)
        if len(run)>=3:runs.append(run)
        else:excluded.extend(run)
        if excluded:holds.append({'reason':'INCOMPLETE_OR_MERGED_GRID_GEOMETRY','unresolved_horizontal_bands':[hs[i] for i in excluded],'observed_vertical_bands':cols})
        for run in runs:
            rows=[hs[i] for i in run];cell_count+=(len(rows)-1)*(len(cols)-1)
            if cell_count>MAX_CELLS:raise ValueError('Ruled table cell budget exceeded')
            grids.append({'horizontal_bands':rows,'vertical_bands':cols,'intersection_status':'COMPLETE_RECTANGULAR_SUBGRID','cells':[]})
    return {'schema':'raster-ruled-grid/v1','grids':grids,'geometry_holds':holds,'tolerance_px':tol,
            'authority':'SOURCE_GEOMETRY_REVIEW_ONLY'}


def _line_regions(crop):
    import cv2,numpy as np
    gray=cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY);bg=float(np.median(gray));mask=(np.abs(gray.astype(float)-bg)>30).astype('uint8')
    n,labels,stats,_=cv2.connectedComponentsWithStats(mask,8);mask=np.zeros(gray.shape,np.uint8)
    for i,s in enumerate(stats[1:],1):
        x,y,w,h,area=map(int,s)
        if area>=3 and w<gray.shape[1]*.95 and h<gray.shape[0]*.95:mask[labels==i]=1
    ys=np.flatnonzero(np.sum(mask,axis=1)>=2)
    if not len(ys):return []
    spans=[];start=end=int(ys[0]);gap=max(4,min(12,round(gray.shape[0]*.06)))
    for y in ys[1:]:
        y=int(y)
        if y-end>gap:spans.append((start,end+1));start=y
        end=y
    spans.append((start,end+1));out=[]
    for y,Y in spans:
        xx=np.flatnonzero(np.any(mask[y:Y,:],axis=0))
        if not len(xx):continue
        x=max(0,int(xx[0])-4);X=min(gray.shape[1],int(xx[-1])+5);y=max(0,y-4);Y=min(gray.shape[0],Y+4)
        if X>x and Y>y:out.append((x,y,X,Y))
    return out


def _numeric_like(text):
    # This is column eligibility only; no unit/quantity inference.
    value=text.strip()
    if value.startswith('م'):value=value[1:]
    elif value.endswith('م'):value=value[:-1]
    value=value.strip()
    return bool(value) and any(c.isdecimal() for c in value) and all(c.isdecimal() or c in '.,،٫' for c in value)


def _descriptor(mask):
    import cv2,numpy as np
    size=48;h,w=mask.shape;scale=(size-12)/max(h,w);hh=max(1,round(h*scale));ww=max(1,round(w*scale))
    small=cv2.resize(mask.astype(np.float32),(ww,hh),interpolation=cv2.INTER_LINEAR)>.5
    out=np.zeros((size,size),np.uint8);y=(size-hh)//2;x=(size-ww)//2;out[y:y+hh,x:x+ww]=small
    return out,cv2.distanceTransform(1-out,cv2.DIST_L2,3)


def _templates(fonts):
    from PIL import Image,ImageFont,ImageDraw
    import numpy as np
    result=[];chars='٠١٢٣٤٥٦٧٨٩،٫,.-0123456789م'
    for path in fonts:
        font=ImageFont.truetype(str(path),64);glyphs={}
        for ch in chars:
            canvas=Image.new('L',(200,200),255);ImageDraw.Draw(canvas).text((30,20),ch,font=font,fill=0)
            a=np.array(canvas)<180;ys,xs=np.where(a)
            if len(ys):glyphs[ch]=a[min(ys):max(ys)+1,min(xs):max(xs)+1].astype(np.uint8)
        typical=float(np.median([glyphs[ch].shape[0] for ch in '١٢٣٤٦٧٨٩' if ch in glyphs]))
        for ch,m in glyphs.items():
            key=str(unicodedata.decimal(ch)) if ch.isdecimal() else '.' if ch in '،٫,.' else ch
            result.append((key,ch,path.name,_descriptor(m),(m.shape[0]/typical,m.shape[1]/typical)))
    return result


def _components(gray,box):
    import cv2
    x,y,X,Y=box;g=gray[y:Y,x:X]
    if not g.size or g.shape[1]/max(1,g.shape[0])>5:return []
    n,l,stats,_=cv2.connectedComponentsWithStats((g<180).astype('uint8'),8);items=[]
    for i,(xx,yy,ww,hh,area) in enumerate(stats[1:],1):
        if area<2 or hh<2 or ww<1:continue
        items.append((int(x+xx),int(y+yy),int(ww),int(hh),(l[yy:yy+hh,xx:xx+ww]==i).astype('uint8')))
    return sorted(items,key=lambda a:a[0]) if 0<len(items)<=MAX_LINE_COMPONENTS else []


def _glyph_hypotheses(items,reference,templates):
    readings=[];glyphs=[]
    for x,y,w,h,m in items:
        a,adt=_descriptor(m);best={}
        if not a.any():return None
        for key,ch,font,(b,bdt),(th,tw) in templates:
            if not b.any():continue
            chamfer=(bdt[a>0].mean()+adt[b>0].mean())/2/36
            val=float(chamfer+.10*abs(math.log(max(h/reference,.02)/max(th,.02)))+.10*abs(math.log(max(w/reference,.02)/max(tw,.02))))
            if key not in best or val<best[key][0]:best[key]=(val,ch,font)
        ordered=sorted(best.items(),key=lambda z:z[1][0])
        if len(ordered)<2:return None
        one,two=ordered[:2];readings.append(one[0]);glyphs.append({'box_px':[x,y,x+w,y+h],
            'candidates':[{'canonical_symbol':k,'template_character':v[1],'font':v[2],'distance':v[0]} for k,v in ordered[:3]],
            'distance_margin':two[1][0]-one[1][0]})
    visual=''.join(readings);numeric=visual;unit=None
    if numeric.startswith('م'):unit='م';numeric=numeric[1:]
    elif numeric.endswith('م'):unit='م';numeric=numeric[:-1]
    return {'status':'UNVERIFIED_GLYPH_CANDIDATE','visual_order_candidate':visual,
            'normalized_number_candidate':numeric if re.fullmatch(r'-?\d+(?:\.\d+)?',numeric) else None,
            'unit_symbol_candidate':unit,'glyphs':glyphs,'reference_height_px':reference,
            'distance_is_not_certified_confidence':True,'authority':'OCR_REVIEW_ONLY'}


def compare_numeric_readings(raw_values,glyph):
    """Expose agreement and disagreement of candidates, without choosing truth."""
    raw=''.join(raw_values).strip();unit=None
    if raw.startswith('م'):unit='م';raw=raw[1:]
    elif raw.endswith('م'):unit='م';raw=raw[:-1]
    value=''
    for ch in raw:
        if ch.isdecimal():value+=str(unicodedata.decimal(ch))
        elif ch in '.,،٫':value+='.'
        elif ch=='-':value+='-'
        elif ch.isspace() or unicodedata.category(ch)=='Cf':continue
        else:value=None;break
    if value is None or not re.fullmatch(r'-?\d+(?:\.\d+)?',value):value=None
    normalized=glyph.get('normalized_number_candidate');glyph_unit=glyph.get('unit_symbol_candidate')
    if value is None or normalized is None:status='SINGLE_OR_UNPARSED_READING_REVIEW_REQUIRED'
    elif value!=normalized:status='CONFLICT_REVIEW_REQUIRED'
    elif unit!=glyph_unit:status='UNIT_EVIDENCE_DIFFERS_REVIEW_REQUIRED'
    else:status='AGREE_UNVERIFIED'
    margins=[g['distance_margin'] for g in glyph.get('glyphs',[]) if type(g.get('distance_margin')) in (int,float) and math.isfinite(g['distance_margin'])]
    return {'schema':'numeric-candidate-comparison/v1','status':status,'ocr_normalized_number_candidate':value,'ocr_unit_symbol_candidate':unit,
            'glyph_normalized_number_candidate':normalized,'glyph_unit_symbol_candidate':glyph_unit,
            'minimum_template_distance_margin':min(margins) if margins else None,'authority':'OCR_REVIEW_ONLY','can_govern_truth':False}


def extract_table_candidates(bgr,arabic_model,font_dir,recognizer_factory):
    """Raw cell line candidates and independent numeral-shape alternatives; no facts."""
    import cv2,numpy as np
    model,fonts=verified_assets(arabic_model,font_dir);gray=cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY)
    geometry=detect_ruled_grids(gray)
    if not geometry['grids']:return {**geometry,'status':'NO_COMPLETE_GRID','authority':'OCR_REVIEW_ONLY'}
    engine=recognizer_factory(model);templates=_templates(fonts);line_count=0
    for grid in geometry['grids']:
        rows=grid['horizontal_bands'];cols=grid['vertical_bands'];cells=grid['cells']
        for i,(top,bottom) in enumerate(zip(rows,rows[1:]),1):
            for j,(left,right) in enumerate(zip(cols,cols[1:]),1):
                x,y,X,Y=left[1]+2,top[1]+2,right[0]-1,bottom[0]-1
                if X-x<8 or Y-y<8:
                    geometry['geometry_holds'].append({'reason':'CELL_INTERIOR_TOO_SMALL','row':i,'col':j,'box_px':[x,y,X,Y]});continue
                cell={'row':i,'col':j,'box_px':[x,y,X,Y],'lines':[]};cells.append(cell);crop=bgr[y:Y,x:X]
                for xx,yy,XX,YY in _line_regions(crop):
                    line_count+=1
                    if line_count>MAX_LINES:raise ValueError('Table line budget exceeded')
                    r=engine(crop[yy:YY,xx:XX],use_det=False,use_cls=False,use_rec=True)
                    texts=[str(t) for t in (r.txts or [])];scores=[float(v) for v in (r.scores or [])]
                    if len(texts)>1 or len(texts)!=len(scores) or any(len(t)>4096 for t in texts) or any(not math.isfinite(v) or not 0<=v<=1 for v in scores):raise ValueError('Table OCR line response invalid')
                    cell['lines'].append({'source_box_px':[x+xx,y+yy,x+XX,y+YY],'raw_text_candidates':texts,'confidence_raw':scores,'authority':'OCR_REVIEW_ONLY'})
        column_reads=defaultdict(list)
        for q in cells:
            if len(q['lines'])==1:column_reads[q['col']].append(_numeric_like(''.join(q['lines'][0]['raw_text_candidates'])))
        eligible={col for col,v in column_reads.items() if len(v)>=3 and sum(v)>=3 and sum(v)/len(v)>=.6}
        grid['numeric_column_candidates']=[{'col':col,'numeric_line_readings':sum(column_reads[col]),'single_line_cells':len(column_reads[col]),'authority':'OCR_REVIEW_ONLY'} for col in sorted(eligible)]
        groups=[];heights=[]
        for q in cells:
            if q['col'] not in eligible or len(q['lines'])!=1:continue
            line=q['lines'][0];items=_components(gray,line['source_box_px'])
            if items:
                groups.append((line,items));heights.extend(v[3] for v in items if v[3]>v[2]*.8 and v[3]>=5)
        if heights:
            reference=float(np.median(heights))
            for line,items in groups:
                glyph=_glyph_hypotheses(items,reference,templates)
                line['numeric_glyph_candidate']=glyph
                if glyph is not None:line['numeric_candidate_comparison']=compare_numeric_readings(line['raw_text_candidates'],glyph)
    verified_assets(arabic_model,font_dir)
    return {**geometry,'status':'UNVERIFIED_TABLE_CANDIDATES','arabic_recognition_model_sha256':ARABIC_MODEL_SHA,
            'font_sha256':FONT_PINS,'authority':'OCR_REVIEW_ONLY','comparison_schema':'numeric-candidate-comparison/v1','combination_rule':'KEEP_INDEPENDENT_READINGS_NO_TRUTH_PROMOTION'}


def validate_table_receipt(received,width,height):
    """Parent-side strict table candidate envelope; reject authority/geometry drift."""
    if not isinstance(received,dict) or received.get('authority')!='OCR_REVIEW_ONLY' or received.get('status') not in ('UNAVAILABLE','NO_COMPLETE_GRID','UNVERIFIED_TABLE_CANDIDATES'):
        raise ValueError('Table receipt authority or status invalid')
    if received['status']=='UNAVAILABLE':return
    if received.get('schema')!='raster-ruled-grid/v1' or not isinstance(received.get('grids'),list) or not isinstance(received.get('geometry_holds'),list):raise ValueError('Table geometry envelope invalid')
    if received['status']=='NO_COMPLETE_GRID' and received['grids']:raise ValueError('Unexpected table grid')
    if received['status']=='UNVERIFIED_TABLE_CANDIDATES' and (received.get('arabic_recognition_model_sha256')!=ARABIC_MODEL_SHA or received.get('font_sha256')!=FONT_PINS):raise ValueError('Table asset provenance mismatch')
    def in_box(box,parent):
        return isinstance(box,list) and len(box)==4 and all(type(v)is int for v in box) and parent[0]<=box[0]<box[2]<=parent[2] and parent[1]<=box[1]<box[3]<=parent[3]
    count=lines=0
    for grid in received['grids']:
        if not isinstance(grid,dict):raise ValueError('Table grid invalid')
        if grid.get('intersection_status')!='COMPLETE_RECTANGULAR_SUBGRID' or not isinstance(grid.get('cells'),list):raise ValueError('Unqualified table grid')
        rows=grid.get('horizontal_bands');cols=grid.get('vertical_bands')
        if not isinstance(rows,list) or not isinstance(cols,list) or len(rows)<3 or len(cols)<3:raise ValueError('Table line geometry invalid')
        for bands,axis_limit,span_limit in ((rows,height,width),(cols,width,height)):
            for band in bands:
                if not isinstance(band,list) or len(band)!=4 or not all(type(v)is int for v in band) or not 0<=band[0]<=band[1]<axis_limit or not 0<=band[2]<band[3]<span_limit:raise ValueError('Grid band out of bounds')
        seen=set()
        for cell in grid['cells']:
            count+=1;i,j=cell.get('row'),cell.get('col');box=cell.get('box_px')
            if type(i)is not int or type(j)is not int or not 1<=i<len(rows) or not 1<=j<len(cols) or (i,j) in seen:raise ValueError('Cell coordinate identity invalid')
            seen.add((i,j));expected=[cols[j-1][1]+2,rows[i-1][1]+2,cols[j][0]-1,rows[i][0]-1]
            if expected!=box or not in_box(box,[0,0,width,height]) or not isinstance(cell.get('lines'),list):raise ValueError('Cell source box mismatch')
            for line in cell['lines']:
                lines+=1;lb=line.get('source_box_px')
                if line.get('authority')!='OCR_REVIEW_ONLY' or not in_box(lb,box):raise ValueError('Table line source box invalid')
                texts=line.get('raw_text_candidates');scores=line.get('confidence_raw')
                if not isinstance(texts,list) or not isinstance(scores,list) or len(texts)!=len(scores) or len(texts)>1 or any(not isinstance(t,str) or len(t)>4096 for t in texts) or any(type(v) not in (float,int) or not math.isfinite(v) or not 0<=v<=1 for v in scores):raise ValueError('Table line candidate invalid')
                glyph=line.get('numeric_glyph_candidate')
                if glyph is not None:
                    if glyph.get('authority')!='OCR_REVIEW_ONLY' or glyph.get('distance_is_not_certified_confidence') is not True or not isinstance(glyph.get('glyphs'),list) or len(glyph['glyphs'])>MAX_LINE_COMPONENTS:raise ValueError('Glyph candidate authority invalid')
                    visual=[]
                    for item in glyph['glyphs']:
                        if not isinstance(item,dict):raise ValueError('Glyph item invalid')
                        if not in_box(item.get('box_px'),lb) or not isinstance(item.get('candidates'),list) or not 2<=len(item['candidates'])<=3:raise ValueError('Glyph source box invalid')
                        for hypothesis in item['candidates']:
                            if not isinstance(hypothesis,dict) or hypothesis.get('font') not in FONT_PINS or hypothesis.get('canonical_symbol') not in '0123456789.-م' or len(hypothesis['canonical_symbol'])!=1 or type(hypothesis.get('distance')) not in (int,float) or not math.isfinite(hypothesis['distance']) or hypothesis['distance']<0:raise ValueError('Glyph provenance invalid')
                        visual.append(item['candidates'][0]['canonical_symbol'])
                    visual=''.join(visual);numeric=visual;unit=None
                    if numeric.startswith('م'):unit='م';numeric=numeric[1:]
                    elif numeric.endswith('م'):unit='م';numeric=numeric[:-1]
                    normalized=numeric if re.fullmatch(r'-?\d+(?:\.\d+)?',numeric) else None
                    if glyph.get('visual_order_candidate')!=visual or glyph.get('normalized_number_candidate')!=normalized or glyph.get('unit_symbol_candidate')!=unit:raise ValueError('Glyph candidate normalization mismatch')
                    if received.get('comparison_schema')=='numeric-candidate-comparison/v1' and line.get('numeric_candidate_comparison')!=compare_numeric_readings(texts,glyph):raise ValueError('Numeric candidate comparison mismatch')
    if count>MAX_CELLS or lines>MAX_LINES:raise ValueError('Table receipt budget exceeded')
