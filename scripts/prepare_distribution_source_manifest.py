"""Bind the existing source bundle to the exact IFC build inputs from this job.

Internal candidate only. This creates neither a release nor a legal clearance.
"""
import argparse
import json
import shutil
from pathlib import Path
try:
    from .build_distribution_source_bundle import sha, build
    from .verify_fpdf_distribution_inputs import SOURCE
    from .stage_controlled_ifc_package import verify_parity, FAMILIES, REVISION
except ImportError:
    from build_distribution_source_bundle import sha, build
    from verify_fpdf_distribution_inputs import SOURCE
    from stage_controlled_ifc_package import verify_parity, FAMILIES, REVISION


def prepare(base_manifest, ifc_inputs, approved_inputs, parity, build_root, cache, output, index):
    data = json.loads(base_manifest.read_text(encoding="utf-8"))
    inputs = json.loads(ifc_inputs.read_text(encoding="utf-8-sig"))
    approved = json.loads(approved_inputs.read_text(encoding="utf-8"))
    proof = verify_parity(parity)
    if inputs != approved or inputs["source_revision"] != REVISION or set(inputs["archives"]) != FAMILIES:
        raise ValueError("Unapproved IFC source inputs")
    if len(data["archives"]) != 71 or any(r["path"].startswith("ifc/") for r in data["archives"]) or [r for r in data["archives"] if r["path"] == SOURCE["path"]] != [SOURCE]:
        raise ValueError("Unexpected prior source-bundle manifest")
    for name, row in sorted(inputs["archives"].items()):
        src = build_root / row["filename"]
        if not src.is_file() or src.is_symlink() or sha(src) != row["sha256"]:
            raise ValueError(f"Source changed after build: {name}")
        rel = "ifc/" + row["filename"]
        dst = cache / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        data["archives"].append({"path": rel, "url": row["url"], "sha256": row["sha256"], "bytes": src.stat().st_size})
    data["status"] = "INTERNAL_SOURCE_BUILT_CANDIDATE_NOT_DISTRIBUTED"
    data["scope"] = "Exact 71 prior archives (including fpdf2) plus six pinned IFC source build inputs; internal candidate only, pending installed proof and distribution authorization."
    data["ifc_source_revision"] = REVISION
    data["ifc_parity_sha256"] = sha(parity)
    data["ifc_reader_version"] = proof["version"]
    data["open"] = ["Final actual installed manifest and license-specific disposition",
                    "Owner redistribution eligibility and delivery authorization",
                    "fpdf2 external source replacement, combined-work notice and exact corresponding source delivery"]
    index.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return build(index, cache, output, download_missing=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("base_manifest", "ifc_inputs", "approved_inputs", "parity", "build_root", "cache", "output", "index"):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    print(json.dumps(prepare(**vars(args)), indent=2))
