"""Verify exact report inputs and matched actual notices for the audit-only lane."""
import json
import re
import sys
from pathlib import Path
try:
    from .verify_fpdf_distribution_inputs import NOTICES
except ImportError:
    from verify_fpdf_distribution_inputs import NOTICES


def norm(name):
    return re.sub(r"[-_.]+", "-", name).casefold()


def check(lock, report):
    expected={}
    for line in Path(lock).read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        m=re.fullmatch(r"([\w.-]+)==([^ ]+) --hash=sha256:([a-f0-9]{64})",line)
        if not m or norm(m[1]) in expected:
            raise ValueError(f"Invalid or duplicate lock entry: {line}")
        expected[norm(m[1])]=(m[2],m[3])
    actual={}
    for x in json.loads(Path(report).read_text(encoding="utf-8-sig"))["install"]:
        name=norm(x["metadata"]["name"])
        if name in actual:
            raise ValueError(f"Duplicate pip input: {name}")
        actual[name]=(x["metadata"]["version"],x["download_info"]["archive_info"]["hashes"]["sha256"])
    if actual!=expected:
        raise ValueError(f"Lock mismatch: missing {expected.keys()-actual.keys()}, unexpected {actual.keys()-expected.keys()}, changed {[k for k in actual.keys()&expected.keys() if actual[k]!=expected[k]]}")
    return expected


def validate(build_lock,build_report,ifc_lock,ifc_report,receipt):
    build=check(build_lock,build_report)
    ifc=check(ifc_lock,ifc_report)
    data=json.loads(Path(receipt).read_text(encoding="utf-8-sig"))
    if not data["python_notice"] or data["missing_notice_or_declaration"] or data["unmapped_analysis_inputs"]:
        raise ValueError("Unresolved package notice or machine input")
    for row in data["distributions"]:
        scope={"frozen-app":build,"ifc-sidecar":ifc}[row["scope"]]
        if scope.get(norm(row["name"]),())[0:1]!=(row["version"],):
            raise ValueError(f"Unpinned observed package: {row['name']}")
    fpdf = [row for row in data["distributions"]
            if row["scope"]=="frozen-app" and norm(row["name"])=="fpdf2"]
    if len(fpdf) != 1 or fpdf[0]["license_expression"]!="LGPL-3.0-only":
        raise ValueError("Missing or changed fpdf2 distribution notice record")
    actual = {row["path"]: row["sha256"] for row in fpdf[0]["files"]}
    if any(actual.get(path)!=sha for path,sha in NOTICES.items()):
        raise ValueError("Missing or changed fpdf2 license or ICC notice")
    print(f"Locked builder inputs={len(build)} IFC inputs={len(ifc)} observed rows={len(data['distributions'])}; native source obligations still open")


if __name__=="__main__":
    validate(*sys.argv[1:])
