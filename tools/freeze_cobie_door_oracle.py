"""Independent literal, fixture-specific STEP and workbook oracle; not a production reader."""
from pathlib import Path
import re,collections,json,hashlib,openpyxl
import argparse
a=argparse.ArgumentParser();a.add_argument('root',type=Path);a.add_argument('output',type=Path);args=a.parse_args();root=args.root
p=root/'Clinic_Architectural.ifc'
wfile=next(root.glob('*.xlsx'))
# Independent literal STEP assignments with quote/nesting delimiter handling.
def fields(s):
 out=[]; st=0; depth=0; quoted=False; i=0
 while i<len(s):
  c=s[i]
  if c=="'":
   if quoted and i+1<len(s) and s[i+1]=="'":i+=2;continue
   quoted=not quoted
  elif not quoted:
   if c=='(':depth+=1
   elif c==')':depth-=1
   elif c==',' and depth==0:out.append(s[st:i]);st=i+1
  i+=1
 out.append(s[st:]);return out
def lit(s):
 if s=='$':return None
 if s.startswith("'") and s.endswith("'"):return s[1:-1].replace("''","'")
 return s
def refs(s):return [int(x) for x in re.findall(r'#(\d+)',s)]
wanted={'IFCDOOR','IFCDOORSTYLE','IFCSPACE','IFCBUILDINGSTOREY','IFCSITE','IFCBUILDING','IFCRELDEFINESBYTYPE','IFCRELCONTAINEDINSPATIALSTRUCTURE','IFCRELSPACEBOUNDARY'}
obj={}
for line in p.open(encoding='utf-8'):
 m=re.fullmatch(r'#(\d+)\s*=\s*(\w+)\((.*)\);\s*',line)
 if m and m[2] in wanted:
  obj[int(m[1])]=(m[2],fields(m[3]),line.rstrip('\r\n'))
doors={lit(f[0]):(i,f) for i,(t,f,r) in obj.items() if t=='IFCDOOR'}
door_ids={i for i,f in doors.values()}
rels=collections.defaultdict(lambda:collections.defaultdict(list))
def endpoint(i):
 t,f,r=obj[i]; return {'step':i,'class':t,'guid':lit(f[0]),'name':lit(f[2])}
for i,(t,f,r) in obj.items():
 if t in ('IFCRELDEFINESBYTYPE','IFCRELCONTAINEDINSPATIALSTRUCTURE'):
  for d in set(refs(f[4])) & door_ids:
   [target]=refs(f[5]); rels[d][t].append({'relationship':i,'target':endpoint(target)})
 elif t=='IFCRELSPACEBOUNDARY' and (set(refs(f[5])) & door_ids):
  [d]=refs(f[5]);[target]=refs(f[4]);rels[d][t].append({'relationship':i,'target':endpoint(target)})
w=openpyxl.load_workbook(wfile,read_only=True,data_only=False)
def rows(sheet):
 it=w[sheet].values;h=next(it);return [(i,dict(zip(h,row))) for i,row in enumerate(it,2)]
component=rows('Component');type_rows=rows('Type');space=rows('Space')
selected=[(i,v) for i,v in component if v['ExtObject']=='IfcDoor']
counter=collections.Counter(v['ExtIdentifier'] for _,v in selected)
valid=lambda g:isinstance(g,str) and bool(re.fullmatch(r'[0-3][0-9A-Za-z_$]{21}',g))
data=[]
for i,v in selected:
 g=v['ExtIdentifier'];d=doors.get(g)
 state='HOLD_NO_MODEL_GUID' if not valid(g) else 'HOLD_DUPLICATE_REGISTER_GUID' if counter[g]!=1 else 'HOLD_NOT_FOUND_IN_SELECTED_MODEL_DOOR_SCOPE' if not d else 'EXACT_GUID_CANDIDATE'
 checks={}
 item={'row':i,'values':{k:v[k] for k in ('Name','TypeName','Space','Description','ExtObject','ExtIdentifier')},'state':state,'native':None,'field_checks':checks}
 if state=='EXACT_GUID_CANDIDATE':
  step,f=d; rr=rels[step]
  item['native']={'step':step,'guid':g,'name':lit(f[2]),'type':rr['IFCRELDEFINESBYTYPE'],'container':rr['IFCRELCONTAINEDINSPATIALSTRUCTURE'],'boundary':rr['IFCRELSPACEBOUNDARY']}
  checks['name']='AGREES' if v['Name']==lit(f[2]) else 'DIFFERS'
  tr=[t for n,t in type_rows if t['Name']==v['TypeName']]
  tt=rr['IFCRELDEFINESBYTYPE'];checks['type']='HOLD'
  if len(tr)==len(tt)==1 and valid(tr[0]['ExtIdentifier']):
   checks['type']='AGREES' if tr[0]['ExtIdentifier']==tt[0]['target']['guid'] else 'DIFFERS'
  bs=rr['IFCRELSPACEBOUNDARY']; names=[x.strip() for x in v['Space'].split(',')]; sr=[[s for n,s in space if s['Name']==name] for name in names];checks['space']='HOLD'
  if all(len(s)==1 and valid(s[0]['ExtIdentifier']) for s in sr) and bs and all(x['target']['class']=='IFCSPACE' for x in bs):
   checks['space']='AGREES' if {s[0]['ExtIdentifier'] for s in sr}=={x['target']['guid'] for x in bs} else 'DIFFERS'
 data.append(item)
print('states',collections.Counter(r['state'] for r in data),'checks',collections.Counter((k,v) for r in data for k,v in r['field_checks'].items()))
print('native rels',collections.Counter((k,len(v)) for r in data if (n:=r['native']) for k,v in n.items() if isinstance(v,list)))
print('sample',data[0])
out={'source_attribution':'BSI (2020) Medical-Dental Test Files, buildingSMART International, CC BY 4.0','sources':[{'file':x.name,'sha256':hashlib.sha256(x.read_bytes()).hexdigest()} for x in (p,wfile)],'component_rows':len(component),'selected_class':'IfcDoor','rows':data,'native_door_count':len(doors)}
args.output.write_text(json.dumps(out,indent=2,ensure_ascii=False)+'\n')
