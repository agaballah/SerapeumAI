"""Reusable selected-region ruled-table structure, independent of file format.

This is a document-reading skill, not an engineering calculation or semantic
table interpretation. Geometry comes from the authenticated original render;
cell readings are source review candidates. No source bytes are changed.
"""
from __future__ import annotations
import hashlib
import math

MAX_PIXELS = 12_000_000
MAX_BANDS = 128
MAX_CELLS = 1000
SCHEMA = "selected-ruled-table-source-review/v1"


def _bands(indices):
    result = []
    for idx in indices:
        v = int(idx)
        if result and v == result[-1][1] + 1:
            result[-1][1] = v
        else:
            result.append([v, v])
    return result


def _bounded_lines(mask, axis, threshold):
    import numpy as np
    strength = mask.mean(axis=axis)
    bands = _bands(np.flatnonzero(strength >= threshold))
    if not 2 <= len(bands) <= MAX_BANDS:
        raise ValueError("Missing, excessive or incomplete ruled-table geometry.")
    return bands


def _state(mask, xb, y0, y1):
    # Only the original visible line band, excluding horizontal intersections;
    # split or broken vertical rules are never silently treated as merged cells.
    import numpy as np
    if y1 <= y0:
        return "AMBIGUOUS", 0.0
    a = mask[y0:y1, max(0, xb[0] - 1):min(mask.shape[1], xb[1] + 2)]
    if not a.size:
        return "AMBIGUOUS", 0.0
    ink = np.any(a, axis=1)
    ratio = float(ink.mean())
    runs = _bands(np.flatnonzero(ink))
    # A visible glyph crossing a nominal column is not a vertical rule.
    # Require a continuous anchored span for a present boundary. A partial
    # anchored span is held; unanchored short ink in a merged heading is text.
    height = len(ink)
    tolerance = max(1, round(height * .06))
    anchored = [r for r in runs if r[0] <= tolerance or r[1] >= height - 1 - tolerance]
    long = max((b - a + 1 for a, b in runs), default=0)
    # Require one continuous stroke connecting both horizontal rules;
    # stacked descender/number stems are not column dividers.
    edge_gap=max(1,min(2,round(height*.03)))
    connects=any(a<=edge_gap and b>=height-1-edge_gap for a,b in runs)
    if ratio >= .85 and connects:
        return "PRESENT", ratio
    if not any(b - a + 1 >= .15 * height for a, b in anchored) and long < .70 * height:
        return "ABSENT", ratio
    return "AMBIGUOUS", ratio


