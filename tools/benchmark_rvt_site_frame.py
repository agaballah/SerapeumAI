"""Diagnose explicit IFC site-frame differences, never fit a transform to tested bodies."""
import argparse,json,hashlib
from pathlib import Path
import ifcopenshell,ifcopenshell.geom
from ifcopenshell.util.placement import get_local_placement
from ifcopenshell.util.unit import calculate_unit_scale
import numpy as np

def frame(model):
    sites=model.by_type('IfcSite')
    if len(sites)!=1 or not sites[0].ObjectPlacement:raise ValueError("Unique explicit site placement required")
    s=sites[0];m=get_local_placement(s.ObjectPlacement);r=m[:3,:3]
    if not np.allclose(r.T@r,np.eye(3),atol=1e-8) or not np.isclose(np.linalg.det(r),1,atol=1e-8):raise ValueError("Rigid right-handed frame required")
    return {'guid':s.GlobalId,'rotation':r.tolist(),'origin_m':(m[:3,3]*calculate_unit_scale(model)).tolist()}

def boxes(model,frame_,oracle):
    settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True)
    r=np.array(frame_['rotation']);o=np.array(frame_['origin_m'])
    lookup={}
    for e in model.by_type('IfcElement'):
        k=str(getattr(e,'Tag',None))
        if k in oracle['elements'] and 'geometry' in oracle['elements'][k] and e.is_a(oracle['elements'][k]['category']):
            lookup.setdefault(k,[]).append(e)
    rows={}
    for k,v in oracle['elements'].items():
        if 'geometry' not in v:continue
        if 'hold' in v['geometry']:rows[k]={'hold':'Original reference geometry hold'};continue
        es=lookup.get(k,[])
        if len(es)!=1:rows[k]={'hold':'Missing/ambiguous typed ID'};continue
        try:
            shape=ifcopenshell.geom.create_shape(settings,es[0]);verts=np.asarray(shape.geometry.verts).reshape(-1,3)
            if not verts.size:raise ValueError("empty mesh")
            rows[k]={'site_local_extents_m':np.ptp((verts-o)@r,axis=0).tolist()}
        except Exception as exc:rows[k]={'hold':str(exc)[:180]}
    return rows

def main():
    p=argparse.ArgumentParser()
    for key in ('reference','derivative','oracle','output'):p.add_argument(key)
    a=p.parse_args();oracle=json.loads(Path(a.oracle).read_text())
    sha=lambda x:hashlib.sha256(Path(x).read_bytes()).hexdigest()
    assert sha(a.reference)==oracle['reference_sha256']
    ref=ifcopenshell.open(a.reference);derivative=ifcopenshell.open(a.derivative)
    f,g=frame(ref),frame(derivative);assert f['guid']==g['guid'],"Site identities do not match"
    e=boxes(ref,f,oracle);o=boxes(derivative,g,oracle);rows=[]
    for k,v in e.items():
        w=o[k];match=None
        if 'site_local_extents_m' in v and 'site_local_extents_m' in w:
            match=all(abs(x-y)<=max(.005,.01*abs(x)) for x,y in zip(v['site_local_extents_m'],w['site_local_extents_m']))
        rows.append({'id':k,'expected':v,'observed':w,'match':match})
    n=sum('site_local_extents_m' in v for v in e.values());emitted=sum(x['match'] is not None for x in rows);correct=sum(x['match'] is True for x in rows)
    result={'scope':'Post-discovery diagnostic only; original global-axis failure retained. Same IFC site GUID and explicit independent site placement rotations; local extents do not prove georeferencing or solid correctness. No fitted transform, quantity authority or substitution of the frozen benchmark.','reference_sha256':sha(a.reference),'derivative_sha256':sha(a.derivative),'original_oracle_sha256':sha(a.oracle),'publisher_frame':f,'derivative_frame':g,'coordinate_frame_matches':bool(np.allclose(f['rotation'],g['rotation'],atol=1e-8) and np.allclose(f['origin_m'],g['origin_m'],atol=.005)),'expected':n,'emitted':emitted,'correct':correct,'local_extent_recall_pct':100*correct/n if n else None,'local_extent_precision_pct':100*correct/emitted if emitted else None,'rows':rows}
    Path(a.output).write_text(json.dumps(result,indent=2)+'\n');print(n,emitted,correct,result['coordinate_frame_matches'])
if __name__=='__main__':main()
