"""Review-only week-band evidence for selected printed programme rows.

Uses positioned authored calendar labels, verified original render and native XML
dates. Never reconstructs hidden weeks or calculates activity dates or durations.
"""
import datetime as dt
import re
from collections import Counter
from hashlib import sha256

# A full PDF point guard covers one preview pixel (up to .67 pt) and
# glyph-bound/antialias variation; borderline candidates remain held.
BOUNDARY_GUARD_PT=1.0


class WeekHold(ValueError):
    pass


def tokens(receipt,line):
    m=receipt["manifest"];x0,y0,x1,y1=m["page_bbox"];rot=m["rotation"]
    def pos(x,y):
        return {0:(x-x0,y1-y),90:(y-y0,x-x0),180:(x1-x,y-y0),270:(y1-y,x1-x)}[rot]
    words=[];buf=[]
    def flush():
        if not buf:return
        s="".join(c["text"] for c in buf)
        if any(c.get("pdfium_generated_flag")!=0 or not c.get("bbox_user_points") for c in buf):
            raise WeekHold("Week header has unverified positioned characters.")
        pts=[pos(x,y) for v in buf for a,b,c,d in [v["bbox_user_points"]] for x in (a,c) for y in (b,d)]
        box=[min(v[0] for v in pts),min(v[1] for v in pts),max(v[0] for v in pts),max(v[1] for v in pts)]
        words.append({"text":s,"source_chars":[buf[0]["char_index"],buf[-1]["char_index"]+1],"display_bbox":box})
        buf.clear()
    for c in receipt["characters"][line["char_start"]:line["char_end_exclusive"]]:
        if not c.get("text") or c["text"].isspace():flush()
        else:buf.append(c)
    flush()
    return words


