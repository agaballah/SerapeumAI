"""Audit genuine publisher RVT/IFC pairs across independently saved versions.

Run after freezing the IFC oracle with benchmark_rvt_independent.py before
reading RVT and mounting each file through the actual project extraction.
No scaffold geometry or material output is silently promoted to source truth.
"""
import collections,hashlib,json,math,re,sqlite3,sys
from pathlib import Path
import ifcopenshell,ifcopenshell.util.element as util,ifcopenshell.util.unit
from tools.benchmark_rvt_compound_source import audit
from tools.benchmark_rvt_independent import score,sha


def native_width_oracle(reference,links,types):
    model=ifcopenshell.open(str(reference));scale=ifcopenshell.util.unit.calculate_unit_scale(model)
    lookup={str(x['element_id']):types[x['type_id']] for x in links}
    expected=[];actual=[];checks=[]
    for wall in model.by_type('IfcWall'):
        tag=str(wall.Tag);mats={m.Name for m in util.get_materials(wall) if m.Name}
        want=[]
        for rel in wall.IsDefinedBy:
            d=rel.RelatingPropertyDefinition
            if not d.is_a('IfcElementQuantity'):continue
            for q in d.Quantities:
                if not q.is_a('IfcPhysicalComplexQuantity') or q.Discrimination!='Layer':continue
                name=q.Name
                if name not in mats:
                    suffix=re.fullmatch(r'(.+) \([2-9][0-9]*\)',name)
                    if suffix and suffix[1] in mats:name=suffix[1]
                widths=[v.LengthValue*scale for v in q.HasQuantities if v.is_a('IfcQuantityLength') and v.Name=='Width']
                if len(widths)==1 and widths[0]>0:want.append((name,round(widths[0],9)))
        if not want:continue
        got=[(q["material_name_reader_observation"],round(q["width_feet"]*.3048,9)) for q in lookup.get(tag,{}).get("rows",[]) if q["width_feet"]>0]
        w=collections.Counter(want);g=collections.Counter(got);match=sum((w&g).values())
        expected.extend(want);actual.extend(got)
        checks.append({"element_id":tag,"expected":want,"observed":got,"matched":match,"exact_sequence":want==got})
    correct=sum(x['matched'] for x in checks)
    return {"expected_positive_layer_widths":len(expected),"emitted_positive_layer_widths":len(actual),"matched_positive_layer_widths":correct,
            "recall_pct":100*correct/len(expected) if expected else None,"precision_pct":100*correct/len(actual) if actual else None,
            "wall_hosts":len(checks),"exact_sequence_hosts":sum(x['exact_sequence'] for x in checks),"checks":checks,
            "scope":"Publisher IFC constituent Qto layer Width, positive-width rows only; exact name and width rounded to 1nm in metres. Numbered duplicate material quantities resolve only to existing constituent name. Zero-width native rows are preserved but not in IFC oracle."}


def case(root,folder):
    final=root/'mounted-ev242'/(folder+'-final')
    work=final if final.is_dir() else root/'mounted-ev242'/folder
    oracle_path=root/f'{folder}-oracle.json';oracle=json.loads(oracle_path.read_text())
    op=json.loads((work/'operation-results.json').read_text())[0]
    project=next(p for p in work.glob('project_*') if not p.name.endswith('__original'))
    db=next(project.rglob('*.sqlite3'))
    original=next(project.glob('*.rvt'))
    assert sha(original)==oracle['source_sha256']==op['expected_sha256'] and op['archive_exact'] and op['independent_restore_exact']
    with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as c:
        assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
        info=json.loads(c.execute('select diagnostics_json from extraction_runs').fetchone()[0])
        derived=db.parent/info['derivative_archive_relpath'];assert sha(derived)==info['derivative_sha256']
        records=[(k,json.loads(v)) for k,v in c.execute('select record_type,raw_json from native_reader_records order by ordinal')]
    base=score(oracle,[v for k,v in records if 'id' in v and 'class_name' in v],
        [v for k,v in records if k=='rvt_derivative_material_association'],derived)
    # Strict byte re-read independently, after restore.
    native=audit(work,oracle_path)
    types={v['type_id']:v for k,v in records if k=='rvt_native_compound_layer_type'}
    links=[v for k,v in records if k=='rvt_native_compound_layer_link']
    ref=next((root/folder).glob('*.ifc'));assert sha(ref)==oracle['reference_sha256']
    widths=native_width_oracle(ref,links,types)
    return {"folder":folder,"source_sha256":op['expected_sha256'],"reference_sha256":sha(ref),"oracle_sha256":sha(oracle_path),
            "operation":op,"reader_version":info['reader_revision'],"derivative_review":base,
            "native_layer_review":native,"publisher_positive_layer_widths":widths,
            "native_type_count":len(types),"source_zero_width_type_rows":sum(q["width_feet"]==0 for t in types.values() for q in t["rows"]),
            "linked_zero_width_count":sum(v.get("zero_width_source_rows",0) for v in links),
            "count_bridges":dict(collections.Counter(v.get("count_bridge") for v in links)),
            "secondary_function_raw_counts":dict(collections.Counter(str(q["secondary_function_raw"]) for t in types.values() for q in t["rows"] if "secondary_function_raw" in q))}


def main(root,output):
    rows=[]
    for folder in ('2022','2024','2024-office','2025','2026','2027'):
        row=case(root,folder);rows.append(row)
        s=row['native_layer_review']['summary'];w=row['publisher_positive_layer_widths']
        print(folder,'native links',s['recovered_host_links'],s['eligible_hosts'],'widths',w['matched_positive_layer_widths'],w['expected_positive_layer_widths'],flush=True)
    output.write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':main(Path(sys.argv[1]),Path(sys.argv[2]))
