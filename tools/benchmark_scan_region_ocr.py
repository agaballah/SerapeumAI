import json,pathlib,unicodedata,re,statistics
root=None
def normalized(s,kind):
 s=unicodedata.normalize('NFKC',s).replace('′',"'").replace('″','"').replace('’',"'").replace('،','.').replace('٫','.')
 s=''.join(str(unicodedata.decimal(c)) if unicodedata.category(c)=='Nd' else c for c in s)
 s=''.join(c for c in s if unicodedata.category(c) not in ('Cf','Mn'))
 s=s.casefold()
 if kind in ('fraction','numeric_label'):
  s=s.replace("'",'').replace('"','')
 # Only whitespace normalization, never equate wrong digits/symbols.
 return re.sub(r'\s+','',s)
def mapped_center(row,image,oriented):
 x0,y0,x1,y1=row['bbox_px'];x=(x0+x1)/2;y=(y0+y1)/2
 if image=='penndot':
  if not oriented:x,y=y,3300-x
  return x*.3,y*.3
 if not oriented:x,y=1686-y,x
 return x,y
def score(spec,rows,image,oriented):
 result=[]
 for a in spec['anchors']:
  x0,y0,x1,y1=a['box']; selected=[]
  for r in rows:
   x,y=mapped_center(r,image,oriented)
   if x0<=x<=x1 and y0<=y<=y1:selected.append((x,y,r['text']))
  # Group words by comparable line y, then order according to script.
  rtl=a['kind']=='arabic';ordered=[]
  for q in sorted(selected,key=lambda r:r[1]):
   if not ordered or abs(q[1]-statistics.mean(s[1] for s in ordered[-1]))>max(5,(y1-y0)*.30):ordered.append([q])
   else:ordered[-1].append(q)
  actual=' '.join(s[2] for group in ordered for s in sorted(group,key=lambda q:q[0],reverse=rtl))
  result.append({**a,'observed':actual,'matched':normalized(actual,a['kind'])==normalized(a['expected'],a['kind']),'observations':[dict(x=x,y=y,text=s) for x,y,s in selected]})
 expected=[r for r in result if r['expected']]
 correct=sum(r['matched'] for r in expected);observed=sum(bool(r['observed']) for r in expected)+sum(bool(r['observed']) for r in result if not r['expected'])
 return {'expected':len(expected),'correct':correct,'observed_regions':observed,'scoped_recall':correct/len(expected),'scoped_precision':correct/observed if observed else None,'blank_false_positive':sum(bool(r['observed']) for r in result if not r['expected']),'anchors':result}
if __name__=='__main__':
 import argparse
 p=argparse.ArgumentParser();p.add_argument("--root",type=pathlib.Path,required=True);args=p.parse_args();root=args.root
 specs=json.loads((pathlib.Path(__file__).resolve().parents[1]/"benchmark/manifests/GENERAL_OCR_SCAN_EXPECTED.json").read_text())
 for image,filename in [('penndot','penndot-source-000.jpg'),('momah','momah-scanned-000.jpg')]:
  spec=specs[image+'-expected.json'];result={}
  for source,orientation in [('primary',False),('oriented-tess',True),('original-rapid',False),('oriented-rapid',True),('tiled-rapid',True),('full-rapid',True),('tiled-arabic',True),('full-arabic',True)]:
   p=root/(filename+'-'+source+'.json')
   if not p.exists():continue
   d=json.loads(p.read_text());rows=d['words']
   result[source]=score(spec,rows,image,orientation)
   print(image,source,result[source]['correct'],result[source]['expected'],'precision',result[source]['scoped_precision'])
   print([(x['id'],x['observed'],x['expected']) for x in result[source]['anchors'] if not x['matched']])
  (root/(image+'-scored.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2))
