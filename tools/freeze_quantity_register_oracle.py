"""Freeze independently read clinic worksheet / exact STEP area source oracle."""
import argparse,collections,hashlib,json,re
from decimal import Decimal,localcontext
from pathlib import Path
from openpyxl import load_workbook

def fields(s):
    out=[];start=0;depth=0;quote=False;i=0
    while i<len(s):
        c=s[i]
        if c=="'":
            if quote and i+1<len(s) and s[i+1]=="'":i+=2;continue
            quote=not quote
        elif not quote:
            if c=="(":depth+=1
            elif c==")":depth-=1
            elif c=="," and depth==0:out.append(s[start:i]);start=i+1
        i+=1
    return out+[s[start:]]
def refs(s):return [int(x) for x in re.findall(r"#(\d+)",s)]
def main(root,out):
    model=root/"Clinic_Architectural.ifc";sheet=root/"2013-10-09-Clinic-Handover-v14.xlsx"
    obj={}
    for line in model.open(encoding="utf-8"):
        m=re.fullmatch(r"#(\d+)\s*=\s*(\w+)\((.*)\);\s*",line)
        if m and m[2] in ("IFCSPACE","IFCQUANTITYAREA","IFCELEMENTQUANTITY","IFCRELDEFINESBYPROPERTIES","IFCSIUNIT","IFCUNITASSIGNMENT","IFCPROJECT"):
            obj[int(m[1])]=(m[2],fields(m[3]))
    spaces={int(k):v[1][0].strip("'") for k,v in obj.items() if v[0]=="IFCSPACE"}
    # Original project unit assignment explicitly provides SI square metres.
    units=[i for i,(t,f) in obj.items() if t=="IFCSIUNIT" and f[1:]==[".AREAUNIT.","$",".SQUARE_METRE."]]
    assert len(units)==1 and any(units[0] in refs(f[0]) for t,f in obj.values() if t=="IFCUNITASSIGNMENT")
    by_guid=collections.defaultdict(list)
    for i,(t,f) in obj.items():
        if t!="IFCRELDEFINESBYPROPERTIES":continue
        for deep in refs(f[-1]):
            x=obj.get(deep)
            if not x or x[0]!="IFCELEMENTQUANTITY" or x[1][2]!="'GSA Space Areas'":continue
            for qi in refs(x[1][-1]):
                typ,q=obj[qi]
                if typ=="IFCQUANTITYAREA" and q[0]=="'GSA BIM Area'":
                    assert q[2]=="$"
                    for sp in set(refs(f[-2]))&set(spaces):
                        by_guid[spaces[sp]].append((sp,qi,q[3]))
    w=load_workbook(sheet,read_only=True,data_only=False);assert w["Facility"]["H2"].value=="squaremeters"
    it=w["Space"].values;h=next(it);rows=[(i,dict(zip(h,r))) for i,r in enumerate(it,2)]
    ids=collections.Counter(r["ExtIdentifier"] for _,r in rows)
    actual=[];matched=[]
    with localcontext() as ctx:
        ctx.prec=60
        for i,r in rows:
            guid=r["ExtIdentifier"];qty=r["GrossArea"];n=by_guid.get(guid,[])
            if not isinstance(guid,str) or not re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}",guid):state="HOLD_INVALID_ID"
            elif ids[guid]!=1:state="HOLD_DUPLICATE_ID"
            elif guid not in spaces.values():state="HOLD_MODEL_ID_MISSING"
            elif type(qty) not in (int,float):state="HOLD_NON_NUMERIC_SOURCE"
            elif len(n)!=1:state="HOLD_MISSING_OR_AMBIGUOUS_QUANTITY"
            else:
                sp,qi,value=n[0];d=Decimal(value)-Decimal(str(qty));state="WITHIN_SELECTED_TOLERANCE" if abs(d)<=Decimal(".001") else "DIFFERS";matched.append((Decimal(str(qty)),Decimal(value)))
            actual.append({"row":i,"guid":guid,"quantity":qty,"state":state,"native":n[0] if len(n)==1 else None})
    result={"attribution":"BSI (2020), Medical-Dental Test Files, buildingSMART International, CC BY 4.0","sources":[{"file":p.name,"sha256":hashlib.sha256(p.read_bytes()).hexdigest()} for p in (model,sheet)],"rows":actual,"counts":dict(collections.Counter(r["state"] for r in actual)),
        "not_listed":sorted(set(spaces.values())-set(ids)),"totals":{"matched_rows":len(matched),"workbook_subtotal":str(sum((a for a,b in matched),Decimal(0))),"model_subtotal":str(sum((b for a,b in matched),Decimal(0)))},"tolerance_si":"0.001"}
    out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n");print(result["counts"],result["totals"])
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("out",type=Path);a=p.parse_args();main(a.root,a.out)
