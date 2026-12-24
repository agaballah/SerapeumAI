"""Compare mounted/restored DGN records with the exact raw parser inventory."""
import argparse,collections,hashlib,json,sqlite3,struct,math
from pathlib import Path
import ezdgn

SHA='45fb1dd2aa878354776a3eb9e892c4f4352e095dd2c64242e15b0189cd1462b9'

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def key(obj):return obj.stream_path,obj.inflated_offset,obj.index

def raw_key(row):return row['stream_path'],row['inflated_offset'],row['index']

def score(source,work):
    source,work=source.resolve(),work.resolve();assert sha(source)==SHA
    operation=json.loads((work/'operation-results.json').read_text())[0];assert operation['archive_exact'] and operation['independent_restore_exact'] and operation['required_data_presence']
    project=next(p for p in work.glob('project_*_dgn_*') if not p.name.endswith('__original'));db=next(project.rglob('*.sqlite3'))
    drawing=ezdgn.open_document(str(source));raw=drawing.raw
    expected={}
    for model in raw.models:
        for obj in model.graphical_objects:expected[('graphical',*key(obj))]=obj.raw_bytes
        for obj in model.control_objects:expected[('control',*key(obj))]=obj.raw_bytes
        for page in model.graphical_auxiliary_pages+model.control_auxiliary_pages:
            for obj in page.records:expected[('auxiliary',*key(obj))]=obj.raw_bytes
    for page in raw.named_pages:
        for obj in page.objects:expected[('named',*key(obj))]=obj.raw_bytes
    for page in raw.named_auxiliary_pages:
        for obj in page.records:expected[('auxiliary',*key(obj))]=obj.raw_bytes
    assert len(expected)==raw.total_object_count+sum(len(p.records) for m in raw.models for p in m.graphical_auxiliary_pages+m.control_auxiliary_pages)+sum(len(p.records) for p in raw.named_auxiliary_pages)
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as c:
        archive=project/'.serapeum'/c.execute('select archive_relpath from file_versions').fetchone()[0];assert sha(archive)==SHA
        rows=[(kind,i,json.loads(value),digest) for kind,i,value,digest in c.execute('select record_type,native_or_derivative_id,raw_json,derivative_sha256 from native_reader_records')];assert len(set(i for _,i,_,_ in rows))==len(rows)
        meta=json.loads(c.execute('select diagnostics_json from extraction_runs').fetchone()[0])['native_ezdgn'];assert meta['source_sha256']==SHA
        assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
        facts=c.execute('select count(*) from facts').fetchone()[0]
    got={};counts=collections.Counter();marker_rows=[];leader_rows=[]
    for kind,identifier,row,digest in rows:
        counts[kind]+=1;assert digest==SHA
        if kind in ('dgn_native_entity','dgn_native_unknown','dgn_native_structure','dgn_raw_control','dgn_raw_named','dgn_raw_auxiliary'):
            family='graphical' if kind.startswith('dgn_native_') else kind.removeprefix('dgn_raw_');r=row['raw'];k=(family,*raw_key(r));assert k not in got
            got[k]=bytes.fromhex(r['raw_bytes']['data']);assert got[k]==expected[k]
            dimension=row.get('dimension_source_observation')
            if dimension:
                assert dimension['display_value_status']=='NOT_DECODED_REVIEW_ONLY';primary=got[k][:r['attribute_words']*2]
                for m in dimension['escaped_marker_observations']:
                    assert primary[m['marker_offset_bytes']:m['literal_offset_bytes']]==b'\xff\xfe\x01\x00' and primary[m['literal_offset_bytes']:m['literal_end_exclusive_bytes']].hex()==m['literal_hex'] and primary[m['literal_end_exclusive_bytes']]==0
                    marker_rows.append({'native_record_id':identifier,**m})
                if dimension.get('note_point_status')=='SOURCE_NOTE_POINTS_REVIEW_ONLY':
                    assert dimension['can_govern_measurement'] is False
                    pts=[list(struct.unpack_from('<3d',primary,i)) for i in dimension['note_point_byte_offsets']]
                    assert pts==dimension['note_points_uor']
                    leader_rows.append({'native_record_id':identifier,'model_storage_path':row['model_storage_path'],'element_id':row['common']['element_id'],'master_unit':dimension['model_master_unit'],'master_points':dimension['note_points_master'],'point_byte_offsets':dimension['note_point_byte_offsets']})
        elif kind=='dgn_native_model':
            rm=next(m for m in raw.models if m.storage_path==identifier)
            assert bytes.fromhex(row['model_header_stream_bytes']['data'])==rm.model_header_stream_bytes
            assert bytes.fromhex(row['model_header_bytes']['data'])==rm.model_header_bytes
            assert bytes.fromhex(row['raw_model_index']['raw_bytes']['data'])==rm.index.raw_bytes
    assert got==expected
    direct_text=[(m.metadata.storage_path,e.raw.index,e.data.text) for m in drawing.models for e in m.elements if getattr(e.data,'text',None)]
    stored_text=[(q['model_storage_path'],q['raw_index'],q['source_text']) for q in meta['all_native_text_observations']];assert direct_text==stored_text
    return {'scope':'Exact raw decoded framing of parsed native DGN graphical/control/named/auxiliary objects, compared against mounted and independently restored records. No payload semantics for unknown extended objects or generated dimensions, no quantity authority.',
            'source_sha256':SHA,'operation':operation,'expected_raw_count':len(expected),'restored_exact_raw_count':len(got),'records_by_type':dict(counts),'total_persisted_records':len(rows),
            'all_native_text_observations':len(stored_text),'projected_text_summary_count':len(meta['text']),'dimension_source_count':meta['dimension_source_count'],
            'dimension_marker_observations':marker_rows,'raw_reference_attachment_records':meta['raw_reference_attachment_record_count'],'raw_reference_override_records':meta['raw_reference_override_record_count'],'note_leader_observations':leader_rows,'facts_created':facts}

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();r=score(a.source,a.work);a.output.write_text(json.dumps(r,ensure_ascii=False,indent=2)+'\n');print(r['expected_raw_count'],r['restored_exact_raw_count'],r['total_persisted_records'],r['all_native_text_observations'],len(r['dimension_marker_observations']),r['facts_created'])
if __name__=='__main__':main()
