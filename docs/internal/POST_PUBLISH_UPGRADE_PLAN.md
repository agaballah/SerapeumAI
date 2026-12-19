# SerapeumAI Post-Publish Upgrade Plan

**Historical roadmap:** Retained for design intent and past work. Not an executable plan for the December MVP. The [development plan](SERAPEUMAI_DEVELOPMENT_PLAN.md), [execution plan](SERAPEUMAI_EXECUTION_PLAN.md) and [branch/record reconciliation](GITHUB_AUTHORITY_CLEANUP_PLAN.md) supersede the old sequencing, issue and rollout instructions below.

> **2026-12-18 owner-directed authority transition (isolated working branch only):** The current product development/acceptance register and execution tracker are now [SERAPEUMAI_DEVELOPMENT_PLAN.md](SERAPEUMAI_DEVELOPMENT_PLAN.md) (SDP-001) and [SERAPEUMAI_EXECUTION_PLAN.md](SERAPEUMAI_EXECUTION_PLAN.md) (SEP-001). This prior plan is retained in full as historical doctrine and test evidence; it is not a third live plan or separate implementation queue. This transition does not merge or publish anything to main.

Task class: release task / post-publish planning artifact
Status: authoritative internal plan after current publish closure
Branch policy: `main` is the only long-lived authority

---

## 1. Purpose

This document freezes the post-publish upgrade direction for SerapeumAI after the current publish rail is closed. It replaces scattered planning issues and stale runtime branches as the active upgrade-control artifact.

The plan is intentionally repo-aware and release-protective. It is not an implementation patch and it is not permission to widen the current publish closure scope.

---

## 2. Fixed product line

SerapeumAI remains a Windows-first, desktop-first, local-first AECO truth workspace.

It is not:

- a generic chatbot,
- a loose RAG viewer,
- a cloud-required product,
- a design-authoring tool,
- an autonomous agent that edits files or models without user trigger,
- or a compliance certifier that guarantees legal approval.

The core product chain remains:

```text
Ingest -> Extract -> Normalize/Link -> Build Facts -> Validate/Certify -> Snapshot -> Chat
```

The governing doctrine remains:

- deterministic extraction before AI narration,
- facts and lineage before fluent answers,
- certified/trusted facts as the strongest authority,
- refusal when required truth is missing,
- human-in-the-loop review,
- explicit separation between deterministic evidence, linked support, and AI-generated support.

---

## 3. GitHub cleanup policy after this plan is merged

After this file is merged to `main`, GitHub should be cleaned so `main` is the only durable authority.

### Keep

- `main`
- this internal plan
- future short-lived packet branches only

### Delete or close after confirmation

- stale planning issues,
- stale runtime-advisor branches,
- stale packet branches identical to `main`,
- PRs that represent partial runtime work but not the full approved upgrade plan.

### Important

Do not merge broad runtime-advisor branches into `main` merely because they contain useful ideas. Mine useful design decisions, then reimplement in bounded packets.

---

## 4. Publish boundary before upgrades

Post-publish upgrade implementation starts only after the publish closure rail passes.

Current publish closure must prove:

1. storage topology is clean,
2. Facts page and chat agree on trusted facts,
3. review/certify/reject actions work on the mounted Facts page,
4. dashboard labels do not overclaim trust or health,
5. File Inspector tabs are real and separated,
6. retrieval is project-isolated,
7. extractor/build outputs are evidence-built,
8. UI shutdown and project close are clean on Windows,
9. user docs match shipped behavior,
10. packaging proof passes last.

No post-publish upgrade may be used to hide an unresolved publish defect.

---

## 5. Upgrade roadmap overview

Recommended post-publish order:

```text
0. Clean GitHub authority after this plan is merged
1. Smarter Local Intelligence
2. Tool-Using Chat, Skills, and Memory Spine
3. Quantization Strategy and Model Fit Matrix
4. Workspace Honesty
5. Schedule Truth Workspace
6. Engineering-Grade Evidence Baseline
7. Document Center / File Inspector Upgrade
8. Optional OCR / Layout / Vision Lab
9. Safe Revit Bridge
10. Optional Acceleration and Ecosystem Lanes
11. Runtime Platform Wave
```

---

## 6. Upgrade 1 — Smarter Local Intelligence

### Objective

Make SerapeumAI smarter on normal engineering laptops, especially Windows machines around 16 GB RAM and RTX 4060 Laptop / 8 GB VRAM class, without requiring a giant always-on model.

### Baseline direction

