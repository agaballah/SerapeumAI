"""Bounded ordinary-language task interpretation on the mounted project.

This layer maps an explicit intent and exact source selectors to an existing
workflow. It never reads document instructions, chooses arbitrary versions,
calculates, executes a model-proposed command, or authorizes engineering work.
"""
import re
from pathlib import PurePosixPath
from contextlib import contextmanager
from contextvars import ContextVar

_CONTEXT=ContextVar("task_interpretation",default=None)
AR=re.compile(r"[\u0600-\u06ff]")
FILES=re.compile(r"[^\s\"'<>:]+\.(?:ifc|dxf|xer|mpp|xml|pdf|txt|docx|xlsx)\b",re.I)
POLITE=re.compile(r"^\s*(?:please\s+|(?:can|could|would)\s+you\s+|i\s+(?:want|need)\s+(?:you\s+)?to\s+)+",re.I)
IFC_CLASSES={"footings":("IfcFooting",),"footing":("IfcFooting",),"foundations":("IfcFooting",),
             "walls":("IfcWall","IfcWallStandardCase"),"wall":("IfcWall","IfcWallStandardCase"),
             "slabs":("IfcSlab",),"slab":("IfcSlab",),"spaces":("IfcSpace",),"space":("IfcSpace",),
             "columns":("IfcColumn",),"beams":("IfcBeam",),"القواعد":("IfcFooting",),"الأساسات":("IfcFooting",),
             "الحوائط":("IfcWall","IfcWallStandardCase"),"الجدران":("IfcWall","IfcWallStandardCase"),
             "البلاطات":("IfcSlab",),"الفراغات":("IfcSpace",),"الأعمدة":("IfcColumn",),"الكمرات":("IfcBeam",)}


@contextmanager
def interpretation_context(receipt):
    token=_CONTEXT.set(receipt)
    try:yield
    finally:_CONTEXT.reset(token)


def current_interpretation():
    return _CONTEXT.get()


def _clarify(query,english,arabic):
    return {"status":"CLARIFICATION_REQUIRED","original_query":query,
            "answer":arabic if AR.search(query) else english}


def _mapped(query,canonical,route,selection=None):
    return {"status":"RESOLVED","original_query":query,"canonical_request":canonical,
            "route":route,"basis":"EXPLICIT_LANGUAGE_AND_CURRENT_PROJECT_SELECTION",
            "selection":selection or {}}


def _sources(db,project_id,exts):
    # Latest registry version, not arbitrary currently indexed previous file.
    if db is None or getattr(db,"project_id",None)!=project_id:return []
    rows=db.execute("""SELECT fv.file_id,fv.file_version_id,fv.source_path,fv.file_ext,fv.sha256
       FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id
       WHERE fr.project_id=? ORDER BY fv.imported_at DESC,fv.rowid DESC""",(project_id,)).fetchall()
    seen=set();out=[]
    for record in rows:
        r=dict(record)
        if r["file_id"] in seen:continue
        seen.add(r["file_id"])
        if str(r["file_ext"]).lower().lstrip(".") not in exts:continue
        name=PurePosixPath(r["source_path"].replace("\\","/")).name
        if not any(c in name for c in '\"\r\n'):
            out.append({**r,"name":name})
    return out


def _pick_file(db,project_id,query,exts):
    rows=_sources(db,project_id,exts)
    lower=query.casefold().replace("\\","/")
    named=[r for r in rows if r["name"].casefold() in lower]
    # Explicit filenames that aren't in the project may not fall back to an
    # unrelated single available file.
    mentions=FILES.findall(query)
    if mentions and not named:return None,rows
    choices=named or rows
    if len(choices)!=1:return None,choices
    # Filename aliases are bounded to unique basenames, as the downstream
    # source binding performs a current-path resolution.
    selected=choices[0]
    if sum(r["name"].casefold()==selected["name"].casefold() for r in rows)!=1:
        return None,choices
    return selected,choices


def _class(db,project_id,query,source):
    low=query.casefold()
    explicit=re.findall(r"\bIfc[A-Za-z0-9]+\b",query,re.I)
    candidates=set(explicit)
    if not candidates:
        for word,types in IFC_CLASSES.items():
            if re.search(r"(?<!\w)"+re.escape(word)+r"(?!\w)",low):
                candidates.update(types)
    if not candidates:return None
    found=[r[0] for r in db.execute("SELECT DISTINCT entity_type FROM ifc_elements WHERE file_version_id=?",
                (source["file_version_id"],)).fetchall() if r[0] and r[0].casefold() in {c.casefold() for c in candidates}]
    # Do not silently merge dissimilar exact IFC classes or pick the largest.
    return found[0] if len(found)==1 else None


