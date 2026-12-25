"""Bounded native font evidence for conflicting PDF ToUnicode mappings.

Identity-H / CIDFontType2 / explicit Identity CIDToGIDMap only. Compare
embedded TrueType Unicode format-4 cmap against the declared PDF Unicode
map. Never replace native text or infer missing glyphs, word order or facts.
"""
from collections import defaultdict
import hashlib
import re
import struct
import unicodedata

MAX_FONT=4*1024*1024
MAX_CMAP=256*1024
MAX_PAGE=512*1024
MAX_ROWS=4000


def _u16(b,i):return struct.unpack_from('>H',b,i)[0]
def _u32(b,i):return struct.unpack_from('>I',b,i)[0]


def _unicode_reverse_cmap(font, *, normalize=True, include_ambiguous=False):
    if len(font)>MAX_FONT or font[:4]!=b'\0\1\0\0':raise ValueError('Unsupported sfnt')
    n=_u16(font,4)
    if not 0<n<=256 or 12+16*n>len(font):raise ValueError('Invalid sfnt directory')
    tables={}
    for i in range(n):
        at=12+16*i;tag=font[at:at+4];off,length=struct.unpack_from('>II',font,at+8)
        if off+length>len(font) or tag in tables:raise ValueError('Invalid sfnt table')
        tables[tag]=font[off:off+length]
    b=tables[b'cmap'];ng=_u16(tables[b'maxp'],4)
    count=_u16(b,2)
    if _u16(b,0)!=0 or not 0<count<=64 or 4+8*count>len(b):raise ValueError('Invalid cmap directory')
    maps=[];seen=set()
    for i in range(count):
        platform,encoding,off=struct.unpack_from('>HHI',b,4+8*i)
        if not (platform==0 or (platform==3 and encoding in (1,10))):continue
        if off in seen:continue
        seen.add(off)
        if len(seen)>4:raise ValueError('Unicode cmap subtable budget')
        if _u16(b,off)!=4:raise ValueError('Unsupported Unicode cmap subtable')
        length=_u16(b,off+2);q=b[off:off+length];seg2=_u16(q,6);seg=seg2//2
        if len(q)!=length or not seg or seg2%2 or 16+8*seg>length:raise ValueError('Invalid format-4 cmap')
        end=14;start=end+2*seg+2;delta=start+2*seg;rangebase=delta+2*seg
        rev=defaultdict(set);last=-1
        for j in range(seg):
            a,z=_u16(q,start+2*j),_u16(q,end+2*j);d=_u16(q,delta+2*j);r=_u16(q,rangebase+2*j)
            if a>z or a<=last:raise ValueError('Overlapping cmap segments')
            last=z
            for cp in range(a,z+1):
                if cp==65535:continue
                if r:
                    loc=rangebase+2*j+r+2*(cp-a)
                    if loc<rangebase+2*seg or loc+2>length:raise ValueError('Cmap glyph offset invalid')
                    g=_u16(q,loc);g=(g+d)&65535 if g else 0
                else:g=(cp+d)&65535
                if g:
                    if g>=ng:raise ValueError('Invalid glyph id')
                    value=unicodedata.normalize('NFKC',chr(cp)) if normalize else chr(cp)
                    rev[g].add(value)
        maps.append(rev)
    if not maps:return {}
    # Accept only unanimous unique mappings across present Unicode subtables.
    ids=set.intersection(*(set(m) for m in maps));out={}
    for g in ids:
        values=set.union(*(m[g] for m in maps))
        if include_ambiguous:out[g]=sorted(values)
        elif len(values)==1:out[g]=next(iter(values))
    return out


def _declared_unicode(data):
    if len(data)>MAX_CMAP:raise ValueError('ToUnicode budget exceeded')
    # Only exact 2-byte Identity-H codes. Decode explicit bfchar / bfrange
    # sections; leave malformed, duplicate or unsupported maps unqualified.
    out={};tokens=re.compile(rb'<([0-9A-Fa-f]+)>|([\[\]])')
    def add(code,raw):
        if code in out or len(raw)%2 or not raw:raise ValueError('Ambiguous ToUnicode')
        out[code]=raw.decode('utf-16-be','strict')
    for mode,body in re.findall(rb'\d+\s+begin(bfchar|bfrange)\b(.*?)end\1',data,re.S):
        ts=[bytes.fromhex(a.decode()) if a else b for a,b in tokens.findall(body)];i=0
        while i<len(ts):
            first=ts[i];i+=1
            if len(first)!=2:raise ValueError('Not a 2-byte code')
            lo=int.from_bytes(first,'big')
            if mode==b'bfchar':add(lo,ts[i]);i+=1;continue
            last=ts[i];i+=1
            if len(last)!=2:raise ValueError('Invalid range')
            hi=int.from_bytes(last,'big')
            if hi<lo or hi-lo>4096:raise ValueError('ToUnicode range budget')
            if ts[i]==b'[':
                i+=1
                for code in range(lo,hi+1):add(code,ts[i]);i+=1
                if ts[i]!=b']':raise ValueError('Invalid ToUnicode array')
                i+=1
            else:
                seq=ts[i];i+=1;n=int.from_bytes(seq,'big')
                for code in range(lo,hi+1):add(code,(n+code-lo).to_bytes(len(seq),'big'))
            if len(out)>65536:raise ValueError('ToUnicode count budget')
    return out


