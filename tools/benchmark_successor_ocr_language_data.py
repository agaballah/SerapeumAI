"""Local OCR-only candidate comparison; never changes production runtime or gold."""
import argparse, hashlib, json, os, re, time
from pathlib import Path
from PIL import Image
from src.engine.extractors import local_ocr
from tools.benchmark_successor_ocr_anchors import DRAWING, CHART, SCATTER, norm

ROOT=Path(__file__).resolve().parents[1]
DATA={
    'fast':{'commit':'87416418657359cb625c412a48b6e1d6d41c29bd','eng.traineddata':'7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2','ara.traineddata':'e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729','LICENSE':'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'},
    'best':{'commit':'e2aad9b983032bb1beff9133104a67cdbb87ca4d','eng.traineddata':'8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba','ara.traineddata':'ab9d157d8e38ca00e7e39c7d5363a5239e053f5b0dbdb3167dde9d8124335896','LICENSE':'a6cba85bc92e0cff7a450b1d873c0eaa2e9fc96bf472df0247a26bec77bf3ff9'},
}
FILES={'Comparison_of_Simlated_and_Measured.jpeg':(SCATTER,(800,317)), 'annual_end_use_comparison.png':(CHART,(1800,900)), '00007v.jpg':(DRAWING,(1024,683)), '00007a.tif':(DRAWING,(1024,683))}

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def compare(inputs, dirs):
    for name,pins in DATA.items():
        for file,digest in pins.items():
            if file!='commit' and sha(dirs[name]/file)!=digest:raise ValueError(f'{name}/{file} hash mismatch')
    acquisitions={x['file']:x for x in json.loads((ROOT/'benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json').read_text())['artifacts']}
    result=[];prior=os.environ.get('TESSDATA_PREFIX')
    try:
        for name,(anchors,base) in FILES.items():
            path=inputs/name;digest=sha(path)
            if digest!=acquisitions[name]['sha256']:raise ValueError(f'{name} input hash mismatch')
            with Image.open(path) as image:im=image.convert('RGB')
            w,h=im.size
            for dataset in ('fast','best'):
                os.environ['TESSDATA_PREFIX']=str(dirs[dataset].resolve())
                t=time.monotonic();_,p=local_ocr.recognize_evidence(im,'eng+ara');duration=time.monotonic()-t
                if p['status']!='OCR_UNVERIFIED':raise RuntimeError(f'{name}/{dataset}: no exact regions')
                rows=[]
                for key,expected,b in anchors:
                    x,y,X,Y=b;x*=w/base[0];X*=w/base[0];y*=h/base[1];Y*=h/base[1]
                    found=[q['text'] for q in p['words'] if x<=(q['bbox_px'][0]+q['bbox_px'][2])/2<=X and y<=(q['bbox_px'][1]+q['bbox_px'][3])/2<=Y];observed=' '.join(found)
                    match=any(norm(expected)==norm(t) for t in found) if re.fullmatch(r'[+-]?\d+(?:\.\d+)?%?',expected) else norm(expected) in norm(observed)
                    rows.append({'key':key,'expected':expected,'observed':observed,'match':match})
                r={'file':name,'source_sha256':digest,'dataset':dataset,'correct':sum(x['match'] for x in rows),'expected':len(rows),'seconds':round(duration,3),'anchors':rows}
                result.append(r);print(name,dataset,r['correct'],r['expected'],r['seconds'],flush=True)
    finally:
        if prior is None:os.environ.pop('TESSDATA_PREFIX',None)
        else:os.environ['TESSDATA_PREFIX']=prior
    return {'scope':'Four distinct public source images; seven extensions represented via already-qualified lossless aliases. Tesseract local 5.5.0; same eng+ara, original pixels, primary OCR only, no model output approval; selected-anchor recall, not general precision.','data':DATA,'results':result}

def main():
    p=argparse.ArgumentParser();p.add_argument('--inputs',type=Path,required=True);p.add_argument('--fast',type=Path,required=True);p.add_argument('--best',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    a.output.write_text(json.dumps(compare(a.inputs,{'fast':a.fast,'best':a.best}),indent=2)+'\n')
if __name__=='__main__':main()