def potential_alias(query):
    if not isinstance(query,str):return False
    q=query.casefold()
    return bool((re.search(r"\b(?:scope|inspection request|method statement)\b|نطاق العمل|نطاق المشروع|طلب فحص|طلب معاينة|طريقة التنفيذ",q)
                 and re.search(r"\b(?:report|summary|draft|prepare|make|write|create|word|excel)\b|تقرير|ملخص|جهز|اعمل|اكتب",q))
                 or (re.search(r"\b(?:volume|authored)\b|حجم|الكمية المكتوبة",q) and re.search(r"\b(?:ifc|bim|model|revit)\b|الموديل|النموذج|ريفيت",q))
                 or (AR.search(q) and re.search(r"البرنامج الزمني|الجدول الزمني|بريمافيرا",q) and re.search(r"قارن|مقارنة|تغييرات|اختلاف",q)))


def interpret_request(db,project_id,query):
    """Return None for existing route/general inquiry. Explicit alias or hold otherwise."""
    if not isinstance(query,str) or len(query)>2000:return None
    q=POLITE.sub("",query).strip()
    low=q.casefold()
    from src.application.services.engineering_scope_workflow import COMMAND as SCOPE
    from src.application.services.engineering_site_draft_workflow import COMMAND as SITE
    from src.application.services.engineering_boq_workflow import COMMAND as BOQ
    from src.application.services.ifc_quantity_review import COMMAND as IFCQ,PREPARE_COMMAND as IFCP
    from src.application.services.ifc_geometry_review import COMMAND as IFCG,PREPARE_COMMAND as IFCGP
    from src.application.services.cad_parallel_review import COMMAND as CAD,LAYER_COMMAND
    from src.application.services.engineering_dossier import saved_review_export_intent
    for cmd,route in ((SCOPE,"SCOPE"),(SITE,"SITE_DRAFT"),(BOQ,"U04"),(IFCQ,"IFC_AUTHORED_REVIEW"),(IFCP,"IFC_AUTHORED_REPORT"),
                      (IFCG,"IFC_GEOMETRY_REVIEW"),(IFCGP,"IFC_GEOMETRY_REPORT"),(CAD,"CAD_EDGE_REVIEW"),(LAYER_COMMAND,"CAD_EDGE_REVIEW")):
        if cmd.fullmatch(q):
            return _mapped(query,q,route) if q!=query else None
    if saved_review_export_intent(q):
        return _mapped(query,q,"REVIEW_EXPORT") if q!=query else None
    if potential_alias(q) and re.search(r"\b(?:do not|don.t|never|without|instead of|not to)\b|لا تعمل|لا تحسب|متعملش|متحسبش",low):
        return _clarify(query,"I will not start a task from a negated or conditional instruction. Which action do you want?",
                        "لن أبدأ مهمة من تعليمات سلبية أو مشروطة. ما الإجراء المطلوب؟")
    if potential_alias(q) and re.search(r"\b(?:then|and also|and compare|and approve|and send)\b|ثم|وبعدين|وبعدها",low):
        return _clarify(query,"Which engineering task should run first? I will not combine unrelated actions or approve/send anything automatically.",
                        "أي مهمة هندسية تريد أولاً؟ لن أدمج مهام مختلفة أو أعتمد أو أرسل شيئاً تلقائياً.")
    # Draft/report only on explicit output request. A plain scope question
    # remains the existing read-only sourced answer and is not converted.
    if re.search(r"\bscope\b|نطاق\s+العمل|نطاق\s+المشروع",low) and re.search(r"\b(report|summary|word|excel)\b|تقرير|ملخص|اكسل|إكسل",low) and re.search(r"\b(create|prepare|make|write|draft|generate|export|give me|need|want)\b|اعمل|جهز|اكتب|أعد|اعد|عاوز|عايز|اريد|أريد",query.casefold()):
        if not re.search(r"\b(?:exclude|only|except|compare|check)\b|فقط|استثن",low):
            return _mapped(query,"Create project scope report as Word and Excel.","SCOPE")
        return _clarify(query,"Do you want the whole preliminary scope report, or a specific scope comparison?",
                        "هل تريد تقرير نطاق المشروع بالكامل أم مقارنة نطاق محدد؟")
    # Explicit geometry vs authored quantity is consequential. File or class
    # is selected from project inventory, never by a model guess.
    geometry=bool(re.search(r"\b(?:solid|geometry|geometric|calculated|calculate|compute)\b|هندس[يية]+|احسب|حساب",low))
    authored=bool(re.search(r"\b(?:authored|recorded|native quantity|model.labeled)\b|مسجل|مكتوب|موجودة في الموديل",low))
    volume=bool(re.search(r"\bvolume\b|حجم|حجوم",low))
    if (volume or authored) and re.search(r"\b(?:ifc|bim|model|revit)\b|الموديل|النموذج|ريفيت",low):
        if not db or not project_id:return _clarify(query,"Open the project containing the IFC model.","افتح المشروع الذي يحتوي على ملف IFC.")
        source,choices=_pick_file(db,project_id,q,{"ifc"})
        if source is None:
            names=", ".join(r["name"] for r in choices[:6]) or "none in this project"
            return _clarify(query,"Which exact IFC model? Available: "+names,"أي ملف IFC تقصد؟ "+names)
        cls=_class(db,project_id,q,source)
        if cls is None:
            return _clarify(query,"Which exact IFC element class? For example IfcFooting, IfcSlab or IfcWallStandardCase.",
                            "حدد نوع العنصر المطلوب بالضبط، مثل IfcFooting أو IfcSlab أو IfcWallStandardCase.")
        if geometry==authored or not volume:
            return _clarify(query,"Do you want volume calculated from the represented geometry, or an authored IFC quantity? For authored values specify the exact quantity set and name.",
                            "هل تريد حساب الحجم من الهندسة أم الكمية المكتوبة في IFC؟ للكمية المكتوبة حدد اسم مجموعة الكميات والكمية.")
        if authored:
            return _clarify(query,"Which exact authored IFC quantity set and quantity name should be reviewed? I will not substitute a geometry value.",
                            "حدد اسم مجموعة الكميات والكمية الأصلية؛ لن أستبدلها بحساب هندسي.")
        report=bool(re.search(r"\b(?:report|schedule|excel|word|prepare|export)\b|تقرير|جدول|اكسل|إكسل",low))
        canonical=f'{"Prepare" if report else "Review"} IFC solid volume for {cls} in "{source["name"]}"'
        return _mapped(query,canonical,"IFC_GEOMETRY_REPORT" if report else "IFC_GEOMETRY_REVIEW",
                       {"file_version_id":source["file_version_id"],"file":source["name"],"class":cls})
    # A site draft needs an explicit item and location. Never infer readiness
    # from the drawing or manufacture an item/location.
    if re.search(r"\b(?:inspection request|method statement)\b|طلب\s+فحص|طلب\s+معاينة|بيان\s+طريقة\s+التنفيذ|طريقة\s+التنفيذ",low):
        if re.search(r"\b(?:draft|prepare|create|generate|issue)\b|اعمل|جهز|أعد|اعد|اكتب",low):
            if AR.search(q):
                m=re.search(r"(?P<kind>طلب\s+(?:فحص|معاينة)|(?:بيان\s+)?طريقة\s+التنفيذ)\s+ل(?:ـ)?(?P<item>.+?)\s+في\s+(?P<loc>.+?)(?:\s+من\s+\"(?P<src>[^\"]+)\")?[.!؟]?\s*$",q)
                if m:
                    item=m["item"].strip(' "');loc=m["loc"].strip(' "')
                    if item and loc and not any(x in item+loc for x in '\"\r\n'):
                        kind="inspection request" if m["kind"].startswith("طلب") else "method statement"
                        canonical=f'Draft {kind} for "{item}" at "{loc}"'
                        if m["src"]:canonical+=f' from "{m["src"]}"'
                        if SITE.fullmatch(canonical):return _mapped(query,canonical,"SITE_DRAFT")
            return _clarify(query,"Which work item and location should the draft cover? Specify the project file if there are several matching sources.",
                            "ما البند والموقع المطلوبان؟ حدد الملف إذا كانت توجد عدة مصادر.")
    # Arabic scheduling phrase can use existing same-file revision comparison.
    if AR.search(q) and re.search(r"قارن|مقارنة|تغييرات|اختلاف",low) and re.search(r"البرنامج\s+الزمني|الجدول\s+الزمني|بريمافيرا",low) and re.search(r"السابق|القديم|الإصدار|الاصدار",low):
        source,choices=_pick_file(db,project_id,q,{"xer","mpp","xml"})
        if source is None:return _clarify(query,"Which exact schedule?", "أي ملف برنامج زمني تقصد؟ "+", ".join(r["name"] for r in choices[:6]))
        return _mapped(query,f'Compare latest and prior revisions of schedule "{source["name"]}".',"U05",{"file_version_id":source["file_version_id"]})
    return None
