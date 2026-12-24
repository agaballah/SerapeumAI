"""Manual visual source anchors, compared against actual restored OCR regions.
Coordinates in original pixels. Each label is a unique, explicit source region,
not a full transcription or a geometric/semantic score.
"""
import argparse,json,sqlite3,re,unicodedata
from pathlib import Path
def norm(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',s).casefold())
def literal(s):return re.sub(r'\s+','',unicodedata.normalize('NFC',s))
CHART=[('title','Annual End-Use Comparison: E+ vs OpenBSE (Mid-Rise Apartment, Denver)',[480,10,1450,50]),
       ('legend_eplus','E+',[215,65,270,100]),('legend_openbse','OpenBSE',[215,95,330,130]),
       ('axis','Energy [kWh]',[15,330,50,485]),
       *[(str(v),str(v),[45,y-15,140,y+15]) for v,y in [(140000,125),(120000,217),(100000,308),(80000,400),(60000,492),(40000,584),(20000,676),(0,768)]],
       *[(v,v,box) for v,box in [('+200.5%',[235,340,340,375]),('+15.2%',[432,545,530,580]),('-0.3%',[631,570,714,600]),('-0.6%',[830,630,912,660]),('-1.0%',[1021,137,1095,168]),('+12.6%',[1204,345,1300,378]),('+46.2%',[1398,738,1490,768]),('+198.5%',[1580,105,1690,139])]],
       *[(v,v,box) for v,box in [('Heating (Gas)',[145,776,290,874]),('Cooling (Elec)',[340,776,480,874]),('Int. Lighting',[550,776,676,874]),('Ext. Lighting',[735,776,870,874]),('Int. Equipment',[908,776,1065,880]),('Fans',[1190,776,1260,828]),('Pumps',[1370,776,1445,835]),('DHW (Gas)',[1523,776,1645,860])]]]
DRAWING=[('wardrobe_plan','WARDROBE PLAN',[147,187,243,208]),('wardrobe_details','WARDROBE DETAILS',[748,190,855,208]),('north','NORTH ELEVATION',[375,162,450,177]),('east','EAST ELEVATION',[528,162,601,177]),('west','WEST ELEVATION',[746,162,820,177]),('section','SECTION',[909,162,950,177]),('guest','GUEST BATHROOM ELEVATIONS',[630,386,790,404]),('master','MASTER BATHROOM ELEVATIONS',[625,575,806,594]),('stair','STAIR SECTION DETAIL',[174,575,282,595]),('title','EDITH FARNSWORTH HOUSE',[982,265,1000,425])]
SCATTER=[('plot_title','Normal Probability Plot',[565,0,685,14]),('legend_standard','Standard',[309,226,373,242]),('legend_symmetry','symmetry',[309,242,375,259]),('legend_error','10% error',[309,258,378,274]),('r_squared','R² =0.802',[270,199,325,222]),('right_y','Frequency',[398,118,423,183]),('left_x','q Simulated [W m⁻²]',[142,300,280,317]),('right_x','measured - simulated difference [ % ]',[510,299,758,317])]
def main():
 p=argparse.ArgumentParser();p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 results=[]
 for r in json.loads((a.work/'operation-results.json').read_text()):
  name=r['file'];ext=r['extension']
  if ext not in ('.png','.jpg','.jpeg','.bmp','.tif','.tiff','.webp'):continue
  q=next(q for q in a.work.glob('project_'+r['expected_sha256'][:12]+'_'+ext[1:]+'_*') if not q.name.endswith('__original'))
  con=sqlite3.connect(next(q.rglob('*.sqlite3')));meta=json.loads(con.execute('select metadata_json from pdf_pages').fetchone()[0]);m=meta['ocr_regions'];con.close()
  anchors,base= (CHART,(1800,900)) if 'annual_end' in name else (SCATTER,(800,317)) if ext=='.jpeg' else (DRAWING,(1024,683))
  result=[]
  independent_passes=[p for p in (meta.get('ocr_candidates') or {}).get('passes',[]) if p.get('strategy')=='INDEPENDENT_RAPIDOCR']
  independent=independent_passes[0] if len(independent_passes)==1 else None
  for key,expected,box in anchors:
   x0,y0,x1,y1=box;fx,fy=m['width']/base[0],m['height']/base[1];x0,x1=x0*fx,x1*fx;y0,y1=y0*fy,y1*fy
   def observe(words):
    found=[]
    for w in words:
     x,y,X,Y=w['bbox_px'];cx,cy=(x+X)/2,(y+Y)/2
     if x0<=cx<=x1 and y0<=cy<=y1:found.append(w['text'])
    return ' '.join(found),found
   def match(text,words):
    # A numeric label or percentage must be a complete recognized token,
    # never a substring (e.g. 0 inside 140000).
    if re.fullmatch(r'[+-]?\d+(?:\.\d+)?%?',expected):
     return any(norm(expected)==norm(w) for w in words)
    return norm(expected) in norm(text)
   actual,words=observe(m['words'])
   alternatives=[]
   for candidate in (meta.get('ocr_candidates') or {}).get('passes',[]):
    observed,tokens=observe(candidate.get('words',[]))
    if observed:
     alternatives.append({'angle':candidate['angle_degrees'],'psm':candidate['psm'],'strategy':candidate.get('strategy','WHOLE_IMAGE'),'observed':observed,'match':match(observed,tokens)})
   matched=match(actual,words)
   independent_observed,independent_tokens=observe(independent.get('words',[])) if independent else ('',[])
   independent_match=match(independent_observed,independent_tokens) if independent and independent.get('status')=='UNVERIFIED' else False
   independent_literal=(any(literal(expected)==literal(w) for w in independent_tokens) if re.fullmatch(r'[+-]?\d+(?:\.\d+)?%?',expected) else literal(expected) in literal(independent_observed)) if independent else False
   result.append({'anchor':key,'expected':expected,'reference_bbox_px':box,'reference_dimensions':base,'observed':actual,'match':matched,
                  'independent_observed':independent_observed,'independent_match':independent_match,'independent_literal_match':independent_literal,'alternatives':alternatives,'candidate_recovered':not matched and any(x['match'] for x in alternatives),
                  'competing_nonmatching_candidates':sum(not x['match'] for x in alternatives)})
  matches=sum(x['match'] for x in result)
  recovered=sum(x['candidate_recovered'] for x in result)
  results.append({'file':name,'extension':ext,'source_sha256':r['expected_sha256'],'correct':matches,'expected':len(result),'recall_pct':round(matches*100/len(result),2),'candidate_recovered':recovered,
                  'candidate_union_recall_pct':round((matches+recovered)*100/len(result),2),'candidate_union_is_not_certified':True,
                  'nonmatching_alternatives':sum(x['competing_nonmatching_candidates'] for x in result),'independent_ocr':({'status':independent['status'],'matching':sum(x['independent_match'] for x in result),'literal_matching':sum(x['independent_literal_match'] for x in result),'expected':len(result),'nonmatching_observed':sum(bool(x['independent_observed']) and not x['independent_match'] for x in result),'missing':sum(not x['independent_observed'] for x in result),'geometry_holds':len(independent.get('geometry_holds',[])),'word_count':len(independent.get('words',[])),'line_count':len(independent.get('lines',[])),'scope':'Existing normalized selected-label recall; literal comparison separately retains case and Unicode typography (no whitespace grouping). Not source precision or authority.'} if independent else None),'anchors':result})
 a.output.write_text(json.dumps({'scope':'Manually transcribed visible selected labels; limited OCR anchor recall only; exact numeric token comparison; candidate union not accepted accuracy, alternatives may conflict; no full OCR accuracy or drawing geometry claims.','results':results},indent=2)+'\n')
if __name__=='__main__':main()
