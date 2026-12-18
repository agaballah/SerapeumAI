# SerapeumAI — Product Development Plan and Acceptance Register

**Document ID:** SDP-001 · **Revision:** 1.22 · **Status date:** 2026-12-18, 23:02 KSA  
**Owner:** Ahmed Gaballa · **Working implementation:** `task/startup-windows`  
**Companion:** [SERAPEUMAI_EXECUTION_PLAN.md](SERAPEUMAI_EXECUTION_PLAN.md)  
**Historical evidence:** [POST_PUBLISH_UPGRADE_PLAN.md](POST_PUBLISH_UPGRADE_PLAN.md) (preserved, not a parallel execution plan).

## 1. Product decision and boundaries

SerapeumAI is a personal AI assistant for an individual engineer, like a competent junior engineer. It is **not** a company-wide engineering/ERP/document management platform, a virtual company, a CAD/BIM authoring replacement, or a substitute for the engineer's professional decision. The employer's current project systems and approval procedures remain in place. The assistant uses documents and tools the individual is authorized to access, completes repetitive work, and hands back reviewable results.

**User promise:** open one local app, choose or confirm project context, ask naturally in Arabic or English, receive the requested evidence-backed deliverable or a precise account of what can and cannot be completed. The user does not need to be a developer, coordinate agents or constantly repeat the next step. The engineer approves, rejects or requests revision and retains responsibility.

- Free/open-source approach; no mandatory paid proprietary authoring SDKs, cloud inference or Internet. Read original files independently using compliant licensed readers; do not modify native originals; outputs are separate open or standardized formats. Supplier prices, codes and other copyrighted content do not become model training material or distributable product content simply because they are accessible.
- Personal assistant complements existing tools. Project database is a private working copy and knowledge/evidence store, not a corporate system of record. No company administrative approval or authenticated engineering certification implied.
- The model knows terminology, how to reason, consult methods and references, decide the next supported action, and identify uncertainty. The application enforces constraints. The deterministic tools compute. The human decides. The source text of codes and standards lives outside the model, with edition and applicability.
- Target: Windows-first ordinary engineer's laptop, 16 GB RAM, 6–8 GB VRAM baseline, optional larger hardware. Owner deferred hardware optimization for application development; it remains a final deployment acceptance gate, not a reason to stop app progress.
- Existing AAC pricing, SBC indexed corpus, project facts, earlier Hermes/SerapeumOS experiments are potential separately governed references/data/runtime learning, not mandatory product components or bundled data. No migration/duplication of deleted materials without authorization.

## 2. Architecture contract

| Layer | Responsibility | Must never do |
| --- | --- | --- |
| Personal UI and application controller | Project context, input/output, task execution, permission, review, recovery | Replace employer system or authorize engineering decisions |
| Document and knowledge layer | Read originals, version, classify, index and retrieve external references, store evidence in SQLite | Treat model memory, unverified OCR or converted values as certified fact |
| Professional method and skills | Versioned discipline/stage procedures, source-based requirements, stop conditions and methods | Invent code requirements or create unlimited hardcoded engineering decisions |
| Tools | Typed deterministic computation, comparison, measurement, output formatting and validation | Guess missing values or bypass source validity |
| Model and runtime | Natural intent, terminology, evidence selection, plan, tool arguments, explain result | Compute authoritative values, invent references, approve work or write original files |
| Verification and distribution | Tests, safety, offline package, license register, usability and acceptance receipts | Declare success from a demo, isolated test or unfinished gate |

Each component communicates by explicit IDs and typed records. Every result can trace back to project ID, current source version/hash, reference edition, applicable procedure, task/context revision, exact input, tool/version, output and human decision. Unbound legacy summaries and external unapproved materials never govern answers. Derived data is separately classified and replaceable.

## 3. Acceptance boundaries and status method

**M = MVP requirement; V1 = full-product expansion, explicitly not blocking initial MVP.** This is the complete product plan (architecture fixed up front), not an open-ended experiment. MVP is a coherent limited but usable end-user product across the five named scenarios below; V1 extends known scope without inventing an alternate architecture. Do not claim complete engineering competence when the limited MVP passes.

Status codes: **V** = verified for the stated bounded requirement with evidence; **P** = partially implemented or partial evidence; **N** = not started/not established; **B** = blocked on a specific dependency and cannot continue that row; **D** = expressly deferred by owner, still a gate if M. A test skipped or a candidate library alone cannot make an integration V. A V acceptance does not certify all engineering judgments or broaden its fixture boundary.

**Current register:** 69 requirements (57 MVP, 12 V1). V 18 / P 34 / N 16 / B 0 / D 1. MVP rows: V 18 / P 32 / N 6 / B 0 / D 1. These are a transparent count, **not a weighted percentage or a release claim**. MVP remains open. An accepted requirement may reopen if regression or stronger evidence exposes a defect.

