"""Authoritative reference intake identity; never infer authority from a filename."""
SOURCE_TYPES={"CODE","STANDARD","MANUAL","PRACTICE","ETHICS","TECHNIQUE","OTHER"}
UNKNOWN={"","unknown","unspecified","unconfirmed","n/a","not known","tbd"}

def classify_scope(filename):
    """A review suggestion only. No file is automatically promoted."""
    stem=str(filename).casefold()
    if any(word in stem for word in ("quotation","quote","price","invoice","عرض سعر")):
        return "USER_PRIVATE_REUSABLE"
    from src.reference_service.approved_reference_catalog import known_name
    if known_name(filename):
        return "GENERAL_REFERENCE"
    if any(word in stem for word in ("code","standard","manual","practice","ethics","كود","مواصفة")):
        return "GENERAL_REFERENCE"
    return "PROJECT_ONLY"

def identity_holds(meta):
    holds=[]
    for field in ("code","edition","region","publisher"):
        if str(meta.get(field) or "").strip().casefold() in UNKNOWN:
            holds.append(f"Reference {field} is unknown or unverified")
    if meta.get("source_type") not in SOURCE_TYPES:
        holds.append("Reference source type is unknown")
    if meta.get("scope")!="GENERAL_REFERENCE" or meta.get("share_confirmed") is not True:
        holds.append("Cross-project reference scope not explicitly confirmed")
    return holds
