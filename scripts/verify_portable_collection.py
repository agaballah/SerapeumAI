"""Audit the actual PyInstaller onedir filesystem TOC before PYZ/EXE/COLLECT.

Only known non-runtime content from exact pinned wheel bytes is omitted.
The independent post-build document-reader manifest is unchanged.
"""
import hashlib
import json
from pathlib import Path, PurePosixPath
from src.infra.services.document_reader_runtime import safe_relative, MAX_FILES, MAX_BYTES

# customtkinter 6.0.0: Finder metadata only.
# python-docx 1.2.0: byte-identical unpacked development copy of default.docx.
# openai 3.74.1: SDK empty-directory documentation placeholder.
EXCLUDED = {
    'customtkinter/assets/.DS_Store': (6148, '57ada387af15bff448242a05e4e35d2b757798b0802cb894c81b4dc4e473002f'),
    'customtkinter/assets/icons/.DS_Store': (6148, 'e53efb2ca4fde2219a3dc5ded422ec46eecc7a0547b6663b9ac9e16196ac6d25'),
    'docx/templates/default-docx-template/[Content_Types].xml': (1782, '888a7cd9d95d0998436a499759f30530350ce1acf84d3c07ef47ed6aba489e9e'),
    'docx/templates/default-docx-template/_rels/.rels': (748, 'f8bc20b7e1d59262abbdc48f9ffa6aca57468688bbd40dc627817732732526b3'),
    'docx/templates/default-docx-template/customXml/item1.xml': (262, 'a86086ffc5d8e83ebd6c71a55d1d2efaa31b137977f5f3a752366e1023612144'),
    'docx/templates/default-docx-template/customXml/itemProps1.xml': (354, 'c542307b13ec29a8b546217bb37936ab4822e044b265d2952985ec3d6afed24e'),
    'docx/templates/default-docx-template/customXml/_rels/item1.xml.rels': (300, '32fa6ddf5bdffdeec97e77d0805928f4d2411f23a3335d1ee0449b740ce1d84d'),
    'docx/templates/default-docx-template/docProps/app.xml': (1132, 'be664981c3141cddfc59362beb287ebf20d0773660e2dd6faac5968a5930a081'),
    'docx/templates/default-docx-template/docProps/core.xml': (753, '10bfd20ea5d9c8ab0236a2f4e49f99cdb207aac6711e4780cf7a390b322a1d40'),
    'docx/templates/default-docx-template/docProps/thumbnail.jpeg': (8324, '96367138dc44ce09bf2c8f0f8e49348a1478d2c5c0af69bbc2bbc38b63cdcead'),
    'docx/templates/default-docx-template/word/document.xml': (1594, 'f5154b3c5dae749abb0e381e10ea02e19e137650065c4b1f11b059c6d75340bf'),
    'docx/templates/default-docx-template/word/fontTable.xml': (2811, '79385fb7f60247507ecaffc292e9ebd52ea0657b8634f629ba6fccc54011d6bb'),
    'docx/templates/default-docx-template/word/numbering.xml': (6747, 'ca605d64e9ba232fd8ff401d700669f7b5c4351865b1c16b91fd5a4aac9be249'),
    'docx/templates/default-docx-template/word/settings.xml': (2749, '31522d2d3c366aec5714c921ce556b4838ca7faa33fa795a66dc32575c710b27'),
    'docx/templates/default-docx-template/word/styles.xml': (438677, '09e350b95e121e7b63841485a6adacf2facd496c189297b2dba634bbb2898a88'),
    'docx/templates/default-docx-template/word/stylesWithEffects.xml': (438131, '463ae0928cf0d84775dbf8cf18d6c3029f6707c81bf590f6d6dd8757a5e93f15'),
    'docx/templates/default-docx-template/word/webSettings.xml': (438, '349d36de7434d09f86987ff671d8814964a0588c1e630c06e562cda7e75e9f95'),
    'docx/templates/default-docx-template/word/_rels/document.xml.rels': (1253, '4f2b7b47d8a7d10d44e3bad6d03829ba2e755cc8b29a2d35a49eef79ed7b11d6'),
    'docx/templates/default-docx-template/word/theme/theme1.xml': (10939, 'e3a8ab7db9ca7afca56f5f2820a56e8b660016c647773555b060b0a02ac76941'),
    'openai/lib/.keep': (163, 'd158fd24d0a55c87d567ec33cfb0eb36c97b6e942a2253526fc5b9eb4a8eb089'),
}
DEFAULT_DOCX = "docx/templates/default.docx"
DEFAULT_DOCX_ID = (38116, "2094b5bddffe9cf973d61fe03388413804f034160718494a65db7e98da40d35d")


