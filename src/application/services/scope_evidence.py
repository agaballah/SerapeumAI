"""Rank bounded current-source scope excerpts; never infer governing authority."""
from __future__ import annotations

OPERATIVE = (
    "shall", "must", "supply", "install", "provide", "include", "exclude",
    "obligation", "responsible", "توريد", "تركيب", "تنفيذ", "يلتزم",
    "يشمل", "تشمل", "استبعاد", "لا يشمل", "غير مشمول",
)
SUBJECT = ("scope", "works", "particulars", "addendum", "نطاق", "مجال", "الأعمال", "ملحق")

def _score(row):
    text = str(row.get("text") or "").casefold()
    # Cover/title-only text should not crowd out operative language.
    operative = sum(term in text for term in OPERATIVE)
    subject = sum(term in text for term in SUBJECT)
    return (operative, min(subject, 3), min(len(text.strip()), 200))

def rank_scope_candidates(*groups, limit=6, max_limit=6):
    """Select across distinct current sources; preserve evidence exactly as read.

    All inputs were checked by search_current_evidence. The selected set
    remains bounded support, not a determination of the contractual hierarchy.
    """
    unique = {}
    for group in groups:
        for row in group:
            unique.setdefault((row["file_version_id"], row["block_id"]), row)
    ranked = sorted(unique.values(), key=_score, reverse=True)
    chosen, sources, keys = [], set(), set()
    maximum=max(0,min(int(limit),int(max_limit),60))
    # Retain diverse operative excerpts (including disagreeing sources);
    # ignore zero-signal front matter in this first pass.
    for row in ranked:
        if len(chosen)>=maximum or len(sources)>=min(maximum,3):
            break
        source=row.get("source_path")
        if source in sources or _score(row)[0]==0:
            continue
        chosen.append(row);sources.add(source);keys.add((row["file_version_id"],row["block_id"]))
    for row in ranked:
        if len(chosen)>=maximum:
            break
        key=(row["file_version_id"],row["block_id"])
        if key not in keys:
            chosen.append(row);keys.add(key)
    return chosen


def retrieve_scope_candidates(db,project_id,query="project scope",*,limit=6,native_only=False,report=False):
    """Shared bilingual current-source retrieval for chat and scope drafts."""
    named=db.search_current_evidence(query,project_id=project_id,limit=120 if report else 24,
                                     scope_documents=True,native_only=native_only)
    english=db.search_current_evidence(
        "scope works shall supply install include exclude addendum particulars obligations",
        project_id=project_id,limit=60 if report else 12,native_only=native_only)
    arabic=db.search_current_evidence(
        "نطاق الأعمال مجال توريد تركيب تنفيذ يلتزم يشمل استبعاد ملحق",
        project_id=project_id,limit=60 if report else 12,native_only=native_only)
    return rank_scope_candidates(named,english,arabic,limit=limit,max_limit=60 if report else 6)
