"""Verify exact native scalar payloads against raw DGN framing and restored DB.

Known layout cross-checked against pinned independent Cadkit source. This is
not an independent publisher geometry/curve evaluation or full DGN accuracy.
"""
import collections, hashlib, json, sqlite3, struct, sys
from pathlib import Path
import ezdgn


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def run(root):
    work=root/'mounted';ops=json.loads((work/'operation-results.json').read_text())
    assert len(ops)==4
    prior=json.loads((Path(__file__).resolve().parents[1]/'benchmark/manifests/GENERAL_DGN_NATIVE_TAG_SOURCE_EV231_RESULT.json').read_text())
    receipts={r['file']:r for r in prior['results']}; results=[]
    for op in ops:
        p=root/op['file'];ref=receipts[p.name];assert sha(p)==op['expected_sha256']==ref['source_sha256']
        assert op['archive_exact'] and op['independent_restore_exact'] and not op['failed_jobs']
        d=ezdgn.open_document(str(p));expected={};unknown=collections.Counter()
        # Raw native model record order; no use of the production observation function.
        for m in d.raw.models:
            items=m.graphical_objects
            for j,r in enumerate(items):
                if r.element_type not in (26,28):continue
                parent=items[j-1 if r.element_type==26 else j-2];pole=items[j+1 if r.element_type==26 else j-1]
                assert parent.element_type==27 and pole.element_type==21
                hdr=parent.primary_bytes
                assert int.from_bytes(hdr[104:108],'little')==2
                count=int.from_bytes(hdr[116:120] if r.element_type==26 else hdr[112:116],'little')
                assert len(r.primary_bytes)==32+count*8==len(r.raw_bytes)
                key=f'{m.storage_path}:{r.index}'
                expected[key]=(r.raw_bytes,tuple(v[0] for v in struct.iter_unpack('<d',r.raw_bytes[32:])),
                               f'{m.storage_path}:{parent.index}',f'{m.storage_path}:{pole.index}',
                               'KNOTS' if r.element_type==26 else 'WEIGHTS')
        for m in d.models:unknown.update(e.raw.element_type for e in m.unknown_elements)
        project=next(q for q in work.glob('project_*_'+p.stem) if not q.name.endswith('__original'))
        with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as db:
            assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
            assert not db.execute('pragma foreign_key_check').fetchall()
            assert db.execute('select count(*) from facts').fetchone()[0]==0
            rel,=db.execute('select archive_relpath from file_versions').fetchone();assert sha(project/'.serapeum'/rel)==sha(p)
            links=collections.Counter(key for key, in db.execute("select native_or_derivative_id from native_reader_records"))
            matches={};counts=collections.Counter(); scalars=0
            for key,j in db.execute("select native_or_derivative_id,raw_json from native_reader_records where record_type='dgn_native_unknown'"):
                row=json.loads(j);ob=row.get('spline_source_observation')
                if ob is None:continue
                assert key in expected and key not in matches
                raw,vals,par,pole,kind=expected[key]
                assert bytes.fromhex(row['raw']['raw_bytes']['data'])==raw
                assert tuple(ob['values'])==vals and ob['value_source_span']==[32,len(raw)]
                assert ob['parent_native_record_id']==par and ob['pole_native_record_id']==pole and ob['scalar_kind']==kind
                assert not ob['can_govern_measurement']
                for linked in (par,pole):assert links[linked]==1
                matches[key]=True;counts[kind]+=1;scalars+=len(vals)
            assert set(matches)==set(expected)
        results.append({'file':p.name,'source_url':ref['source_url'],'source_sha256':sha(p),'expected_scalar_arrays':len(expected),'matched_arrays':len(matches),'exact_scalar_values':scalars,'counts':dict(counts),'base_unknown_types':dict(unknown),'operation':op})
    fhwa=root/'Std501-1.dgn';assert sha(fhwa)=='45fb1dd2aa878354776a3eb9e892c4f4352e095dd2c64242e15b0189cd1462b9'
    d=ezdgn.open_document(str(fhwa));ext=[e for m in d.models for e in m.unknown_elements if e.raw.element_type==106]
    assert len(ext)==914
    assert all(e.raw.role=='standalone' and len(e.raw.primary_bytes)==112 and not e.raw.attribute_bytes and e.raw.primary_bytes[104:]==b'\0'*8 for e in ext)
    return {'checkpoint':'EV244','status':'OPEN','scope':'Source B-spline knots/weights and parent identity, exact native byte observations; no complete curve reconstruction or DGN general 95% claim.',
            'baseline':'ezdgn 0.3.2 exposes type26/28 as UNKNOWN and interprets scalar payload as generic display fields; actual raw arrays not surfaced before.',
            'layout_reference':'https://github.com/TNYCL/cadkit/blob/v0.5.8/crates/cadkit-dgn/src/native/decode_v8.rs','layout_sha256':sha(root/'decode_v8_pinned.rs'),
            'results':results,'aggregate':{'arrays_expected':sum(r['expected_scalar_arrays'] for r in results),'arrays_matched':sum(r['matched_arrays'] for r in results),'exact_scalar_values':sum(r['exact_scalar_values'] for r in results)},
            'type106_disposition':{'source_sha256':sha(fhwa),'records':len(ext),'zero_range':sum(e.common.range_uor==((0,0,0),(0,0,0)) for e in ext),'all_standalone_112_bytes_no_attributes_zero_tail':True,'reference':'https://bentleysystems.service-now.com/community?id=kb_article&sysparm_article=KB0055168','hold':'No scalar or geometry body in these immediate primary records; associations/extended auxiliary semantics not decoded. Generic extended graphical family not a dimension type; cannot claim they are irrelevant.'},
            'remaining':'DGN type33 display/style, extended objects and attachments; no automatic geometry interpretation or quantity approval. Type26/28 arrays recovered; curve reconstruction separate.'}

if __name__=='__main__':
    r=run(Path(sys.argv[1]));Path(sys.argv[2]).write_text(json.dumps(r,indent=2)+'\n');print(r['aggregate'])