def _identity(source):
    p = Path(source)
    st = p.lstat()
    if p.is_symlink() or getattr(st, "st_file_attributes", 0) & 0x400 or not p.is_file():
        raise ValueError("Collection source is not a regular unlinked file")
    with p.open("rb") as stream:
        return st.st_size, hashlib.file_digest(stream, "sha256").hexdigest()


def audit_collection(datas, binaries, zipfiles, output=None):
    """Return exact filtered data TOC; refuse every other unsafe file pre-EXE."""
    kept, rows, omitted = [], [], []
    seen = set()
    total = 0
    result = {"status": "HOLD", "scope": "Analysis filesystem source TOC before EXE; final frozen runtime manifest remains mandatory"}
    try:
        for group, members in (("data", datas), ("binary", binaries), ("zipfile", zipfiles)):
            for original_name, source, kind in members:
                name = str(original_name).replace(chr(92), "/")
                rel = "_internal/" + name
                if rel.casefold() in seen:
                    raise ValueError("Duplicate collection destination: " + rel)
                seen.add(rel.casefold())
                if kind not in {"DATA", "BINARY", "EXTENSION", "ZIPFILE"}:
                    raise ValueError("Unsupported filesystem TOC kind: " + str(kind))
                if name in EXCLUDED:
                    if group != "data" or kind != "DATA":
                        raise ValueError("Non-runtime exclusion is not a data file: " + rel)
                    size, digest = _identity(source)
                    if (size, digest) != EXCLUDED[name]:
                        raise ValueError("Pinned non-runtime exclusion identity changed: " + rel)
                    omitted.append({"path": rel, "bytes": size, "sha256": digest})
                    continue
                if not safe_relative(rel) or any(part.startswith(".") for part in PurePosixPath(name).parts):
                    raise ValueError("Unsafe collection destination before EXE: " + rel)
                size, digest = _identity(source)
                total += size
                if len(rows) + 3 > MAX_FILES or total > MAX_BYTES:
                    raise ValueError("Planned reader collection exceeds resource budget")
                rows.append({"path": rel, "bytes": size, "sha256": digest, "kind": kind})
                if group == "data":
                    kept.append((original_name, source, kind))
        if any(x["path"].startswith("_internal/docx/templates/default-docx-template/") for x in omitted):
            default = [r for r in rows if r["path"] == "_internal/" + DEFAULT_DOCX]
            if len(default) != 1 or (default[0]["bytes"], default[0]["sha256"]) != DEFAULT_DOCX_ID:
                raise ValueError("Cannot omit unpacked DOCX template without exact packed runtime template")
        result["status"] = "PASS"
        return kept, result
    finally:
        result.update({"retained": sorted(rows, key=lambda r:r["path"]), "excluded": sorted(omitted, key=lambda r:r["path"]), "source_bytes": total, "retained_count": len(rows), "excluded_count": len(omitted)})
        if output is not None:
            Path(output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


def preflight_package_data(output):
    """Run the exact high-risk data collectors on the staged build interpreter."""
    from PyInstaller.utils.hooks import collect_data_files, copy_metadata
    from PyInstaller.building.utils import format_binaries_and_datas
    datas = []
    for package in ("customtkinter", "docx", "fpdf", "pypdfium2_raw"):
        datas.extend(collect_data_files(package))
    for package in ("fpdf2", "pypdfium2", "ezdgn"):
        datas.extend(copy_metadata(package))
    # copy_metadata returns a directory tuple, not individual files. Use
    # the exact same hook-input expansion as the real Analysis stage.
    entries = [(dest, source, "DATA") for dest, source
               in sorted(format_binaries_and_datas(datas))]
    _, receipt = audit_collection(entries, [], [], output)
    excluded = {r["path"].removeprefix("_internal/") for r in receipt["excluded"]}
    if not ({k for k in EXCLUDED if k.startswith(("customtkinter/", "docx/"))} <= excluded):
        # The exact pinned wheel/hook combination must expose all reviewed
        # data or we cannot claim the early package-data proof.
        receipt["status"] = "HOLD"
        Path(output).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        raise ValueError("Pinned wheel collector source inventory differs")
    return receipt


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m scripts.verify_portable_collection RECEIPT")
    r = preflight_package_data(sys.argv[1])
    print("Pinned package-data preflight", r["retained_count"], "retained,", r["excluded_count"], "exact exclusions")