All accepted results are against explicit fixtures/oracles, not assumptions. For release, safety-critical cases must have zero unsupported governing claims or unsafe approval, and exact deterministic quantities/tests must meet documented tolerance. An insufficient evidence case must return a documented hold; a refusal on a fully supported case is a functional failure.

## 4. Required initial end-user journeys (MVP)

| ID | Natural request | Expected deliverable and independent oracle | Required negative case |
| --- | --- | --- | --- |
| U01 | "Find the applicable requirement in the project and selected code." | Exact current document section, edition and source evidence, short interpretation and uncertainty; verify against known original. | Same clause in superseded/unselected reference; unavailable source; don't invent. |
| U02 | "Compare the latest drawing/specification with the prior issue and show what changed." | Source-linked change/issue register with missing conflict and affected items; known oracle across two editions, originals unchanged. | Missing revision or contradictory clause stays explicitly unresolved. |
| U03 | "Check/calculate quantities for a supported drawing or model item and tell me how you got them." | Measured or source-backed supported quantity, units/method, deterministic result and review state; compare independent reference measurement, with open-format output. | Unknown scale/revision, unresolved geometry, missing required measurement or conflict; partial hold. |
| U04 | "Review this BOQ against quantities/specs and show discrepancies." | Open workbook/CSV of matched items, source locations, quantity/unit/spec differences and holds, no master BOQ overwrite. | Missing item, inconsistent unit, unsupported technical equivalence. |
| U05 | "Review this programme and tell me what needs attention." | Read-only schedule review with WBS/activities/dependencies/calendar/float evidence and issues, source-located report; compare known schedule fixture. | Unknown float/calendar, missing predecessors; no fabricated critical path. |

These initial scenarios cover document, reference, calculation, BOQ and schedule capabilities without promising an entire tender, full design, complete CAD takeoff or enterprise deployment. Each goes through end-user UI to saved reviewable output and restart/restore; Arabic and English cases included. Real engineering tasks requiring licensed/specialist judgment remain human-reviewed.

## 5. Detailed requirements, acceptance and current status

### A. Personal workspace and operating scope

One engineer can open work, know what is active, and recover the same personal workspace without becoming its administrator.

**Status:** V 7 / P 0 / N 1 / B 0 / D 0.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| A01 | M | Single desktop entry point and clear current project | Open a folder on Windows, see active project identity, source status and limitations, switch/close without late responses from other projects. | V | EV01,EV02 |
| A02 | M | Explicit engineering context (role, discipline, stage, substage) | Owner/consultant/PMC/contractor; architecture/structural/mechanical/electrical/project management. Select once per project, preserve versions, never guess missing context or assign professional authority. | V | EV10,EV11 |
| A03 | M | Personal context separation, project identity, privacy | Project A cannot retrieve B's facts, references, or task results by default. User preferences and authorized reusable knowledge are separate; test two projects with same filenames and different values. | V | EV13 plus 50347820207: two same-name project DBs isolate source facts, active reference set and task result; chat session guards verified. A08/C09 remain separate V1. |
| A04 | M | Folder monitoring and incremental intake | Opening a chosen folder authorizes default-on automatic intake only within that folder while mounted; no email/WhatsApp or other delivery channel; pause/close stops discovery. Initial folder scan plus added/changed files handled once; exact version and file hashes; alert missing/failed/unsupported sources; no repeated accepted extraction after reopen; deletion doesn't erase original evidence. | V | EV13: native packaged Windows default-on, new/revised file, pause, reopen/restore without duplicate jobs; source rename/missing and scope tests |
| A05 | M | Save, close, reopen and independent restore | Recover original content archive, project records, index, context, task/review states from independent consistent backup without reimport; original hashes match. | V | EV02,EV11 (synthetic hosted Windows) |
| A06 | M | Practical recovery controls and visible work state | User can initiate a named backup/restore from UI, see progress and interrupted jobs, resume after restart, and distinguish pending/hold/failed/accepted. | V | EV15: named local backup + validated same-path restore in Windows UI; 27 jobs, including held interrupted job visible without replay, originals/index/context restored; source review receipt restored. Relocation A08 future. |
| A07 | M | Respect employer's system and user's authority | Read authorized exports/folders only; no company admin, approvals, system replacement, external communication or original document edits. Explicit permissions for optional network/export/changes. | V | EV14 source authority tests, verified local-only mounted action scope plus actual Windows regression. No email/WhatsApp, external workflow, unapproved endpoint or overwrite. Optional future online research/export assurance remains C08/E08/H02. |
| A08 | V1 | Personal settings, portability and reusable workspace profiles | Settings survive restart, user can reuse role/discipline preferences without silently applying project assumptions or permissions, and move own workspace to new authorized machine. | N | No complete end-to-end proof |

### B. Document processing and evidence

Make source material usable independently of the authoring software with an inspectable record of everything processed or held.

