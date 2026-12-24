"""Deterministic source-only numeric glyph hypotheses, never OCR truth.

Reuse the pinned font inventory and ruled-grid discovery. Script alternatives
and baseline-relative dot positions are retained separately (Arabic ٥ vs
Latin 0, or ٠ vs decimal dot). No learned model or source-font copying.
"""
import hashlib,math,os,re,sys,unicodedata
from pathlib import Path
from .raster_table_candidates import FONT_PINS, _verified_file, detect_ruled_grids, _descriptor, _line_regions

MAX_PIXELS=12_000_000
MAX_CELLS=256
MAX_ROWS=512


def _templates(fonts,script):
    import numpy as np
    from PIL import Image,ImageFont,ImageDraw
    digits='٠١٢٣٤٥٦٧٨٩' if script=='ARABIC_INDIC' else '0123456789'
    out=[]
    for path in fonts:
        font=ImageFont.truetype(str(path),64);glyphs={}
        for ch in digits+'،٫,.x×()−-':
            image=Image.new('L',(200,200),255);ImageDraw.Draw(image).text((30,20),ch,font=font,fill=0)
            a=np.array(image)<180;ys,xs=np.where(a)
            if len(ys):glyphs[ch]=(a[ys.min():ys.max()+1,xs.min():xs.max()+1].astype('uint8'),int(ys.max())+1)
        typical=[glyphs[ch] for ch in digits[1:] if ch in glyphs]
        if len(typical)<9:continue
        h=float(np.median([a.shape[0] for a,_ in typical]));baseline=float(np.median([end for _,end in typical]))
        for ch,(a,end) in glyphs.items():
            key=str(unicodedata.decimal(ch)) if ch.isdecimal() else '.' if ch in '،٫,.' else 'x' if ch in 'x×' else '-' if ch in '−-' else ch
            out.append((key,ch,path.name,_descriptor(a),(a.shape[0]/h,a.shape[1]/h,(baseline-end)/h)))
    return out


def _read(components,templates,script):
    import numpy as np
    if not 1<=len(components)<=12:return None
    hmax=max(q[3] for q in components);tall=[q for q in components if q[3]>=max(5,hmax*.65)]
    if not tall:return None
    h=float(np.median([q[3] for q in tall]));base=float(np.median([q[1]+q[3] for q in tall]));glyphs=[]
    for x,y,w,hh,a in components:
        u,udt=_descriptor(a);best={}
        if not u.any():return None
        for key,ch,font,(v,vdt),(th,tw,dy) in templates:
            if not v.any():continue
            d=float((vdt[u>0].mean()+udt[v>0].mean())/72+.10*abs(math.log(max(hh/h,.02)/max(th,.02)))+.10*abs(math.log(max(w/h,.02)/max(tw,.02)))+.6*abs((base-(y+hh))/h-dy))
            if key not in best or d<best[key][0]:best[key]=(d,ch,font)
        order=sorted(best.items(),key=lambda q:q[1][0])[:3]
        if len(order)<2:return None
        glyphs.append({'box_px':[x,y,x+w,y+hh],'candidates':[{'symbol':k,'template':v[1],'font':v[2],'distance':v[0]} for k,v in order]})
    visual=''.join(q['candidates'][0]['symbol'] for q in glyphs)
    if not re.fullmatch(r'(?:-?\d+(?:\.\d+)?(?:x\d+(?:\.\d+)?){0,2}|\(\d+\))',visual):return None
    worst=max(q['candidates'][0]['distance'] for q in glyphs)
    if worst>.22:return None
    margin=min(q['candidates'][1]['distance']-q['candidates'][0]['distance'] for q in glyphs)
    return {'script':script,'visual_order_candidate':visual,'glyphs':glyphs,'worst_template_distance':worst,'min_within_script_margin':margin,
            'status':'AMBIGUOUS_SHAPE_REVIEW' if margin<.02 else 'UNVERIFIED_SHAPE_REVIEW','reference_height_px':h,'baseline_px':base}


def _parts(gray,box):
    import cv2,numpy as np
    x,y,X,Y=box;crop=gray[y:Y,x:X]
    if not crop.size:return []
    threshold=min(170,float(np.median(crop))-45)
    n,labels,stats,_=cv2.connectedComponentsWithStats((crop<threshold).astype('uint8'),8);co=[]
    if n>128:return []
    for i,(xx,yy,w,h,a) in enumerate(stats[1:],1):
        if a>=2 and h>=2 and w>=1:co.append((int(x+xx),int(y+yy),int(w),int(h),(labels[yy:yy+h,xx:xx+w]==i).astype('uint8')))
    return sorted(co,key=lambda q:(q[0],q[1]))


