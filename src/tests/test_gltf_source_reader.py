"""Original authored glTF evidence; no invented BIM facts or external reads."""
import base64
import hashlib
import json
import struct
from pathlib import Path
from src.engine.extractors.gltf_source import GltfSourceExtractor

def fixture():
    binary=struct.pack('<9f3H',0,0,0,2,0,0,0,3,0,0,1,2)
    obj={"asset":{"version":"2.0"},"scene":0,"scenes":[{"nodes":[0]}],
         "nodes":[{"name":"Door A","mesh":0,"translation":[1,2,3]}],
         "meshes":[{"primitives":[{"attributes":{"POSITION":0},"indices":1,"material":0}]}],
         "materials":[{"name":"Finish","pbrMetallicRoughness":{"baseColorFactor":[1,0.5,0,1]}}],
         "buffers":[{"byteLength":len(binary)}],
         "bufferViews":[{"buffer":0,"byteLength":36},{"buffer":0,"byteOffset":36,"byteLength":6}],
         "accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[2,3,0]},
                      {"bufferView":1,"componentType":5123,"count":3,"type":"SCALAR"}]}
    return obj,binary

def glb(obj,binary):
    raw=json.dumps(obj).encode();raw+=b' '*(-len(raw)%4);binary+=b'\0'*(-len(binary)%4)
    return struct.pack('<4sII',b'glTF',2,12+8+len(raw)+8+len(binary))+struct.pack('<II',len(raw),0x4e4f534a)+raw+struct.pack('<II',len(binary),0x004e4942)+binary

def test_embedded_glb_and_inline_gltf(tmp_path):
    obj,binary=fixture()
    path=tmp_path/'model.glb';path.write_bytes(glb(obj,binary))
    t=tmp_path/'model.gltf';obj['buffers'][0]['uri']='data:application/octet-stream;base64,'+base64.b64encode(binary).decode();t.write_text(json.dumps(obj))
    for f in (path,t):
        r=GltfSourceExtractor().extract(f)
        assert r.success and r.metadata['partial']
        m=r.metadata['gltf_source'];assert m['decoded_position_accessors']==m['decoded_index_accessors']==1
        assert m['scene_counts']['nodes']==1 and m['source_sha256']==hashlib.sha256(f.read_bytes()).hexdigest()
        rows={x['data']['raw']['pointer']:x['data']['raw'] for x in r.records}
        a=rows['/accessors/0']['binary_receipt'];assert a['decoded_min']==[0,0,0] and a['decoded_max']==[2,3,0]
        assert rows['/nodes/0']['authored']['translation']==[1,2,3]
        assert all(not x['can_govern_truth'] for x in rows.values())
        assert not m['external_resources_opened']

def test_external_and_malformed_are_honest_holds(tmp_path):
    obj,binary=fixture();obj['buffers'][0]['uri']='file:///unknown/private.bin'
    p=tmp_path/'external.gltf';p.write_text(json.dumps(obj));r=GltfSourceExtractor().extract(p)
    assert r.success and r.metadata['partial'] and r.metadata['gltf_source']['decoded_position_accessors']==0
    assert any('external' in h.lower() for h in r.metadata['coverage_holds'])
    p=tmp_path/'broken.glb';p.write_bytes(b'glTFinvalid')
    assert not GltfSourceExtractor().extract(p).success
    p=tmp_path/'duplicate.gltf';p.write_text('{"asset":{"version":"2.0"},"nodes":[],"nodes":[]}')
    assert not GltfSourceExtractor().extract(p).success

def test_actual_isolated_intake_retains_original_and_scene_records(tmp_path):
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.file_inspector_presentation import build_file_inspector_payload
    obj,binary=fixture();p=tmp_path/'model.glb';p.write_bytes(glb(obj,binary))
    db=run_ingest(tmp_path,[p])
    try:
        vid,rel,digest,state,raw=db.execute('SELECT fv.file_version_id,fv.archive_relpath,fv.sha256,er.status,er.diagnostics_json FROM file_versions fv JOIN extraction_runs er USING(file_version_id)').fetchone()
        m=json.loads(raw)['gltf_source']
        assert state=='PARTIAL' and m['decoded_position_accessors']==1
        assert (Path(db.root_dir)/rel).read_bytes()==p.read_bytes()
        assert digest==hashlib.sha256(p.read_bytes()).hexdigest()
        rows=db.execute("SELECT raw_json FROM native_reader_records WHERE file_version_id=? ORDER BY ordinal",(vid,)).fetchall()
        assert len(rows)==m['source_record_count']
        assert any(json.loads(row[0]).get('pointer')=='/nodes/0' for row in rows)
        payload=build_file_inspector_payload(db,file_version_id=vid)
        assert 'glTF' in json.dumps(payload)
        from src.application.services.project_readiness import read_intake_readiness
        from src.application.services.trial_diagnostics import build_report
        readiness=read_intake_readiness(db,'offline',{str(p):digest},enumerated=True)
        diag=build_report(db,'offline',readiness)
        source=diag['intake']['files'][0]
        assert source['format']=='.glb' and source['reader']=='gltf'
        assert source['native_status']=='NATIVE_GLTF_REVIEW_ONLY'
        assert 'Door A' not in json.dumps(diag)
    finally:db.close_all_connections()