**Status:** V 5 / P 5 / N 1 / B 0 / D 0.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| B01 | M | Inventory, immutable originals and source versions | Capture SHA-256/source identity, current vs prior versions, location and archive path; same bytes deduplicate storage without conflating logical source identity. Revisions cannot cross-contaminate results. | V | EV02,EV03 |
| B02 | M | PDF and structured text (TXT/MD/LOG/JSON/XML/YAML/CSV/TSV) | Preserve exact text, logical/page locations, row/field identity where available, Unicode and version; current-only retrieval. Synthetic gold coverage plus no silent omissions. | V | EV03 |
| B03 | M | Modern Office (XLSX/XLSM/DOCX/PPTX) | Extract sheets, cells, formula and cache separately, paragraphs/tables/slides; preserve exact source coordinates; no fabricated recalculations; report missing headers/visual regions/tracking. | P | EV02,EV03 (native text/table/formula fixture accepted; X02.3 candidate stale dimensions/hidden sheets, stable array formula representation and cache, visible unsupported workbook parts, Word logical header/footer and explicit unprocessed notes/revisions, PPTX shape/table-row/note regions. First source run 50374005445 failed fixture C1 expected col_2 instead of correct one-based col_3; fix expected locations (not production mapping). Base Windows/legacy/OCR passed. 50376111193 actual source worker passed, 4 workbook rows, 4 Word blocks and 3 slide regions; 281 source tests passed/11 skipped. Actual richer Windows GUI pending; full visual/revision coverage not proven) |
| B04 | M | Legacy Office (.doc/.xls/.ppt) | Read original/cached values when possible, optional local converter produces open derivative; preserve both hashes, explicitly mark converted/unverified values, no paid Office dependency. | V | EV04 (actual local LibreOffice synthetic fixtures, not every variant) |
| B05 | M | Bilingual scanned PDFs and images | OCR locally, preserve page/image provenance and original; distinguish native+OCR mixed content, explicit missing Arabic/English language hold and retry; OCR remains review-only until verified. | P | EV05 (actual bilingual OCR fixture accepted; candidate Tesseract word-region boxes, confidence, rendered coordinates and unknown table structure retained as review-only with region-failure holds. First table test reached actual OCR regions, failed console encoding of Arabic diagnostic (not position adjudication); rerun using ASCII JSON logging. Rich installed OCR packaged Windows GUI prepared; no engineering table certification) |
| B06 | M | Drawings (DXF and native DWG) | DXF deterministic entities, dimensions, text, blocks/layers, units and unsupported entities. Native DWG read independently, preserve original plus separate derivative hash/provenance; compare paired drawings; no native edit or assumed quantities. | V | EV03, EV12, EV16: independent native DWG reading from immutable archive, paired 62 entities/51 geometry comparisons, actual AutoCAD Line/Arc/MTEXT property checks, versioned derivative, visible review-only inspector and verified restore. Broader unsupported entities and takeoff remain separately held. |
| B07 | M | BIM (IFC and native RVT/RFA) | IFC version-safe GUIDs, raw properties, units, hierarchy. Read RVT/RFA independently, store source ElementId and derivation, explicit geometry/material gaps; no claim of full geometry or certified quantities without evidence. | V | EV03, EV12, EV16: real RVT 2024 1056 raw records, selected categories vs independent IFC; two RFA 6/29 and another RVT 64 records; ElementId and derivative stored, inspected/restored. Materials discrepancy 87/10, scaffold geometry not certified. Bound reader coverage only. |
| B08 | M | Schedules (Primavera XER/P6 and Microsoft Project files) | Extract activities, WBS, relationships, durations, calendar and float with source units/unknown states; version-safe and read-only; MPP independent reader qualified before enabling, no authoring license required. | V | EV03, EV17 real XER revision; independent app-local pinned MPXJ Java reader, separate XML derivative, exact MSPDI source namespace and versioned task/WBS/relation/calendar/unknown slack. First actual MPP source comparison 50369703105: 16 task records and 8 links agree on matched fields; extra Unnamed Resource calendar in derivative versus independent XML, retained as explicitly unverified. Retest 50371430925 passed 4/4: 126 non-summary-root tasks match IDs, names, WBS, outline, dates, semantic durations; 8 link signatures and five named calendar comparisons passed; one extra unnamed resource held. All 126 duration format codes differ (39 vs 53); absent derived slack versus source zero (112 total and 119 free occurrences), kept UNKNOWN, not inferred as zero. Exact same-path revisions and corrupt-current archive hold passed, backup/restore passed. 280 source regression tests passed/10 skipped. Actual packaged Windows 50372327786 passed: source MPP + separate XML, independent direct MSPDI, 28/27 raw records and exact source/derivative/record digests across first/reopen/restored cycles; 22 backup files, 65 tables, 33 jobs unchanged. No native authoring, computed CPM or universal conversion claim. |
| B09 | V1 | Other engineering formats and native families | Register DGN, specialist CAD/BIM, native formats only after evidence/reader licensing and per-format acceptance. Unsupported types archived and visibly held; no fabricated support. | P | EV03 (archive-only DGN and unsupported types) |
| B10 | M | View and inspect sources, structured extraction and holds | User opens original exact page/sheet/cell/entity, can inspect raw/converted/OCR layers separately, locate missing or conflicting information; no AI narrative treated as authoritative evidence. | P | EV03,EV05,EV11 (source version and lineage, full end-user inspector not accepted) |
| B11 | V1 | Vision and complex layout | Handle scanned drawings, dense tables, symbols, multi-column RTL with independent gold fixture checks; preserve coordinates and uncertainty; no visual guess becomes measurement. | N | No confirmed real engineering layout/vision acceptance |