def _digest(b):return hashlib.sha256(b).hexdigest()


def capture_font_mapping(page):
    """Inspect page-local text-show operands only when font has numeric conflicts."""
    eligible={};holds=[]
    try:
        resources=page.get('/Resources',{});resources=resources.get_object() if hasattr(resources,'get_object') else resources
        fonts=resources.get('/Font',{});fonts=fonts.get_object() if hasattr(fonts,'get_object') else fonts
        if len(fonts)>128:return None
        for name,ref in fonts.items():
            try:
                f=ref.get_object()
                if f.get('/Subtype')!='/Type0' or f.get('/Encoding')!='/Identity-H':continue
                ds=f['/DescendantFonts']
                if len(ds)!=1:continue
                d=ds[0].get_object()
                if d.get('/Subtype')!='/CIDFontType2' or d.get('/CIDToGIDMap')!='/Identity':continue
                ff=d['/FontDescriptor']['/FontFile2'];tu=f['/ToUnicode']
                if len(getattr(ff,'_data',b''))>MAX_FONT or len(getattr(tu,'_data',b''))>MAX_CMAP:continue
                font=ff.get_data();unicode=tu.get_data()
                if len(font)>MAX_FONT or len(unicode)>MAX_CMAP:continue
                cmap=_unicode_reverse_cmap(font);declared=_declared_unicode(unicode)
                # Related shape/presentation forms are not themselves proof
                # of corrupted prose. Trigger only actual numeric disagreement.
                mismatch={gid for gid,ch in cmap.items() if len(ch)==1 and ch.isdecimal() and gid in declared
                          and (len(declared[gid])!=1 or not declared[gid].isdecimal() or unicodedata.decimal(ch)!=unicodedata.decimal(declared[gid]))}
                if mismatch:eligible[str(name)]={'font_object':getattr(ref,'idnum',None),'font_sha256':_digest(font),'to_unicode_sha256':_digest(unicode),'cmap':cmap,'declared':declared,'mismatch':mismatch}
            except Exception:continue
        if not eligible:return None
        contents=page.get_contents()
        if contents is None:return None
        data=contents.get_data()
        if len(data)>MAX_PAGE:return {'status':'SOURCE_FONT_MAPPING_REVIEW_REQUIRED','reason':'CONFLICTING_FONT_PAGE_CONTENT_BUDGET','rows':[],'can_govern_truth':False}
        active=None;stack=[];rows=[];numeric_conflicts=0
        for i,(args,op) in enumerate(contents.operations):
            if op==b'q':stack.append(active)
            elif op==b'Q':active=stack.pop() if stack else None
            elif op==b'Tf':active=str(args[0])
            elif op in (b'Tj',b'TJ',b"'",b'"') and active in eligible:
                info=eligible[active]
                seq=args[0] if op==b'TJ' else [args[-1]]
                for j,item in enumerate(seq):
                    raw=getattr(item,'original_bytes',None)
                    if raw is None and isinstance(item,bytes):raw=bytes(item)
                    if raw is None:continue
                    if len(raw)%2:
                        holds.append('ODD_LENGTH_CID_OPERAND');continue
                    codes=[int.from_bytes(raw[k:k+2],'big') for k in range(0,len(raw),2)]
                    if not any(len(info['cmap'].get(g,''))==1 and info['cmap'][g].isdecimal() for g in codes):continue
                    numeric_conflicts+=sum(g in info['mismatch'] for g in codes)
                    if len(rows)>=MAX_ROWS or len(raw)>8192:raise ValueError('Font evidence row budget')
                    rows.append({'operation_index':i,'operand_index':j,'operator':op.decode('ascii'),'font_resource':active,
                        'font_object':info['font_object'],'font_sha256':info['font_sha256'],'to_unicode_sha256':info['to_unicode_sha256'],
                        'operand_hex':raw.hex(),'glyphs':[{'byte_offset':k*2,'cid_gid':g,'declared_unicode':info['declared'].get(g),
                                  'embedded_cmap_unicode_candidate':info['cmap'].get(g),'numeric_conflict':g in info['mismatch']} for k,g in enumerate(codes)]})
        if not numeric_conflicts and not holds:return None
        return {'schema':'pdf-native-font-mapping/v1','status':'SOURCE_FONT_MAPPING_REVIEW_REQUIRED','rows':rows,
                'numeric_conflict_count':numeric_conflicts,'holds':sorted(set(holds)), 'source_content_sha256':_digest(data),
                'authority':'SOURCE_REVIEW_ONLY','can_govern_truth':False,'scope':'Page-local Identity-H glyph operands only; no geometry, semantic repair, or inferred text order.'}
    except Exception:
        return {'status':'SOURCE_FONT_MAPPING_REVIEW_REQUIRED','reason':'CONFLICTING_FONT_INSPECTION_INCOMPLETE','rows':[],'can_govern_truth':False} if eligible else None
