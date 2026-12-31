"""Bounded glTF 2.x/GLB original-source inventory (Khronos glTF 2.0).

No external URI is opened, no embedded code is executed and no engineering
measurement or BIM identity is inferred. Original bytes are the authority.
See https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html.
"""
from __future__ import annotations
import base64
import hashlib
import json
import math
import mmap
from pathlib import Path
import struct
from src.engine.extractors.base import BaseExtractor,ExtractionResult

SCHEMA="serapeum.gltf-original-scene/v1"
RECORD_TYPE="gltf_authored_scene_source"
MAX_FILE=512*1024*1024
MAX_JSON=24*1024*1024
MAX_RECORD=1024*1024
MAX_TOTAL_RECORD_BYTES=48*1024*1024
MAX_ITEMS=100_000
MAX_INLINE=16*1024*1024
MAX_DECODE_VALUES=4_000_000
MAX_SPAN=128*1024*1024
MAX_TOTAL_SPAN=512*1024*1024
COMPONENTS={5120:('b',1),5121:('B',1),5122:('h',2),5123:('H',2),5125:('I',4),5126:('f',4)}
DIMENSIONS={'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4}
ARRAYS=('scenes','nodes','meshes','materials','accessors','bufferViews','buffers','textures','images','samplers','cameras','skins','animations')

def _digest(data):return hashlib.sha256(data).hexdigest()
def _canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')
def _int(value):return type(value) is int and value>=0
def _idx(value,array):return _int(value) and value<len(array)
def _same_hash(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()
def _parse(raw):
    def pairs(items):
        d={}
        for k,v in items:
            if k in d:raise ValueError('Duplicate glTF JSON key')
            d[k]=v
        return d
    def finite(s):
        value=float(s)
        if not math.isfinite(value):raise ValueError('Nonfinite glTF numeric value')
        return value
    obj=json.loads(raw.decode('utf-8','strict'),object_pairs_hook=pairs,parse_float=finite,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Invalid numeric literal')))
    if not isinstance(obj,dict) or not isinstance(obj.get('asset'),dict) or obj['asset'].get('version')!='2.0':raise ValueError('Only explicit glTF 2.0 assets are qualified')
    if obj['asset'].get('minVersion') not in (None,'2.0'):raise ValueError('glTF minimum version is not qualified')
    for key in ARRAYS:
        if key in obj and (not isinstance(obj[key],list) or any(not isinstance(r,dict) for r in obj[key])):raise ValueError('Invalid glTF authored array: '+key)
    if sum(len(obj.get(k,[])) for k in ARRAYS)>MAX_ITEMS:raise ValueError('glTF source item count exceeds bounded inventory')
    return obj

def _pointer(key):return key.replace('~','~0').replace('/','~1')

def _glb_chunks(mm):
    if len(mm)<20:raise ValueError('Truncated GLB')
    magic,version,total=struct.unpack_from('<4sII',mm,0)
    if magic!=b'glTF' or version!=2 or total!=len(mm):raise ValueError('GLB magic, version or declared byte length differs')
    chunks=[];pos=12;raw=None;binary=None
    while pos<len(mm):
        if pos+8>len(mm):raise ValueError('Truncated GLB chunk header')
        size,typ=struct.unpack_from('<II',mm,pos);start=pos+8;end=start+size
        if size%4 or end>len(mm):raise ValueError('GLB chunk alignment or byte range invalid')
        if not chunks and typ!=0x4E4F534A:raise ValueError('GLB JSON must be first')
        if typ==0x4E4F534A:
            if raw is not None or not 0<size<=MAX_JSON:raise ValueError('GLB JSON chunk duplicate or exceeds bound')
            raw=mm[start:end]
        elif typ==0x004E4942:
            if binary is not None or len(chunks)!=1:raise ValueError('GLB BIN order or duplicate invalid')
            binary=(start,size)
        if len(chunks)>=1024:raise ValueError('Too many GLB chunks')
        chunks.append({'chunk_type_hex':f'{typ:08x}','data_offset':start,'byte_length':size,'sha256':_digest(memoryview(mm)[start:end])})
        pos=end
    if raw is None:raise ValueError('GLB JSON missing')
    return raw,binary,chunks

def _array_inventory(obj):
    return {k:len(obj.get(k,[])) for k in ARRAYS}

def _graph_holds(obj):
    nodes=obj.get('nodes',[]);meshes=obj.get('meshes',[]);scenes=obj.get('scenes',[]);materials=obj.get('materials',[]);accessors=obj.get('accessors',[])
    holds=[];parents=[0]*len(nodes);adj=[[] for _ in nodes]
    for i,n in enumerate(nodes):
        if 'mesh' in n and not _idx(n['mesh'],meshes):holds.append(f'node {i}: mesh reference invalid')
        if 'matrix' in n and any(k in n for k in ('translation','rotation','scale')):holds.append(f'node {i}: matrix and TRS both authored')
        for field,count in (('matrix',16),('translation',3),('rotation',4),('scale',3)):
            v=n.get(field)
            if field in n and (not isinstance(v,list) or len(v)!=count or any(type(x) not in (float,int) or not math.isfinite(x) for x in v)):holds.append(f'node {i}: {field} not a finite authored transform')
        children=n.get('children',[])
        if not isinstance(children,list):holds.append(f'node {i}: invalid children');continue
        for child in children:
            if not _idx(child,nodes):holds.append(f'node {i}: child reference invalid');continue
            parents[child]+=1;adj[i].append(child)
    if any(n>1 for n in parents):holds.append('Node hierarchy has repeated/multiple parent references')
    from collections import deque
    q=deque(i for i,n in enumerate(parents) if n==0);degrees=parents[:];visited=0
    while q:
        v=q.popleft();visited+=1
        for child in adj[v]:
            degrees[child]-=1
            if degrees[child]==0:q.append(child)
    if visited!=len(nodes):holds.append('Node hierarchy cycle detected')
    for i,s in enumerate(scenes):
        roots=s.get('nodes',[])
        if not isinstance(roots,list) or any(not _idx(n,nodes) or parents[n]!=0 for n in roots):holds.append(f'scene {i}: invalid root node reference')
    if 'scene' in obj and not _idx(obj['scene'],scenes):holds.append('Default scene reference invalid')
    positions=set();index_ids=set();primitive_rows=[]
    for i,m in enumerate(meshes):
        prims=m.get('primitives')
        if not isinstance(prims,list):holds.append(f'mesh {i}: primitives not an array');continue
        for j,p in enumerate(prims):
            if not isinstance(p,dict) or not isinstance(p.get('attributes'),dict):holds.append(f'mesh {i} primitive {j}: attributes invalid');continue
            attr=p['attributes'];position=attr.get('POSITION');index=p.get('indices')
            if not _idx(position,accessors):holds.append(f'mesh {i} primitive {j}: POSITION unavailable or invalid')
            else:positions.add(position)
            if any(not _idx(v,accessors) for v in attr.values()):holds.append(f'mesh {i} primitive {j}: attribute accessor invalid')
            if index is not None:
                if not _idx(index,accessors):holds.append(f'mesh {i} primitive {j}: index accessor invalid')
                else:index_ids.add(index)
            if 'material' in p and not _idx(p['material'],materials):holds.append(f'mesh {i} primitive {j}: material reference invalid')
            if _idx(position,accessors) and _idx(index,accessors):primitive_rows.append((i,j,position,index))
    return holds,positions,index_ids,primitive_rows


def _buffers(obj,mm,binary,holds):
    out={};info={}
    for i,b in enumerate(obj.get('buffers',[])):
        declared=b.get('byteLength');uri=b.get('uri')
        if not _int(declared):holds.append(f'buffer {i}: length invalid');continue
        if uri is None and i==0 and binary is not None:
            offset,length=binary
            if not declared<=length<=declared+3:holds.append('GLB BIN size disagrees with declared buffer');continue
            out[i]=(mm,offset,declared,'GLB_ORIGINAL_FILE_BYTES');info[i]={'kind':'GLB_BIN','byte_length':declared,'source_byte_offset':offset}
        elif isinstance(uri,str) and uri.startswith(('data:application/octet-stream;base64,','data:application/gltf-buffer;base64,')):
            try:
                payload=uri.split(',',1)[1]
                if len(payload)>MAX_INLINE*4//3+8:raise ValueError('inline buffer exceeds budget')
                data=base64.b64decode(payload,validate=True)
                if len(data)!=declared or len(data)>MAX_INLINE:raise ValueError('inline buffer length differs')
                out[i]=(data,0,declared,'DECODED_INLINE_BUFFER');info[i]={'kind':'INLINE','byte_length':declared,'decoded_sha256':_digest(data)}
            except (ValueError,TypeError) as e:holds.append(f'buffer {i}: {e}')
        else:holds.append(f'buffer {i}: external/missing dependency not opened');info[i]={'kind':'EXTERNAL_OR_MISSING_HELD','byte_length':declared}
    return out,info


def _actual_accessor(obj,i,buffers,positions,index_ids,remaining,span_remaining):
    a=obj['accessors'][i];views=obj.get('bufferViews',[])
    summary={'status':'AUTHORED_ACCESSOR_REVIEW_ONLY','decoded_geometry':False}
    def held(reason):return {**summary,'status':'ACCESSOR_HELD','reason':reason},0
    if 'sparse' in a:return held('Sparse accessor reconstruction not qualified')
    view_id=a.get('bufferView')
    if not _idx(view_id,views):return held('Buffer view missing or invalid')
    v=views[view_id];buf=v.get('buffer');back=buffers.get(buf) if _int(buf) else None
    if back is None:return held('External or unavailable binary buffer not opened')
    component=a.get('componentType');kind=a.get('type');count=a.get('count')
    if type(component) is not int or component not in COMPONENTS:return held('Component type not qualified')
    if not isinstance(kind,str) or kind not in DIMENSIONS:return held('Matrix/special accessor layout not qualified')
    if not _int(count) or count==0:return held('Accessor element count invalid')
    fmt,size=COMPONENTS[component];width=DIMENSIONS[kind];element=size*width
    vo=v.get('byteOffset',0);ao=a.get('byteOffset',0);length=v.get('byteLength');stride=v.get('byteStride',element)
    if not all(_int(x) for x in (vo,ao,length,stride)) or stride<element or stride%size or (vo+ao)%size:return held('Invalid buffer offset, length or stride')
    span=(count-1)*stride+element;data,base,declared,origin=back
    if ao+span>length or vo+length>declared or span>MAX_SPAN:return held('Accessor buffer range invalid or exceeds span budget')
    if span>span_remaining:return held('Document binary span verification budget exceeded')
    at=base+vo+ao;digest=_digest(memoryview(data)[at:at+span])
    summary.update(status='EXACT_BINARY_SPAN_REVIEW_ONLY',origin=origin,byte_span_start=at,byte_span_length=span,byte_stride=stride,span_sha256=digest,element_count=count,component_type=component,accessor_type=kind)
    if i not in positions and i not in index_ids:return summary,0
    if count*width>remaining:return {**summary,'decode_hold':'Document decoded geometry value budget exceeded'},0
    if i in positions and (component!=5126 or kind!='VEC3' or a.get('normalized')):return {**summary,'decode_hold':'Only native float VEC3 POSITION decoding qualified'},0
    if i in index_ids and (component not in (5121,5123,5125) or kind!='SCALAR' or a.get('normalized')):return {**summary,'decode_hold':'Only native unsigned scalar index decoding qualified'},0
    try:
        decoder=struct.Struct('<'+fmt*width);lo=[math.inf]*width;hi=[-math.inf]*width
        for j in range(count):
            vals=decoder.unpack_from(data,at+j*stride)
            if any(not math.isfinite(x) for x in vals):return {**summary,'decode_hold':'Nonfinite native geometry value'},j*width
            for k,x in enumerate(vals):lo[k]=min(lo[k],x);hi[k]=max(hi[k],x)
        summary.update(decoded_geometry=True,decoded_count=count,decoded_min=lo,decoded_max=hi,geometry_authority='ORIGINAL_ACCESSOR_VALUES_ONLY_NOT_WORLD_QUANTITIES')
        if i in positions:
            authored_min=a.get('min');authored_max=a.get('max')
            summary['declared_bounds_match']=all(isinstance(v,list) and len(v)==width and all(type(x) in (int,float) and math.isclose(x,y,rel_tol=1e-6,abs_tol=1e-7) for x,y in zip(v,actual)) for v,actual in ((authored_min,lo),(authored_max,hi)))
        return summary,count*width
    except (ValueError,struct.error,OverflowError):return {**summary,'decode_hold':'Binary accessor decode failed'},0


class GltfSourceExtractor(BaseExtractor):
    """Retain literal authored scene fields and scoped original binary geometry receipts."""
    maturity='VERIFIED'
    @property
    def id(self):return 'gltf-native-source-v1'
    @property
    def version(self):return '1.0.0'
    @property
    def supported_extensions(self):return ['.glb','.gltf']
    def extract(self,file_path,context=None):
        p=Path(file_path);context=context or {};run=context.get('run_id','unbound');result=ExtractionResult()
        try:
            if p.suffix.lower() not in self.supported_extensions or not 0<p.stat().st_size<=MAX_FILE:raise ValueError('glTF format or input size is not qualified')
            source_sha=_same_hash(p)
            if context.get('source_sha256') not in (None,source_sha):raise ValueError('glTF source identity changed')
            with p.open('rb') as f,mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as mm:
                if p.suffix.lower()=='.glb':raw,binary,chunks=_glb_chunks(mm)
                else:
                    if len(mm)>MAX_JSON:raise ValueError('glTF JSON exceeds bound')
                    raw=mm[:];binary=None;chunks=[]
                obj=_parse(raw);counts=_array_inventory(obj);holds,positions,index_ids,primitives=_graph_holds(obj)
                if obj.get('extensionsUsed') or obj.get('extensionsRequired'):holds.append('Declared glTF extensions preserved, extension-specific semantics not qualified')
                if any(isinstance(x.get('uri'),str) and not x['uri'].startswith('data:') for x in obj.get('images',[])):holds.append('External image/texture URI preserved; never opened')
                if obj.get('animations') or obj.get('skins'):holds.append('Animation/skin deformation not evaluated')
                if any(x['chunk_type_hex'] not in ('4e4f534a','004e4942') for x in chunks):holds.append('Unknown GLB chunks preserved in original container; not interpreted')
                buffers,buffer_info=_buffers(obj,mm,binary,holds);accessor_info={};budget=MAX_DECODE_VALUES;span_budget=MAX_TOTAL_SPAN
                for i,_ in enumerate(obj.get('accessors',[])):
                    detail,used=_actual_accessor(obj,i,buffers,positions,index_ids,budget,span_budget);budget-=used;span_budget-=detail.get("byte_span_length",0);accessor_info[i]=detail
                    if detail.get('status')=='ACCESSOR_HELD' or detail.get('decode_hold'):holds.append(f'accessor {i}: '+str(detail.get('reason') or detail.get('decode_hold')))
                    if detail.get('declared_bounds_match') is False:holds.append(f'accessor {i}: authored position bounds do not match verified native values')
                for i,j,pos,idx in primitives:
                    pos_info=accessor_info[pos];idx_info=accessor_info[idx]
                    if pos_info.get('decoded_geometry') and idx_info.get('decoded_geometry') and idx_info['decoded_max'][0]>=pos_info['decoded_count']:holds.append(f'mesh {i} primitive {j}: decoded index outside position range')
                records=[];record_bytes=0;record_holds=0
                def emit(pointer,value,extra=None):
                    nonlocal record_bytes,record_holds
                    if len(pointer)>1024 or "\x00" in pointer:raise ValueError("Unqualified glTF pointer length or control character")
                    row={'schema':SCHEMA,'source_sha256':source_sha,'pointer':pointer,'can_govern_truth':False,'authority':'ORIGINAL_SOURCE_REVIEW_ONLY','authored':value}
                    if extra:row['binary_receipt']=extra
                    encoded=_canonical(row)
                    if len(encoded)>MAX_RECORD:
                        # Exact original retained; do not duplicate multi-MB
                        # data URIs or other enormous values in the project DB.
                        row.pop('authored');row.update(authored_hold='LARGE_AUTHORED_OBJECT_IN_ORIGINAL',authored_canonical_sha256=_digest(_canonical(value)),authored_canonical_bytes=len(_canonical(value)))
                        encoded=_canonical(row);record_holds+=1
                    if record_bytes+len(encoded)>MAX_TOTAL_RECORD_BYTES or len(records)>=MAX_ITEMS:raise ValueError('glTF source record storage budget exceeded')
                    record_bytes+=len(encoded);records.append({'type':'native_reader_record','data':{'run_id':run,'ordinal':len(records),'native_or_derivative_id':'gltf:'+pointer,'record_type':RECORD_TYPE,'raw':row,'derivative_sha256':source_sha},'provenance':{'source_sha256':source_sha,'json_pointer':pointer}})
                for key,value in obj.items():
                    base_pointer='/'+_pointer(key)
                    if key in ARRAYS:
                        for i,item in enumerate(value):emit(base_pointer+'/'+str(i),item,accessor_info.get(i) if key=='accessors' else buffer_info.get(i) if key=='buffers' else None)
                    else:emit(base_pointer,value)
                if record_holds:holds.append(f'{record_holds} large authored objects retained only in verified original bytes')
                holds.append('Scene-source inventory and native accessor review only; no 3D renderer, world-transform geometry takeoff, engineering quantities or BIM semantics certified')
                result.records=records
                result.metadata={'partial':True,'native_reader_status':'NATIVE_GLTF_REVIEW_ONLY','coverage_holds':holds[:1000],
                  'gltf_source':{'schema':SCHEMA,'source_sha256':source_sha,'json_sha256':_digest(raw),'format':p.suffix.lower(),'scene_counts':counts,'glb_chunks':chunks,'source_record_count':len(records),'source_record_bytes':record_bytes,'record_set_sha256':_digest(b''.join(hashlib.sha256(_canonical(r['data']['raw'])).digest() for r in records)),'native_position_accessors':len(positions),'decoded_position_accessors':sum(bool(accessor_info[i].get('decoded_geometry')) for i in positions),'decoded_index_accessors':sum(bool(accessor_info[i].get('decoded_geometry')) for i in index_ids),'total_hold_count':len(holds),'external_resources_opened':False,'can_govern_truth':False}}
            if _same_hash(p)!=source_sha:raise ValueError('glTF source changed during extraction')
            return result
        except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError,struct.error) as e:
            return ExtractionResult(success=False,diagnostics=['glTF source held; original retained: '+str(e)[:300]],metadata={'partial':True,'native_reader_status':'GLTF_SOURCE_HELD'})
