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


VULKAN_SOURCES=[{'path': 'managed-vulkan/shaderc.tar.gz', 'url': 'https://codeload.github.com/google/shaderc/tar.gz/b64fd42c4a2a9d501c47aca5d3571f7673a5e9cc', 'sha256': 'b0f73c2f50df5f24e78fae6d04f1e95131c65ea3ea13fd8998a317a5d632a51f', 'bytes': 237669}, {'path': 'managed-vulkan/glslang.tar.gz', 'url': 'https://codeload.github.com/KhronosGroup/glslang/tar.gz/e1b562a8bed273a02f30b59b66a5d499793cede5', 'sha256': '907174a24713c6202c146f164bf81783f1fbc79c8cb821a30f18f159eb980312', 'bytes': 4641535}, {'path': 'managed-vulkan/spirv-tools.tar.gz', 'url': 'https://codeload.github.com/KhronosGroup/SPIRV-Tools/tar.gz/ef96ed763b43b59b33b31b362f09a02b729fa1c9', 'sha256': '82c62146083fd558735a3171cf97cfc47903ca7d368482e87f94bd44883c0f00', 'bytes': 3559528}, {'path': 'managed-vulkan/spirv-headers.tar.gz', 'url': 'https://codeload.github.com/KhronosGroup/SPIRV-Headers/tar.gz/04fd3caa1e8267e4d95c806cad901181728e1006', 'sha256': '392f4801409aad9c4f1b77745f179952fd6264e4c8bd0fc1bc45dfa6807bf6d0', 'bytes': 594644}, {'path': 'managed-vulkan/vulkan-headers.tar.gz', 'url': 'https://codeload.github.com/KhronosGroup/Vulkan-Headers/tar.gz/refs/tags/vulkan-sdk-1.4.357.0', 'bytes': 3376379, 'sha256': 'e87dce08116151f6b6d7de6b6faf41498e87e6cf848ff16fa3bd5402190ad4a3'}]

def validate_base(data):
    archives=data["archives"]
    actual=[r for r in archives if r["path"].startswith("managed-vulkan/")]
    if len(archives)!=76 or any(r["path"].startswith("ifc/") for r in archives) or [r for r in archives if r["path"]==SOURCE["path"]]!=[SOURCE] or sorted(actual,key=lambda r:r["path"])!=sorted(VULKAN_SOURCES,key=lambda r:r["path"]):
        raise ValueError("Unexpected prior or Vulkan source-bundle manifest")

def prepare(base_manifest, ifc_inputs, approved_inputs, parity, build_root, cache, output, index):
    data = json.loads(base_manifest.read_text(encoding="utf-8"))
    inputs = json.loads(ifc_inputs.read_text(encoding="utf-8-sig"))
    approved = json.loads(approved_inputs.read_text(encoding="utf-8"))
    proof = verify_parity(parity)
    if inputs != approved or inputs["source_revision"] != REVISION or set(inputs["archives"]) != FAMILIES:
        raise ValueError("Unapproved IFC source inputs")
    validate_base(data)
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
    data["scope"] = "Exact 76 base archives (including fpdf2 and five Vulkan sources) plus six pinned IFC source build inputs; internal candidate only, pending installed proof and distribution authorization."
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
