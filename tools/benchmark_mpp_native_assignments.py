"""Independent MPP14 native fixed assignment verification against Project XML."""
import argparse,collections,hashlib,json,re,sqlite3,struct
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET
import olefile

NS={'m':'http://schemas.microsoft.com/project'}
FIELDS={'uid':'UID','task_uid':'TaskUID','resource_uid':'ResourceUID','units':'Units',
        'work':'Work','actual_work':'ActualWork','regular_work':'RegularWork','remaining_work':'RemainingWork',
        'start':'Start','finish':'Finish','cost':'Cost','actual_cost':'ActualCost','remaining_cost':'RemainingCost'}
WORK={'work','actual_work','regular_work','remaining_work'}
NUM={'units','cost','actual_cost','remaining_cost'}
def sha(b):return hashlib.sha256(b).hexdigest()
def val(k,v):
    if v in (None,''):return None
    if k in WORK:
        m=re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?',v)
        if not m:return None
        return Decimal(m[1] or 0)*60+Decimal(m[2] or 0)+Decimal(m[3] or 0)/60
    if k in NUM:return Decimal(v)
    if k.endswith('uid'):return int(v)
    return v
def metric(exp,obs):
    return {'expected':len(exp),'correct':sum(obs.get(k)==v for k,v in exp.items()),
            'emitted_in_reference_scope':sum(k in exp for k in obs)}
def run(base):
    sources={r['file']:r for r in json.loads((base/'sources.json').read_text())}
    results=[]
    for op in json.loads((base/'op'/'operation-results.json').read_text()):
        path=base/'corpus'/op['file'];ref=path.with_suffix('.xml')
        assert sha(path.read_bytes())==sources[path.name]['sha256'] and sha(ref.read_bytes())==sources[ref.name]['sha256']
        assert op['archive_exact'] and op['independent_restore_exact']
        root=next(p for p in (base/'op').glob('project_'+op['expected_sha256'][:12]+'_*') if not p.name.endswith('__original'))
        db=next(root.rglob('*.sqlite3'))
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as c:
            assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
            info=json.loads(c.execute('select diagnostics_json from extraction_runs').fetchone()[0])
            assert info['mpp_native_assignments_status']=='REVIEW_ONLY',info.get('coverage_holds')
            raw=c.execute("select source_uid,raw_json from mspdi_records where record_kind='mpp_native_assignment_field' order by ordinal").fetchall()
            cache=db.parent/info['mpp_cached_observations_archive_relpath']
            assert sha(cache.read_bytes())==info['mpp_cached_observations_sha256']
            derivative=ET.parse(db.parent/info['derivative_archive_relpath']).getroot()
        rows={u:json.loads(j) for u,j in raw};summary=info['mpp_native_assignments_summary']
        with olefile.OleFileIO(path) as o:
            props=o.openstream(['   114','Props']).read()
            meta=o.openstream(['   114','TBkndAssn','FixedMeta']).read()
            data=o.openstream(['   114','TBkndAssn','FixedData']).read()
            vm=o.openstream(['   114','TBkndAssn','VarMeta']).read()
        for name,b in [('props',props),('fixed_meta',meta),('fixed_data',data),('var_meta',vm)]:
            assert sha(b)==summary[name+'_sha256']
        maps={}
        for key,label in [(131095,'map'),(50331671,'secondary_map')]:
            a=summary[label+'_props_offset'];size,k=struct.unpack_from('<ii',props,a-12)
            assert k==key;maps[label]=props[a:a+size];assert sha(maps[label])==summary[label+'_sha256']
        varids={struct.unpack_from('<i',vm,i)[0] for i in range(24,len(vm),12)}
        active={str(struct.unpack_from('<i',data,struct.unpack_from('<i',meta,i+4)[0])[0]) for i in range(16,len(meta),34) if meta[i]==0}
        assert set(rows)==active&{str(x) for x in varids}
        observations=0
        for u,row in rows.items():
            for k,buf,length in [('fixed_meta',meta,34),('var_meta',vm,12)]:
                offset=row[k+'_offset'];assert buf[offset:offset+length].hex()==row[k+'_hex']
            for field,o in row['fields'].items():
                for k,label in [('field_map','map'),('secondary_field_map','secondary_map')]:
                    m=o[k];assert maps[label][m['map_offset']:m['map_offset']+28].hex()==m['map_record_hex']
                b=bytes.fromhex(o['bytes_hex']);assert data[o['offset']:o['offset']+len(b)]==b
                observations+=1
        refxml=ET.parse(ref).getroot()
        refs={t.findtext('m:UID',namespaces=NS):t for t in refxml.findall('m:Assignments/m:Assignment',NS)}
        old={t.findtext('m:UID',namespaces=NS):t for t in derivative.findall('m:Assignments/m:Assignment',NS)}
        fields={}
        for k,tag in FIELDS.items():
            exp={u:v for u,t in refs.items() if (v:=val(k,t.findtext('m:'+tag,namespaces=NS))) is not None}
            obs={u:v for u,t in rows.items() if (v:=t['fields'][k]['decoded_source_observation']['value']) is not None}
            if k in NUM or k in WORK:obs={u:Decimal(v) for u,v in obs.items()}
            prev={u:v for u,t in old.items() if (v:=val(k,t.findtext('m:'+tag,namespaces=NS))) is not None}
            fields[k]={'native':metric(exp,obs),'derivative':metric(exp,prev),
                       'native_mismatch':[[u,str(exp[u]),str(obs.get(u))] for u in exp if obs.get(u)!=exp[u]]}
        results.append({'file':path.name,'source_sha256':sources[path.name]['sha256'],'reference_sha256':sources[ref.name]['sha256'],
                        'native_byte_fields':observations,'native_assignments':len(rows),'reference_assignments':len(refs),
                        'native_extra_uids':sorted(rows.keys()-refs.keys()),'native_missing_uids':sorted(refs.keys()-rows.keys()),
                        'derivative_extra_uids':sorted(old.keys()-refs.keys()),'derivative_missing_uids':sorted(refs.keys()-old.keys()),
                        'source_row_accounting':{k:summary[k] for k in ('row_count','inactive_count','held_count')},
                        'fields':fields,'operation':op})
    return results

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('base',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
    results=run(a.base)
    a.output.write_text(json.dumps(results,indent=2)+'\n')
    for r in results:
        print(r['file'],r['native_assignments'],r['reference_assignments'],r['native_byte_fields'],r['derivative_extra_uids'],{k:v['native_mismatch'] for k,v in r['fields'].items() if v['native_mismatch']})
