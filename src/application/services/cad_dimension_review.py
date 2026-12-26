"""Current original native CAD dimension evidence and explicit literal discrepancy.

This is a drawing inspection skill, not a measurement method, element identity,
quantity approval, or correction of authored geometry.
"""
from decimal import Decimal,InvalidOperation
from pathlib import Path
import json,shutil,tempfile
from src.application.services.source_quantity_observations import _source
from src.application.services.engineering_boq_workflow import UNITS
from src.application.services.drawing_quantity_inputs import _explicit_dimension_mm
from src.infra.services.document_reader_process import execute_reader
from src.engine.extractors.pdfium_vector_evidence import canonical

def _decimal(v):
    if type(v) not in (int,float,str):return None
    try:
        n=Decimal(str(v));return n if n.is_finite() else None
    except (ValueError,InvalidOperation):return None

def compare_dimension(r,code):
    """Keep source-recorded, independently derived, and written override distinct."""
    geo=_decimal(r.get('geometry_derived_measurement'));source=_decimal(r.get('source_recorded_measurement'))
    result={'status':'HOLD_UNQUALIFIED_LENGTH','source_recorded_mm':None,'geometry_derived_mm':None,'written_override_mm':None,'written_minus_geometry_mm':None,'geometry_computation_basis':'NATIVE_READER_DERIVED_SCALAR'}
    # Linear/aligned length only. Angles/ordinate/unsupported geometry are NOT lengths.
    if r.get('dimension_kind_code') not in (0,1) or code not in UNITS or r.get('measurement_unit')!=f'DXF_INSUNITS_{code}':return result
    factor=UNITS[code][1]*Decimal(1000)
    if source is not None:result['source_recorded_mm']=str(source*factor)
    if geo is not None and geo>0:
        # For explicitly cardinal rotated-linear dimensions independently
        # compute the projected length from stored definition endpoints in
        # decimal source units. This avoids binary-float display artifacts.
        # Matching below is computation agreement only, not a drawing tolerance.
        angle=_decimal(r.get('angle_deg'));points=r.get('definition_points') or {}
        a=points.get('defpoint2');b=points.get('defpoint3')
        if r.get('dimension_kind_code')==0 and angle is not None and angle%90==0 and isinstance(a,list) and isinstance(b,list) and len(a)==len(b)==3:
            p=[_decimal(v) for v in a];q=[_decimal(v) for v in b]
            if None not in p+q and p[2]==q[2]:
                ax=0 if angle%180==0 else 1;exact=abs(q[ax]-p[ax])
                if abs(exact-geo)>max(Decimal('0.000000001'),abs(exact)*Decimal('0.000000001')):
                    result['status']='HOLD_COORDINATE_READER_DISAGREEMENT';return result
                geo=exact;result['geometry_computation_basis']='DECIMAL_CARDINAL_NATIVE_ENDPOINT_PROJECTION'
        result['geometry_derived_mm']=str(geo*factor)
    literal=r.get('text_override')
    try:written=_explicit_dimension_mm(literal.strip()) if isinstance(literal,str) else None
    except (ValueError,ArithmeticError):written=None
    if written is not None:result['written_override_mm']=str(written)
    if r.get('measurement_status') in ('SOURCE_GEOMETRY_CONFLICT_HOLD','SCALAR_UNAVAILABLE'):
        result['status']='HOLD_NATIVE_SOURCE_GEOMETRY_CONFLICT_OR_MISSING';return result
    if geo is None or geo<=0:result['status']='HOLD_GEOMETRY_UNAVAILABLE';return result
    if written is None:result['status']='HOLD_NO_EXPLICIT_WRITTEN_LENGTH';return result
    diff=written-geo*factor;result['written_minus_geometry_mm']=str(diff)
    result['status']='EXACT_NUMERIC_AGREEMENT_REVIEW_ONLY' if diff==0 else 'DIFFERENT_WRITTEN_AND_GEOMETRY_REVIEW_ONLY'
    return result

def review_dimensions(db,project,vid):
    if db.project_id!=project:raise ValueError('Drawing project mismatch.')
    row,archive=_source(db,vid)
    if row['file_ext'].lower()!='.dxf':raise ValueError('Exact native DXF drawing required.')
    with tempfile.TemporaryDirectory(prefix='native-dimensions-') as td:
        local=Path(td)/'original.dxf';shutil.copyfile(archive,local)
        fresh=execute_reader('dxf',local,{'doc_id':'dimension-review','file_version_id':vid,'source_sha256':row['sha256'],'run_id':row['run_id']},include_appenders=False)
    if not fresh.success:raise ValueError('Protected original dimension read unavailable.')
    def stable(r):return {k:v for k,v in r.items() if k!='source_file'}
    source=[stable(r['data']) for r in fresh.records if r['type']=='dxf_dimension']
    stored=[dict(r) for r in db.execute('SELECT handle,layer,dimension_type,measurement,text_override,raw_json FROM cad_dimensions WHERE file_version_id=? ORDER BY handle',(vid,))]
    if len({r['handle'] for r in source})!=len(source) or not source:raise ValueError('Exact unique native dimension inventory unavailable.')
    current=[]
    for r in stored:
        native=stable(json.loads(r['raw_json']));current.append(native)
        if any(r[k]!=native.get(k) for k in ('handle','layer','dimension_type','measurement','text_override')):raise ValueError('Stored native dimension columns differ from source receipt.')
    source.sort(key=lambda r:r['handle'])
    if canonical(source)!=canonical(current):raise ValueError('Stored native dimension geometry differs from exact archived source.')
    drawings=db.execute('SELECT raw_json FROM cad_drawings WHERE file_version_id=?',(vid,)).fetchall();code=fresh.metadata.get('insunits')
    if type(code) is not int or len(drawings)!=1 or json.loads(drawings[0][0]).get('insunits')!=code:raise ValueError('Native insertion unit differs from current source.')
    result=[]
    for r in source:
        result.append({**r,'insunits':code,'literal_geometry_review':compare_dimension(r,code),'source_sha256':row['sha256'],'file_version_id':vid,'source_path':row['source_path'], 'authority':'DRAWING_DIMENSION_REVIEW_ONLY'})
    return result
