"""Restore the exact accepted public raster inputs, including declared aliases."""
import argparse,hashlib,json,shutil,urllib.request
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
def main():
    p=argparse.ArgumentParser();p.add_argument('output',type=Path);a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=False)
    entries=[x for x in json.loads((ROOT/'benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json').read_text())['artifacts']
             if Path(x['file']).suffix.lower() in {'.tif','.tiff','.png','.jpeg','.jpg','.bmp','.webp'}]
    for x in entries:
        target=a.output/x['file'];ext=target.suffix.lower()
        if ext=='.tiff':
            shutil.copyfile(a.output/'00007a.tif',target)
        elif ext in {'.bmp','.webp'}:
            with Image.open(a.output/'annual_end_use_comparison.png') as source:
                source.convert('RGB').save(target,**({'lossless':True} if ext=='.webp' else {}))
        else:
            req=urllib.request.Request(x['source_url'],headers={'User-Agent':'SerapeumAI-public-corpus-verification'})
            with urllib.request.urlopen(req,timeout=90) as r:target.write_bytes(r.read())
        assert target.stat().st_size==x['bytes'] and hashlib.sha256(target.read_bytes()).hexdigest()==x['sha256'],x['file']
        print(x['file'],'verified',flush=True)
    assert len(entries)==7
if __name__=='__main__':main()
