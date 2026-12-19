# Repository authority and reconciliation

**Checkpoint:** 19 December 2026, KSA. **Decision:** documentation reconciliation only; no new EXE build, branch merge, release, or branch deletion. This register points to the two governing plans; it is not a third plan.

## Which record to use

| Question | Authority |
| --- | --- |
| What does the personal-engineer product need and what counts as accepted? | [Development plan (SDP-001)](SERAPEUMAI_DEVELOPMENT_PLAN.md) |
| What is the current packet, blocker, evidence, and next action? | [Execution plan (SEP-001)](SERAPEUMAI_EXECUTION_PLAN.md) |
| How is a controlled trial run? | [Install](../../INSTALL.md), [clean offline validation](../../CLEAN_MACHINE_README.md), and [exact Windows proof](../../WINDOWS_RELEASE_PROOF.md) |
| What has previously shipped? | [Tagged releases](https://github.com/agaballah/SerapeumAI/releases) and [release index](../../RELEASE_NOTES.md); old packages are not this MVP |
| What should later work reuse? | [Planning consolidation](PLANNING_CONSOLIDATION_REGISTER.md), the [post-publish archive](POST_PUBLISH_UPGRADE_PLAN.md), and source/test receipts. These do not schedule implementation. |

## All four remote branches

Counts are from `git rev-list --left-right --count origin/main...<branch>` at the source heads below, before this docs-only change.

| Branch at review | Behind / ahead of `main` | Tracked paths | Decision |
| --- | --- | ---: | --- |
| `main` · `239dd53e7f22c0f70d65180d1eeb5b55bb0f3877` | 0 / 0 | 521 | Durable default/historical release baseline. No changes or merge in this review. |
| `task/startup-windows` · `f003df57da8d42ebe62b1acaef70458a594717f1` | 0 / 218 | 627 | Only active MVP implementation branch. 177 paths differ from main. These plans and candidate proof apply here, not to old downloads. |
| `task/task-028-parked-plan-modernization` · `148eebb2beec974d7269699611429c0dee74674d` | 36 / 3 | 434 | [#158](https://github.com/agaballah/SerapeumAI/pull/158), 10 docs, no implementation. Preserve historical CAD, fixture, quality and runtime controls as references. Do not merge this older branch wholesale or describe its assumptions as today's evidence. |
| `task/windows-launch` · `f979111a4b29580dd8200e95bad4049aee5fcacd` | 0 / 2 | 521 | Two unique commits affect only the legacy clean-machine workflow. Retain process-handle, window-title and log trace ideas if a relevant launch fault recurs. This branch is not an alternative product build and is not evidence that the current Inspector renders correctly. |

The earlier cleanup plan referred to retired planning, presenter, and audit branches. None of those names is a live remote branch now. The present four are retained; no auto-retirement.

## GitHub backlog and historical records

Inventory before reconciliation: **75 issues (73 closed, 2 open)** and **85 PRs (84 closed, 1 open)**; GitHub's combined issues endpoint returns all 160 records, including PRs. All issue bodies and 224 comments across 49 commented issue records were retrieved; open items and governing historical dispositions were checked against the branch history. Three release tags are historical packages. Closed packets were left intact.

| Record | Verified reconciliation |
| --- | --- |
| [#151](https://github.com/agaballah/SerapeumAI/issues/151) / [#157](https://github.com/agaballah/SerapeumAI/pull/157) | Read-only presenter and focused tests landed at `579fc7b9f083502badfb1a1fce4bdddd5539e5cc`. Seven focused tests were reported in the merged PR. Narrow scope complete: no wizard UI, model recommendation, install or benchmark implied. |
| [#136](https://github.com/agaballah/SerapeumAI/issues/136) | Keep open as future runtime/hardware umbrella. Read-only presenter and provider baseline are not the full wizard. No custom-model training, hardware benchmarking or automatic provisioning in this MVP gate. |
| [#158](https://github.com/agaballah/SerapeumAI/pull/158) | Keep open, planning reference only. Useful acceptance techniques are mapped in the consolidation register. No merge, activation or reader/model adoption. |
| #6, #24, #138; #125/#126, #129 and #135 | Earlier master/backlog and first-publish controls were superseded or closed. Preserve as historical decisions, not live MVP authority. |
| Other closed records | Preserve implementation/quality receipts. Earlier runtime, truth paths, packaging, agent contracts and P6 fixes are bounded to their own commits; do not reopen or restamp them due to this review. |

## What the review covered

Tracked inventories for all branches; unique branch commits and affected paths; root user docs; internal plan and policy documents, including all seven unique TASK-028 planning/validation files; quality/release evidence index; startup, installer and clean-machine workflows; relevant project intake, review/export, and Windows acceptance sources and receipts. The path inventory is not a line-by-line acceptance of every application module, test fixture or binary. Past proof records retain their dates and scope.

## Next gate

The [exact Windows run 50512334739](https://github.com/agaballah/SerapeumAI/actions/runs/50512334739) is **not a trial approval**. Build and smoke passed; the offline UI lane failed before mounted-folder proof because the open Inspector was clipped. Follow SEP-001: reconcile and verify the doc checkpoint first, then address the actual viewport defect and rerun the bounded UI gate on the isolated branch before preparing a trial package. A hosted pass is separate from clean offline user validation and redistribution clearance.