def discover_selected_grid(gray, *, scan_rules=False, faint_scan_rgb=None):
    """Return source-space ruled bands and row-specific cell spans.

    Require a selected complete outer table. Full-width horizontal rules are
    mandatory; within each row, missing vertical separators are represented
    as merged cells. Ambiguous rules hold that row. This deliberately does not
    infer invisible table rules or content.
    """
    import numpy as np
    if not isinstance(gray, np.ndarray) or gray.dtype != np.uint8 or gray.ndim != 2:
        raise ValueError("Expected a source grayscale pixel array.")
    h, w = gray.shape
    if not 20 <= h or not 20 <= w or h * w > MAX_PIXELS:
        raise ValueError("Selected table exceeds bounded geometry scope.")
    # Require a light-background dark-rule drawing, not an arbitrary photograph.
    background = float(np.median(gray))
    if background < 180:
        raise ValueError("Unqualified dark or nonuniform table background.")
    threshold = min(170, int(background) - 55)
    mask = gray < threshold
    faint_evidence = None
    if faint_scan_rgb is not None:
        # Optional source-only review of printed dotted/faint rules. RGB and
        # its exact grayscale projection must correspond; chromatic marks
        # cannot masquerade as neutral rule evidence.
        from PIL import Image
        rgb = faint_scan_rgb
        if (not scan_rules or not isinstance(rgb, np.ndarray)
                or rgb.dtype != np.uint8 or rgb.shape != (h,w,3)
                or not np.array_equal(np.asarray(Image.fromarray(rgb).convert("L")),gray)):
            raise ValueError("Exact corresponding RGB scan required.")
        neutral = (rgb.max(axis=2).astype(np.int16)-rgb.min(axis=2))<=32
        mask &= neutral
        faint_threshold = min(235,round(background)-10)
        faint_mask = (gray<faint_threshold)&neutral
        support_rows=[]
        witnesses=[]
        # Fixed 5-pixel evidence band; every accepted band has observed
        # source ink across the actual selection, not inferred row spacing.
        nbins=max(8,round(w/32))
        for y in range(2,h-2):
            union=faint_mask[y-2:y+3].any(axis=0)
            coverage=float(union.mean())
            if coverage<.86:
                continue
            support=float(np.mean([part.mean()>=.3 for part in np.array_split(union,nbins)]))
            if support>=.95:
                support_rows.append(y)
                witnesses.append({"row":y,"ink_fraction":round(coverage,6),"bin_support":round(support,6)})
        ybands=_bands(support_rows)
        if not 2<=len(ybands)<=MAX_BANDS or any(b-a+1>max(8,round(w*.007)) for a,b in ybands):
            raise ValueError("Missing, excessive or ambiguous faint rule evidence.")
        faint_evidence={"source_rgb_sha256":hashlib.sha256(rgb.tobytes()).hexdigest(),
                        "analysis_gray_sha256":hashlib.sha256(gray.tobytes()).hexdigest(),
                        "threshold":faint_threshold,"neutral_chroma_max":32,
                        "chromatic_pixels_excluded_from_grid":int((~neutral).sum()),
                        "witnesses":witnesses,"authority":"SOURCE_GEOMETRY_REVIEW_ONLY"}
    elif scan_rules:
        # A raster rule can step between adjacent pixel rows even after
        # reversible deskew. Require evidence over the actual full width
        # of a narrow band, not one arbitrarily chosen center row.
        strength=mask.mean(axis=1)
        max_thickness=max(4,round(w*.004))
        ybands=[r for r in _bands(np.flatnonzero(strength>=.45))
                if r[1]-r[0]+1<=max_thickness
                and np.any(mask[r[0]:r[1]+1],axis=0).mean()>=.80]
        if not 2<=len(ybands)<=MAX_BANDS:
            raise ValueError("Missing or incomplete scan rule bands.")
    else:
        ybands = _bounded_lines(mask, 1, .80)
    projected_x = _bounded_lines(mask, 0, .55)
    # Repeated vertically aligned text (e.g. centered item numbers) can have
    # high column pixel occupancy. A true common grid axis must form an
    # anchored boundary on a majority of full data-row-sized intervals.
    heights = [b[0] - a[1] - 1 for a,b in zip(ybands,ybands[1:])]
    typical = max(1, float(np.median([v for v in heights if v > 0])))
    eligible = [(a[1]+1,b[0]) for a,b in zip(ybands,ybands[1:])
                if b[0]-a[1]-1 >= max(3, .35*typical)]
    if len(eligible)<2:
        raise ValueError("Too few independently bounded row intervals.")
    xbands = []
    unconfirmed = []
    for i,band in enumerate(projected_x):
        states = [_state(mask,band,y,Y)[0] for y,Y in eligible]
        support = states.count("PRESENT")
        if i in (0,len(projected_x)-1) or support / len(eligible) >= .50:
            xbands.append(band)
        else:
            # Keep the non-grid evidence visible. A persistent partial-column
            # sequence may be a heterogeneous table, not aligned text.
            longest = 0
            run = 0
            for state in states:
                run = run+1 if state=="PRESENT" else 0
                longest=max(longest,run)
            unconfirmed.append({"band":band,"present_rows":support,
                                "considered_rows":len(eligible),"longest_present_sequence":longest})
            if longest >= 3:
                raise ValueError("Persistent partial-width grid axis; split or review distinct table regions.")
    if len(xbands)<2:
        raise ValueError("No qualified common vertical table grid.")
    if (ybands[0][0] > .12 * h or ybands[-1][1] < .88 * h
            or xbands[0][0] > .12 * w or xbands[-1][1] < .88 * w):
        raise ValueError("Select the complete table outer boundaries.")
    if (len(ybands) - 1) * (len(xbands) - 1) > MAX_CELLS:
        raise ValueError("Ruled-table cell budget exceeded.")
    rows = []
    for index, (upper, lower) in enumerate(zip(ybands, ybands[1:])):
        top, bottom = upper[1] + 1, lower[0]
        if bottom <= top:
            rows.append({"row": index, "status": "EMPTY_RULE_GAP", "cells": []})
            continue
        # A colored mark crossing a faint-rule region can hide or revise a
        # boundary or a cell value. Do not silently merge or read that row.
        if faint_evidence is not None:
            a=max(0,upper[0]); b=min(h,lower[1]+1)
            chromatic=int((~neutral[a:b,xbands[0][0]:xbands[-1][1]+1]).sum())
            if chromatic:
                rows.append({"row":index,"status":"CHROMATIC_SOURCE_MARK_REVIEW_REQUIRED",
                             "bbox":[xbands[0][0],a,xbands[-1][1]+1,b],
                             "chromatic_pixels":chromatic,"cells":[]})
                continue
        boundary = []
        for band in xbands:
            status, ratio = _state(mask, band, top, bottom)
            boundary.append({"status": status, "coverage": round(ratio, 6)})
        if boundary[0]["status"] != "PRESENT" or boundary[-1]["status"] != "PRESENT" or any(
                b["status"] == "AMBIGUOUS" for b in boundary):
            rows.append({"row": index, "status": "GRID_BOUNDARY_REVIEW_REQUIRED",
                         "bbox": [xbands[0][0], top, xbands[-1][1] + 1, bottom],
                         "boundary": boundary, "cells": []})
            continue
        cells = []
        left = 0
        for right in range(1, len(xbands)):
            if boundary[right]["status"] != "PRESENT":
                continue
            x0, x1 = xbands[left][1] + 1, xbands[right][0]
            if x1 <= x0:
                raise ValueError("Invalid non-positive table cell interior.")
            cells.append({"column": left, "column_span": right - left,
                          "bbox": [x0, top, x1, bottom], "status": "SOURCE_CELL"})
            left = right
        rows.append({"row": index, "status": "ROW_GEOMETRY_REVIEW_ONLY",
                     "boundary": boundary, "cells": cells})
    result = {"schema": SCHEMA, "width": w, "height": h,
            "source_pixels_sha256": hashlib.sha256(gray.tobytes()).hexdigest(),
            "threshold": threshold, "horizontal_bands": ybands, "vertical_bands": xbands,
            "rows": rows, "unconfirmed_projected_columns": unconfirmed, "authority": "SOURCE_GEOMETRY_REVIEW_ONLY", "can_govern_truth": False}
    if faint_evidence is not None: result["faint_rule_evidence"]=faint_evidence
    return result