- Embedded GGUF + llama.cpp becomes the preferred future baseline runtime.
- LM Studio remains an optional provider mode.
- Ollama and LocalAI-style OpenAI-compatible providers may be added later behind the same provider contract.
- Runtime selection must be manifest/profile driven.
- Model loading must avoid heavy user-visible churn.

### Required components

- `RuntimeProfile`: Safe, Balanced, Visual, Workstation.
- `HardwareProfile`: CPU/GPU/RAM/VRAM detection.
- `ModelCatalog`: model role, quant, provider, memory requirements.
- `ProviderRegistry`: installed/runtime provider discovery.
- `RecommendationEngine`: profile/model recommendation.
- `ModelRoleManifest`: router, narrator, structured JSON, compressor, vision, embeddings, reranker.

### Non-negotiable

Calculations never run through the LLM. The app executes deterministic calculation tools and the LLM only narrates verified results.

### Likely future surfaces

- `src/infra/adapters/llm_service.py`
- `src/infra/adapters/model_manager.py`
- `src/infra/adapters/model_router.py`
- `src/infra/services/benchmark_service.py`
- `src/infra/services/model_recommender.py`
- runtime setup / settings UI

### Risks

- Packaging risk: high if native runtimes are mixed too early.
- Windows risk: medium/high because of GPU/native binaries.
- Rollback risk: low if runtime choices remain manifest-driven.

---

## 7. Upgrade 1B — Tool-Using Chat, Skills, and Memory Spine

### Objective

Convert chat into a bounded AECO tool-using truth assistant.

### Core rule

```text
The LLM may choose tools and fill arguments.
The application executes tools.
The LLM narrates verified results.
The LLM does not calculate, certify, or silently create truth.
```

### Tool registry contract

Every tool must declare:

- `tool_id`
- `input_schema`
- `output_schema`
- `authority_level`
- `scope`
- `side_effects`
- `requires_consent`
- `can_govern_truth`
- `audit_log_required`

### First deterministic tools

- calculator tool,
- unit conversion tool,
- quantity/formula tool,
- fact query tool,
- evidence retrieval tool,
- schedule query tool,
- metadata inspection tool,
- register/table comparison tool,
- file inspector query tool.

### Serapeum skills

- `schedule_review.skill`
- `drawing_inspection.skill`
- `submittal_tracker.skill`
- `quantity_check.skill`
- `metadata_audit.skill`
- `claim_clause_review.skill`
- `ifc_ids_validation.skill`

### Memory separation

- session memory: active chat only,
- project memory: project DB only,
- user preferences: global DB only,
- runtime/tool memory: diagnostics only.

Memory may support UX, but it must never silently become certified truth.

### Forbidden

- arbitrary MCP execution in baseline,
- autonomous file edits,
- internet tools by default,
- memory as certified fact,
- LLM arithmetic.

---

## 8. Upgrade 1C — Quantization Strategy and Model Fit Matrix

### Objective

Make local model selection hardware-aware, role-aware, and truth-aware.

### Baseline quantization policy

| Profile | Quantization |
|---|---|
| Safe | GGUF Q4_K_M / Q4_K_S |
| Balanced | GGUF Q4_K_M |
| Preferred quality | GGUF Q5_K_M |
| Quality/reference | GGUF Q6_K / Q8_0 |
| Helper ONNX | INT8 only after proof |
| Workstation lab | AWQ / GPTQ / EXL2 / TensorRT experiments only |

### Model role fit

| Role | Preferred quantization |
|---|---|
| router/classifier | small GGUF Q4 or ONNX INT8 |
| answer narrator | GGUF Q4_K_M / Q5_K_M |
| structured JSON/tool model | Q5_K_M preferred |
| evidence compressor | Q4_K_M / Q5_K_M |
| vision helper | optional/on-demand |
| embeddings/reranker | small local/ONNX |
| calculations | no LLM |

### QuantBench must test

- tool-call correctness,
- JSON validity,
- refusal behavior,
- citation discipline,
- evidence preservation,
- schedule-tool routing,
- no hallucinated calculation,
- Arabic/English routing,
- repeatability.

### Rule

GGUF is baseline. AWQ/GPTQ/EXL2/TensorRT stay workstation experiments until proven and explicitly approved.

---

## 9. Upgrade 2 — Workspace Honesty

### Objective

Make every visible surface mean exactly one thing.

### Locked rules

- Chat means this project + this snapshot + this truth scope.
- Normal DB is authority.
- Vector DB is derived retrieval only.
- Snapshot is real or not shown as real.
- Facts page and chat must agree.
- Project A must never answer from Project B.

