"""Common literal source coverage contract for every currently routed format.

This is an observed-runtime source inventory, not the benchmark ground truth.
Use per-reader authored count receipts and explicit holds, never infer absence
or correctness from SUCCESS, no matching text, or a zero convenience count.
No model, geometry inference, source repair or fact writes here.
"""
from collections import Counter
import hashlib,json
from src.engine.extractors.pdfium_vector_evidence import canonical

FORMAT_FAMILIES={
    ".pdf":"PDF",
    ".bmp":"RASTER",".jpeg":"RASTER",".jpg":"RASTER",".png":"RASTER",".tif":"RASTER",".tiff":"RASTER",".webp":"RASTER",
    ".txt":"LITERAL",".md":"LITERAL",".log":"LITERAL",".csv":"LITERAL",".tsv":"LITERAL",".json":"LITERAL",".xml":"LITERAL",".yaml":"LITERAL",".yml":"LITERAL",
    ".docx":"WORD",".doc":"WORD_LEGACY",".pptx":"PRESENTATION",".ppt":"PRESENTATION_LEGACY",
    ".xlsx":"WORKBOOK",".xlsm":"WORKBOOK",".xls":"WORKBOOK_LEGACY",
    ".dxf":"CAD_DXF",".dwg":"CAD_NATIVE",".dgn":"CAD_DGN",
    ".glb":"GLTF_SCENE",".gltf":"GLTF_SCENE",
    ".ifc":"BIM_IFC",".rvt":"BIM_NATIVE",".rfa":"BIM_NATIVE",".xer":"SCHEDULE_XER",".mpp":"SCHEDULE_MPP",
}
def _hash(v):return hashlib.sha256(canonical(v).encode()).hexdigest()
def _number(v):return type(v) is int and v>=0
def _count(db,table,vid):return db.execute(f"SELECT COUNT(*) FROM {table} WHERE file_version_id=?",(vid,)).fetchone()[0]
def _typed(db,vid,run,table="native_reader_records",kind="record_type"):
    return dict(db.execute(f"SELECT {kind},COUNT(*) FROM {table} WHERE file_version_id=? AND run_id=? GROUP BY {kind} ORDER BY {kind}",(vid,run)).fetchall())
def _array_count(db,vid,run,kind,key,source_sha):
    return db.execute(f"SELECT COUNT(*),COALESCE(SUM(CASE WHEN json_valid(raw_json) THEN json_array_length(raw_json,'$.{key}') ELSE 0 END),0),COALESCE(SUM(CASE WHEN json_valid(raw_json) THEN CASE WHEN json_extract(raw_json,'$.source_sha256')=? THEN 0 ELSE 1 END ELSE 1 END),0) FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=?",(source_sha,vid,run,kind)).fetchone()
