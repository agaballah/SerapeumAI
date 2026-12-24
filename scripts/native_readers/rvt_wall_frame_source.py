"""Bounded source wall frame/axis evidence; no reconstructed joined body.

Adapted layout observations from Apache-2.0 rvt-rs 0.31.0
partition_element_records_2023.rs, partition_element_records.rs and
partition_beam_axes.rs. Explicit measured 2022/2024 layouts only.
"""
import collections,hashlib,math,struct
from rvt_compound_source import capture_windows,layout_for

LINE=b'\x04\0\x08\x01'
LAYOUT={2022:(4,14,38,46,52,b'\x29\x01'+b'\xff'*4+b'\x48\x05',60,108,48,8,12),
        2024:(8,18,66,74,80,b'\x46\x01'+b'\xff'*4+b'\xab\x05',88,136,52,12,16)}


def decode_frames(version,eid,class_tag,prologue,native):
    width,cat,placement,cls,marker,magic,box,refs,hdr,sizeoff,ncls=LAYOUT[version];fmt='<I' if width==4 else '<Q';sformat='<i' if width==4 else '<q'
    if (len(prologue)<refs+4 or len(native)<hdr+18 or struct.unpack_from(fmt,prologue)[0]!=eid or
        struct.unpack_from(sformat,prologue,cat)[0]!=-2000011 or struct.unpack_from('<H',prologue,cls)[0]!=class_tag or
        struct.unpack_from('<I',prologue,placement)[0]!=0xffffef7f or prologue[marker:marker+8]!=magic):raise ValueError('Wall prologue identity/layout hold')
    bounds=struct.unpack_from('<6d',prologue,box)
    if not all(math.isfinite(v) for v in bounds) or not all(bounds[i]<bounds[i+3] for i in range(3)):raise ValueError('Wall box hold')
    count=struct.unpack_from('<I',prologue,refs)[0];end=refs+4+width*count
    if not 0<count<=256 or end>len(prologue):raise ValueError('Wall reference list hold')
    ids=[struct.unpack_from(fmt,prologue,refs+4+width*i)[0] for i in range(count)]
    if eid not in ids:raise ValueError('Wall reference identity hold')
    header=layout_for(version)[0];size=struct.unpack_from('<I',native,sizeoff)[0]
    if (struct.unpack_from(fmt,native)[0]!=eid or struct.unpack_from('<H',native,ncls)[0]!=class_tag or
        native[hdr:hdr+len(header)]!=header or struct.unpack_from(fmt,native,hdr+len(header))[0]!=eid or not hdr+18<size<=128*1024*1024):raise ValueError('Wall native header hold')
    stop=min(size,len(native));start=hdr+len(header)+8;hits=[]
    while (at:=native.find(LINE,start,stop))>=0:
        start=at+4
        if at+68>stop:continue
        a,b,*v=struct.unpack_from('<8d',native,at+4);o=v[:3];d=v[3:]
        if not(all(math.isfinite(q) for q in (a,b,*v)) and a<b and abs(sum(q*q for q in d)-1)<1e-9 and abs(d[2])<1e-9):continue
        # Do not take an arc's axes as the line. Reject a marked arc candidate.
        if at>=8 and struct.unpack_from('<Q',native,at-8)[0]==1 and at+100<=stop:
            x=struct.unpack_from('<12d',native,at+4)
            if all(math.isfinite(q) for q in x) and abs(sum(q*q for q in x[2:5])-1)<1e-9 and abs(sum(q*q for q in x[5:8])-1)<1e-9:continue
        endpoints=[[o[k]+t*d[k] for k in range(3)] for t in (a,b)]
        hits.append((at,a,b,o,d,endpoints))
    if len(hits)!=1:raise ValueError('Unique horizontal source line not located in bounded native frame')
    at,a,b,o,d,ends=hits[0]
    if abs(ends[0][2]-bounds[2])>1e-6:raise ValueError('Wall line elevation mismatch')
    return {'element_id':eid,'native_class_tag':class_tag,'bbox_feet':list(bounds),'bbox_source_span':[box,box+48],'reference_source_span':[refs,end],
            'source_reference_ids':ids,'prologue_prefix_hex':bytes(prologue[:end]).hex(),'native_frame_size':size,'native_header_source_span':[0,hdr+len(header)+width],
            'native_header_hex':bytes(native[:hdr+len(header)+width]).hex(),'line_source_span':[at,at+68],'line_source_hex':bytes(native[at:at+68]).hex(),
            'source_start_parameter_feet':a,'source_end_parameter_feet':b,'source_origin_feet':list(o),'source_direction':list(d),'source_line_endpoints_feet':ends,
            'use':'NATIVE_WALL_AXIS_AND_BOX_REVIEW_ONLY','can_govern_quantity':False,'body_status':'JOINED_BODY_NOT_RECONSTRUCTED'}


def capture_wall_frames(f,elements,provenance,declared_ids):
    if f.version not in LAYOUT:return None
    walls=[e for e in elements if e.get('class_name')=='Wall'];declared=set(declared_ids);groups=collections.defaultdict(list);holds=[]
    if len(walls)>4096:raise ValueError('Wall frame budget exceeded')
    for e in walls:
        eid=e.get('id');p=provenance.get(str(eid),{});n=p.get('native',{})
        if (eid not in declared or p.get('carrier')!='partition_element_record_first_prologue' or p.get('class_name')!='SWall' or n.get('copies')!=1 or n.get('class_name')!='SWall' or p.get('class_tag')!=n.get('class_tag') or p.get('stream')!=n.get('stream') or not str(p.get('stream','')).startswith('Partitions/')):
            holds.append({'element_id':eid,'reason':'Source frame/copy not qualified'});continue
        groups[p['stream']].append((e,p,n))
    rows=[];receipts={}
    for stream,items in groups.items():
        offsets=[q for _,p,n in items for q in (p['offset'],n['offset'])]
        try:windows,receipt=capture_windows(f.read_stream(stream),offsets);receipts[stream]=receipt
        except Exception as exc:holds.extend({'element_id':e['id'],'reason':str(exc)[:120]} for e,_,_ in items);continue
        for e,p,n in items:
            try:
                r=decode_frames(f.version,e['id'],p['class_tag'],windows[p['offset']],windows[n['offset']]);fields={x['name']:x.get('value') for x in e['fields']}
                ext=[r['bbox_feet'][i+3]-r['bbox_feet'][i] for i in range(3)];reader=[fields.get('m_bbox'+a) for a in ('Width','Depth','Height')]
                if any(type(v) not in (float,int) or not math.isfinite(v) for v in reader):raise ValueError('Reader box fields unavailable')
                r.update(source_bbox_extents_feet=ext,reader_bbox_extents_feet=reader,source_bbox_matches_reader=all(math.isclose(v,d,abs_tol=1e-8) for v,d in zip(reader,ext)))
                r.update(stream=stream,stream_sha256=receipt['stored_stream_sha256'],prologue_inflated_offset=p['offset'],native_inflated_offset=n['offset'],revit_year=f.version,
                         upstream_body_source=fields.get('m_wall_body_source'),upstream_trim_start_feet=fields.get('m_wall_trim_start'),upstream_trim_end_feet=fields.get('m_wall_trim_end'))
                rows.append(r)
            except Exception as exc:holds.append({'element_id':e['id'],'reason':str(exc)[:120]})
    return {'use':'NATIVE_WALL_AXIS_AND_BOX_REVIEW_ONLY','eligible_wall_count':len(walls),'record_count':len(rows),'records':rows,'holds':holds,'stream_receipts':receipts,'can_govern_quantity':False}
