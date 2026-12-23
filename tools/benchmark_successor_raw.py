"""Independent source-versus-restored-record benchmark (bounded raw fidelity).
No product extractors are imported. This is not a semantic engineering score.
"""
import argparse,csv,hashlib,io,json,sqlite3
from pathlib import Path
from xml.etree import ElementTree as ET

def compare(expected,actual):
    keys=expected.keys() & actual.keys()
    correct=sum(expected[k]==actual[k] for k in keys)
    return {'expected':len(expected),'observed':len(actual),'correct':correct,
            'recall_pct':round(100*correct/len(expected),4) if expected else None,
            'precision_pct':round(100*correct/len(actual),4) if actual else None,
            'missing':len(expected.keys()-actual.keys()),'unexpected':len(actual.keys()-expected.keys()),
            'wrong':len(keys)-correct}

def flatten(obj,path=()):
    if isinstance(obj,dict):
        return {k:v for key,val in obj.items() for k,v in flatten(val,path+(str(key),)).items()}
    if isinstance(obj,list):
        return {k:v for i,val in enumerate(obj) for k,v in flatten(val,path+(i,)).items()}
    return {path:(type(obj).__name__,obj)}

def xml_inventory(element,path=()):
    out={path+('element',):(element.tag,tuple(sorted(element.attrib.items()))),
         path+('text',):element.text or ''}
    for index,child in enumerate(element):
        out.update(xml_inventory(child,path+(index,)))
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,action='append',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    results={}
    for work in a.work:
        for r in json.loads((work/'operation-results.json').read_text()):
            ext=r['extension']; name=r['file']; sha=r['expected_sha256']
            if ext not in ('.txt','.log','.md','.json','.yaml','.yml','.csv','.tsv','.xer','.xml'): continue
            path=a.corpus/name; assert hashlib.sha256(path.read_bytes()).hexdigest()==sha
            date=next(q for q in work.glob('project_'+sha[:12]+'_'+ext[1:]+'_*') if not q.name.endswith('__original'))
            con=sqlite3.connect(next(date.rglob('*.sqlite3')))
            assert r['independent_restore_exact']
            metrics={}
            if ext=='.xer':
                exp={}; table=None; fields=None
                for i,line in enumerate(path.read_text(encoding='cp1252').splitlines(),1):
                    t,*parts=line.split('\t')
                    if t=='%T':table=parts[0]
                    elif t=='%F':fields=parts
                    elif t=='%R':exp[i]=(table,fields,parts)
                obs={i:(t,json.loads(f),json.loads(v)) for i,t,f,v in con.execute('SELECT source_line,source_table,field_names_json,field_values_json FROM p6_raw_rows')} if con.execute("SELECT 1 FROM sqlite_master WHERE name='p6_raw_rows'").fetchone() else {}
                metrics['source_rows']=compare(exp,obs)
                metrics['source_fields']=compare({(i,j):(f[j] if j<len(f) else None,vv) for i,(_,f,v) in exp.items() for j,vv in enumerate(v)},
                                       {(i,j):(f[j] if j<len(f) else None,vv) for i,(_,f,v) in obs.items() for j,vv in enumerate(v)})
            elif ext=='.xml':
                exp=ET.parse(path).getroot()
                rows=con.execute("SELECT raw_json FROM mspdi_records WHERE record_kind='raw_xml_section' ORDER BY ordinal").fetchall()
                rawroot=con.execute("SELECT raw_json FROM mspdi_records WHERE record_kind='raw_xml_root'").fetchone()
                obs={}
                if rawroot:
                    root=json.loads(rawroot[0]);obs[('element',)]=(root['tag'],tuple(sorted(root['attributes'].items())));obs[('text',)]=root['text'] or ''
                for (v,) in rows:
                    d=json.loads(v);obs.update(xml_inventory(ET.fromstring(d['xml']),(d['section_index'],)))
                metrics['complete_source_xml_elements_and_values']=compare(xml_inventory(exp),obs)
                metrics['top_level_sections']=compare({i:x.tag for i,x in enumerate(exp)},{json.loads(v)['section_index']:json.loads(v)['tag'] for (v,) in rows})
            else:
                exp=path.read_text(encoding='utf-8-sig')
                obs=''.join(v or '' for (v,) in con.execute('SELECT text_content FROM pdf_pages ORDER BY page_no'))
                metrics['source_lines']=compare(dict(enumerate(exp.splitlines(keepends=True))),dict(enumerate(obs.splitlines(keepends=True))))
                if ext in ('.csv','.tsv'):
                    delim=',' if ext=='.csv' else '\t'
                    def cells(s):return {(i,j):v for i,row in enumerate(csv.reader(io.StringIO(s),delimiter=delim)) for j,v in enumerate(row)}
                    metrics['source_cells_via_retained_text']=compare(cells(exp),cells(obs))
                elif ext in ('.json','.yaml','.yml'):
                    if ext=='.json': parse=json.loads
                    else:
                        import yaml
                        parse=yaml.safe_load
                    metrics['scalar_paths_via_retained_text']=compare(flatten(parse(exp)),flatten(parse(obs)))
            con.close()
            results[name]={'file':name,'extension':ext,'source_sha256':sha,'raw_fidelity_metrics':metrics,
                           'scope':'Actual independently restored extraction records; no certified facts or measurement.'}
    a.output.write_text(json.dumps({'scope':'Independent raw fidelity by relevant information type, not blanket engineering accuracy. Missing or unmeasured domains remain open.','cases':list(results.values())},indent=2)+'\n')
if __name__=='__main__':main()
