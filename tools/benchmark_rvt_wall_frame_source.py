"""Verify restored native wall axes and boxes; separately audit roof decomposition."""
import hashlib,json,math,sqlite3,struct,sys
from pathlib import Path
import rvt,ifcopenshell,ifcopenshell.geom,ifcopenshell.util.unit
from tools.benchmark_rvt_independent import shape_values,sha
from scripts.native_readers.rvt_compound_source import capture_windows


def axis_length(m,e):
    scale=ifcopenshell.util.unit.calculate_unit_scale(m)
    if not e.Representation:return None
    axes=[q for rep in e.Representation.Representations if rep.RepresentationIdentifier=='Axis' for q in rep.Items]
    if len(axes)!=1:return None
    q=axes[0]
    if q.is_a('IfcIndexedPolyCurve') and q.Segments is None:points=q.Points.CoordList
    elif q.is_a('IfcPolyline'):points=[v.Coordinates for v in q.Points]
    else:return None
    if len(points)!=2:return None
    return math.dist(*points)*scale


def run(root):
    work=root/'mounted';ops=json.loads((work/'operation-results.json').read_text());assert len(ops)==3
    prior=json.loads((Path(__file__).resolve().parents[1]/'benchmark/manifests/GENERAL_RVT_CROSS_RELEASE_EV242_RESULT.json').read_text());pinned={s.split('  ')[1]:s.split('  ')[0] for s in prior['sha_manifest'].splitlines()};out=[]
    for op,folder in zip(ops,('2022','2022-office','2024-office')):
        path=(root/'publisher'/folder if folder=='2024-office' else root/folder);p=next(path.glob('*.rvt'));ref=next(path.glob('*.ifc'))
        assert sha(p)==pinned[folder+'/'+p.name]==op['expected_sha256'] and sha(ref)==pinned[folder+'/'+ref.name]
        assert op['archive_exact'] and op['independent_restore_exact'] and not op['failed_jobs']
        project=next(q for q in work.glob('project_*_'+p.stem) if not q.name.endswith('__original'));dbpath=next(project.rglob('*.sqlite3'))
        with sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro',uri=True) as db:
            assert db.execute('pragma integrity_check').fetchone()[0]=='ok' and not db.execute('pragma foreign_key_check').fetchall()
            rows=[json.loads(v) for v, in db.execute("select raw_json from native_reader_records where record_type='rvt_native_wall_frame'")];assert db.execute('select count(*) from facts').fetchone()[0]==0
            info=json.loads(db.execute('select diagnostics_json from extraction_runs').fetchone()[0]);derived=dbpath.parent/info['derivative_archive_relpath'];assert sha(derived)==info['derivative_sha256']
        f=rvt.RevitFile(str(p));m=ifcopenshell.open(str(ref));d=ifcopenshell.open(str(derived));settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True);walls={str(e.Tag):e for e in m.by_type('IfcWall') if e.Tag};candidates={str(e.Tag):e for e in d.by_type('IfcWall') if e.Tag};assert len(rows)==len(walls)
        checks=[]
        for stream in sorted({r['stream'] for r in rows}):
            subset=[r for r in rows if r['stream']==stream];offsets=[o for r in subset for o in (r['prologue_inflated_offset'],r['native_inflated_offset'])];windows,receipt=capture_windows(f.read_stream(stream),offsets)
            for r in subset:
                pb=windows[r['prologue_inflated_offset']];nb=windows[r['native_inflated_offset']];a,b=r['bbox_source_span'];assert list(struct.unpack('<6d',pb[a:b]))==r['bbox_feet'];assert bytes(pb[:r['reference_source_span'][1]]).hex()==r['prologue_prefix_hex']
                c,z=r['line_source_span'];assert bytes(nb[c:z]).hex()==r['line_source_hex'];v=struct.unpack('<8d',nb[c+4:z]);assert list(v[:2])==[r['source_start_parameter_feet'],r['source_end_parameter_feet']] and list(v[2:5])==r['source_origin_feet'] and list(v[5:])==r['source_direction'];assert receipt['stored_stream_sha256']==r['stream_sha256'] and not r['can_govern_quantity']
                eid=str(r['element_id']);w=walls[eid];expected=shape_values(w,settings);observed=shape_values(candidates[eid],settings);a=axis_length(m,w);raw_length=(v[1]-v[0])*.3048;rawbox=max(r['source_bbox_extents_feet'][:2])*.3048;readerbox=max(r['reader_bbox_extents_feet'][:2])*.3048
                bbox_ok=all(math.isclose(x,y,rel_tol=.01,abs_tol=.005) for x,y in zip(expected['bbox_axis_extents_m'],observed['bbox_axis_extents_m']));volume_ok=math.isclose(expected['volume_m3'],observed['volume_m3'],rel_tol=.02,abs_tol=.001)
                checks.append({'element_id':eid,'source_line_length_m':raw_length,'source_bbox_run_m':rawbox,'reader_bbox_run_m':readerbox,'publisher_axis_length_m':a,'source_line_axis_equal':a is not None and math.isclose(a,raw_length,abs_tol=1e-6),'reader_bbox_axis_equal':a is not None and math.isclose(a,readerbox,abs_tol=1e-6),'source_bbox_matches_reader':r['source_bbox_matches_reader'],'expected_body':expected,'observed_body':observed,'bbox_match':bbox_ok,'volume_match':volume_ok,'byte_spans_verified':3,'upstream_body_source':r['upstream_body_source']})
        case={'folder':folder,'source_sha256':sha(p),'reference_sha256':sha(ref),'operation':op,'wall_count':len(rows),'source_frames_verified':len(checks),'source_bbox_reader_difference_count':sum(not x['source_bbox_matches_reader'] for x in checks),'publisher_axis_available':sum(x['publisher_axis_length_m'] is not None for x in checks),'raw_axis_exact_untrimmed':sum(x['source_line_axis_equal'] for x in checks),'reader_box_axis_exact':sum(x['reader_bbox_axis_equal'] for x in checks),'wall_body_extent_matches':sum(x['bbox_match'] for x in checks),'wall_body_volume_matches':sum(x['volume_match'] for x in checks),'checks':checks}
        if folder=='2024-office':
            pid='1200226';r,=[e for e in m.by_type('IfcRoof') if str(e.Tag)==pid];child,=[q for rel in r.IsDecomposedBy if rel.is_a('IfcRelAggregates') for q in rel.RelatedObjects if q.is_a('IfcSlab') and str(q.Tag)==pid and q.PredefinedType=='ROOF'];dst,=[e for e in d.by_type('IfcRoof') if str(e.Tag)==pid]
            assert not r.Representation and child.Representation and dst.Representation;ex=shape_values(child,settings);got=shape_values(dst,settings);assert all(math.isclose(x,y,abs_tol=1e-8) for x,y in zip(ex['bbox_axis_extents_m'],got['bbox_axis_extents_m'])) and math.isclose(ex['volume_m3'],got['volume_m3'],abs_tol=1e-8)
            case['roof_decomposition_review']={'tag':pid,'publisher_parent':'IfcRoof, no representation','publisher_child':'IfcSlab ROOF, explicit IfcRelAggregates with same Tag','publisher_parent_globalid':r.GlobalId,'publisher_child_globalid':child.GlobalId,'derivative':'IfcRoof tessellation direct body','expected':ex,'observed':got,'geometry_match':True,'class_difference_retained':True}
        out.append(case)
    return {'checkpoint':'EV247','status':'OPEN','scope':'Native axis and prologue bbox/reference-list byte evidence, independent Revit IFC body and axis review, explicit roof parent-child decomposition identity. No joined geometry reconstruction, authority, or general RVT 95%.','publisher_url':prior['publisher_url'],'publisher_commit':prior['publisher_commit'],'reader':'rvt 0.31.0 source-only','source_layout':'https://github.com/DrunkOnJava/rvt-rs','source_distribution_sha256':sha(root/'rvt-0.31.0.tar.gz'),'results':out,'remaining':'Narrow 2015–2023 axis-aligned wall body uses reader fallback joined-box trimming; layered joined geometry not reconstructed. 2024 office roof body is not absent: same Tag and parent-child relationship, shape exact, IFC class difference retained. Actual body and materials general acceptance remains open.'}

if __name__=='__main__':
 r=run(Path(sys.argv[1]));Path(sys.argv[2]).write_text(json.dumps(r,indent=2)+'\n');print([(x['folder'],x['source_frames_verified'],x['wall_body_extent_matches'],x['wall_body_volume_matches'],x['wall_count']) for x in r['results']])
