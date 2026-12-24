"""Isolated source-only RapidOCR candidate probe; no application adoption."""
import argparse,json,re,time,hashlib,socket
from importlib.metadata import version
from pathlib import Path
import onnxruntime as ort
ort.disable_telemetry_events()
from rapidocr import RapidOCR
from rapidocr.main import flatten_word_results
from tools.benchmark_successor_ocr_anchors import DRAWING,CHART,SCATTER,norm
from PIL import Image
from unittest.mock import patch
parser=argparse.ArgumentParser();parser.add_argument('--inputs',type=Path,required=True);parser.add_argument('--models',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
root=args.inputs;md=args.models
pins={'PP-OCRv6_det_small.onnx':'090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f','PP-OCRv6_rec_small.onnx':'6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884','ch_ppocr_mobile_v2.0_cls_mobile.onnx':'e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c'}
assert version('rapidocr')=='3.10.1' and version('onnxruntime')=='1.32.0'
for file,digest in pins.items():assert hashlib.sha256((md/file).read_bytes()).hexdigest()==digest,file
acquisitions={x['file']:x for x in json.loads((Path(__file__).resolve().parents[1]/'benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json').read_text())['artifacts']}
params={'Det.model_path':str(md/'PP-OCRv6_det_small.onnx'),'Rec.model_path':str(md/'PP-OCRv6_rec_small.onnx'),'Cls.model_path':str(md/'ch_ppocr_mobile_v2.0_cls_mobile.onnx'),'EngineConfig.onnxruntime.intra_op_num_threads':2,'EngineConfig.onnxruntime.inter_op_num_threads':1,'Global.log_level':'warning'}
def blocked(*a,**k):raise RuntimeError('network disabled in OCR candidate qualification')
with patch.object(socket.socket,'connect',blocked),patch.object(socket,'create_connection',blocked):
 engine=RapidOCR(params=params)
 result=[]
 for name in ['Comparison_of_Simlated_and_Measured.jpeg','annual_end_use_comparison.png','00007v.jpg','00007a.tif']:
    p=root/name;assert hashlib.sha256(p.read_bytes()).hexdigest()==acquisitions[name]['sha256']
    with Image.open(p) as im:w,h=im.size
    anchors,base=(SCATTER,(800,317)) if name.endswith('.jpeg') else (CHART,(1800,900)) if name.endswith('.png') else (DRAWING,(1024,683))
    t=time.monotonic();r=engine(str(p),return_word_box=True);duration=time.monotonic()-t
    words=[]
    for text,score,poly in flatten_word_results(r.word_results):
        xs,ys=zip(*poly);words.append({'text':str(text),'bbox_px':[float(min(xs)),float(min(ys)),float(max(xs)),float(max(ys))],'score':float(score)})
    lines=[]
    for poly,text,score in zip(r.boxes,r.txts,r.scores):
        xs,ys=zip(*poly);lines.append({'text':str(text),'bbox_px':[float(min(xs)),float(min(ys)),float(max(xs)),float(max(ys))],'score':float(score)})
    def eval(rows):
      out=[]
      for key,expected,b in anchors:
        x,y,X,Y=b;x*=w/base[0];X*=w/base[0];y*=h/base[1];Y*=h/base[1]
        found=[q['text'] for q in rows if x<=(q['bbox_px'][0]+q['bbox_px'][2])/2<=X and y<=(q['bbox_px'][1]+q['bbox_px'][3])/2<=Y];observed=' '.join(found)
        match=any(norm(expected)==norm(t) for t in found) if re.fullmatch(r'[+-]?\d+(?:\.\d+)?%?',expected) else norm(expected) in norm(observed)
        out.append({'key':key,'expected':expected,'observed':observed,'match':match})
      return out
    a=eval(words);b=eval(lines);res={'file':name,'source_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'word_correct':sum(x['match'] for x in a),'line_correct':sum(x['match'] for x in b),'expected':len(a),'seconds':round(duration,3),'word_anchors':a,'line_anchors':b,'words':words,'lines':lines};result.append(res);print(name,'words',len(words),res['word_correct'],'lines',len(lines),res['line_correct'],'expected',len(a),'sec',duration,flush=True)
    args.output.write_text(json.dumps({'scope':'Four distinct public source images; selected pre-existing label oracle only, no authority or full precision. Network access denied in Python during engine construction and calls. Local CPU only; no installed Windows or Arabic qualification.','rapidocr':'3.10.1','onnxruntime':'1.32.0','model_sha256':pins,'results':result},indent=2)+'\n')