### Canonical status vocabulary

- `CANDIDATE`
- `VALIDATED`
- `HUMAN_CERTIFIED`
- `REJECTED`
- `REFUSED`

### Required work

- scope-bound chat sessions,
- real snapshot object,
- unified review state machine,
- startup schema audit,
- storage topology audit,
- one mounted review/truth chain.

### Likely future surfaces

- `src/application/api/fact_api.py`
- `src/application/services/coverage_gate.py`
- `src/application/services/scope_router.py`
- `src/application/orchestrators/agent_orchestrator.py`
- `src/domain/facts/models.py`
- `src/domain/facts/repository.py`
- `src/infra/persistence/database_manager.py`
- `src/infra/adapters/vector_store.py`
- chat/facts/snapshot UI surfaces

### Risks

- Packaging risk: low.
- Windows risk: medium due path/storage behavior.
- Rollback risk: medium because semantics tighten.

---

## 10. First visible slice — Schedule Truth Workspace

### Objective

Deliver one strong AECO-native workflow early after publish.

### Direction

- Schedule page authority comes from certified schedule facts.
- Raw P6/XER staging remains diagnostic only.
- Snapshot governs schedule view.
- Schedule chat uses schedule-specific tools/templates.
- Clicking activities reveals evidence and lineage.
- Critical path/float are shown only when deterministic data supports them.

### Deliverables

- schedule fact builder hardening,
- schedule graph engine,
- float/critical path gate,
- schedule query tool,
- evidence-linked task view,
- schedule-specific refusal behavior.

### Acceptance

- known XER fixture passes,
- activity dates match,
- missing float/critical path support refuses instead of overclaiming,
- schedule UI and chat agree.

---

## 11. Upgrade 3 — Engineering-Grade Evidence Baseline

### Objective

Turn evidence into typed, provenance-rich engineering data.

### Baseline evidence stack

| File type | Baseline |
|---|---|
| PDF | PyMuPDF/native extraction plus qpdf/pikepdf inspection/repair |
| Scanned PDF | OCRmyPDF/Tesseract/OpenCV after classification |
| IFC | IfcOpenShell traversal |
| IFC validation | IfcTester / IDS lane |
| P6/XER | deterministic schedule graph |
| Office | native DOCX/XLSX/PPTX extraction |
| Images/drawings | OCR/vision support with quality gates |

### Typed evidence packet fields

- file id,
- file version id,
- page/sheet/row/cell/GUID/activity id,
- bbox where applicable,
- extractor name/version,
- source lane,
- confidence/quality,
- lineage anchor.

### Acceptance fixtures

- gold text PDF,
- gold scanned PDF,
- gold mixed PDF,
- gold IFC,
- gold XER/P6,
- gold Excel/register,
- gold drawing/image.

---

## 12. Upgrade 4 — Document Center / File Inspector

### Objective

Make File Inspector the human verification cockpit.

### Required tabs

1. Consolidated Review
2. Full Metadata
3. Raw Deterministic Extraction
4. AI Output Only

### Tab rules

- Consolidated Review may summarize but must label source lanes.
- Full Metadata must expose audit-relevant file/container metadata where available.
- Raw Deterministic Extraction must contain parser/OCR output and counts, not AI narration.
- AI Output Only must contain AI/VLM/support material and must be clearly non-governing unless promoted through review/certification.

---

## 13. Upgrade 5 — Optional OCR / Layout / Vision Lab

### Objective

Benchmark powerful document-AI tools without polluting the baseline.

### Candidate lanes

- Docling / docling-parse,
- PaddleOCR / PaddleOCR-VL,
- layout/table extraction helpers,
- Qwen/Gemma/LFM-style VLM helpers,
- drawing interpretation helpers.

### Rules

- lab output never governs truth,
- all output is labeled support,
- deterministic baseline remains primary,
- no packaging-hostile dependency enters baseline without review,
- no GPL/AGPL component enters distributable baseline without explicit legal/packaging approval.

---

## 14. Upgrade 6 — Safe Revit Bridge

### Objective

Connect Revit to SerapeumAI safely without making SerapeumAI a design-authoring product.

### Locked direction

- thin Revit add-in,
- local file-based handoff first,
- read-only MVP,
- no autonomous authoring,
- no silent model edits,
- no cloud-required path.

### MVP commands

- export selected elements,
- export selected views,
- export review package,
- reopen issue package.

### Future path

- BCF issue package,
- IFC package,
- Revit GUID mapping,
- local report round-trip,
- controlled write-back only after explicit approval.