def calendar_axis(receipt,lines,first_row_y):
    header=sorted((r for r in lines if r["display_bbox"][3]<first_row_y),key=lambda r:r["display_bbox"][1])
    year_lines=[r for r in header if re.fullmatch(r"(?:19|20)\d\d(?: (?:19|20)\d\d){0,3}",r["text"])]
    if len(year_lines)!=1:raise WeekHold("One explicit printed calendar year line required.")
    yr=year_lines[0];years=[int(x) for x in yr["text"].split()]
    if years!=list(range(years[0],years[0]+len(years))):raise WeekHold("Printed years not consecutive.")
    nlines=[r for r in header if r["display_bbox"][1]>yr["display_bbox"][3] and re.fullmatch(r"\d{1,2}(?: \d{1,2}){4,100}",r["text"])]
    options=[]
    for week_line,day_line in zip(nlines,nlines[1:]):
        weeks=tokens(receipt,week_line);days=tokens(receipt,day_line)
        if len(days) not in (len(weeks),len(weeks)-1):continue
        dates=[];yi=0;prev=0
        try:
            for w in weeks:
                week=int(w["text"])
                if week<=prev:
                    if prev<48 or week>5:raise ValueError
                    yi+=1
                date=dt.date.fromisocalendar(years[yi],week,1);dates.append(date);prev=week
            if yi!=len(years)-1:continue
        except (ValueError,IndexError):continue
        offset=len(weeks)-len(days)
        center=lambda t:(t["display_bbox"][0]+t["display_bbox"][2])/2
        if any(int(d["text"])!=date.day for d,date in zip(days,dates[offset:])):continue
        if any(abs(center(d)-center(w))>max(12,(w["display_bbox"][2]-w["display_bbox"][0])*3) for d,w in zip(days,weeks[offset:])):continue
        anchors=[None]*offset+days
        centers=[None]*offset+[center(d) for d in days]
        if any(b<=a for a,b in zip(centers[offset:],centers[offset+1:])):continue
        options.append((dates,weeks,anchors,centers))
    if len(options)!=1:raise WeekHold("No unique ISO-week and authored Monday-date header pairing.")
    dates,weeks,anchors,centers=options[0]
    # The first/last unbounded intervals and every omitted week remain held.
    bands={date:(centers[i],centers[i+1]) for i,date in enumerate(dates[:-1]) if centers[i] is not None}
    missing=[(dates[0]+dt.timedelta(days=7*i)).isoformat() for i in range((dates[-1]-dates[0]).days//7+1) if dates[0]+dt.timedelta(days=7*i) not in dates]
    return bands,{"year_source":yr,"weeks":[{"week_monday":d.isoformat(),"week_label":w,"day_label":a} for d,w,a in zip(dates,weeks,anchors)],"omitted_weeks":missing}


def legend_palette(image,lines,last_row_y,sx,sy):
    import numpy as np
    labels=[r for r in lines if r["display_bbox"][1]>last_row_y and r["text"].casefold() in ("legend","legenda")]
    if len(labels)!=1:raise WeekHold("One explicit printed legend required.")
    label=labels[0];following=[r for r in lines if r["display_bbox"][1]>label["display_bbox"][3]]
    if not following:raise WeekHold("Legend descriptions unavailable.")
    text=min(following,key=lambda r:r["display_bbox"][1]);b=text["display_bbox"];l=label["display_bbox"]
    rect=[max(0,int((l[0]-3)*sx)),max(0,int(l[3]*sy)),min(image.width,int((b[2]+3)*sx)+1),min(image.height,int((b[3]+1)*sy)+1)]
    values=np.array(image.crop(rect).convert("RGB")).reshape(-1,3)
    hist=Counter(tuple(map(int,v)) for v in values if int(max(v))-int(min(v))>=70)
    if not hist:raise WeekHold("No distinct color swatch evidence.")
    peak=max(hist.values());palette=[k for k,n in hist.most_common() if n>=max(5,peak*.55)]
    if not 2<=len(palette)<=12:raise WeekHold("Legend swatches not distinct.")
    return palette,{"legend_label":label,"legend_descriptions":text,"legend_pixels":rect,"swatch_rgb":[list(c) for c in palette]}


def raster_bars(image,rows,lines,bands,axis,width,height):
    import numpy as np
    sx=image.width/width;sy=image.height/height
    if min(sx,sy)<1.5 or abs(sx-sy)>.01:raise WeekHold("Review render frame or resolution insufficient.")
    cy=lambda row:(row["number_source"]["display_bbox"][1]+row["number_source"]["display_bbox"][3])/2
    palette,legend=legend_palette(image,lines,cy(rows[-1]),sx,sy)
    arr=np.asarray(image.convert("RGB"),dtype=np.float32)
    diff=255-arr
    mask=np.zeros(arr.shape[:2],dtype=bool)
    for c in palette:
        v=255-np.asarray(c,dtype=np.float32)
        a=(diff*v).sum(axis=2)/(v*v).sum()
        residual=((diff-a[...,None]*v)**2).sum(axis=2)
        mask |= (a>=.22)&(a<=1.08)&(residual<=16**2)
    from statistics import median
    week_centers=[(v["week_label"]["display_bbox"][0]+v["week_label"]["display_bbox"][2])/2 for v in axis["weeks"]]
    step=median(b-a for a,b in zip(week_centers,week_centers[1:]))
    left=week_centers[0]-step*.75;right=week_centers[-1]+step*.75
    spans={}
    for i,row in enumerate(rows):
        center=cy(row)
        if row["state"]!="HOLD_AMBIGUOUS_NAME":continue
        # Restrict to the actual same-row interior, excluding adjacent chart rows.
        low=max(center-1.3,(cy(rows[i-1])+center)/2 if i else 0)
        high=min(center+2.6,(cy(rows[i+1])+center)/2 if i<len(rows)-1 else height)
        y0=max(0,round(low*sy));y1=min(image.height,round(high*sy))
        x0=max(0,round((left-4)*sx));x1=min(image.width,round((right+2)*sx))
        occupied=np.flatnonzero(mask[y0:y1,x0:x1].sum(axis=0)>=1)+x0
        groups=[]
        for x in occupied:
            if not groups or x>groups[-1][-1]+1:groups.append([])
            groups[-1].append(int(x))
        spans[row["row"]]=[{"pixels":[g[0],y0,g[-1]+1,y1],"x_points":[round(g[0]/sx,4),round((g[-1]+1)/sx,4)]} for g in groups if len(g)>=2]
    return spans,legend


def date_bands(c,bands):
    def monday(s):
        v=dt.date.fromisoformat(s[:10]);return v-dt.timedelta(days=v.weekday())
    try:a,b=monday(c["start"]),monday(c["finish"])
    except (ValueError,TypeError,KeyError):return None
    if b<a or (b-a).days>730 or any(a+dt.timedelta(days=7*i) not in bands for i in range((b-a).days//7+1)):return None
    return bands[a],bands[b]


def compare_spans(spans,candidates,bands):
    comparisons=[]
    for span in spans:
        lo,hi=span["x_points"];possible=[];robust=[]
        for c in candidates:
            interval=date_bands(c,bands)
            if not interval:continue
            a,b=interval
            # Broad candidate envelope of printed Monday label centers; not a
            # boundary calibration. A hidden week or unbounded date stays held.
            if a[0]-3<=lo<=a[1]+1 and b[0]-3<=hi<=b[1]+1:
                possible.append(c["uid"])
                if a[0]-3+BOUNDARY_GUARD_PT<=lo<=a[1]+1-BOUNDARY_GUARD_PT and b[0]-3+BOUNDARY_GUARD_PT<=hi<=b[1]+1-BOUNDARY_GUARD_PT:robust.append(c["uid"])
        comparisons.append({**span,"candidate_uids":possible,"guarded_candidate_uids":robust})
    unique=bool(comparisons) and all(len(s["candidate_uids"])==1 and s["guarded_candidate_uids"]==s["candidate_uids"] for s in comparisons)
    unique=unique and len({s["candidate_uids"][0] for s in comparisons})==len(comparisons)
    return {"status":"WEEK_BAND_NAME_CANDIDATES" if unique else "HOLD_WEEK_BAND_UNRESOLVED","spans":comparisons,
            "candidate_uids":[s["candidate_uids"][0] for s in comparisons] if unique else [],
            "uncompared_native_uids":[c["uid"] for c in candidates if date_bands(c,bands) is None],
            "authority":"VISUAL_WEEK_BAND_REVIEW_ONLY","printed_activity_dates_inferred":False}


def assess(receipt,lines,rows,archive,page):
    from src.application.services.pdfium_measurement_evidence import render_review_image
    first=rows[0]["number_source"]["display_bbox"][1]
    bands,axis=calendar_axis(receipt,lines,first)
    b=receipt["manifest"]["page_bbox"];rot=receipt["manifest"]["rotation"]
    size=(b[3]-b[1],b[2]-b[0]) if rot in (90,270) else (b[2]-b[0],b[3]-b[1])
    image=render_review_image(archive,page)
    spans,legend=raster_bars(image,rows,lines,bands,axis,*size)
    comparisons={r["row"]:compare_spans(spans.get(r["row"],[]),r["candidates"],bands) for r in rows if r["state"]=="HOLD_AMBIGUOUS_NAME"}
    # A candidate reused by distinct printed rows has not been disambiguated.
    usage=Counter((r["printed_label"],uid) for r in rows if r["row"] in comparisons for uid in comparisons[r["row"]]["candidate_uids"])
    for r in rows:
        c=comparisons.get(r["row"])
        if c and any(usage[(r["printed_label"],uid)]>1 for uid in c["candidate_uids"]):
            c["status"]="HOLD_WEEK_BAND_REUSED_TASK";c["candidate_uids"]=[]
    return comparisons,{"axis":axis,"legend":legend,"render_sha256":sha256(image.tobytes()).hexdigest(),"render_size":list(image.size),"renderer":"protected PDFium review render","boundary_policy":"Monday label center envelope; 3 pt left / 1 pt right outer envelope with 1 pt inner uncertainty guard; omitted weeks held; visual only"}