def review_cell_readings(gray, grid, read_image):
    """Call existing OCR on exact source cell crop, not model-generated text.

    read_image is a local/protected worker callback returning both original
    segmentation readings, not a selected or corrected result. Retain exact
    source coordinates, crop hash, independent mode outputs, and disagreements.
    """
    import numpy as np
    if hashlib.sha256(gray.tobytes()).hexdigest() != grid["source_pixels_sha256"]:
        raise ValueError("Table source pixels changed.")
    rows = []
    for row in grid["rows"]:
        rr = {**row, "cells": []}
        for cell in row["cells"]:
            x, y, X, Y = cell["bbox"]
            crop = gray[y:Y, x:X]
            if not crop.size or min(crop.shape) < 2:
                rr["cells"].append({**cell, "reading_status": "HOLD_CELL_TOO_SMALL", "reading_candidates": []})
                continue
            # A blank cell is evidenced only if the interior has no material
            # ink; the threshold is fixed and the crop remains linked.
            dig = hashlib.sha256(crop.tobytes()).hexdigest()
            if int((crop < grid["threshold"]).sum()) == 0:
                readings = ["", ""]
            else:
                readings = read_image(crop)
                if (not isinstance(readings, list) or len(readings) != 2
                        or any(not isinstance(t, str) or len(t) > 8192 for t in readings)):
                    raise ValueError("Invalid bounded source-cell OCR result.")
            status = ("AGREE_REVIEW_ONLY" if readings[0] == readings[1] and readings[0]
                      else "EMPTY_REVIEW_ONLY" if readings == ["", ""] and not np.any(crop < grid["threshold"])
                      else "HOLD_READER_DISAGREEMENT_OR_NO_READING")
            rr["cells"].append({**cell, "source_crop_sha256": dig, "reading_status": status,
                                "reading_candidates": readings,
                                "can_govern_truth": False})
        rows.append(rr)
    return {**grid, "rows": rows, "authority": "SOURCE_READING_REVIEW_ONLY", "can_govern_truth": False}