---

## 15. Upgrade 7 — Optional Acceleration and Ecosystem Lanes

### Objective

Add power without narrowing the product.

### Support tiers

| Tier | Allowed |
|---|---|
| Baseline | llama.cpp/GGUF, SQLite, deterministic tools, local evidence |
| Optional | LM Studio, Ollama, Chroma, OCRmyPDF/Tesseract, ONNX/Windows ML |
| Workstation | TensorRT for RTX, TensorRT-LLM, AWQ/GPTQ/EXL2, advanced VLM/OCR |
| Enterprise | NIM, Milvus, OpenSearch, Keycloak, server/control plane |

### Rules

- NVIDIA improves performance but is not required.
- Containers are not baseline.
- Cloud is not baseline.
- Enterprise stack is not the desktop promise.
- Optional lanes must fail gracefully.

---

## 16. Runtime Platform Wave

### Objective

Build the future shareable runtime/distribution system.

### Required components

- `ProviderAdapter`
- `ProviderRegistry`
- `HardwareProfile`
- `ModelCatalog`
- `RecommendationEngine`
- `SessionOrchestrator`
- consent-gated runtime actions

### Distribution strategy

- bootstrap EXE,
- portable/offline bundle,
- enterprise package later.

### Non-negotiables

- no silent internet,
- no silent installs,
- no silent model downloads,
- ask before using internet,
- ask before downloading models,
- detect before provisioning.

---

## 17. Standing implementation rules

- Treat `src/**` as primary editable code.
- Touch `run.py` only when needed.
- Packaging files are sensitive and require explicit approval:
  - `SerapeumAI_Portable.spec`
  - `build_portable.ps1`
  - `build_portable.bat`
- Do not treat these as edit targets:
  - `build/**`
  - `dist/**`
  - `.serapeum/**`
  - `models/**`
  - `**/__pycache__/**`
- No dependency upgrades unless explicitly approved.
- Preserve Windows portability.
- Prefer minimal, reviewable diffs.

---

## 18. First implementation packet after this document

### Packet PP-001 — GitHub authority cleanup

Task class: release task

Objective: after this file is merged to `main`, close/delete stale GitHub planning surfaces and make `main` the only long-lived authority.

Allowed:

- close stale planning issues,
- close stale partial-runtime PRs,
- delete branches identical to `main`,
- delete partial runtime branches after confirming no unique required code remains.

Forbidden:

- no source edits,
- no packaging edits,
- no dependency edits,
- no broad runtime merge,
- no publish claim.

Exit condition:

- `main` contains this plan,
- no stale planning issue is treated as authority,
- no stale branch is treated as authority,
- future work starts from short packet branches only.

---

## 19. Short status line

Past: publish doctrine and upgrade direction consolidated.
Current: archive plan into repo, then clean GitHub authority.
Next: finish publish closure, then start post-publish Upgrade 1.


---

## 20. Isolated implementation and acceptance checkpoint — 2026-12-18

**Scope:** `task/startup-windows` only, production-code commit `601fac10837a3027a862ca698d74d92d8bcf5163`.
Main remains `239dd53e7f22c0f70d65180d1eeb5b55bb0f3877`. This checkpoint records work within this branch; it is not a merge, release, or qualification of the complete engineering assistant.

### Fixed engineering assistant boundaries

- The product is a local/offline engineer's assistant, not an autonomous engineer. The human remains responsible for the decision and its intended project stage.
- The model interprets the task, identifies relevant source evidence and an appropriate supported method, and proposes inputs. It neither supplies authoritative code text from memory nor performs authoritative calculations, certifies evidence, or decides for the engineer.
- The application controls project identity, document versions, immutable original archives, the external reference library, explicit edition selection, evidence quality, workflow state, and local review history.
- Existing deterministic, allowlisted tools execute the calculations and record inputs, method, units, outputs and audit events. The engineer reviews the result, its source and its uncertainty before adoption. A source-based provisional quantity or a stage review record is not a certified design, verified takeoff, or approval for construction.
- Use the ordinary local laptop target (16 GB RAM, 6–8 GB VRAM); open/free local components where practical. Hosted CPU tests do not establish performance or reliability on a target laptop.

### Verified acceptance matrix