def inspect_source(db,ident,meta,*,entries=()):
    ext=ident["file_ext"];family=FORMAT_FAMILIES.get(ext)
    if ext==".xml" and meta.get("schedule_format")=="MSPDI":family="SCHEDULE_MSPDI"
    vid=ident["file_version_id"];run=ident["extraction_run_id"];source_sha=ident["source_sha256"];out=[]
    native=_typed(db,vid,run)
    def cap(key,required,*,expected=None,observed=None,state=None,evidence=None):
        if state is None:
            if _number(expected) and _number(observed):
                state="DECLARED_ZERO_SCOPE_ONLY" if expected==observed==0 else "OBSERVED_COUNT_MATCH_SCOPE_ONLY" if expected==observed else "OBSERVED_COUNT_MISMATCH_HOLD"
            else:state="CAPTURED_SCOPE_ONLY" if _number(observed) and observed>0 else "REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT"
        out.append({"capability":key,"required_authored_information":required,"state":state,"expected":expected,"observed":observed,"evidence":evidence or {},"independent_accuracy":None})
    def native_count(kind,key,required,expected=None):
        cap(key,required,expected=expected,observed=native.get(kind,0),evidence={"record_type":kind})
    def pages():
        raw=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(vid,)).fetchall()
        return [json.loads(r[0] or "{}") for r in raw]
    if family=="LITERAL":
        m=meta.get("structured_literal_source") or {}
        c,n,bad=_array_count(db,vid,run,"structured_literal_source_chunk","items",source_sha)
        required={".csv":"Literal ordered rows/cells, physical source lines and delimiter", ".tsv":"Literal ordered rows/cells, physical source lines and delimiter",
            ".json":"Authored scalar types and values, member order/duplicates and exact paths",
            ".xml":"Authored elements, namespaces, attributes, text/tail and hierarchy",
            ".yaml":"Authored event/scalar values, anchors/aliases and source positions",
            ".yml":"Authored event/scalar values, anchors/aliases and source positions"}.get(ext,"Literal text lines, byte ranges and encoding")
        state=None
        if m.get("status")!="SOURCE_RECORDS_RETAINED":state="SOURCE_SCOPE_HOLD" if m else "REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT"
        elif m.get("source_sha256")!=source_sha or c!=m.get("chunks") or bad:state="SOURCE_MANIFEST_OR_CHUNK_HOLD"
        cap("literal_source_inventory",required,expected=m.get("items"),observed=n,state=state,evidence={"manifest_status":m.get("status"),"expected_chunks":m.get("chunks"),"observed_chunks":c,"wrong_source_chunks":bad,"encoding":m.get("encoding")})
        cap("literal_raw_text_projection","Literal original logical text",expected=meta.get("page_count"),observed=_count(db,"pdf_pages",vid))
        if ext in (".json",".yaml",".yml"):
            version=m.get("location_version")
            located=db.execute("""SELECT COUNT(*) FROM native_reader_records r,
                json_each(CASE WHEN json_valid(r.raw_json) THEN r.raw_json ELSE '{}' END,'$.items') j
                WHERE r.file_version_id=? AND r.run_id=? AND r.record_type='structured_literal_source_chunk'
                AND j.type='object' AND json_type(CASE WHEN j.type='object' THEN j.value ELSE '{}' END,'$.path')='array'
                AND json_array_length(CASE WHEN j.type='object' THEN j.value ELSE '{}' END,'$.char_span')=2
                AND json_array_length(CASE WHEN j.type='object' THEN j.value ELSE '{}' END,'$.byte_span')=2""",(vid,run)).fetchone()[0]
            cap("literal_structured_locations","Exact ordered source member/event identity, key/value/container character and byte source spans",
                expected=m.get("items"),observed=located,state="EXPLICIT_SOURCE_GAP" if version!=1 else None,
                evidence={"source_location_version":version,"encoding":m.get("encoding"),"alias_resolution":"NOT_EXPANDED_SOURCE_ONLY"})

    elif family=="PDF":
        pg=pages();cap("physical_pages","Physical page inventory",expected=meta.get("pdf_page_count"),observed=len(pg))
        for key,required in (("pdfium_raw_text_manifest","Native character codes, positions and visibility"),
                             ("pdfium_raw_vector_manifest","Native paths, geometry, transformations and layers"),
                             ("pdf_authored_text_operand_manifest","Authored encoded text operands, font maps and source structure")):
            statuses=Counter((m.get(key) or {}).get("status","UNASSESSED") for m in pg)
            cap(key,required,observed=sum(n for k,n in statuses.items() if k not in ("HOLD","UNASSESSED","PARTIAL_SOURCE_HOLD","NATIVE_TEXT_HOLD")),state="CAPTURED_SCOPE_ONLY" if statuses and not (set(statuses)&{"HOLD","UNASSESSED","PARTIAL_SOURCE_HOLD","NATIVE_TEXT_HOLD"}) else "SOURCE_SCOPE_HOLD",evidence={"page_status_counts":dict(statuses)})
        from src.engine.extractors.pdfium_text_evidence import mode_scope
        mode_review=sum(mode_scope(x.get("pdfium_raw_text_manifest") or {}) for x in pg)
        if any("render_command_spans" in (x.get("pdfium_raw_text_manifest") or {}) or x.get("evidence_quality")=="NATIVE_RENDER_MODE_UNVERIFIED" for x in pg):
            cap("native_text_render_commands","Native character rendering-command modes and local text object identity; not actual visibility",expected=len(pg),observed=len(pg)-mode_review,state="EXPLICIT_SOURCE_GAP" if mode_review else "CAPTURED_SCOPE_ONLY",evidence={"review_required_pages":mode_review,"paint_command_not_visibility":True})
        cap("visual_text","Literal printed/raster/outlined text, exact visible regions",observed=len([e for e in entries if e["state"]=="NO_EXPLICIT_TEXT_GAP"]),state="EXPLICIT_SOURCE_GAP" if any(e["state"]=="EXPLICIT_SOURCE_TEXT_GAP" for e in entries) else "REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT",evidence={"page_source_states":dict(Counter(e["state"] for e in entries))})
        cap("annotations_measure_and_tables","Authored annotation values, scale/unit conversion, tagged and native cell structure",state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT",evidence={"stored_native_types":{k:v for k,v in native.items() if any(t in k for t in ("annotation","table","viewport","widget"))}})
        shx=[e for e in entries if e.get("primary_shx_inventory")]
        if shx:
            known=[e["primary_shx_inventory"] for e in shx]
            cap("authored_shx_annotation_literals","Stored authored CAD SHX annotation literals and exact original PDF location; not visible text certification",
                observed=sum(v["record_count"] for v in known),state="SOURCE_SCOPE_HOLD" if any(v["held_count"] or v["markup_budget_hold"] for v in known) else "CAPTURED_SCOPE_ONLY",
                evidence={"pages":[{"page":e["page"],**e["primary_shx_inventory"]} for e in shx],"other_visible_text":"UNKNOWN_NOT_ABSENT"})
        tagged=[e for e in entries if any(x in e.get("reasons",[]) for x in ("EXACT_AUTHORED_TABLE_CELL_LITERAL_BINDING_GAP","AUTHORED_TABLE_CELL_LITERAL_BINDING_HELD"))]
        if tagged:
            cap("authored_tagged_cell_literal_binding","Exact authored tagged table cell and MCID literal character membership, source scope only",state="EXPLICIT_SOURCE_GAP",
                expected=len(tagged),evidence={"known_source_pages":[e["page"] for e in tagged],"eligible_pages":[e["page"] for e in tagged if "PDF_TAGGED_NATIVE_CELL_TEXT" in e["eligible_skills"]],"untagged_tables":"UNKNOWN_NOT_ABSENT"})
    elif family=="RASTER":
        pg=pages();cap("source_frames","Physical source frames, exact pixel identity and canvas",expected=meta.get("page_count"),observed=len(pg))
        source_receipt=sum(bool(x.get("raster_source_receipt")) for x in pg)
        cap("pixel_receipts","Original decoded source pixel/canvas receipt",expected=len(pg),observed=source_receipt)
        qualities=Counter(x.get("evidence_quality","UNKNOWN") for x in pg)
        cap("printed_text","Printed/raster text and source regions",state="EXPLICIT_SOURCE_GAP" if any(k in qualities for k in ("OCR_REQUIRED","OCR_UNVERIFIED")) or meta.get("ocr_holds") else "REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT",evidence={"quality_counts":dict(qualities),"ocr_hold_count":len(meta.get("ocr_holds",[]))})
        cap("handwriting_and_images","Handwriting partial support; graphics, lines, symbols and exact visible source",state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT")
    elif family in ("WORD","PRESENTATION"):
        pg=pages();expected=meta.get("logical_record_count") if family=="WORD" else meta.get("page_count")
        cap("logical_records","Authored paragraphs, tables and source locations" if family=="WORD" else "Authored slides, text shapes, tables and notes",expected=expected,observed=len(pg))
        cap("package_components","Authored charts, comments, tracked review, embedded/related content",state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT",evidence={"native_type_counts":native,"external_relationship_counts":meta.get("external_relationship_counts")})
    elif family=="WORD_LEGACY":
        native_count("legacy_doc_main_story","main_story","Original binary main story segments and character identity",meta.get("native_doc_main_segment_count"))
        native_count("legacy_doc_header_story","header_story","Original header/footer stories and section associations",meta.get("native_doc_header_story_count"))
        native_count("legacy_doc_field_cache","field_cache","Original recorded field values and cache identity",meta.get("native_doc_field_count"))
        cap("layout_and_fields","Printed layout, table topology, hidden/revised and unresolved control fields",state="SOURCE_SCOPE_HOLD",evidence={"main_story_status":meta.get("native_doc_main_story_status"),"header_story_status":meta.get("native_doc_header_story_status"),"field_status":meta.get("native_doc_field_status"),"legacy_conversion_status":meta.get("legacy_conversion_status")})
    elif family=="PRESENTATION_LEGACY":
        m=meta.get("legacy_ppt_source") or {}
        native_count("legacy_ppt_text_atom","original_atoms","Original binary text atoms and offsets",m.get("atom_count"))
        cap("active_slides","Original active slide inventory",expected=m.get("active_slide_count"),observed=_count(db,"pdf_pages",vid))
        cap("rendered_presentation","Rendered layouts, table/shape geometry, charts and master/notes applicability",state="SOURCE_SCOPE_HOLD",evidence={"encoding_holds":m.get("encoding_holds"),"orphan_text_headers":m.get("orphan_text_headers")})
    elif family in ("WORKBOOK","WORKBOOK_LEGACY"):
        cap("worksheet_rows","Original worksheet/cell locations, values and recorded formula/cache information",expected=meta.get("row_count"),observed=_count(db,"register_rows",vid))
        cap("formula_notes_charts","Formula/cache separation, array formulas, authored notes/charts and linked content",state="SOURCE_SCOPE_HOLD" if family=="WORKBOOK_LEGACY" else "REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT",evidence={"native_type_counts":native,"external_relationship_counts":meta.get("external_relationship_counts"),"legacy_conversion_status":meta.get("legacy_conversion_status")}) 
        m=meta.get("workbook_native_definitions")
        if m:
            c,n,bad=_array_count(db,vid,run,"workbook_native_definition","rows",source_sha)
            expected=sum((m.get("counts") or {}).values())
            cap("native_workbook_definition_source","Authored sheet/defined-name/validation/reference and physical formula descriptors, raw saved values; no recalculation",
                expected=expected,observed=n,state="SOURCE_MANIFEST_OR_CHUNK_HOLD" if c!=m.get("chunks") or bad or n!=expected else "SOURCE_SCOPE_HOLD" if m.get("status")!="NATIVE_WORKBOOK_DEFINITION_SOURCE_RETAINED" else "CAPTURED_SCOPE_ONLY",evidence={"manifest_status":m.get("status"),"source_formula_kinds":m.get("formula_kinds"),"external_not_followed":True,"expected_chunks":m.get("chunks"),"observed_chunks":c})

    elif family=="CAD_DXF":
        cap("layout_entity_inventory","Original drawing entity traversal, native handles and layouts",expected=meta.get("layout_source_entity_count"),observed=meta.get("layout_entity_count"))
        for table,required in (("cad_drawings","Drawing identity, source units, layers and layout metadata"),("cad_layers","Original layers"),("cad_entities","Native geometry and entity records"),("cad_blocks","Block definitions and references"),("cad_text_annotations","Authored text, position and rotation"),("cad_dimensions","Authored dimensions and source associations")):
            cap(table,required,observed=_count(db,table,vid))
        cap("external_references","External dependency closure (not followed automatically)",state="SOURCE_SCOPE_HOLD" if meta.get("xref_declaration_count") else "REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT",evidence={"declared_references":meta.get("xref_declaration_count")})
    elif family=="CAD_DGN":
        m=meta.get("native_ezdgn") or {}
        cap("native_source_records","Native objects, raw source identities and geometry fields",observed=sum(native.values()),state="SOURCE_SCOPE_HOLD" if meta.get("dgn_status")=="hold" or m.get("unsupported_count") or m.get("v7_unprojected_raw_record_count") else None,evidence={"reader_status":meta.get("dgn_status"),"reader_hold_reason":meta.get("hold_reason"),"native_types":native,"unsupported_count":m.get("unsupported_count"),"unprojected_raw":m.get("v7_unprojected_raw_record_count"),"framing_hold":m.get("v7_declared_framing_hold_count")})
        cap("native_reference_and_text","Native reference/attachment transform and explicit path, text/dimension source",state="SOURCE_SCOPE_HOLD",evidence={"reference_count":meta.get("v7_reference_source_count"),"xref_status":meta.get("xref_decode_status"),"text_layout_status_counts":meta.get("source_text_layout_status_counts")})
    elif family in ("CAD_NATIVE","BIM_NATIVE"):
        cap("native_reader_boundary","Native authored geometry, entity identity, materials/properties and relations; derivative evidence distinct",observed=sum(native.values()),state="SOURCE_SCOPE_HOLD",evidence={"reader_status":meta.get("native_reader_status"),"reader_pending":meta.get("native_reader_pending"),"reader_revision":meta.get("reader_revision"),"native_type_counts":native,"derivative_format":meta.get("derivative_format"),"derivative_sha256":meta.get("derivative_sha256")})
        if family=="CAD_NATIVE":
            d=meta.get("reader_diagnostics") or {};m=d.get("dwg_native_source_summary") or {};packet_sha=d.get("dwg_native_source_packet_sha256")
            observed=native.get("dwg_native_circle",0)+native.get("dwg_native_lwpolyline",0)
            layers=native.get("dwg_native_layer",0)
            nstatus=d.get("dwg_native_source_status")
            if nstatus=="REVIEW_ONLY" and isinstance(packet_sha,str) and len(packet_sha)==64 and all(c in "0123456789abcdef"for c in packet_sha) and m.get("source_sha256")==source_sha and m.get("packet_sha256")==packet_sha and _number(m.get("eligible_native_rows")) and _number(m.get("held_native_rows")) and m["held_native_rows"]<=m["eligible_native_rows"]:
                valid_rows,layer_refs=db.execute("""SELECT COUNT(*),COUNT(DISTINCT json_extract(CASE WHEN json_valid(raw_json) THEN raw_json ELSE '{}' END,'$.layer_handle')) FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type IN ('dwg_native_circle','dwg_native_lwpolyline') AND json_extract(CASE WHEN json_valid(raw_json) THEN raw_json ELSE '{}' END,'$.source_sha256')=? AND json_extract(CASE WHEN json_valid(raw_json) THEN raw_json ELSE '{}' END,'$.packet_sha256')=?""",(vid,run,source_sha,packet_sha)).fetchone()
                valid_layers=db.execute("""SELECT COUNT(*) FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='dwg_native_layer' AND json_extract(CASE WHEN json_valid(raw_json) THEN raw_json ELSE '{}' END,'$.source_sha256')=? AND json_extract(CASE WHEN json_valid(raw_json) THEN raw_json ELSE '{}' END,'$.packet_sha256')=?""",(vid,run,source_sha,packet_sha)).fetchone()[0]
                expected=m["eligible_native_rows"]-m["held_native_rows"]
                object_state="SOURCE_MANIFEST_OR_CHUNK_HOLD" if valid_rows!=expected or observed!=valid_rows or native.get("dwg_native_source_summary",0)!=1 else "SOURCE_SCOPE_HOLD" if m["held_native_rows"] or m.get("type_prefix_held") else None
                layer_expected=layer_refs-m.get("layer_refs_held",0) if _number(m.get("layer_refs_held")) and m["layer_refs_held"]<=layer_refs else None
                layer_state="SOURCE_MANIFEST_OR_CHUNK_HOLD" if layer_expected is None or valid_layers!=layer_expected or layers!=valid_layers else "SOURCE_SCOPE_HOLD" if m["layer_refs_held"] else None
                cap("native_original_circle_polyline_objects","Original AC1032 circle/polyline native handle, raw object frame, direct literal fields (no derivative or whole geometry claim)",expected=m["eligible_native_rows"],observed=valid_rows,state=object_state,evidence={"mapped_handles":m.get("mapped_handles"),"type_prefix_held":m.get("type_prefix_held"),"eligible_original_entities":m["eligible_native_rows"],"explicit_held_entities":m["held_native_rows"],"native_other_types_unqualified":True,"packet_source_identity_bound":True})
                cap("native_original_layer_refs","Exact authored layer table name and native reference handle for selected original circle/polyline objects",expected=layer_refs,observed=valid_layers,state=layer_state,evidence={"eligible_layer_references":layer_refs,"explicit_held_layer_refs":m.get("layer_refs_held")})
            else:
                cap("native_original_circle_polyline_objects","Exact original AC1032 circle/polyline source handle/fields, distinct from derivative",observed=observed,state="SOURCE_MANIFEST_OR_CHUNK_HOLD" if observed or nstatus=="REVIEW_ONLY" else "SOURCE_SCOPE_HOLD",evidence={"packet_status":nstatus,"requires_approved_native_source_helper":True})
                cap("native_original_layer_refs","Exact authored native referenced layer identity and name",observed=layers,state="SOURCE_SCOPE_HOLD")
    elif family=="GLTF_SCENE":
        m=meta.get("gltf_source") or {}
        cap("authored_scene_source","Original JSON scene hierarchy, nodes, meshes, materials, transforms and embedded accessor receipts",expected=m.get("source_record_count"),observed=native.get("gltf_authored_scene_source",0),state="SOURCE_SCOPE_HOLD" if m.get("source_sha256")!=source_sha or m.get("source_record_count")!=native.get("gltf_authored_scene_source",0) else None,evidence={"scene_counts":m.get("scene_counts",{}),"external_resources_opened":False})
        cap("world_geometry_and_engineering_semantics","World-space geometry, extension/external resources, rendering and BIM/quantity authority",state="SOURCE_SCOPE_HOLD")
    elif family=="BIM_IFC":
        m=meta.get("ifc_authored_source_graph") or {};c,n,bad=_array_count(db,vid,run,"ifc_source_graph_chunk","records",source_sha)
        cap("authored_graph","Native entity records and authored reference graph",expected=m.get("entities"),observed=n,state=("SOURCE_SCOPE_HOLD" if m.get("status")!="LITERAL_SOURCE_GRAPH_RETAINED" else "SOURCE_MANIFEST_OR_CHUNK_HOLD" if c!=m.get("chunks") or bad else None),evidence={"graph_status":m.get("status"),"expected_chunks":m.get("chunks"),"actual_chunks":c,"wrong_source_chunks":bad})
        for table,required in (("ifc_projects","Project and source units"),("ifc_spatial_structure","Spatial identities and relationships"),("ifc_elements","Element properties, authored geometry and materials")):cap(table,required,observed=_count(db,table,vid))
        ct=meta.get("ifc_component_type_identity_evidence")
        if ct:
            n=db.execute("""SELECT count(*) FROM ifc_elements WHERE file_version_id=? AND EXISTS
                (SELECT 1 FROM json_each(raw_properties_json) p WHERE json_type(p.value,'$.native_component_type_evidence')='object')""",(vid,)).fetchone()[0]
            cap("direct_component_type_identity","Native occurrence GUID and direct authored type reference, exact STEP statement digests",expected=ct.get("count"),observed=n,state="SOURCE_SCOPE_HOLD" if ct.get("status")!="LITERAL_DIRECT_TYPE_IDENTITIES_RETAINED" else None,evidence=ct)
    elif family=="SCHEDULE_XER":
        cap("raw_xer_rows","Original schedule rows, exported field names/values and source locations",expected=meta.get("raw_xer_row_count"),observed=_count(db,"p6_raw_rows",vid),evidence={"authored_table_counts":meta.get("raw_xer_table_counts"),"text_disposition":meta.get("raw_xer_text_disposition")})
        cap("schedule_source_fields","Activities, WBS, resources, dependencies, calendars, authored durations/float",state="SOURCE_SCOPE_HOLD" if meta.get("projection_holds") or meta.get("coverage_holds") else "REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT",evidence={"projection_holds":meta.get("projection_holds"),"calendar_status":meta.get("calendar_status")})
    elif family in ("SCHEDULE_MPP","SCHEDULE_MSPDI"):
        rows=_typed(db,vid,run,"mspdi_records","record_kind")
        cap("schedule_source_rows","Saved activities, links, calendars, duration and float; native or derivative exact boundary",observed=sum(rows.values()),state="SOURCE_SCOPE_HOLD" if family=="SCHEDULE_MPP" or meta.get("schedule_status")!="REVIEW_ONLY" else "CAPTURED_SCOPE_ONLY",evidence={"schedule_status":meta.get("schedule_status"),"record_kind_counts":rows,"source_kind":meta.get("source_kind"),"reader_pending":meta.get("mpp_reader_pending")})
        if family=="SCHEDULE_MPP":
            for k in ("cached_observations","native_fixed","native_manual","native_assignments","native_resource_calendar","native_relations"):
                cap(k,"Recorded native "+k.replace("_"," ")+" fields; no recalculation",state="CAPTURED_SCOPE_ONLY" if meta.get("mpp_"+k+"_status")=="REVIEW_ONLY" else "SOURCE_SCOPE_HOLD",evidence={"status":meta.get("mpp_"+k+"_status")})
        else:cap("unrecorded_schedule_fields","Absent recorded fields unknown, not computed or assumed",state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT")
    else:
        cap("unregistered_format","Native source capability contract unavailable",state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT")
    if family=="PRESENTATION":
        m=meta.get("pptx_native_source")
        counts=m.get("counts",{}) if isinstance(m,dict) else {}
        expected=sum(counts.values()) if isinstance(counts,dict) and all(_number(n) for n in counts.values()) else None
        status=m.get("status") if isinstance(m,dict) else None
        cap("authored_presentation_components","Native slide order, shape/placeholder/transform/tree, notes/layout/master relationships (not effective rendering)",
            expected=expected if status else None,observed=native.get("pptx_native_source",0),
            state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT" if not status else "SOURCE_SCOPE_HOLD" if m.get("hold_count") or m.get("source_sha256")!=source_sha else None,
            evidence={"source_status":status,"native_counts":counts,"rendered_layout":"NOT_RESOLVED"})
    if family=="WORD":
        m=meta.get("word_numbering_source")
        counts=m.get("counts",{}) if isinstance(m,dict) else {}
        expected=sum(counts.values()) if isinstance(counts,dict) and all(_number(n) for n in counts.values()) else None
        status=m.get("status") if isinstance(m,dict) else None
        cap("authored_numbering_source","Exact authored numbering/style definitions and paragraph controls/direct source links (not displayed numbering)",
            expected=expected if status else None,observed=native.get("word_numbering_source",0),
            state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT" if not status else "SOURCE_SCOPE_HOLD" if m.get("hold_count") or m.get("source_sha256")!=source_sha else None,
            evidence={"source_status":status,"native_counts":counts,"displayed_numbering":"NOT_RESOLVED"})
    if family in ("WORD","PRESENTATION","WORKBOOK"):
        m=meta.get("office_picture_source")
        counts=m.get("counts",{}) if isinstance(m,dict) else {}
        expected=sum(counts.values()) if isinstance(counts,dict) and all(_number(n) for n in counts.values()) else None
        status=m.get("status") if isinstance(m,dict) else None
        cap("authored_picture_custody","Native occurrence/anchor, relationship and archived media byte identity; not visual interpretation",
            expected=expected if status else None,observed=native.get("office_picture_source",0),
            state="REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT" if not status else "SOURCE_SCOPE_HOLD" if m.get("hold_count") or m.get("source_sha256")!=source_sha else None,
            evidence={"source_status":status,"native_counts":counts,"exact_visual_content":"UNKNOWN_NOT_ABSENT"})
    holds=meta.get("coverage_holds") or []
    if not isinstance(holds,list):holds=[str(holds)]
    if meta.get("hold_reason") and meta["hold_reason"] not in holds:holds=[*holds,str(meta["hold_reason"])]
    # Holds may be authority/derivative restrictions, not missing authored
    # content; keep exact reason text rather than classify it as a count gap.
    result={"schema":"SOURCE_CAPABILITY_COVERAGE_V1","family":family or "UNREGISTERED","source":ident,
            "capabilities":out,"reported_scope_holds":holds,"eligible_approved_skills":sorted({k for e in entries for k in e.get("eligible_skills",[])}),
            "independent_accuracy":None,"can_govern_truth":False}
    result["contract_sha256"]=_hash(result)
    return result
