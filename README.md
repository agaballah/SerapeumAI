# SerapeumAI

SerapeumAI is a Windows-first, local assistant for an individual engineer. It organizes your project documents, traces results to their sources, and helps check work. You decide what to approve. It does not replace your employer's systems, sign off engineering work, or make a procurement or construction decision.

**Status: development candidate; not ready for a user trial.** The [latest tested Windows build](https://github.com/agaballah/SerapeumAI/actions/runs/50512334739) starts on hosted Windows, but the workspace Inspector was clipped in the offline GUI check. Clean offline setup, representative engineer acceptance and distribution review are separate gates. [Historical releases](RELEASE_NOTES.md) are not this MVP. See the [development plan](docs/internal/SERAPEUMAI_DEVELOPMENT_PLAN.md) and [current execution checkpoint](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md).

## First use on an approved Windows candidate

1. Extract the whole verified portable ZIP to a test folder; keep `_internal` and the other folders beside `SerapeumAI.exe`. Check the package hash against the receipt supplied with the same build. Do not substitute an older release. Embedded Python is part of the portable package; do not install Python manually for it.
2. Launch the EXE and choose **Open Project Folder**. Start with a disposable folder and copies of documents you are allowed to use. SerapeumAI does not read your email or WhatsApp. The candidate treats originals as read-only and adds or reuses `Working` for drafts and `Deliverables` for reviewed outputs. It does not automatically ingest either output folder as evidence. Files you put elsewhere under the selected project folder are eligible for automatic intake; use **Sync Project** to run a scan manually. The hosted workspace/folder flow has not passed its new end-to-end gate.
3. In **Documents**, open a file in **File Inspector** and verify the original, revision and page, sheet or element. Check whether the content is native text, OCR or a derived result. OCR and any unsupported or incomplete extraction need review; an unreadable page is not evidence that a requirement does not exist.
4. For a code question, use the project's **Selected references** to confirm the exact authorized edition. If the source or its applicability is missing, leave the affected result on hold. Optional public reference discovery needs your explicit permission; suggestions are not adopted automatically.
5. Use **Expert Chat** when an enabled local model is ready. The app can ingest and inspect documents without one. Don't treat an estimate or AI suggestion as a verified fact: open the result's sources, calculation, assumptions and applicable stage before recording your decision. A reviewed result saved to Deliverables is not approval for construction. The optional, read-only Inspector exposes the technical evidence without being part of the normal workflow. No model, public code corpus or paid cloud service is required to open the candidate; model-assisted work needs a configured local model.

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
