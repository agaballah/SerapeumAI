"""Compare selected native dimension labels on restored FHWA drawings to Poppler.

Written observations only: no assignment to elements/geometry or measurement.
"""
import argparse, collections, hashlib, json, re, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page, select_written_text
DIGEST='10bff2699c4d2c6f717dba629e19b359044ee3479b51d7898f15365ab5f4365e'

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def center(row):
    a,b,c,d=row['bbox'];return ((a+c)/2,(b+d)/2)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--source',type=Path,required=True)
    p.add_argument('--restored-project',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    archived=a.restored_project/'.serapeum/originals/sha256'/DIGEST[:2]/DIGEST
    assert sha(a.source)==sha(archived)==DIGEST
    pages=[]
    for page in (1,2):
        text=subprocess.check_output(['pdftotext','-f',str(page),'-l',str(page),'-layout',str(a.source),'-'],text=True)
        evidence=read_pdfium_written_page(archived,DIGEST,page)
        if page==1:
            pattern=r'2\'-0"|12"|2"(?=\s+clear)|4"\s*x\s*4"|15 inches'
            expected=collections.Counter(re.findall(pattern,text))
            values={'2\'-0"':'24','12"':'12','2"':'2','4" x 4"':'4 × 4','15 inches':'15'}
        else:
            expected=collections.Counter(re.findall(r'(?<![0-9])(?:610|305|51(?=\s+clear)|380 mm)(?![0-9])',text))
            values={'610':'610','305':'305','51':'51','380 mm':'380'}
            assert len(evidence['unit_notes'])==1
            assert 'Dimensions without units are millimeters' in text
        actual=collections.Counter()
        matched=[]
        for r in evidence['candidates']:
            if r['literal'] not in values or r['value']!=values[r['literal']]:
                continue
            if r['unit'] is None:
                result=select_written_text(evidence,center(r),center(evidence['unit_notes'][0]))
            else:
                result=select_written_text(evidence,center(r))
            assert result['status']=='WRITTEN_TEXT_REVIEW_ONLY' and not result['engineering_dimension_verified']
            assert result['unit']==('in' if page==1 else 'mm')
            actual[r['literal']]+=1
            matched.append({k:r[k] for k in ('literal','value','bbox','source_char_range')})
        assert expected==actual,(page,expected,actual)
        pages.append({'page':page,'independent_label_count':sum(expected.values()),'matched_label_count':sum(actual.values()),'labels':dict(actual),'observations':matched,'unit_notes':evidence['unit_notes']})
    a.output.write_text(json.dumps({'scope':'Selected explicit imperial and metric dimension labels; independent Poppler inventory and restored archived PDFium native text, exact character span and bbox, selected unit-note provenance, no geometry association or takeoff. Both pages say NO SCALE.','source_sha256':DIGEST,'pages':pages},indent=2)+'\n')
if __name__=='__main__':main()
