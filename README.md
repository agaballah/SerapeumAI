# SerapeumAI

**A local Windows workspace for individual engineers.** Open an existing project folder, inspect the exact document revision, and review a calculation or comparison against its sources. SerapeumAI prepares the evidence; the engineer makes the decision.

**Current status: owner-only development trial available; no public MVP download.** The [EV153 hosted Windows distribution candidate](https://github.com/agaballah/SerapeumAI/actions/runs/51113022984) passed the complete installed offline app, local CPU coordinator, deterministic calculation and review, PDF/IFC intake, independent recovery and scoped uninstall. EV154 reproduced these checks in an authorized private build and supplied the exact setup with corresponding sources and notices to the owner. The supplied private trial is unchanged; development source has since advanced, including a separately qualified selected Qwen3.5-9B CPU coordinator profile and source-reader corrections. No newer installer has been delivered. Clean disconnected Windows, first-time engineer tasks and redistribution/release approval remain open. [Historical releases](RELEASE_NOTES.md) are not the current MVP. [Installation](INSTALL.md) · [Engineer guide](docs/ENGINEER_QUICKSTART.md) · [Development scope](docs/internal/SERAPEUMAI_DEVELOPMENT_PLAN.md) · [Acceptance register](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md)

## What the app does

- Opens the engineer's existing folder without moving or renaming source documents.
- Keeps drafts in `Working` and reviewed output in `Deliverables`, separate from sources.
- Connects supported results to original files and revisions. Makes missing evidence visible instead of interpreting it as a pass.

The app owns its local coordinator; no cloud account or separate model provider is required. The previous private trial uses its original pinned small sample model. The current development source selects the exact Qwen3.5-9B Q4_K_M CPU profile, with real bounded coordinator behavior verified on hosted Windows. Its conservative startup gate is 11 GiB **available** RAM, not installed total RAM; the selected model has not been installed and qualified on the target engineer laptop. If the supplied runtime/model is unavailable, altered or lacks memory, document intake and supported deterministic review remain available while affected model-backed requests hold. No silent fallback or external provider. The next offline delivery must contain the exact approved assets. The 9B model exceeds the documented NSIS 2 GB setup limit, so it will be supplied as an exact companion file alongside one setup EXE inside the offline delivery bundle. Setup verifies and copies it automatically; no manual model install or internet. Physical clean-machine performance and engineer acceptance are pending.

## First use on an approved Windows candidate

[Engineer quickstart](docs/ENGINEER_QUICKSTART.md): open a project, verify a source, and review your first result.

1. After trial clearance, use the exact Offline Setup EXE and hash named in its receipt. An authorized portable test ZIP must be extracted as a whole, keeping `_internal` and companion folders beside `SerapeumAI.exe`. Do not substitute an older release. Python is embedded; no manual Python installation is required.
2. Launch the EXE and choose **Open Project Folder**. Start with a disposable folder and copies of documents you are allowed to use. SerapeumAI does not read your email or WhatsApp. The candidate treats originals as read-only and adds or reuses `Working` for drafts and `Deliverables` for reviewed outputs. It does not automatically ingest either output folder as evidence. Files you put elsewhere under the selected project folder are eligible for automatic intake; use **Sync Project** to run a scan manually. Hosted Windows verified initial intake, automatic changes after switching projects, and independent project recovery; a clean offline engineer trial has not started.
3. In **Documents**, open a file in **File Inspector** and verify the original, revision and page, sheet or element. Check whether the content is native text, OCR or a derived result. OCR and any unsupported or incomplete extraction need review; an unreadable page is not evidence that a requirement does not exist.
4. Set **Project Context** before engineering work. The installation keeps one shared **Reference library**. In each project, use **Selected references** to confirm its own exact authorized edition. If the source or its applicability is missing, leave the affected result on hold. Optional public reference discovery needs your explicit permission; suggestions are not adopted automatically.
5. In **Expert Chat**, wait until project intake has checked the files and found a usable source. A request naming a changed file is held until the new version is read. Ingestion and source inspection do not require a model. For the managed offline kit, the app verifies its internal runtime and displays readiness; do not connect an external account or install a provider to work around a hold. Open the result's sources, calculation, assumptions and applicable stage before recording your decision. A same-label/unit discrepancy can be saved as an unissued clarification draft in Working. Saved results distinguish current checked evidence from historical decisions requiring re-review; changed source, method or context prevents stale approval/export. Deliverables contain reviewed outputs, not construction approval. The small Technical Inspector is optional.

## Read-only evidence you can inspect

| Input | Bounded candidate coverage and limits |
| --- | --- |
| PDF, images | Native PDF text and exact original/page review; vector evidence and selected calibrated measurement/written size in tested cases, subject to scale and drawing restrictions. Scans need working local OCR and applicable language packs; verify against the page. No blanket understanding of engineering tables or drawings. |
| Word, PowerPoint, Excel | Native document/slide/cell evidence for tested modern formats. Existing spreadsheet formulas are retained as source evidence; no assumption that the program recalculates or certifies them. Some legacy formats depend on an available local reader. |
| DXF, IFC | Tested native drawing or model evidence. The verified CAD/BOQ workflow compares an explicitly identified supported shape to a specified BOQ row and makes a separate workbook. This is not automatic whole-project takeoff. IFC evidence is source-linked; material/quantity completeness is not certified. |
| XER, MSPDI, MPP | Read-only evidence within tested versions and readers. Revision comparison needs matching project identity and usable source data. Unknown float or calendars remain unknown. No critical-path calculation or programme approval. |
| DWG, DGN, RVT, RFA, other CAD/BIM | Independent-reader coverage depends on the exact format, file version and reader. Inspect what was actually read; do not infer geometry, quantities or full compatibility. |

## Back up and recover

Use **Backup Project** and choose a location outside the live project, preferably independent of the project drive. Keep the resulting backup intact. The candidate's **Restore Backup** requires the recorded original project path to be absent; it refuses an occupied path or relocation. For an approved recovery trial use only a disposable project: close it, preserve the current copy under a different name, then restore to its original now-empty path. Do not move or overwrite a live project. Reopen the restored project and verify the source versions and saved review. A project backup does not in itself restore the separately maintained global reference library or local model; preserve those separately under your own approved procedures. Keep a pre-upgrade backup; the older EXE is not a guaranteed rollback of a migrated database.

## If something doesn't work

Report the candidate build, Windows version, file type, action, expected result, actual result and the exact status shown. For example: “Native PDF, second revision, File Inspector opens the wrong original.” Keep real documents, screenshots with client details, project databases, tokens and logs containing sensitive paths out of public issues. Use a sanitized reproduction or describe the symptom privately.

Project source licensing: see [LICENSE](LICENSE), [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md). Source licensing alone does not clear every bundled dependency for redistribution.