def native_cells(grid, receipt, *, crop_origin_display_points, pixels_per_point):
    """Locate exact native glyph receipts in an already authenticated table grid.

    The source text receipt must come from the same archived page and render.
    Native descenders may cross a printed row rule; assign a glyph once only
    when its visual center and authored baseline agree on the row. Retain full
    original glyph boxes/indices. Missing mappings or cross-row ambiguity are
    held rather than silently discarding the characters.
    """
    if receipt.get("status") != "NATIVE_TEXT_CAPTURED":
        raise ValueError("Complete native PDF source receipt required.")
    m = receipt["manifest"]
    if (not isinstance(crop_origin_display_points, (list, tuple))
            or len(crop_origin_display_points) != 2
            or not all(type(v) in (int, float) and math.isfinite(v) for v in crop_origin_display_points)
            or not isinstance(pixels_per_point, (int, float))
            or not math.isfinite(pixels_per_point) or not 0 < pixels_per_point <= 10):
        raise ValueError("Invalid exact source crop coordinate frame.")
    ox, oy = crop_origin_display_points
    p0, q0, p1, q1 = m["page_bbox"]
    w, h = p1-p0, q1-q0
    rotation = m["rotation"]
    if rotation not in (0, 90, 180, 270):
        raise ValueError("Unknown native page rotation.")
    dw, dh = (h,w) if rotation in (90,270) else (w,h)
    if not (0 <= ox < dw and 0 <= oy < dh
            and ox+grid["width"]/pixels_per_point <= dw+.01
            and oy+grid["height"]/pixels_per_point <= dh+.01):
        raise ValueError("Selected source crop is outside the physical page.")

    def screen(x,y):
        a,b=x-p0,q1-y
        u,v={0:(a,b),90:(h-b,a),180:(w-a,h-b),270:(b,w-a)}[rotation]
        return (u-ox)*pixels_per_point,(v-oy)*pixels_per_point

    def contains(box,point):
        return box[0]<=point[0]<box[2] and box[1]<=point[1]<box[3]

    cells=[(r["row"],c) for r in grid["rows"] for c in r["cells"]]
    assigned={(ri,c["column"]):[] for ri,c in cells}
    held={(ri,c["column"]):[] for ri,c in cells}
    unassigned=[]
    characters=receipt["characters"]
    if len(characters)>150_000:
        raise ValueError("Native character budget exceeded.")
    # Pre-index exact row intervals; the number of cells is bounded and the
    # source index remains the authoritative reading order within each cell.
    for c in characters:
        text=c.get("text") or ""
        b=c.get("bbox_user_points")
        if not b or text in ("\n","\r") or len(b)!=4:
            continue
        pts=[screen(b[0],b[1]),screen(b[2],b[3])]
        box=[min(p[0] for p in pts),min(p[1] for p in pts),max(p[0] for p in pts),max(p[1] for p in pts)]
        center=((box[0]+box[2])/2,(box[1]+box[3])/2)
        if not (0<=center[0]<grid["width"] and 0<=center[1]<grid["height"]):
            continue
        matches=[(ri,cell) for ri,cell in cells if contains(cell["bbox"],center)]
        if len(matches)!=1:
            if text.strip() and c.get("pdfium_generated_flag")==0:
                unassigned.append({"source_char_index":c["char_index"],"display_center":list(center),
                                   "reason":"NO_UNIQUE_PHYSICAL_CELL"})
            continue
        ri,cell=matches[0]; key=(ri,cell["column"])
        origin=screen(*c["origin_user_points"]) if c.get("origin_user_points") else None
        if c.get("unicode_map_error_flag")!=0 and c.get("pdfium_generated_flag")==0:
            held[key].append({"source_char_index":c["char_index"],"reason":"NATIVE_UNICODE_MAPPING_UNVERIFIED"})
            continue
        if c.get("pdfium_generated_flag") not in (0,1) or not text:
            held[key].append({"source_char_index":c["char_index"],"reason":"NATIVE_GLYPH_UNAVAILABLE"})
            continue
        if not text.isspace() and (not origin or not cell["bbox"][1]<=origin[1]<cell["bbox"][3]):
            held[key].append({"source_char_index":c["char_index"],"reason":"CENTER_AND_BASELINE_DIFFERENT_ROW"})
            continue
        assigned[key].append({"source_char_index":c["char_index"],"text":text,
                              "generated":c["pdfium_generated_flag"]==1,
                              "original_bbox_user_points":b,"display_bbox_pixels":box,
                              "extends_beyond_cell":not (cell["bbox"][0]<=box[0] and cell["bbox"][1]<=box[1]
                                                          and cell["bbox"][2]>=box[2] and cell["bbox"][3]>=box[3])})
    rows=[]
    for r in grid["rows"]:
        rr={**r,"cells":[]}
        for c in r["cells"]:
            key=(r["row"],c["column"])
            glyphs=sorted(assigned[key],key=lambda v:v["source_char_index"])
            # Preserve original sequence; layout runs separated by other cell
            # contents or explicit line breaks remain separately identified.
            segments=[]
            for glyph in glyphs:
                if not segments or glyph["source_char_index"]!=segments[-1][-1]["source_char_index"]+1:
                    segments.append([])
                segments[-1].append(glyph)
            original_segments=["".join(x["text"] for x in s) for s in segments]
            value=" ".join(x.strip() for x in original_segments if x.strip())
            issue=held[key]
            rr["cells"].append({**c,"native_literal":value,
                                "native_source_segments":original_segments,
                                "native_glyphs":glyphs,
                                "native_holds":issue,
                                "native_reading_status":"HOLD_NATIVE_CELL" if issue else "NATIVE_SOURCE_REVIEW_ONLY",
                                "can_govern_truth":False})
        rows.append(rr)
    return {**grid,"rows":rows,"native_manifest_sha256":m.get("chunk_set_sha256"),
            "native_source_sha256":m.get("source_sha256"),"native_unassigned":unassigned,
            "authority":"NATIVE_SOURCE_REVIEW_ONLY","can_govern_truth":False}


