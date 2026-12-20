# SerapeumAI

**A local Windows workspace for individual engineers.** Open an existing project folder, inspect the exact document revision, and review a calculation or comparison against its sources. SerapeumAI prepares the evidence; the engineer makes the decision.

**Current status: development candidate. No approved MVP download.** Hosted Windows verified [project intake, named changed-source refusal and independent recovery](https://github.com/agaballah/SerapeumAI/actions/runs/50639736134/job/156258339882) and [separate project contexts and pins using one shared library, with reviewed results recovered from an independent backup](https://github.com/agaballah/SerapeumAI/actions/runs/50644740749/job/156273898945). The [latest hosted candidate](https://github.com/agaballah/SerapeumAI/actions/runs/50649158034) passed all 11 Windows jobs. Independent offline engineer acceptance and redistribution are still open. [Historical releases](RELEASE_NOTES.md) are not the current MVP. [Installation status](INSTALL.md) · [Development scope](docs/internal/SERAPEUMAI_DEVELOPMENT_PLAN.md) · [Acceptance evidence](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md)

## What the app does

- Opens the engineer's existing folder without moving or renaming source documents.
- Keeps drafts in `Working` and reviewed output in `Deliverables`, separate from sources.
- Connects supported results to original files and revisions. Makes missing evidence visible instead of interpreting it as a pass.

The target is a bundled local coordinator with automatic CPU/GPU selection and no cloud account. The present candidate can inspect and manage documents without a model; model-assisted workflows still need a configured local provider. The bundled model and first-run offline experience are not yet release-qualified.

## First use on an approved Windows candidate

[Engineer quickstart](docs/ENGINEER_QUICKSTART.md): open a project, verify a source, and review your first result.

1. Extract the whole verified portable ZIP to a test folder; keep `_internal` and the other folders beside `SerapeumAI.exe`. Check the package hash against the receipt supplied with the same build. Do not substitute an older release. Embedded Python is part of the portable package; do not install Python manually for it.
2. Launch the EXE and choose **Open Project Folder**. Start with a disposable folder and copies of documents you are allowed to use. SerapeumAI does not read your email or WhatsApp. The candidate treats originals as read-only and adds or reuses `Working` for drafts and `Deliverables` for reviewed outputs. It does not automatically ingest either output folder as evidence. Files you put elsewhere under the selected project folder are eligible for automatic intake; use **Sync Project** to run a scan manually. Hosted Windows verified initial intake, automatic changes after switching projects, and independent project recovery; a clean offline engineer trial has not started.
3. In **Documents**, open a file in **File Inspector** and verify the original, revision and page, sheet or element. Check whether the content is native text, OCR or a derived result. OCR and any unsupported or incomplete extraction need review; an unreadable page is not evidence that a requirement does not exist.
4. Set **Project Context** before engineering work. The installation keeps one shared **Reference library**. In each project, use **Selected references** to confirm its own exact authorized edition. If the source or its applicability is missing, leave the affected result on hold. Optional public reference discovery needs your explicit permission; suggestions are not adopted automatically.
5. In **Expert Chat**, wait until project intake has checked the files and found a usable source. A request naming a changed file is held until the new version is read. Model-assisted tasks need a configured local provider; ingestion and source inspection do not. Don't treat an estimate or AI suggestion as a verified fact: open the result's sources, calculation, assumptions and applicable stage before recording your decision. A reviewed result saved to Deliverables is not approval for construction. The small technical Inspector is intended for optional diagnostics; opening it from the desk is verified on the hosted Windows candidate. No model, public code corpus or paid cloud service is required to open the candidate; model-assisted work needs a configured local model.

## Read-only evidence you can inspect

| Input | Bounded candidate coverage and limits |
| --- | --- |
| PDF, images | Native PDF text and exact original/page review. Scans require working local OCR and applicable language packs; check recognized text against the page. No blanket validation of engineering tables or drawings. |
| Word, PowerPoint, Excel | Native document/slide/cell evidence for tested modern formats. Existing spreadsheet formulas are retained as source evidence; no assumption that the program recalculates or certifies them. Some legacy formats depend on an available local reader. |
| DXF, IFC | Tested native drawing or model evidence. The verified CAD/BOQ workflow compares an explicitly identified supported shape to a specified BOQ row and makes a separate workbook. This is not automatic whole-project takeoff. IFC evidence is source-linked; material/quantity completeness is not certified. |
| XER, MSPDI, MPP | Read-only evidence within tested versions and readers. Revision comparison needs matching project identity and usable source data. Unknown float or calendars remain unknown. No critical-path calculation or programme approval. |
| DWG, RVT, RFA, other CAD/BIM | Independent-reader coverage depends on the exact format, file version and reader. Inspect what was actually read; do not infer geometry, quantities or full compatibility. |

## Back up and recover

Use **Backup Project** and choose a location outside the live project, preferably independent of the project drive. Keep the resulting backup intact. To test **Restore Backup**, restore to a separate location; don't overwrite the live project for a trial. Reopen the restored project and verify the source versions and saved review. A project backup does not in itself restore the separately maintained global reference library or local model; preserve those separately under your own approved procedures. Keep a pre-upgrade backup; the older EXE is not a guaranteed rollback of a migrated database.

## If something doesn't work

Report the candidate build, Windows version, file type, action, expected result, actual result and the exact status shown. For example: “Native PDF, second revision, File Inspector opens the wrong original.” Keep real documents, screenshots with client details, project databases, tokens and logs containing sensitive paths out of public issues. Use a sanitized reproduction or describe the symptom privately.

Project source licensing: see [LICENSE](LICENSE), [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md). Source licensing alone does not clear every bundled dependency for redistribution.
