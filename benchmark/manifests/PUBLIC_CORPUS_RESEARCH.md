# Public engineering corpus research — 2026-12-23

## Why this exists

Gold V1 has 123 unique file digests across 31 extensions in its manifest (99 previously supplied project files, 24 public files). Original bytes are unavailable in the current checkout. Preserve the original manifest, ground truth, scorecards and regression assertions. Do not request confidential project files again; do not silently replace those bytes or claim historical tests passed.

A public successor must contain independent engineering evidence, not just valid container formats. Passing structural checks is not the same as achieving the owner's 95% extraction completeness target. Keep separate: file coverage and missing files, per-file expected-item recall and correctness, provenance quality, ID stability, timing, and engineering workflow acceptance.

## Verified acquisition

See `PUBLIC_CORPUS_ACQUISITIONS.json` for 35 locally downloaded file/ZIP-member identities (27 input candidates, 8 reference outputs) across **10 of 31** input extensions. These are acquisition receipts only, not qualified coverage. Source binaries are not committed or bundled.

* [FHWA FLH Standard Drawings](https://highways.dot.gov/federal-lands/std-drawings): native 501-1 DGN and matching PDF; 601 PDF with 16 sheets. Independent Poppler page counts agree with Serapeum (2/2 and 16/16 respectively); local extraction succeeded in 1.9 and 31.18 seconds. These are only initial page-count/timing checks, not engineering completeness. A Poppler optional-content warning was observed on 601; no layer fidelity assertion.
* [FHWA engineer estimate template](https://highways.dot.gov/federal-lands/estimates/forms/basic-estimate-spreadsheet) and [A/E fee estimate XLSM](https://highways.dot.gov/federal-lands/pm/cfl/ae-fee-ige-spreadsheet): actual engineering workbooks, compare XML/formula inventories without executing macros.
* [NIBS/WBDG Common BIM Files](https://legacy.wbdg.org/bim/cobie/common-bim-files): downloaded Duplex architecture and MEP IFC models, their PDFs and five independent published IFCAnalyzer spreadsheets. Office and redacted Clinic packages are additional candidates. Public evaluation purpose is explicit; no right to republish original archives is asserted.
* [CADCraft corpus](https://github.com/storytold/cadcraft-corpus) / [LibreDWG](https://github.com/LibreDWG/libredwg): reuse the already-pinned recipe in `scripts/native_readers/prepare_fixtures.py`; acquired two DWG/DXF authoring pairs and three DWG/property-dump pairs. These are feature-specific public regression specimens, not a claim of whole-project drawing support.
* [MPXJ](https://github.com/joniles/mpxj): reused existing pinned MPP/MSPDI authoring pairs and public Primavera predecessor/successor calendar XER fixtures. These are schedule regression specimens, not representative full construction programmes.

## Remaining extension map

| Existing formats | Acquisition state and next evidence |
|---|---|
| PDF, DGN | Acquired; compare dimensions, scale, paths, notes, units and cross-format omissions. More varied drawings and raster sheets needed. |
| DWG, DXF | Acquired small authoring examples; add larger project drawings and diverse versions through documented public sources. Compare entity identities, geometry, layers, blocks, layouts, dimensions and XREF handling. |
| IFC | Acquired paired architecture/MEP models and publisher reports; count independent entity and property populations and compare exact locations; add IFC4/4.3 and larger projects via [buildingSMART certification data](https://github.com/buildingSMART/Certification-datasets). |
| RVT | Already-pinned Magnetar [Revit test datasets](https://github.com/magnetar-io/revit-test-datasets) native/IFC pair; acquire and reuse existing comparison, check version diversity. |
| MPP, XER, XML | Acquired authoring pairs; independently compare activity IDs, relationships, calendars, WBS, constraints and durations; add genuine large schedules. |
| XLSX, XLSM | Acquired agency templates; independent ZIP/XML cell, formula, sheet, range and cached-value comparison; add completed BOQs and formula-heavy schedules. |
| XLS, DOC, PPT, DOCX, PPTX | Research publisher/original engineering documents in each native format. Apache POI [test-data](https://github.com/apache/poi/tree/trunk/test-data) is a codec/edge case fallback, NOT evidence of engineering content. Check per-file notices; conversion of an engineering document is a labelled derivative, not a native original. |
| TIFF, TIF, JPG, JPEG, PNG, BMP, WEBP | [Library of Congress HABS/HAER/HALS](https://www.loc.gov/collections/historic-american-buildings-landscapes-and-engineering-records/about-this-collection/) measured drawings, with [rights guidance](https://wwws.loc.gov/rr/print/res/114_habs.html); select government-original sheets with visible dimensions and independent manual transcriptions. Other image encodings may be controlled derivatives, labelled as such. |
| TXT, MD, JSON, CSV, TSV, YAML, YML, LOG | Find real engineering data, solver/validation output, standards metadata and project documentation from public engineering projects/agencies; parse raw independent records. Do not count reader property-dump oracle TXT as a representative document. |

The original 31-extension scope is retained. RFA and newer formats are not silently added to this census. A published source or downloadable file alone does not establish measurement truth or redistribution rights. Pin each original with exact source, version, digest, file-specific usage terms and independent assertions. Run actual project intake, persistence and reopening tests with the qualified corpus. Report unknowns, mismatches, and excluded originals explicitly; the 95% target must be measured against a predeclared ground-truth population, never internal record count or the model's own judgement.