def deskew_ruled_scan(gray):
    """Bounded reversible row-shear for a skewed raster table review.

    Detect one common horizontal rule slope via a source-pixel projection
    search. Use integer-column shifts without interpolating glyph pixels.
    Original crop coordinates stay recoverable through the saved shifts.
    Never apply this as geometric drawing scale or repair original bytes.
    """
    import numpy as np
    if not isinstance(gray,np.ndarray) or gray.dtype!=np.uint8 or gray.ndim!=2:
        raise ValueError("Exact source grayscale pixels required.")
    h,w=gray.shape
    if h*w>MAX_PIXELS or min(h,w)<50 or max(h,w)>6000 or float(np.median(gray))<180:
        raise ValueError("Unqualified scan deskew scope.")
    y,x=np.nonzero(gray<170)
    if not 50<=len(y)<=2_000_000:
        raise ValueError("Deskew source ink budget.")
    cx=(w-1)/2
    # A bounded ±1.15 degree search; no optimization against expected cell text.
    candidates=[]
    padding=math.ceil(.02*w/2)+2
    positions=x-cx
    for step in range(-40,41):
        slope=step/2000
        shifts=np.rint(positions*slope).astype(np.int32)
        bins=np.bincount(y-shifts+padding,minlength=h+2*padding)
        count=int(np.count_nonzero(bins>.65*w))
        score=int(np.square(bins[bins>.45*w].astype(np.int64)).sum())
        candidates.append((score,count,step))
    baseline=next(c for c in candidates if c[2]==0)
    best=max(candidates,key=lambda v:(v[0],v[1],-abs(v[2])))
    if best[2]==0 or best[1]<5 or best[0]<1.25*max(1,baseline[0]):
        raise ValueError("No reliable common scan skew correction established.")
    shifts=np.rint((np.arange(w)-cx)*(best[2]/2000)).astype(int)
    out=np.full_like(gray,255)
    lost_ink=0
    for col,k in enumerate(shifts):
        if k>0:
            out[:h-k,col]=gray[k:,col];lost_ink+=int(np.count_nonzero(gray[:k,col]<170))
        elif k<0:
            out[-k:,col]=gray[:h+k,col];lost_ink+=int(np.count_nonzero(gray[h+k:,col]<170))
        else:out[:,col]=gray[:,col]
    # Do not silently clip original ink. Ask for a slightly larger table selection.
    if lost_ink:
        raise ValueError("Deskew would clip source ink; select the complete region with margin.")
    return out,{"schema":"scan-ruled-table-row-shear/v1","original_pixels_sha256":hashlib.sha256(gray.tobytes()).hexdigest(),
                "analysis_pixels_sha256":hashlib.sha256(out.tobytes()).hexdigest(),"slope":best[2]/2000,
                "width":w,"height":h,"column_y_shifts":shifts.tolist(),
                "original_y_equals_analysis_y_plus_column_shift":True,
                "baseline_projection_score":baseline[0],"corrected_projection_score":best[0],
                "corrected_strong_row_count":best[1],"lost_source_ink":lost_ink,
                "authority":"SOURCE_GEOMETRY_REVIEW_ONLY"}


