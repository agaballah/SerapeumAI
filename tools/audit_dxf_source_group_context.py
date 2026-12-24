"""Post-run independent DXF source context audit. Preserves frozen prior score;
disambiguates repeated group 40 at source embedded-object boundary and original
paper space VIEWPORT handles from BLOCKS. Neither output-derived oracle change
nor source modification; exact original raw tags establish the distinction.
"""
import json,sqlite3,sys
from pathlib import Path
from tools.benchmark_new_native_corpus import cad_oracle,score,sha
p=Path(sys.argv[1]);root=Path(sys.argv[2]);out=Path(sys.argv[3])
ei,ef,_,_=cad_oracle(p)
lines=p.read_text(encoding='utf-8-sig').splitlines();records=[];section=None;cur=None;block=None
for i in range(0,len(lines),2):
    k=int(lines[i]);v=lines[i+1]
    if k==0:
        if cur:
            if cur[0][1]=='BLOCK':block=next((v for c,v in cur if c==2),None)
            if cur[0][1]=='ENDBLK':block=None
            records.append((section,block,cur))
        cur=[(k,v.strip())]
        if v.strip()=='ENDSEC':section=None
    elif k==2 and cur and cur[0]==(0,'SECTION'):section=v.strip()
    elif cur:cur.append((k,v))
added=[];corrected=[]
for sec,block,tags in records:
    typ=tags[0][1];h=next((v.strip() for k,v in tags if k==5),None)
    if typ=='VIEWPORT' and sec=='BLOCKS' and block and block.casefold().startswith('*paper_space'):
        layer=next(v.strip().casefold() for k,v in tags if k==8)
        if h not in ei:ei[h]=(typ,layer);added.append({'handle':h,'type':typ,'source_block':block,'layer':layer})
    if typ=='MTEXT' and sec=='ENTITIES' and (h,'height') in ef:
        end=next((j for j,(k,v) in enumerate(tags) if k==101 and v.strip()=='Embedded Object'),None)
        if end is not None:
            values=[float(v) for k,v in tags[:end] if k==40]
            later=[float(v) for k,v in tags[end:] if k==40]
            if len(values)==1 and later:
                new=round(values[0],8);old=ef[h,'height']
                if new!=old:corrected.append({'handle':h,'entity_nominal_height':new,'embedded_group40':later,'old_flat_tag_oracle':old});ef[h,'height']=new
proj=next(q for q in root.glob('project_'+sha(p)[:12]+'_dxf_*') if not q.name.endswith('__original'))
with sqlite3.connect(next(proj.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
    a={}
    for table in ('cad_entities','cad_text_annotations','cad_dimensions'):
        for h,j in c.execute(f'select handle,raw_json from {table}'+(" where layout!='summary'" if table=='cad_entities' else '')):
            v=json.loads(j);a[h]=(v.get('entity_type','DIMENSION'),v.get('layer','0').casefold(),v)
    ai={h:(v[0],v[1]) for h,v in a.items() if v[0] not in ('VERTEX','SEQEND','ATTRIB')}
    af={}
    for h,k in ef:
        if h not in a or k not in a[h][2]:continue
        v=a[h][2][k]
        if k=='vertices':v=[{kk:round(float(vv),8) for kk,vv in pt.items()} for pt in v]
        elif isinstance(v,float):v=round(v,8)
        af[h,k]=v
res={'source_sha256':sha(p),'source_original_layout_viewports':added,'source_context_oracle_disambiguation':corrected,'identities_including_original_layout_viewports':score(ei,ai),'explicit_source_fields_context_scoped':score(ef,af),'wrong_identity':[(h,ei[h],ai[h]) for h in ei.keys()&ai.keys() if ei[h]!=ai[h]],'authority':['https://help.autodesk.com/cloudhelp/2017/ENU/AutoCAD-DXF/files/GUID-5E5DB93B-F8D3-4433-ADF7-E92E250D2BAB.htm','https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-66D32572-005A-4E23-8B8B-8726E8C14302.htm'],'remaining':'Original initial scores retained. Embedded object geometry fields unscored. ACAD_TABLE layer mismatch real; complex unsupported geometry separate.'}
out.write_text(json.dumps(res,indent=2)+'\n');print(res)