def _split_cell(gray,b,depth=0):
    """Split only a thin observed divider crossing the entire cell interior."""
    import numpy as np
    x,y,X,Y=b;part=gray[y:Y,x:X]
    if depth>=4 or not part.size:return [b]
    for axis in (0,1):
        idx=np.flatnonzero((part<100).mean(axis=axis)>.95)
        for g in np.split(idx,np.flatnonzero(np.diff(idx)>1)+1):
            if not len(g):continue
            lo,hi=int(g[0]),int(g[-1])+1;size=part.shape[1 if axis==0 else 0]
            if lo<12 or size-hi<12 or hi-lo>max(5,round(size*.025)):continue
            b1,b2=([x,y,x+lo-2,Y],[x+hi+2,y,X,Y]) if axis==0 else ([x,y,X,y+lo-2],[x,y+hi+2,X,Y])
            if all(q[2]-q[0]>=8 and q[3]-q[1]>=8 for q in [b1,b2]):return _split_cell(gray,b1,depth+1)+_split_cell(gray,b2,depth+1)
    return [b]


def _white_separator_cells(bgr):
    """Filled-color rectangular table with observable white separators.

    Deskewed geometry proposes conservative *original* source pixel boxes;
    the glyph reader receives original pixels, not the warped image.
    """
    import cv2,numpy as np
    H,W=bgr.shape[:2];hsv=cv2.cvtColor(bgr,cv2.COLOR_BGR2HSV);mask=((hsv[:,:,1]>=12)&(hsv[:,:,2]>=50)).astype('uint8')
    mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((4,4),np.uint8));mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((9,9),np.uint8))
    n,_,stats,_=cv2.connectedComponentsWithStats(mask,8);cells=[]
    for xx,yy,ww,hh,area in stats[1:]:
        x,y,w,h=map(int,(xx,yy,ww,hh))
        if w<max(150,W*.12) or h<100 or area/(w*h)<.5 or w*h>4_000_000:continue
        crop=bgr[y:y+h,x:x+w];e=cv2.Canny(cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY),25,70)
        lines=cv2.HoughLinesP(e,1,np.pi/1800,60,minLineLength=round(.6*w),maxLineGap=10)
        if lines is None:continue
        angles=[math.degrees(math.atan2(Y-Y0,X-X0)) for X0,Y0,X,Y in lines[:,0] if X>X0 and abs(math.degrees(math.atan2(Y-Y0,X-X0)))<2]
        if len(angles)<3:continue
        angle=float(np.median(angles))
        if max(abs(a-angle) for a in angles)>.6:continue
        matrix=cv2.getRotationMatrix2D((w/2,h/2),angle,1);inverse=cv2.invertAffineTransform(matrix)
        rotated=cv2.warpAffine(crop,matrix,(w,h),borderValue=(255,255,255));hsv2=cv2.cvtColor(rotated,cv2.COLOR_BGR2HSV);white=(hsv2[:,:,1]<24)&(hsv2[:,:,2]>230)
        def bands(axis,threshold,size):
            ix=np.flatnonzero(white.mean(axis=axis)>=threshold);g=[(int(a[0]),int(a[-1])) for a in np.split(ix,np.flatnonzero(np.diff(ix)>1)+1) if len(a) and len(a)<=max(6,size*.025)]
            return g if len(g)>=3 and g[0][0]<=3 and g[-1][1]>=size-4 else []
        rows=bands(1,.96,h);cols=bands(0,.70,w)
        if not rows or not cols:continue
        for a,b in zip(rows,rows[1:]):
            for c,d in zip(cols,cols[1:]):
                if b[0]-a[1]<14 or d[0]-c[1]<14:continue
                poly=cv2.transform(np.array([[[c[1]+2,a[1]+2],[d[0]-2,a[1]+2],[d[0]-2,b[0]-2],[c[1]+2,b[0]-2]]],np.float32),inverse)[0]+[x,y]
                X0,Y0=np.ceil([max(poly[0,0],poly[3,0]),max(poly[0,1],poly[1,1])]).astype(int);X1,Y1=np.floor([min(poly[1,0],poly[2,0]),min(poly[2,1],poly[3,1])]).astype(int)
                box=list(map(int,(X0,Y0,X1,Y1)))
                if 0<=box[0]<box[2]<=W and 0<=box[1]<box[3]<=H:cells.append((box,'COLOR_WHITE_SEPARATOR',round(angle,5)))
    return cells