def discover_scan_grid(gray):
    """Read one selected scan without discarding ink or interpolating pixels.

    Preserve the existing inexpensive single-axis path. A genuinely skewed
    two-axis scan can have row rules but no continuous vertical rules after
    the first correction. Add a bounded white analysis margin and compose
    integer row/column shears, retaining the exact inverse source mapping.
    This is source navigation only, never a drawing-scale correction.
    """
    import numpy as np
    try:
        corrected, receipt = deskew_ruled_scan(gray)
        return corrected, discover_selected_grid(corrected,scan_rules=True), receipt
    except ValueError:
        pass
    h,w=gray.shape
    padding=math.ceil(.02*max(h,w)/2)+3
    if (h+2*padding)*(w+2*padding)>MAX_PIXELS or max(h,w)+2*padding>6000:
        raise ValueError("Selected scan exceeds padded source-analysis budget.")
    padded=np.pad(gray,((padding,padding),(padding,padding)),constant_values=255)
    row_corrected,row=deskew_ruled_scan(padded)
    transposed,col=deskew_ruled_scan(row_corrected.T.copy())
    corrected=transposed.T.copy()
    # Both steps preserve ink; additionally verify every original pixel by
    # the composed integer inverse, including blank source pixels.
    dy=np.asarray(row["column_y_shifts"],dtype=np.int32)
    dx=np.asarray(col["column_y_shifts"],dtype=np.int32)
    xs=np.arange(w,dtype=np.int32)+padding
    for y in range(h):
        ys=y+padding-dy[xs]
        outx=xs-dx[ys]
        if np.any(outx<0) or np.any(outx>=corrected.shape[1]) or not np.array_equal(corrected[ys,outx],gray[y]):
            raise ValueError("Padded scan correction failed exact source-pixel round trip.")
    grid=discover_selected_grid(corrected,scan_rules=True)
    receipt={"schema":"scan-ruled-table-two-shear/v1",
             "original_pixels_sha256":hashlib.sha256(gray.tobytes()).hexdigest(),
             "analysis_pixels_sha256":hashlib.sha256(corrected.tobytes()).hexdigest(),
             "original_width":w,"original_height":h,"width":corrected.shape[1],"height":corrected.shape[0],
             "padding":padding,"row_shear":row,"column_shear_transposed":col,
             "row_then_column_integer_inverse":True,"all_original_pixels_round_trip":True,
             "lost_source_ink":0,"authority":"SOURCE_GEOMETRY_REVIEW_ONLY"}
    return corrected,grid,receipt


