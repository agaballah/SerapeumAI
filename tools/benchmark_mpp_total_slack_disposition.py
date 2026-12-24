"""Independent source-field map survey and diagnostic, not schedule calculation."""
import hashlib,json,struct,sys,xml.etree.ElementTree as ET
from pathlib import Path
import olefile
from src.engine.extractors.mpp_native_values import decode_source_observation,total_slack_source_disposition

def sha(data):return hashlib.sha256(data).hexdigest()

def u16(b,i):return struct.unpack_from('<H',b,i)[0]
def i32(b,i):return struct.unpack_from('<i',b,i)[0]

def parse_map(b):
    assert len(b)%28==0
    out={};block=0;last=0
    for i in range(0,len(b),28):
        off=u16(b,i+4);cat=u16(b,i+20);fid=i32(b,i+12)-188743680
        if cat not in (11,100) and off!=65535:
            if off<last:block+=1
            last=off
        if fid in (21,22,23,41,86,438,439):
            assert fid not in out
            out[fid]={'map_offset':i,'data_offset':off,'category':cat,'width':u16(b,i+22),'block':block,'record_hex':b[i:i+28].hex()}
    return out

def examine(src,ref):
    with olefile.OleFileIO(str(src)) as o:
        dirs=[n for n in ('   114','   112','   19') if o.exists([n,'Props'])]
        assert len(dirs)==1
        d=dirs[0]
        srcprops=o.openstream([d,'Props']).read()
        at=16;maps={}
        for _ in range(u16(srcprops,12)):
            size,key=struct.unpack_from('<II',srcprops,at);at+=12
            assert size>0 and at+size<=len(srcprops)
            if key in (131092,50331668):
                assert key not in maps
                b=srcprops[at:at+size];maps[key]={'sha256':sha(b),'offset':at,'size':size,'raw_target_fields':parse_map(b)}
            at+=size+(size&1)
        assert 131092 in maps
        m=maps[131092]['raw_target_fields']
        total_declared=any(22 in v['raw_target_fields'] for v in maps.values())
        meta=o.openstream([d,'TBkndTask','FixedMeta']).read()
        data=o.openstream([d,'TBkndTask','FixedData']).read()
        count=i32(meta,8);assert i32(meta,0)&0xffffffff==0xFADFADBA and len(meta)==16+47*count
        ns={'p':'http://schemas.microsoft.com/project'};xml=ET.parse(ref).getroot()
        tasks={int(t.findtext('p:UID',namespaces=ns)):t for t in xml.findall('p:Tasks/p:Task',ns)}
        rows={};deleted=set()
        for i in range(3,count):
            mp=16+i*47;st=i32(meta,mp+4);end=i32(meta,mp+51) if i+1<count else len(data)
            if st<0 or st>=end or end>len(data):continue
            if i32(meta,mp)&2:
                if st+m[86]['data_offset']+2<=end:deleted.add(u16(data,st+m[86]['data_offset']))
                continue
            if st+m[86]['data_offset']+4>end or st+m[23]['data_offset']+4>end:continue
            uid=i32(data,st+m[86]['data_offset']);identifier=i32(data,st+m[23]['data_offset'])
            if uid not in tasks or str(identifier)!=tasks[uid].findtext('p:ID',namespaces=ns):continue
            obs={}
            for fid in (21,438,439,41):
                f=m.get(fid)
                if f is None or f['block']!=0 or f['width']!=4 or f['category']!=(19 if fid==41 else 3):continue
                off=st+f['data_offset']
                if off+4<=end:
                    obs[str(fid)]={'offset':off,'raw_hex':data[off:off+4].hex(),'value':i32(data,off)}
            rows.setdefault(uid,[]).append(obs)
        checks=[]
        for uid,t in tasks.items():
            total=t.findtext('p:TotalSlack',namespaces=ns)
            if uid==0 or total is None:continue
            if uid in deleted or len(rows.get(uid,[]))!=1:continue
            r=rows[uid][0]
            if '438' not in r or '439' not in r or '41' not in r:continue
            expected=int(total)
            s,f=r['438']['value'],r['439']['value']
            ac=decode_source_observation('actual_start',r['41'])
            if ac['status'] not in ('SOURCE_NULL_DAY_CODE','NATIVE_LOCAL_TIMESTAMP_REVIEW_ONLY'):continue
            has_start=ac['status']=='NATIVE_LOCAL_TIMESTAMP_REVIEW_ONLY'
            diag=f if has_start else min(s,f)
            checks.append({'uid':uid,'expected_xml_total':expected,'native_source':r,'actual_start_status':ac['status'],'min_diagnostic':min(s,f),'actual_start_aware_diagnostic':diag,'min_match':min(s,f)==expected,'actual_start_aware_match':diag==expected})
    xml_totals=[int(t.findtext('p:TotalSlack',namespaces=ns)) for uid,t in tasks.items() if uid!=0 and t.findtext('p:TotalSlack',namespaces=ns) is not None]
    validated_rows=[{"fields":{"total_slack":None,"start_slack":x["native_source"].get("438"),
            "finish_slack":x["native_source"].get("439"),"actual_start":x["native_source"].get("41")}} for x in checks]
    disposition=total_slack_source_disposition("NOT_DECLARED_IN_CAPTURED_TASK_MAPS",validated_rows) if not total_declared else None
    return {'file':src.name,'source_sha256':sha(src.read_bytes()),'reference_file':ref.name,'reference_sha256':sha(ref.read_bytes()),
            'project_storage':d,'props_sha256':sha(srcprops),'fixed_meta_sha256':sha(meta),'fixed_data_sha256':sha(data),
            'explicit_task_maps':maps,'total_slack_declared':total_declared,'application_source_disposition_test':disposition,'publisher_xml_total_count':len(xml_totals),'publisher_xml_nonzero_count':sum(v!=0 for v in xml_totals),'publisher_xml_negative_count':sum(v<0 for v in xml_totals),
            'diagnostic_comparable':len(checks),'min_matches':sum(c['min_match'] for c in checks),'actual_start_aware_matches':sum(c['actual_start_aware_match'] for c in checks),'checks':checks,
            'reference_lane':'DIRECT_MSPDI_AFTER_MPP14' if d=='   114' else 'GENERATOR_DISTINCT_SAVED_FORMAT_STATE'}

if __name__=='__main__':
    root=Path(sys.argv[1]);out=[]
    for f in sorted((root/'corpus').glob('*.mpp')):
        stem=f.stem.rsplit('-mpp',1)[0];ref=root/'corpus'/(stem+'-mspdi.xml')
        if ref.is_file():out.append(examine(f,ref))
    Path(sys.argv[2]).write_text(json.dumps(out,indent=2)+'\n')
    for r in out:print(r['file'],r['total_slack_declared'],r['publisher_xml_total_count'],r['publisher_xml_nonzero_count'],r['diagnostic_comparable'],r['actual_start_aware_matches'])