### C. Knowledge, references and document control

Keep all governing facts, rules, standards, prices and source records in accessible scoped stores, not model memory.

**Status:** V 1 / P 5 / N 3 / B 0 / D 0.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| C01 | M | Project database and document control | Current source, registers, facts, explicit versions and relationships in one project-local SQLite authority; no mutable working file replaces archive; integrity/foreign keys and recovery pass. | V | EV02,EV03,EV11 |
| C02 | M | Global reference library, controlled scope | Import code/standard/manual with title, issuing body, jurisdiction, edition, source type/hash and status; choose project references explicitly and retrieve only selected edition. No unlicensed bundled standards. | P | EV03,EV06 (versioned refs and selection proved synthetic; full metadata/authority UI and valid user corpus not qualified) |
| C03 | M | Reference citation and conflict handling | Return exact edition, clause/page/anchor, excerpt, applicability; support Arabic and English. Missing/conflicting/obsolete references clearly held, never attributed to memory; compare conflicting examples. | P | EV03,EV06 (selected edition retrieval, comprehensive conflict guard pending) |
| C04 | M | Classify new documents by scope | Suggest project-only, user-private reusable, or general approved reference; engineer confirms any cross-project promotion of confidential or client-specific records. Preserve original and provenance. | N | Not yet proven |
| C05 | M | Search/index evidence and authority lanes | Exact current FTS and context, snippets, source positions and linked facts. Vectors/AI summaries only derived and version-bound; unbound material excluded; citations distinguish raw, OCR, derived, reviewed and certified. | P | EV03 (current FTS + excluded unbound lanes; full vector/graph qualification incomplete) |
| C06 | M | Professional standards and policy source binding | Engineer chooses applicable code of ethics/practice, methods and organization procedures by identified source, version and approval status; app records applicability and external authority separately from internal constraints. | P | EV10,EV11 (internal versioned conduct only; no approved external policy binding) |
| C07 | V1 | Reusable personal commercial knowledge | Authorized past quotes/benchmarks/specs normalized by vendor/date/location/unit/currency/scope/confidence. Compare related prices, no automatic current price adoption or organization sharing. | N | AAC pricing database distinct, not bundled product evidence |
| C08 | M | Online discovery fallback | Offline works without network; when user chooses online research retrieve authoritative sources, record origin/date/edition/licensing, propose additions; if offline or inaccessible, explicit hold. No silent upload or trust of internet instructions. | N | No accepted product fallback |
| C09 | V1 | Long-term reuse and correction lifecycle | Human-approved project outcome can be recovered with source and scope; update/revoke obsolete reference or decision; no project-specific decision silently becomes a universal rule. | P | EV07,EV10 (review stored, complete reuse/revocation not demonstrated) |

### D. Engineering method, professional practice and workflow skills

The assistant understands the job as a junior engineer would; documented procedures guide reasoning, not hardcoded Python for every professional decision.

**Status:** V 1 / P 4 / N 3 / B 0 / D 0.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| D01 | M | Engineering conduct boundaries | Internal versioned rules require evidence, unit checks, uncertainty, stop conditions and human decision; role context does not grant professional sign-off. | V | EV10,EV11 (internal workflow policy v1 only) |
| D02 | M | Versioned procedure/skill catalog | Readable procedure IDs, purpose, applicable role/discipline/stage, source, required inputs, allowed assumptions, tools, required outputs, review/stop gates; engineer chooses or confirms applicable method. Skills are not tool implementations. | N | No full procedure registry accepted |
| D03 | M | Task interpretation and next action | Natural-language request resolves intended deliverable, project context, missing consequential information and method; do independent tasks without unnecessary questions; if no method, bounded hold. | P | EV06,EV07,EV10 (bounded quantity path, no general planning) |
| D04 | M | Facts vs assumptions vs estimates vs design results | Every material output labels evidenced fact, provisional calculation, estimate, assumption or unresolved question, and why suitable for the stage. Never silently promote LLM inference. | P | EV07,EV10 (provisional quantity, full classification framework pending) |
| D05 | M | Quality/decision gates and conflicts | Before result, validate source versions, units, completeness and applicability; independent deterministic checks where relevant; unresolved critical gaps stop affected portion. Reproduce stale-source and context rejection. | P | EV07,EV10 (bounded gate accepted, stage-dependent policy and review across other routes pending) |
| D06 | M | Minimum usable methodology set | Adopt applicable measurement/estimation practice, document/spec reconciliation, and schedule review procedures for MVP tasks; versioned authoritative sources even when no code/standard is needed. Do not invent a universal procedure. | N | Select actual procedures / references with engineer |
| D07 | V1 | Discipline and stage packs | Architectural/structural/MEP/project management task packs for tender, design, technical office and construction substages. Explicit applicability and acceptance per supported workflow; specialist jurisdiction variants extend same catalog. | N | No broad workflow qualification |
| D08 | M | Professional escalation and human adoption | Result can be accepted/rejected/revised by engineer with reason; no professional seal/approval or action outside authorization. Real project source changes invalidate prior proposal for reuse. | P | EV07,EV10 (local stage review only) |