TABLE_FACT_TYPE="project.observation.ruled_table_source"
TABLE_METHOD="SELECTED_ORIGINAL_RULED_TABLE_REVIEW_V1"


def _compact_table_lane(lane):
    if lane is None:return None
    rows=[]
    for row in lane["rows"]:
        cells=[]
        for c in row["cells"]:
            cell={k:c[k] for k in ("column","column_span","bbox")}
            for k in ("native_literal","native_source_segments","native_holds","native_reading_status",
                      "source_crop_sha256","reading_candidates","reading_status","rule_corner_pixels"):
                if k in c:cell[k]=c[k]
            if "native_glyphs" in c:
                cell["source_char_indices"]=[x["source_char_index"] for x in c["native_glyphs"]]
                cell["partially_overlapping_source_glyphs"]=[x["source_char_index"] for x in c["native_glyphs"]
                                                             if x["extends_beyond_cell"]]
            cells.append(cell)
        rows.append({**row,"cells":cells})
    return {**lane,"rows":rows}


def review_current_pdf_table(db,selection):
    """Use current mounted project truth, archived original, and fixed worker.

    Source reading / table geometry only. The resulting candidate is never a
    verified engineering fact and does not establish contract item meanings.
    """
    from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
    from src.application.services.pdfium_raw_text_review import read_page
    from src.infra.services.document_reader_process import execute_document_review
    from src.infra.persistence.original_archive import current_mounted_source_matches
    if not isinstance(selection,dict) or set(selection)!={"file_version_id","page","region_user_points","language"}:
        raise ValueError("Select one exact current PDF version, page, table region and language.")
    vid=selection["file_version_id"];page=selection["page"]
    row=resolve_inspector_version(db,file_version_id=vid)
    if (row["registry_project_id"]!=db.project_id or row["file_ext"].lower()!=".pdf"
            or not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",
                              (db.project_id,row["source_path"],row["sha256"])).fetchone()
            or not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"])):
        raise ValueError("Table source version is not current in the active project.")
    run=db.execute("SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
    if not run or run["status"] not in ("SUCCESS","PARTIAL"):
        raise ValueError("Table source has no completed extraction disposition.")
    archive=verified_inspector_archive(db,row)
    stored=read_page(db,vid,page)
    op={"kind":"pdf_ruled_table","page":page,"region":selection["region_user_points"],"language":selection["language"]}
    fresh,_,_=execute_document_review(archive,row["sha256"],op,timeout=65)
    stable=lambda m:{k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
    if stored.get("status")=="NATIVE_TEXT_CAPTURED":
        if stable(stored["manifest"])!=fresh["native_text_manifest"]:
            raise ValueError("Stored native source text manifest differs from the protected original.")
        text_binding="STORED_SOURCE_MATCHED"
    elif fresh["status"]=="NATIVE_TABLE_REVIEW_ONLY":
        raise ValueError("Native table text was not persisted before source review; re-extract current source.")
    else:
        text_binding="STORED_NATIVE_TEXT_UNAVAILABLE_VISUAL_REVIEW_ONLY"
    latest=db.execute("SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
    if not latest or tuple(latest)!=tuple(run) or not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]):
        raise ValueError("Current table source changed during review.")
    return {"selection":selection,"source_path":row["source_path"],"source_sha256":row["sha256"],
            "extraction_run_id":run["run_id"],"source_native_binding":text_binding,
            "table":{**fresh,"native":_compact_table_lane(fresh.get("native")),
                     "ocr":_compact_table_lane(fresh.get("ocr")),
                     "grid":_compact_table_lane(fresh.get("grid"))},
            "authority":"TABLE_SOURCE_REVIEW_ONLY","can_govern_truth":False}


def _table_fact(db,r):
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    from src.engine.extractors.pdfium_vector_evidence import canonical
    s=r["selection"];fid="fact_ruled_table_"+hashlib.sha256(canonical([db.project_id,r]).encode()).hexdigest()
    loc={"source_file":r["source_path"],"source_type":".pdf","page":s["page"],
         "bbox":s["region_user_points"],"receipt_sha256":hashlib.sha256(canonical(r).encode()).hexdigest()}
    return Fact(fid,db.project_id,TABLE_FACT_TYPE,"ruled_table",str(s["region_user_points"]),
                {"file_version_id":s["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},
                ValueType.JSON,r,None,FactStatus.CANDIDATE,
                1.0 if r["table"]["status"]=="NATIVE_TABLE_REVIEW_ONLY" and r["source_native_binding"]=="STORED_SOURCE_MATCHED" else 0.0,
                TABLE_METHOD,
                [FactInput(s["file_version_id"],loc,"deterministic")],db._ts(),db._ts())


def save_table_review(db,r):
    from src.domain.facts.repository import FactRepository
    from src.engine.extractors.pdfium_vector_evidence import canonical
    fresh=review_current_pdf_table(db,r["selection"])
    if canonical(fresh)!=canonical(r):raise ValueError("Displayed table source review changed.")
    fact=_table_fact(db,fresh);FactRepository(db).save_facts([fact]);return fact.fact_id


def review_saved_table_fact(db,fact,result):
    import json
    from src.engine.extractors.pdfium_vector_evidence import canonical
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=TABLE_METHOD:
            raise ValueError("Candidate table source review required.")
        saved=json.loads(fact["value_json"]);fresh=review_current_pdf_table(db,saved["selection"])
        expected=_table_fact(db,fresh)
        inputs=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        ei=expected.inputs[0]
        if (canonical(saved)!=canonical(fresh) or expected.fact_id!=fact["fact_id"] or len(inputs)!=1
                or inputs[0][0]!=ei.file_version_id or inputs[0][2]!=ei.input_kind
                or canonical(json.loads(inputs[0][1]))!=canonical(ei.location)):
            raise ValueError("Saved exact table source receipt differs.")
        result.update(status="REVIEW_ONLY",reason="RULED_TABLE_ORIGINAL_SOURCE_VERIFIED",unique_matching_hashes=1,
                      matches=[{"relation":"TABLE_SOURCE_ONLY","file_version_id":ei.file_version_id,
                                "source_path":fresh["source_path"],"page_no":fresh["selection"]["page"],
                                "location_label":"Original selected table","literal":fresh["table"]["status"]}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError,AttributeError):
        result["reason"]="RULED_TABLE_SOURCE_OR_CANDIDATE_CHANGED"
    return result