def extract_numeric_glyph_review(image,fonts):
    import cv2,numpy as np
    if image.mode!='RGB' or not 0<image.width*image.height<=MAX_PIXELS:raise ValueError('Numeric glyph pixel budget')
    bgr=cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR);gray=cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY);H,W=gray.shape
    factor=min(1.,math.sqrt(4_000_000/(W*H)));small=cv2.resize(gray,(round(W*factor),round(H*factor))) if factor<1 else gray
    geom=detect_ruled_grids(small);cells=[]
    for grid in geom['grids']:
        for a,b in zip(grid['horizontal_bands'],grid['horizontal_bands'][1:]):
            for c,d in zip(grid['vertical_bands'],grid['vertical_bands'][1:]):
                box=[round((c[1]+2)*W/small.shape[1]),round((a[1]+2)*H/small.shape[0]),round((d[0]-1)*W/small.shape[1]),round((b[0]-1)*H/small.shape[0])]
                cells.extend((q,'RULED_GRID',0.) for q in _split_cell(gray,box))
    if not cells:cells=_white_separator_cells(bgr)
    if len(cells)>MAX_CELLS:raise ValueError('Numeric glyph cell budget')
    templates={s:_templates(fonts,s) for s in ('ARABIC_INDIC','LATIN')};rows=[]
    for (x,y,X,Y),geometry,angle in cells:
        if X-x<8 or Y-y<8:continue
        for xx,yy,XX,YY in _line_regions(bgr[y:Y,x:X]):
            line=[x+xx,y+yy,x+XX,y+YY];parts=_parts(gray,line)
            if not parts:continue
            def candidates(group):return [v for s,t in templates.items() if (v:=_read(group,t,s)) is not None]
            whole=candidates(parts)
            groups=[(parts,whole)] if whole else []
            if not whole:
                gap=max(3,round(.42*max(p[3] for p in parts)));split=[]
                for p in parts:
                    if split and p[0]-max(z[0]+z[2] for z in split[-1])<=gap:split[-1].append(p)
                    else:split.append([p])
                groups=[(q,candidates(q)) for q in split if len(q)>=2]
            for g,cands in groups:
                if not cands:continue
                box=[min(q[0] for q in g),min(q[1] for q in g),max(q[0]+q[2] for q in g),max(q[1]+q[3] for q in g)]
                rows.append({'source_box_px':box,'cell_box_px':[x,y,X,Y],'geometry':geometry,'geometry_deskew_degrees':angle,'source_crop_rgb_sha256':hashlib.sha256(image.crop(box).tobytes()).hexdigest(),
                             'hypotheses':cands,'authority':'OCR_REVIEW_ONLY','script_resolution':'NOT_RESOLVED','can_govern_truth':False})
                if len(rows)>MAX_ROWS:raise ValueError('Numeric glyph observation budget')
    return {'schema':'numeric-glyph-table-review/v1','strategy':'SOURCE_NUMERIC_GLYPH_TABLE','status':'UNVERIFIED' if rows else 'NO_CANDIDATES','authority':'OCR_REVIEW_ONLY','coordinate_space':'original_image_pixels_top_left','width':W,'height':H,'rgb_pixel_sha256':hashlib.sha256(image.tobytes()).hexdigest(),'font_sha256':FONT_PINS,'cell_count':len(cells),'rows':rows,'words':[],'can_govern_truth':False}


def numeric_source_enabled():
    return not getattr(sys,'frozen',False) and bool(os.environ.get('SERAPEUM_NUMERIC_GLYPH_SOURCE_FONTS'))


def source_numeric_glyph_candidate(image):
    """Opt-in developer source lane only; no installed feature claim."""
    if not numeric_source_enabled():return None
    try:
        base=Path(os.environ['SERAPEUM_NUMERIC_GLYPH_SOURCE_FONTS']);fonts=[_verified_file(base/name,sha,8*1024*1024) for name,sha in FONT_PINS.items()]
        result=extract_numeric_glyph_review(image,fonts)
        for name,sha in FONT_PINS.items():_verified_file(base/name,sha,8*1024*1024)
        return result
    except Exception as exc:return {'schema':'numeric-glyph-table-review/v1','strategy':'SOURCE_NUMERIC_GLYPH_TABLE','status':'UNAVAILABLE','reason':str(exc)[:180],'authority':'OCR_REVIEW_ONLY','words':[],'rows':[],'can_govern_truth':False}