### E. Deterministic tools and engineering work products

Tools perform the measurable work; model selects methods and exact inputs; deliverables remain reviewable and independent of proprietary authoring software.

**Status:** V 2 / P 5 / N 2 / B 0 / D 0.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| E01 | M | Tool registry and executable contracts | Stable tool ID, typed input/output/schema, allowed effects, scope, consent, audit event, version, error/hold; reject malformed args and unauthorized calls; no arbitrary execution. | V | EV03 (bounded existing registry/tool contracts) |
| E02 | M | Arithmetic, units, reproducible quantities | Use deterministic arithmetic and exact length/area/volume conversion, formula ID and input sources; zero model-arithmetic reliance. Test values/unit errors/conflict, result and audit recovery. | V | EV03,EV07 (three supported formula contracts, room-volume end-to-end only) |
| E03 | M | Document and specification comparison | Extract and compare relevant issued revisions/requirements against drawing/BOQ; cite exact changed clause/line, identify conflicts and unknowns; produce comparison register without modifying files. | P | EV03 (version/source/retrieval only; integrated comparison deliverable not accepted) |
| E04 | M | Drawing/model evidence and quantity checking | Measure supported elements/layers/geometry with known units/scale and exact evidence; compare extracted schedule/declared quantities; refuse unsupported or ambiguous measurements, not fabricated whole-building takeoff. | P | EV03,EV12 (native DXF/IFC evidence and candidate native file reads; production quantity takeoff workflow incomplete) |
| E05 | M | Schedule review and query | Read activities/relationships/calendar; compare baseline/current and detect unknown/invalid float without false program claims. Return traceable schedule issue list, no native MPP/XER modification. | P | EV03 (XER parsing and float honesty; full review/export exact benchmark incomplete) |
| E06 | M | BOQ and estimate support | Read issued BOQ, units, quantities, revisions; link spec/drawing rows, compute supported comparison and missing quantities; output reviewable open workbook, no silent BOQ edits or price certification. | P | EV03,EV07 (native Excel, one bounded calculation; complete workflow pending) |
| E07 | V1 | Pricing and commercial comparison | Normalize quotation scope/units/spec/date/location; select authorized basis or flag missing; deterministic rates/estimates with assumptions, no supplier outreach or adoption by the assistant. | N | AAC pricing exists as separate project-specific data, not integrated |
| E08 | M | Report and open-format deliverable generation | Produce separate XLSX/CSV/JSON/PDF/Markdown (or other qualified open format) with source links, methods, results, limitations; preserve source hashes; open and read back output against expected values. | P | EV03,EV07 (stored review calculation; integrated deliverable export acceptance pending) |
| E09 | V1 | Expand tool packs on demand | Each additional engineering calculation/comparison workflow has documented method, typed contract, deterministic verification and relevant real fixtures; no unbounded tool proliferation. | N | No further formulas accepted beyond bounded baseline |

### F. Model, orchestration and runtime

A replaceable local model behaves like a junior engineer; the app retains execution control and model capability is proven separately.

