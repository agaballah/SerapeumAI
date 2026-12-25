# Clean offline Windows acceptance

**Current MVP status: pending.** The full [hosted Windows installed runtime and quantity/restore proof](https://github.com/agaballah/SerapeumAI/actions/runs/51055882748) passed with actual local CPU inference, exact source, four tool calls and stage review; it does not prove a physically clean disconnected user machine. A historic v0.3 colleague test is not current acceptance. The historical frozen v0.3 workflow and its package are separate from this gate. Do not dispatch the historical workflow or rebuild an EXE just to refresh documentation.

## Entry conditions

- The [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md) identifies the exact candidate, accepted GUI proof and permission to run the controlled trial. This is a last-stage trial and not authorized by a successful hosted job. Verify all app-owned prerequisites first.
- Pin source commit, exact setup or portable/companion assets, hashes and dependency/license disposition. Do not mix assets from different runs or tags.
- Use a disposable clean 64-bit Windows 10/11 installation without developer Python, Git, global Tesseract, or a preconfigured provider. Use a standard user, disconnected network, and a separate backup destination. For the full offline kit, confirm the authorized runtime and model are supplied by the exact offline bundle (embedded in the earlier kit; selected 9B profile as a verified local companion beside setup); record exact identity/digests and current disposition separately. If either is absent, record FAIL for the model gate instead of installing a separate provider.
- Use synthetic files for install regression only and genuine, permissioned files with frozen independent expected engineering results for final engineer tasks. Do not upload project evidence to public CI or support records.

For the next selected 9B candidate, record actual available RAM before launch, peak whole-machine RAM, startup time, request-to-reviewed-result time and any review-only/low-memory state. An 11 GiB available-memory threshold is a startup gate, not a performance pass; use the actual target laptop and record its GPU/VRAM even when the coordinator uses CPU.

The hosted installer proof covers occupied-target refusal and narrowly scoped uninstall, not full teardown or a clean device. Internal candidate payload remains by design.

## Checks

| Order | Verify |
| --- | --- |
| 1. Install and launch | Verify the offline kit hash; install for the current user; start without requiring global tools, external provider or a network login. Record local-assistant readiness or its exact HOLD; do not treat an app+OCR-only installation as full kit success. Record Windows build, resolution/scaling and package identity. |
| 2. Workspace | Open a copy of the project. Preserve original paths and compare hashes. Check Working and Deliverables are distinct and excluded as automatic intake sources. Disclose each unreadable source; wait for the intake gate and configure the role and stage before engineering work. Check first-use context is saved once per project and switching preserves the correct project context. Verify progress and actual accuracy separately. Open and close Inspector; its contents and controls must fit without obscuring normal work. |
| 3. Evidence and OCR | Read an ordinary PDF and a known Arabic/English scan with available local OCR. Open exact original/version, record correct source location, retain review-only classification where appropriate. Verify protected local reader operation and explicit failed-manifest/reader holds; note incomplete legacy DOC/PPT, scanned/outlined text and other remaining source limits without treating a hold as a passing positive case. For an approved native DWG case, verify required evidence and original digest; if isolation cannot start, verify the affected file is held with no unrestricted fallback. |
| 4. Work and review | Execute one authorized supported case through result, source, method and user decision. A draft belongs in Working; a reviewed dossier belongs in Deliverables. Reference claims need exact editions and evidence. A stage review is not construction sign-off. Record any blocked/missing/model path rather than inventing a result. |
| 5. Real local coordinator | Disconnect networking; ensure no global provider is running and no account is configured. From the actual application, submit the approved fixture request and compare the result against the independent expected quantity. Require a recorded local model session, exact source/revision, deterministic tool execution and review-only decision. A fixed response or arithmetic-only run does not count. Temporarily make the local model unavailable in this disposable test and confirm the affected request visibly holds rather than switching to the internet or inventing an answer. If the candidate does not supply the approved local runtime and model as part of its offline setup, record FAIL rather than installing a provider manually to pass the gate. |
| 6. Reopen and restore | Verify the result and review after reopening; for the disposable trial only, close and displace the test project into a preserved alternate folder, then restore the backup to the recorded original now-empty path (relocation/overwrite refused) and verify exact sources/output without replay. Confirm no original file changed. Export privacy-safe diagnostics outside the project, check reader/hold/fact states, local-assistant status and that no source names, content or raw logs are present. Switch between two projects: use the same installation reference library while each project retains its own context and pins. |
| 7. Decision | Save actual observations and expected results under the exact candidate in the execution plan. Clean-machine PASS is not a release or user/product acceptance by itself. |

## Record one verdict per check

Copy this record into the approved trial report. Use synthetic filenames or case IDs; keep any logs and private project evidence in the authorized workspace.

```text
Candidate commit / installer SHA-256:
Windows version / Windows user type / display scaling:
Initial state: network disconnected; no global OCR, Python or provider:
Local model/runtime identifier and digests (or NOT SUPPLIED):
Installed RAM / free at startup / GPU-VRAM / observed peak whole-machine RAM:
Launch and task timings / local assistant readiness or exact hold:
Approved fixture ID / independent expected result and units:
01 install | 02 intake | 03 OCR | 04 review | 05 local coordinator | 06 restore:
For each: PASS / FAIL / NOT RUN, observed behavior, exact evidence ID.
First blocking failure and next action:
```

PASS for any hosted Actions job may be listed as supporting evidence only. It cannot fill in a clean-machine PASS. The separate [five-task first engineer trial](docs/ENGINEER_QUICKSTART.md#5-first-engineer-trial-prepared-not-yet-run) is not recorded as part of this checklist.

The older v0.3 harness, asset checksum expectations and archived release reports are available from its [tag](https://github.com/agaballah/SerapeumAI/releases/tag/v0.3-colleague-test) and [repository reconciliation](docs/internal/GITHUB_AUTHORITY_CLEANUP_PLAN.md). Keep the legacy diagnostics as evidence, not as directions to publish that build again.
