# Planning Consolidation Register

**Current use (2026-12-19):** strategic and historical reference only. The two MVP authorities and live branch/issue status are linked from [repository reconciliation](GITHUB_AUTHORITY_CLEANUP_PLAN.md). The two old planning branches named below are no longer remote heads; the retirement instructions are historical, not commands to run now.

## TASK-028: item-by-item disposition before the next merge

Source: [parked PR #158](https://github.com/agaballah/SerapeumAI/pull/158/files), commit `148eebb`. Seven standalone documents plus three amendments; no executable work on that branch. The dates and outcomes in its reports apply to their historical fixtures only. Keep the branch/PR as evidence; do not merge it wholesale or copy its superseded plans into root.

| Parked document or amendment | Disposition | Accepted use or remaining work |
| --- | --- | --- |
| Parked Plan Modernization | Superseded as an execution roadmap | Keep one disposition per technology and evidence-first gates. Use SDP/SEP only. Discard the dated instruction that external providers are the normal route for end users. |
| Historical Plan Knowledge Impact Reconciliation | Archive as context | Current revision comparison and explicit DXF/BOQ comparison replace the earlier assertion that neither exists. General cross-domain correlation and field inspection IR/NCR remain outside the MVP. |
| CAD Drawing Intelligence Plan | Split: bounded MVP vs future | Keep read-only native provenance, units/scale and release scope limits. Existing explicit DXF/BOQ and bounded DWG evidence counts only for covered cases. Do not promise arbitrary DWG semantics, automatic takeoff or drawing overlays. |
| Evidence Trust Integration Validation | Adopt controls, not historical pass status | Reject placeholder facts and unverified OCR-derived values at the evidence gate; show source/edition/version. Exact current artifact must pass negative tests; the parked report is not a new acceptance receipt. |
| Gold Fixture Implementation Plan | Adopt method, avoid duplicate suite | Use legal synthetic or public fixtures, pinned bytes/version, independent expected values and negative controls. Reuse PDF/XER/IFC/Office/DXF fixtures; add only missing release cases. |
| Excel Gold Fixture Validation | Archive as limited evidence | Value/cell/formula provenance for tested workbooks. No blanket formula recalculation, complex template or BOQ automation claim. |
| IFC Gold Fixture Validation | Archive as limited evidence | Source/identity/version proof on named fixtures; no IFC material takeoff guarantee. Keep negative tests for absent native dependency, partial records and revision mix-up. |
| Post-Publish Upgrade Plan amendment | Superseded as governing sequence | Fold release-blocking workspace honesty, evidence baseline and document control into the active plans. Keep advanced OCR/vision, Revit bridge and external ecosystems as separately scoped later work. |
| Runtime Platform Status amendment | Route to F04/F06/H05 and #136 | Discovery/presenter is not runtime management. Product target is a locally bundled coordinator, auto CPU/GPU routing, a useful no-model fallback and no required account. Fix the app UI independently; do not count a model test as runtime release proof. |
| Runtime Distribution Consent Matrix amendment | Keep privacy, supersede baseline provider posture | An already bundled and licensed local runtime can start as part of normal app use. Adding external software, downloading weights or sending data outside the machine remains explicit. No silent cloud fallback. |

`task/windows-launch` is **historical diagnostic evidence only**, not another implementation branch. Keep window-title, process-handle and log-trace checks where still useful. Do not transplant the legacy workflow, retire the branch or close #158 without a separate recorded disposition.

## Purpose

This register captures planning decisions preserved from stale planning branches
before those branches are retired. It keeps the useful direction without merging
the old branch structures wholesale.

`main` remains the repository authority. This document is not implementation,
does not approve implementation, and does not describe shipped behavior.

## Preserved Ideas From `docs/local-ai-planning-v0-1`

- The agent layer must start read-only, deterministic, local-first, and
  evidence-governed.
- Auto-Ingest must be a controlled scheduler over the existing
  ingest/extract/build-facts pipeline, not a new truth path.
- Auto-validation must be deterministic and policy-based.
- Allowed and blocked fact classes must be explicit before any
  auto-certification policy exists.
- Evidence anchors must be replayable so a user can return to the exact source
  location and verify the value.
- Tool registry and skill registry designs must be typed, bounded, and
  safety-gated.
- Tool and skill runs need safe trace fields that show procedure without
  exposing private reasoning.
- Runtime/context concurrency should queue jobs, preflight context, and keep
  C3+ concurrency experimental until repeatedly proven.

## Preserved Ideas From `docs/total-quality-upgrade-v3-3`

- Quality work should start with a DOC-first sequence before deeper
  implementation packets.
- A quality contract and extension matrix should be an early
  implementation-quality packet.
- Domain-specific acceptance criteria are needed for PDF, OCR, drawings,
  IFC/BIM, P6/XER, Office/registers, Document Center, facts, chat, and agent
  workflows.
- Gold fixtures need a legality policy and fixture metadata requirements.
- New dependencies, copied assets, models, fixtures, binaries, and license
  obligations need an admission checklist before entering the repository.
- The release gate must block overclaimed docs, unreviewed dependencies, unsafe
  agents, packaging drift, and unproven Windows behavior.
- Lab boundaries are required for MCP/external connectors, review swarms,
  QuantBench, and local 3D review.

## Future Packet Mapping

| Packet | Source branch | Scope | Implementation status |
|---|---|---|---|
| Auto-Ingest policy | `docs/local-ai-planning-v0-1` | Define controlled Auto-Ingest modes over the existing ingest/extract/build-facts pipeline. | Not implemented here |
| Deterministic auto-validation policy | `docs/local-ai-planning-v0-1` | Define allowed and blocked fact classes plus deterministic promotion rules. | Not implemented here |
| Evidence anchor schema | `docs/local-ai-planning-v0-1` | Define replayable source anchors for candidate and validated facts. | Not implemented here |
| Safe trace schema | `docs/local-ai-planning-v0-1` | Define procedural trace fields for tool and skill runs. | Not implemented here |
| Total Quality packet sequence | `docs/total-quality-upgrade-v3-3` | Preserve the DOC-first and quality-packet ordering for future work. | Not implemented here |
| Domain acceptance criteria | `docs/total-quality-upgrade-v3-3` | Preserve quality pass criteria by domain and workflow surface. | Not implemented here |
| Gold fixture policy | `docs/total-quality-upgrade-v3-3` | Define fixture legality, metadata, and expected-output rules. | Not implemented here |
| Dependency/license checklist | `docs/total-quality-upgrade-v3-3` | Define admission review fields for dependencies, assets, fixtures, and binaries. | Not implemented here |
| Release gate policy | `docs/total-quality-upgrade-v3-3` | Define release blockers for docs, dependencies, agents, packaging, and Windows proof. | Not implemented here |
| Lab boundary policy | `docs/total-quality-upgrade-v3-3` | Define disabled-by-default boundaries for MCP, external connectors, review swarms, QuantBench, and local 3D review. | Not implemented here |

## Branch Retirement Rule

Delete `origin/docs/local-ai-planning-v0-1` only after Auto-Ingest,
auto-validation, evidence-anchor, and safe-trace ideas are captured or mapped to
issues.

Delete `origin/docs/total-quality-upgrade-v3-3` only after packet sequence,
acceptance criteria, fixture policy, dependency checklist, and release gate
ideas are captured or mapped to issues.

This file is intended to satisfy the captured-in-main requirement for
high-level planning. Individual implementation packets still need their own
issues, branches, scopes, proofs, and review.