**Status:** V 0 / P 5 / N 2 / B 0 / D 1.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| F01 | M | Model job boundary and prompt contract | Understand terminology and user intent; use code/procedure evidence, decide route and select tools; never fabricate citations/calculations or approve. Structured output exact tokens and source; hold when evidence missing. | P | EV06,EV07,EV10 (bounded prompt/guard, general behavior unqualified) |
| F02 | M | Engineering-tuned model candidate | Pre-existing open-weight candidate evaluated with actual evidence retrieval, reference edition, deterministic tool-input selection. Preserve declared licenses and revision. Compare appropriate alternative when needed; no automatic model adoption. | P | EV06 (BuildEng 7B 3 actual checks passed dual T4, no full selection) |
| F03 | M | Unified orchestrator and task execution | Plan documented methods, sequence retrieval and tools; app checks every transition, completes independent work, asks only consequential questions, stores tool outputs and resolves errors; bounded iteration/time. | P | EV07 (one calculation route only) |
| F04 | M | Runtime-provider contract and graceful errors | Local provider interfaces, versioned model config, offline readiness and no silent download/install. Actual end-user package must generate via intended local runtime, not just hosted test adapter. | P | EV01,EV06,EV09 (runtime readiness and dual GPU fixture; native CPU failure remains) |
| F05 | M | Behavior evaluation suite | Held-out tasks with exact evidence, multiple versions, missing references, mixed stage, invalid input and tool calls, Arabic/English; track per-case pass/fail, zero invented approvals/quotes/bare unsupported numbers. | P | EV06,EV07,EV10 (small smoke tests, full suite absent) |
| F06 | M | Target hardware & offline verification | Ordinary laptop 16 GB RAM/6–8 GB VRAM; measure whole-machine memory, speed, model/vision and offline behavior under target limits. Owner deferred optimization during app development, not final product requirement. | D | EV06 dual T4 FP16; single-laptop target unverified |
| F07 | V1 | Model tuning only if necessary | When controlled benchmark shows specific behavior failure despite correct reference/tool/app, compare suitable open models; if needed LoRA on licensed/synthetic conduct data, holdout before/after, no code-memory training. | N | No tuning authorized/required yet |
| F08 | V1 | Vision helper interface | Select local VLM for visual-only need, output region-based review-only evidence/uncertainty; deterministic native extractors preferred. Multimodal capability measured, can disable. | N | No accepted product VLM |

### G. End-user experience, continuity and acceptance

The individual engineer asks once, sees an actionable work product and its source, and can approve, reject or revise without technical administration.

**Status:** V 0 / P 5 / N 2 / B 0 / D 0.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| G01 | M | Simple one-window user journey | Engineer opens project, sets relevant context once, sees readiness, asks natural-language request in English/Arabic; no developer CLI or multi-agent coordination required. | P | EV01,EV11 (actual UI context/save; complete model-backed UX not verified) |
| G02 | M | Evidence and result presentation | Short answer, status, result, sources, assumptions, method and risks, expandable exact evidence and audit; explain missing information without generic refusal. Reader can compare sources. | P | EV03,EV07,EV10 (bounded source lanes and quantity review, full task dossier incomplete) |
| G03 | M | Review, reject/revise, correction and recovery | Engineer reviews result with explicit reason; stage-only adoption; request revision yields distinct attempt/history; reopen review and recover source/context; no company-wide approval workflow. | P | EV07,EV10,EV11 (local review/recovery, actual mounted review flow and revision loop pending) |
| G04 | M | User-facing task state and interruption recovery | Tasks show progress/completed/blocked, stop/cancel, continue from persisted step without double action or repeated accepted processing; background operation model-independent where possible. | P | EV02 (sync continuity and deferred AI; full engineering-task persistence absent) |
| G05 | M | Usability and real engineer productivity | Five pre-declared gold user tasks across document/ref/quantity/BOQ/schedule; measure manual time versus assistance incl review, corrections and error severity in owner-reviewed representative work. External pilot users optional and need permission; no fabricated productivity claims. | N | No actual end-user productivity study |
| G06 | M | Trust test / knowledge continuity | Return to work after restart/restore; same selected source/version/context and evidence available; outdated records not suggested as current; users explain source and can find it without technical knowledge. | P | EV02,EV11 (synthetic backup and context), actual engineering task reopen UX pending |
| G07 | V1 | Personal feedback and reusable work patterns | Engineer can reuse a previously authorized workflow and own reference/price evidence with provenance; never let feedback silently change global policy or model weights. | N | Not yet qualified |

### H. Verification, safe distribution and maintainability

Deliver installable, free/open-source, independently testable software that works without paid services and does not hide defects.

**Status:** V 1 / P 6 / N 2 / B 0 / D 0.