| Area | Demonstrated result | Evidence |
| --- | --- | --- |
| Windows startup and independent recovery | Build, EXE smoke, synthetic project import, reopen, independent backup restoration and unchanged originals; 20 jobs, no repeat import. | [Windows run 50308908493](https://github.com/agaballah/SerapeumAI/actions/runs/50308908493) |
| Deterministic ingestion, source and retrieval | 232 tests passed; 6 skipped. Includes version-bound PDF and modern Office, structured text, exact-current retrieval/project isolation, DXF/IFC/XER revision evidence, selected-reference library, and bounded quantity workflow. | [Source run 50308908310](https://github.com/agaballah/SerapeumAI/actions/runs/50308908310) |
| Local bilingual OCR | 3 actual CPU tests passed. English/Arabic synthetic source, missing-language hold and retry. OCR is review-only; no automatic engineering quantity certification. | [OCR/source run 50308908310](https://github.com/agaballah/SerapeumAI/actions/runs/50308908310) |
| Binary Office | 2 real LibreOffice tests passed. DOC/XLS/PPT conversion, text/table/slide/converted formula, original and derivative hashes. Converted values remain review-only. | [Legacy/source run 50308908310](https://github.com/agaballah/SerapeumAI/actions/runs/50308908310) |
| Actual local-model retrieval, prior checkpoints | Qwen2.5-1.5B-Instruct Q4_K_M through CPU llama-cpp-python and mounted production chat returned a source-backed unique marker and refused without evidence. Actual selected-edition reference retrieval used LIME-77 instead of unselected BROWN-66. These were synthetic inference tests, not model selection or engineering behavior certification. | [50303319253](https://github.com/agaballah/SerapeumAI/actions/runs/50303319253), [50305582902](https://github.com/agaballah/SerapeumAI/actions/runs/50305582902) |
| Bounded quantity/review workflow | Controlled planner test: project-selected method reference, exact cited length/width/height, three deterministic unit conversions and one formula call, 30 m³ provisional, four audits, local human stage-review event stored and recovered. Stale source approval rejected. No certified facts were created. | [Source run 50308908310](https://github.com/agaballah/SerapeumAI/actions/runs/50308908310) |
| Actual model-to-quantity gate | **Not accepted.** Earlier actual Qwen proposals selected the right method but returned a placeholder field and subsequently bare values rather than structured source citations. Application withheld the quantity. Evidence-token selection was added without relaxing verification. Both subsequent actual-model attempts failed before the quantity test at initial baseline inference with Windows native error 0xc000001d (illegal instruction); exact CPU compatibility cause unconfirmed. The application-level controlled test and package recovery remain green. | [50307215404](https://github.com/agaballah/SerapeumAI/actions/runs/50307215404), [50308321481](https://github.com/agaballah/SerapeumAI/actions/runs/50308321481), [50308908480](https://github.com/agaballah/SerapeumAI/actions/runs/50308908480) (attempts 1 and 2) |

### Explicit limitations and remaining acceptance gates

1. **Runtime and model:** qualify a CPU build whose instruction set matches the host and target laptop, including clean failure reporting (a native runtime error is not a successful synthesis). Repeat the same actual model-to-evidence-token quantity test without weakening the oracle. Then qualify on the target Windows hardware and the intended model/vision roles, not merely through hosted CI. No real packaged AI inference, comprehensive model-fit benchmark or training acceptance yet. The sample Qwen is not a selected product model.
2. **Data coverage:** DWG/DGN/RVT and other unsupported proprietary or experimental formats including native MPP are archive-only holds, not parsed. DXF/IFC/XER evidence tests do not establish comprehensive drawing comprehension, verified takeoff, schedule CPM certification or all format/encoding/layout variants. Native/converted/OCR source classifications remain visible; Arabic corpus-wide accuracy, tables and vision interpretation are not certified.
3. **Professional practice and references:** project-selected edition and immutable source retrieval are proven with synthetic references. Complete applicable code-of-practice/ethics policies, role/discipline/stage/substage authority and governing edition review must be documented and qualified before general engineering decision support. User-supplied codes/standards must be properly authorized for local use; no actual corpus is bundled by this checkpoint. A selected reference does not make the text or a decision legally certified.
4. **Tools and review:** only the bounded rectangle area/room volume/concrete volume proposal route is present at this checkpoint; accepted controlled fixture is room volume. Other workflows and formulas need the same explicit inputs, applicability, source validation and acceptance gate; the app must not silently answer unsupported calculation requests with model arithmetic. Local review events are not authenticated professional signatures. Full project-role separation and workflow approval authorities are not yet qualified.
5. **Continuity:** unbound legacy page summaries/vector/graph material is excluded from governing or supporting model answers until it carries exact current source provenance. The manual independent database-and-archive restore test is not a shipped one-click backup UI, and the new calculation review UI has not been accepted on an actual engineer's laptop.
6. **Distribution:** no merge, PR, release, tag or deployment authorized by this checkpoint. Preserve verified prior work and the strict evidence gates rather than bypassing them to report a completed product.

This is the acceptance boundary, not an estimate of percentage completion. Continue from the failed runtime/model gate before broadening model-led engineering workflows.


### 20.1 Model qualification checkpoint — 2026-12-18, 18:24 Riyadh

- Kaggle account API authorization passed ([50323998361](https://github.com/agaballah/SerapeumAI/actions/runs/50323998361)). No credential is recorded here.
- Private synthetic GPU smoke [50324411142](https://github.com/agaballah/SerapeumAI/actions/runs/50324411142) was allocated two Tesla T4 cards, each 15360 MiB. It failed in dependency installation before inference. Read-only [50325139425](https://github.com/agaballah/SerapeumAI/actions/runs/50325139425) confirmed source wheel build failure of `llama-cpp-python==0.3.38`; refined [50325437441](https://github.com/agaballah/SerapeumAI/actions/runs/50325437441) independently repeated those markers but had a diagnostic regex error so exact compiler cause remains unknown. No model result, VRAM consumption measurement or GPU performance claim. Do not repeatedly submit GPU jobs without a concrete setup correction. Official CUDA 12.4 Linux wheel 0.3.37 exists ([release](https://github.com/abetlen/llama-cpp-python/releases/tag/v0.3.37-cu124)); compatibility is not demonstrated and this is only a potential test runtime alternative, not an adopted production dependency.
- User clarified the model selection objective: reuse existing engineering-tuned models rather than treat generic Qwen2.5-1.5B as production or train from scratch. Generic Qwen was only an integration baseline. Candidate discovery is not acceptance or permission to change the production model.

| Candidate | Developer-documented reuse potential | Qualification limits |
| --- | --- | --- |
| [OLMo-2-1124-7B-BuildEng](https://huggingface.co/Irfanuruchi/OLMo-2-1124-7B-BuildEng) | Apache-2.0, full merged native BF16 checkpoint, previously fine-tuned by QLoRA on approximately 48.5k rows, broad building engineering. Preferred starting candidate for further behavior tuning. | Developer's small 16-prompt quantization test had numerous truncated responses; no base comparison or independent SerapeumAI acceptance. Target quantized memory, Arabic, reference routing and tool use must be measured. |
| [Ornith-1.5-9B-BuildEng-V9](https://huggingface.co/Irfanuruchi/Ornith-1.5-9B-BuildEng-V9-GGUF) | MIT with underlying Qwen notices; text GGUF Q4_K_M 5.68 GB weights; local inference challenger. | GGUF generated from a fused 8-bit MLX base, not pristine BF16; independent engineering accuracy, multimodal capability, throughput and peak memory unverified. Find trainable checkpoint/adapter before further fine-tuning. |
| [BuildEng 1.5B](https://huggingface.co/Irfanuruchi/qwen2.5-1.5b-buildeng) | Apache-2.0 merged weights and [LoRA adapter](https://huggingface.co/Irfanuruchi/qwen2.5-1.5b-buildeng-lora); low-resource comparison on same base as control. | Synthetic simplified data, primarily structural behavior; capacity and tool/reference compliance unverified. BuildEng 3B upstream research license is not default commercial permission. |
| [Keystone AEC 35B](https://huggingface.co/constructelligence/Keystone-AEC-35B-GGUF) | Apache-2.0; developer synthetic benchmark 80/84 with its runtime (68/84 plain tool loop); useful high-resource comparator. | Approximately 20 GB GPU/unified memory; runtime-assisted results are not model-only or independently validated; not default 6–8 GB VRAM target. |

Public [BuildEng dataset](https://huggingface.co/datasets/Irfanuruchi/buildeng) lists ~145k English synthetic examples under Apache-2.0, including tagged refusal, missing inputs, adversarial pressure and unit checks. Curate rather than copy all rows; remove unsupported claims, preserve licensing/provenance, separate training from holdout. No private engineering data upload. Do not train authoritative code text into the weights. Candidate behavior acceptance must use the same fresh held-out project contexts, role/discipline/stage, reference selection and edition conflict, missing evidence, tool argument schema, exact cited input tokens, abstention and review gates; compare Arabic/English and measured peak memory on target hardware. Record per-case scores and failure category. Engineer retains final adoption. No model selected until qualified.


### 20.2 First engineering-specialized model GPU acceptance — 2026-12-18, 18:40 Riyadh

**Accepted bounded behavior/integration fixture, not production model adoption.** [GPU run 50328367114](https://github.com/agaballah/SerapeumAI/actions/runs/50328367114), isolated test commit `03790cc262c0c218c43601943c5607c188b8e6dd` against source `5a72320c11d63fd1d5d3e05fce0751c9fc781c87`. Kaggle private batch, synthetic records, actual OLMo-2-1124-7B-BuildEng checkpoint `d83a6894fb2df84fd3fc704eb7c194834a0c4db1`, native PyTorch 2.11.0+cu130/Transformers 5.20.2 FP16 split across two Tesla T4s. Driver 580.178.04. No llama-cpp source compilation. Prior run [50327164525](https://github.com/agaballah/SerapeumAI/actions/runs/50327164525) had GPU load but no captured synthesis (diagnostic [50328107401](https://github.com/agaballah/SerapeumAI/actions/runs/50328107401)). Corrected test-only adapter passed explicit input_ids/attention_mask and used documented upstream OLMo2 role-marker template because tokenizer had no chat template. This correction **did not relax any production acceptance assertions**.

- GPU direct marker NEON-27 generated and matched. Four actual generation calls, four succeeded (one direct preflight and three mounted production-workflow calls).
- Source-backed unique marker retrieved; no-evidence refusal and no extra model invocation passed.
- Selected global reference edition LIME-77 rather than unselected BROWN-66 passed.
- Model selected exact source evidence tokens for plant-room dimensions; selected reference quotation validated. Existing deterministic tools returned 30 m³ provisional TENDER quantity, four audit events. State PROPOSED, never automatic engineering approval.
- Pytest exit 0; fixture 17.91 seconds. Peak PyTorch allocated 7109.1 and 7105.7 MiB on the two T4 cards (not whole-system GPU memory and not single-GPU fit).
- Actual Transformers adapter exercised production mounted chat and existing `chat_json`/source validation/quantity workflow. The shipped llama.cpp/Windows execution path is not accepted by this result.

**Next acceptance gates:** retain the exact checkpoint and same source/evidence oracle; evaluate quantized single-GPU peak memory with 6–8 GB target, then compare shortlisted specialized candidates with held-out role/discipline/stage and tool/reference/abstention tasks (Arabic and English), using the same conditions. Qualify the local packaged runtime and offline target hardware. Fine-tune only demonstrated behavior gaps using approved synthetic/authorized data, not memorized codes. No claim of broad engineering competence or production release. No production model or dependency adoption yet.


### 20.3 Application-first project context — 2026-12-18, 18:59 Riyadh

Owner direction: defer the 6–8 GB memory optimization and focus on the application. The accepted dual-T4 BuildEng evidence is retained; no model fine-tuning or additional GPU use needed for this application packet.

- Isolated source commit `8743831263cdc893f5a32c5e305ce41932f9b443`: new project-local immutable revision history (migration 029) for role, discipline, project stage, substage, selection reason and internal conduct policy version/rules. Existing role labels are retained. No guessed default or automatic authority. This internal application policy is not an externally approved professional Code of Practice; applicable external professional-body and organization policy binding remains a separate gate.
- Expert Chat exposes Engineering context and current revision. Bounded quantities hold without saved context or with conflicting requested stage; the saved context is included in the exact model proposal request and result record. The application preserves existing source, reference and deterministic tool rules. Historical proposals cannot be approved under a changed/missing context; reject or revise remains possible. Human review remains local and provisional, not professional authorization.
- [Windows source acceptance 50331168575](https://github.com/agaballah/SerapeumAI/actions/runs/50331168575): 233 passed, six skipped; three actual OCR and two real legacy Office tests passed. Context tests exercised no-context hold, selected reference hold, stage conflict, revision/no duplicate, project isolation, proposal record and close/reopen, stale-context and stale-source approval rejection, SQLite integrity. [Package run 50331168595](https://github.com/agaballah/SerapeumAI/actions/runs/50331168595) build and smoke passed; original offline GUI recovery job still running when recorded. Separate generic-Qwen CPU [50331168672](https://github.com/agaballah/SerapeumAI/actions/runs/50331168672) again failed with native Windows 0xc000001d before source synthesis; not a context defect.
- Next native UI acceptance: select role, discipline, stage, substage and reason through the real bundled application, check the persisted row directly, reopen and independently restore the project and same context revision. No claim of that result until actual package/UI test completes. Follow with selected external professional-practice policy binding and general evidence-based work routes; no new parallel plan.


**Native UI acceptance completed 2026-12-18 19:30 Riyadh** — [run 50337619181](https://github.com/agaballah/SerapeumAI/actions/runs/50337619181), head `4ce09959ae3808a19c8456b08ae31568fadb7e62`: build, smoke, native GUI passed. Three prior native failures exposed a hidden context control, a mounted project missing its authoritative projects row, and a save control clipped below the runner display. Fixed direct context entry, missing project registration before access (preserve existing row), context refresh, and always-visible save header. Actual EXE selected Contractor/Arch/TENDER/Concept estimate and saved revision 1; same context/identity observed on reopen and independent project backup restore. All 20 sync jobs, 63 tables with integrity, original hashes and search/facts retained, no reimport. Existing source regression [50335744673](https://github.com/agaballah/SerapeumAI/actions/runs/50335744673) passed.

### 20.4 Personal-assistant scope and independent native file reading (owner direction, 2026-12-18)

SerapeumAI is a personal assistant for an individual engineer, like a junior engineer, not a company management or enterprise workflow system. Existing company procedures, software and approval authorities remain external. Minimize configuration and accept natural user tasks. The engineer reviews decisions. The earlier six workstream taxonomy is a discussion, not authority to create six products or a parallel master plan.

Read project originals without modifying them. For deliverables prefer open exchange formats (DXF, IFC, CSV, JSON, ISO-standard OOXML when appropriate) instead of writing proprietary native DWG/RVT or replacing their authoring software. No mandatory vendor SDK/software license or paid/cloud service; independently licensed open-source readers, appropriate permissions and license obligations still apply. Do not claim unsupported input or exact quantities from partial recovery. Owner explicitly requested evaluating native DWG/RVT independent readers. Candidate test only, not production dependency adoption:

- acadrust (MPL-2.0, pinned `efa49d8054bc5de81ad7d025b8f2bba7351def23`) read native DWGs and produce separate temporary open DXF; compare two MIT/Apache-2.0 CADCraft corpus paired samples (`d62336b8a369851e8a7c39465ae99afb9d23ca86`) using independent ezdxf counts, layer, units, comparable geometry. Samples originated in CADCraft; not proof of all AutoCAD drawings.
- rvt-rs Python package rvt 0.29.0 (Apache-2.0, official wheel) read an open MIT-licensed 2024 native Revit project (magnetar-io/revit-test-datasets pinned `fd755e18cec40ed016d06b082f420d796571fef1`); compare allowed reader's open-format IFC projection to paired Revit IFC export with independent IfcOpenShell counts. No proprietary API or native write, explicit warning/coverage diagnostics and unchanged source hashes. One project category comparison is not proof of measured geometry or full extraction.


**Independent reader feasibility verified 2026-12-18 19:38 Riyadh** — [Windows run 50339207321](https://github.com/agaballah/SerapeumAI/actions/runs/50339207321), head `4cf1e1fd3a330bb85b4e8978fff309a4ac8ece5e`. No Autodesk software, no commercial vendor SDK, no native write. Both jobs passed; outputs were explicitly MATCH or PARTIAL, not blanket qualification.

| Fixture | Compared evidence | Result |
| --- | --- | --- |
| CADCraft bracket DWG / paired DXF | 46/46 modelspace entity type/layer records, 36/36 comparable geometry records, units identical | MATCH |
| CADCraft floorplan DWG / paired DXF | 16/16 modelspace entity type/layer records, 15/15 comparable geometry records, units identical | MATCH |
| Real 2024 Core Interior RVT / paired Revit IFC | 15 levels, 360 walls, 256 columns, 132 doors, 80 slabs, 116 spaces, 6 windows, zero beams/roofs and one unit assignment all equal | PARTIAL: material count 87 vs 10 (reader may preserve more unassigned material records; cannot infer equivalence) |

All native input and paired oracle hashes unchanged, real RVT no unread-stream limits; library reported geometry and one diagnostic warning. Body generation includes source bounding boxes and saved meshes, so counts do not certify dimensions or quantities. The DWG paired samples were generated by CADCraft, not native AutoCAD reference exports. Both readers are promising independent, open-source candidates. For SerapeumAI integration: optional isolated native-file reader with bounded memory/time, immutable original and distinct derivative hash/provenance, raw review-only evidence, explicit unsupported/missing/partial statuses. Do not promote derived geometry/quantities into certified facts, do not follow embedded external references, do not distribute dependency binaries without checking exact license/notice requirements. Keep existing native DXF/IFC support and archive-only path when an optional reader is unavailable. New dependencies not adopted by this feasibility checkpoint.