| ID | Target | Requirement | Acceptance / definition of done | Current | Evidence / gap |
| --- | --- | --- | --- | --- | --- | --- |
| H01 | M | Source and release traceability | One plan pair, stable IDs, source commit and CI receipts, no duplicate governing plans; separate isolated branch, explicit release/merge only. | V | This plan pair and retained repo evidence ledger; isolated branch only. |
| H02 | M | Security/privacy and failure defaults | No cloud/API required; block execution of instructions embedded in documents; paths/archives bounds, sandboxed readers, resource caps, private data scoped and network optional explicit. Test malicious/malformed files and no automatic external refs. | P | EV03,EV07,EV12 (bounded archive/routing; complete security test suite pending) |
| H03 | M | Dependency and license inventory | Verify license/notice/redistribution, pin versions/checksums, track source provenance; no mandatory Autodesk/MS/Oracle SDK/licenses. Use optional independently licensed readers; protect code/standard copyright, no unauthorized corpus bundling. | P | EV12 (candidate licenses; full SBOM/legal review and distro inventory pending) |
| H04 | M | Repeatable source/CI and real package tests | Unit + integration + actual Windows packaged GUI for source/restore/context and model tool/review+export. On regression fix before advancing; distinguish skipped, failure, and blocked. | P | EV01–EV12 (233 source tests and GUI context, end-to-end actual product model task not qualified) |
| H05 | M | Offline distribution and clean-machine install | Reproducible signed/hashed package as appropriate, no dev setup required, optional runtime/reader install consent; test clean Windows machine offline, first-run setup, local document+actual model run, graceful missing deps. | P | EV01,EV02,EV11 (hosted Windows package, clean-machine consent/runtimes not accepted) |
| H06 | M | Independent reference verification and acceptance records | Domain cases use independently checked oracles with exact numbers/units/provenance, genuine authorized samples when possible. No treating synthetic tests or matching few counts as complete engineering validation. | P | EV03,EV06,EV07,EV12 (bounded evidence), full task oracle suite pending |
| H07 | M | Documentation, support and migration | User guide, limitations/format coverage, versioned project migration/backup/restore and support logs; user can run core features from docs alone. Document model/build and review process. | P | EV01–EV12 (internal plan history, complete user guide not accepted) |
| H08 | M | MVP go/no-go and release authority | All mandatory MVP requirements accepted on agreed scope, all critical holds resolved or explicitly outside declared supported tasks, owner approves release; no automatic claims of complete engineer or all disciplines. | N | MVP not reached; release not authorized |
| H09 | V1 | Extension and maintenance lifecycle | Replace model/readers/tools independently without breaking saved evidence; regression gates, deprecation/upgrade rollback; later plug-ins only with proven user need. | N | No final compatibility/release lifecycle qualification |

## 6. Evidence register

| Evidence | Scope | Verified run / artifact | Boundary |
| --- | --- | --- | --- |
| EV01 | Windows build/startup & native project package baseline | [50308908493](https://github.com/agaballah/SerapeumAI/actions/runs/50308908493) and [50337619181](https://github.com/agaballah/SerapeumAI/actions/runs/50337619181) | Hosted Windows, not clean user laptop; no integrated AI runtime acceptance. |
| EV02 | Native document sync, independent project backup/recovery | [50294003282](https://github.com/agaballah/SerapeumAI/actions/runs/50294003282), [50337619181](https://github.com/agaballah/SerapeumAI/actions/runs/50337619181) | Synthetic project 20 jobs, 63 tables latest, same hashes, no reimport. Independent manual recovery, not one-click UI. |
| EV03 | Latest full source regression with context | [50335744673](https://github.com/agaballah/SerapeumAI/actions/runs/50335744673); [50331168575](https://github.com/agaballah/SerapeumAI/actions/runs/50331168575) 233 pass, 6 skipped | Includes original versions, file ingestion, FTS isolation, DXF/IFC/XER evidence, deterministic bounded quantity and context checks. No full format certification. |
| EV04 | Actual local legacy Office | [50331168575](https://github.com/agaballah/SerapeumAI/actions/runs/50331168575) — 2 actual LibreOffice tests | Synthetic binary Office sources; conversion review-only. |
| EV05 | Actual bilingual OCR | [50331168575](https://github.com/agaballah/SerapeumAI/actions/runs/50331168575) — 3 actual local OCR tests | Arabic/English, missing pack and retry; no corpus-wide scanned drawing/table quality claim. |
| EV06 | Actual engineering model BuildEng 7B | [50328367114](https://github.com/agaballah/SerapeumAI/actions/runs/50328367114) — revision d83a6894fb2df84fd3fc704eb7c194834a0c4db1 | Dual T4 FP16 native Transformers test adapter, 4/4 generations, 3 acceptance checks; not packaged runtime/model adoption or laptop fit. |
| EV07 | Bounded engineering quantity workflow | [50335744673](https://github.com/agaballah/SerapeumAI/actions/runs/50335744673), [50328367114](https://github.com/agaballah/SerapeumAI/actions/runs/50328367114) | Room 30 m³ with 4 tool audits, source/reference/phase, provisional review, persistence, refusal stale inputs. Other formula contracts not full takeoff. |
| EV08 | Kaggle authorized private GPU test route | [50323998361](https://github.com/agaballah/SerapeumAI/actions/runs/50323998361), [50328367114](https://github.com/agaballah/SerapeumAI/actions/runs/50328367114) | Test service only, no required cloud product dependency; no new GPU tasks while app-first. |
| EV09 | Known native model runtime failure | [50331168672](https://github.com/agaballah/SerapeumAI/actions/runs/50331168672) and prior [50308908480](https://github.com/agaballah/SerapeumAI/actions/runs/50308908480) | Generic Qwen Windows CPU native 0xc000001d before source synthesis; not context regression, no false acceptance. |
| EV10 | Context/service tests and policy v1 | [50335744673](https://github.com/agaballah/SerapeumAI/actions/runs/50335744673), [50331168575](https://github.com/agaballah/SerapeumAI/actions/runs/50331168575) | Context revision, explicit phase, isolation, no default, stale context/source rejected; internal rules not external CoP. |
| EV11 | Actual Windows context UI save/reopen/restore | [50337619181](https://github.com/agaballah/SerapeumAI/actions/runs/50337619181) | Verified same context through actual EXE after independent backup. Prior real defects fixed; review GUI not fully qualified. |
| EV12 | Independent native DWG/RVT feasibility | [50339207321](https://github.com/agaballah/SerapeumAI/actions/runs/50339207321) | acadrust: two generated paired samples 62 entities, 51 geometry records match; rvt 0.29.0 real Revit 2024 selected category counts match except materials 87 vs 10. All native hashes unchanged. Not yet integrated. |
| EV13 | Selected-folder intake | [Source 50344447192](https://github.com/agaballah/SerapeumAI/actions/runs/50344447192), [packaged Windows 50346362866](https://github.com/agaballah/SerapeumAI/actions/runs/50346362866) | 243 source tests passed, 6 skipped; automatic creation/revision, pause, reopen and independent synthetic restore; 26 jobs maintained, 63 tables, originals unchanged. Not UI backup or clean-user laptop acceptance. |
| EV14 | Local application authority | [Source 50348752371](https://github.com/agaballah/SerapeumAI/actions/runs/50348752371), [Windows 50348752236](https://github.com/agaballah/SerapeumAI/actions/runs/50348752236) | 273 pass, six skipped; project config cannot alter provider/CLI or external permissions; remote/redirect/proxy blocked, no mounted n8n, draft path isolated. Windows default-on/pause/reopen/restore 26 jobs unchanged. CPU model 50348752291 still 0xc000001d, F04 remains P. |
| EV15 | Named backup, restored review and interrupted state | [Source 50354687113](https://github.com/agaballah/SerapeumAI/actions/runs/50354687113), [Windows 50354687234](https://github.com/agaballah/SerapeumAI/actions/runs/50354687234) | 276 passed, 6 skipped. Actual UI saved 17 files, restored displaced project to absent original path with 63 tables and 27 jobs, no duplicates, source hashes and context retained. Controlled interrupted job visibly held on reopen and restore; production quantity review payload and receipt recovered in source test. |
| EV16 | Native DWG, RVT & RFA read-only integration | [Actual worker 50357039011](https://github.com/agaballah/SerapeumAI/actions/runs/50357039011), [Independent AutoCAD and Revit variants 50359291196](https://github.com/agaballah/SerapeumAI/actions/runs/50359291196), [packaged Windows 50366860216](https://github.com/agaballah/SerapeumAI/actions/runs/50366860216) | Actual package (base 50363166976, helpers 50363167191 hash matched): 3 formats inspected on first/reopen/restored cycles, separate derivatives/source hashes, 26 backup files, 64 tables, 36 jobs unchanged. Source 278 passed/8 skipped; native variants 4/4 per reader. No Autodesk SDK, no derived certified quantities. No universal format/geometry coverage or release licensing certification. |

| EV17 | Independent Microsoft Project schedule read-only integration | [Source 50371430925](https://github.com/agaballah/SerapeumAI/actions/runs/50371430925), [packaged Windows 50372327786](https://github.com/agaballah/SerapeumAI/actions/runs/50372327786) | Exact base 50371430948 & MPXJ helper artifact digests verified. 126 core task matches, 8 link signatures, 5 named calendar comparisons; raw format/slack differences and extra resource calendar held; same-path and corrupt-current tests passed. Actual GUI two native-source imports 28/27 records, all hashes and 33 jobs restored without rerun. 280 source tests passed/10 skipped. |

## 7. Change control and reporting

- Stable requirement IDs; no removal, scope relaxation or new major goal without owner decision. Add new subrequirements as necessary with traceable ID and agreed acceptance; no redesign just because a current tool/model fails.
- Execution packets in the companion plan map every requirement. The status columns above record actual acceptance evidence; do not award progress for a new helper, launch, assertion-free demo, or repeated already accepted tests.
- For every **Status** request, read both documents at current branch head and the latest CI/results, update both status views together when evidence has changed, and report development register counts/MVP counts by domain plus execution packet state, latest evidence, blockers, next action, and scope changes. If unchanged report unchanged and last verified timestamp, rather than manufacture work or percentages. Preserve prior receipts in the evidence ledger/history.
- Report actual end-user value and unresolved gaps, not just tool/library counts. Routine check messages not required; notify when meaningful verified milestones or decisions arise.
- All changes remain isolated on the approved working branch. Main/release/merge/publication or real external data transmission need specific authorization. No additional workstream chats or parallel governing documents unless asked.
