# Clean offline Windows acceptance

**Current MVP status: honest partial-support scope accepted by owner; final release still pending.** The full [hosted Windows installed runtime and quantity/restore proof](https://github.com/agaballah/SerapeumAI/actions/runs/51055882748) passed with actual local CPU inference, exact source, four tool calls and stage review; it does not prove a physically clean disconnected user machine. A historic v0.3 colleague test is not current acceptance. The historical frozen v0.3 workflow and its package are separate from this gate. Do not dispatch the historical workflow or rebuild an EXE just to refresh documentation.

## Entry conditions

- The [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md) identifies the exact candidate, accepted GUI proof and permission to run the controlled trial. This is a last-stage trial and not authorized by a successful hosted job. Verify all app-owned prerequisites first.
- Pin source commit, exact setup or portable/companion assets, hashes and dependency/license disposition. Do not mix assets from different runs or tags.
- Use a disposable clean 64-bit Windows 10/11 installation without developer Python, Git, global Tesseract, or a preconfigured provider. Use a standard user, disconnected network, and a separate backup destination. For the full offline kit, confirm the authorized runtime and model are supplied by the exact offline bundle (embedded in the earlier kit; selected 9B profile as a verified local companion beside setup); record exact identity/digests and current disposition separately. If either is absent, record FAIL for the model gate instead of installing a separate provider.
- Use synthetic files for install regression only and genuine, permissioned files with frozen independent expected engineering results for final engineer tasks. Do not upload project evidence to public CI or support records.

For the next selected 9B candidate, record actual available RAM before launch, peak whole-machine RAM, startup time, request-to-reviewed-result time and any review-only/low-memory state. The source-host qualified candidate supports the exact selected model on the single RTX 4060 8GB Vulkan profile (b13494, direct I/O, auto offload, 8192 context, one slot, 6 GiB free RAM and 6800 MiB free dedicated VRAM); source-host EV566 passed all three strict witnesses. The installed candidate must independently verify actual GPU device, all 33/33 layers, DIO (no buffered fallback) and resource monitoring. CPU fallback uses `-ngl 0 -c 8192 -t 4 --reasoning off` and retains 11 GiB available minimum. The 11 GiB available guard is derived conservatively from the prior hosted 9.04 GiB process peak, not a general hardware claim. An idle-machine low-memory hold is a real F06/live-model FAIL, never a successful model task. An 11 GiB available-memory threshold is a startup gate, not a performance pass; use the actual target laptop and record its GPU/VRAM even when the coordinator uses CPU.

The hosted installer proof covers occupied-target refusal and narrowly scoped uninstall, not full teardown or a clean device. Internal candidate payload remains by design.

## Private one-build preparation (not yet executed)

Do not run the build until the owner approves the actual machine and safe time. The repository is public; the existing hosted workflow intentionally uploads sanitized evidence only. Never upload the setup, model, source archive or private source data as a public artifact.

The private builder reuses the exact source-only gated distribution workflow, never a duplicate recipe. It requires a dedicated clean checkout on an authorized drive with a new disposable Python 3.12.10 x64 virtual environment and existing VS2022 C++/CMake, SWIG 4.3.1, 7-Zip, NSIS 3.11, rustup (pinned DWG Rust 1.91.1), Git and PowerShell 7. Build-time acquisition is permitted only for exact pinned dependencies after authorization; installation and engineer use are offline. A conservative **80 GiB free on the same drive** for checkout/build staging/source archives/owner kit is a planning floor, not measured peak space. Check other active work and do not interrupt Hermes.

Read-only preflight (no file write, install or model launch):
```powershell
pwsh -NoProfile -File scripts/private_windows_build_preflight.ps1 -WorkParent "<authorized existing build parent>" -ModelPath "<existing exact selected model if available>"
```
Use the same current branch commit and SHA of the exact workflow. In the authorized disposable source/build environment, after preflight, the following is the one gated command; do not execute merely to inspect:
```powershell
& "<private-venv>\Scripts\python.exe" scripts/private_windows_candidate.py --work "<new private work folder>" --expected-commit "<exact reviewed public development commit>" --workflow-sha256 "<exact reviewed workflow SHA256>" --selected-model "<existing exact Qwen3.5-9B GGUF, if supplied>" --confirm-private-build
```
Omit `--selected-model` if the owner explicitly authorizes the one pinned model acquisition as part of build. The wrapper executes the existing gated recipe once, stages native helper paths/receipts, checks source and installed parity, assembles an owner-only not-released kit with setup EXE, exact companion model, all corresponding-source archives and manifest. A failure stops the build; do not rebuild without diagnosing and authorizing a new candidate. The adapter is source-qualified structurally only until actual Windows execution.

Before the private build and before loading the selected model, check available RAM while idle. Background workloads must not be interrupted automatically. If neither the qualified Vulkan path (6 GiB RAM and 6800 MiB dedicated VRAM) nor CPU path (11 GiB RAM) is eligible after the owner frees memory, leave model-backed work held and record F06 failure; do not lower the guard or substitute Atomic/Qwen4/remote provider. Actual clean Windows verification is a separate step below.

## Checks

| Order | Verify |
| --- | --- |
| 1. Install and launch | Verify the offline kit hash; install for the current user; start without requiring global tools, external provider or a network login. Record local-assistant readiness or its exact HOLD; do not treat an app+OCR-only installation as full kit success. Record Windows build, resolution/scaling and package identity. |
| 2. Workspace | Open a copy of the project. Preserve original paths and compare hashes. Check Working and Deliverables are distinct and excluded as automatic intake sources. Disclose each unreadable source; wait for the intake gate and configure the role and stage before engineering work. Check first-use context is saved once per project and switching preserves the correct project context. Verify progress and actual accuracy separately. Open and close Inspector; its contents and controls must fit without obscuring normal work. |
| 3. Evidence and OCR | Read an ordinary PDF and a known Arabic/English scan with available local OCR. Open exact original/version, record correct source location, retain review-only classification where appropriate. Verify protected local reader operation and explicit failed-manifest/reader holds; note incomplete legacy DOC/PPT, scanned/outlined text and other remaining source limits without treating a hold as a passing positive case. For an approved native DWG case, verify required evidence and original digest; if isolation cannot start, verify the affected file is held with no unrestricted fallback. |
| 4. Work and review | Execute one authorized supported case through result, source, method and user decision. A draft belongs in Working; a reviewed dossier belongs in Deliverables. Reference claims need exact editions and evidence. A stage review is not construction sign-off. Record any blocked/missing/model path rather than inventing a result. |
| 5. Real local coordinator | Disconnect networking; ensure no global provider is running and no account is configured. From the actual application, submit the approved fixture request and compare the result against the independent expected quantity. Require a recorded local model session, exact source/revision, deterministic tool execution and review-only decision. A fixed response, mocked selector, arithmetic-only run, skip or low-memory hold does not count. Run strict actual selected model source acceptance on the authorized exact assets and genuine original fixtures (below), then the live installed model engineering smoke and independent engineer tasks. Temporarily make the local model unavailable in this disposable test and confirm the affected request visibly holds rather than switching to the internet or inventing an answer. If the candidate does not supply the approved local runtime and model as part of its offline setup, record FAIL rather than installing a provider manually to pass the gate. |
| 6. Reopen and restore | Verify the result and review after reopening; for the disposable trial only, close and displace the test project into a preserved alternate folder, then restore the backup to the recorded original now-empty path (relocation/overwrite refused) and verify exact sources/output without replay. Confirm no original file changed. Export privacy-safe diagnostics outside the project, check reader/hold/fact states, local-assistant status and that no source names, content or raw logs are present. Switch between two projects: use the same installation reference library while each project retains its own context and pins. |
| 7. Decision | Save actual observations and expected results under the exact candidate in the execution plan. Clean-machine PASS is not a release or user/product acceptance by itself. |

## Strict real selected model source acceptance witness

Use the exact staged app-owned `managed_runtime` with selected Qwen3.5-9B GGUF SHA-256 `cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13` and verified notices/exact CPU or qualified Vulkan runtime. Do not use Hermes, Qwen4, an external endpoint or mocked model. Before the final build if the exact authorized source-host payload is safely available, otherwise during the final private candidate validation, run:
```powershell
$env:SERAPEUM_REQUIRE_LIVE_COORDINATOR='1'
$env:SERAPEUM_SELECTED_RUNTIME_ROOT='<exact staged installation root>'
$env:SERAPEUM_SELECTED_OCR_ROOT='<exact staged app-local optional_tools/tesseract directory>'
$env:SERAPEUM_PUBLIC_MODEL_DOCX='<authorized original CE-QUAL-W2 DOCX SHA 8bcbc9c9c282cb7467935f8095d4ec1bde5a26e7eb46569dd6f4b7f8edabc121>'
$env:SERAPEUM_LIVE_RECOVERY_PPTX='<authorized original MARAD PPTX SHA e967f6cf367f2f41c762555abd65f5bf5da6e0bce73d135425bddd4f096311b1>'
$env:SERAPEUM_LIVE_BRUSHY_DIR='<authorized original Brushy plans/spec PDFs>'
$env:SERAPEUM_LIVE_BRUSHY_ORACLE='<independent EV556 oracle JSON SHA 7254754305177e53b92c1ea525ddd8f3482248637d41832b223622e7297dd8d9>'
& "<private-venv>\Scripts\python.exe" -m pytest -q -s src/tests/test_real_managed_coordinator.py
```
Expected actual source witnesses: 10 m exact native DOCX source citation; valid strict eligible picture-custody recovery (40 native occurrences/8 media, no visual truth) and unsupported request refusal; real model-selected partial drawing/issuer comparison with all 22 independently checked issuer rows, current source, editable draft and non-payable/review-only result. The recovery witness intentionally tests a controlled legacy source missing its appender, using genuine original bytes and actual protected recovery. Strict mode must FAIL for missing asset, low-memory nonexecution, wrong selection or task result. These are real model/source integration witnesses but not the separate five new real engineer acceptance tasks. The installed existing GUI smoke must also execute actual selected model U03 quantity 30 m³ with the four expected tool calls and source/reopen/restore; a synthetic smoke is not a replacement for independent engineer trial.

## Installed native partial reader checks (same installer, no rebuild)

During the actual clean offline test, use one disposable installation from the exact owner-only kit. Use authorized local copies of the pinned historical native fixture originals, prepared before disconnecting (existing `scripts/native_readers/prepare_fixtures.py` for DWG/RVT/DGN and `scripts/native_readers/mpp/prepare_fixtures.py`; do not include them as distributed files). The installed app must open each exact DWG, RVT, RFA and MPP, inspect scoped native/derivative values and original SHA, preserve explicit unsupported data and produce AppContainer isolation receipts. Also check the separate native DGN and IFC scoped sources. A missing helper, unavailable source field, false complete status or unrestricted fallback is a failure for the claimed source scope. Verify backup/reopen and changed original refusal. The existing automated GUI harness can use `SERAPEUM_NATIVE_GUI_FIXTURES` and `SERAPEUM_MPP_GUI_FIXTURES` with the **same** disposable installed candidate; these native-only lanes intentionally hold the model during independent reader persistence tests (do not mistake them for the live model test), and restore its exact file after the lane. Do not dispatch the old native-reader or MPP installer workflows. The model-backed GUI smoke is separate on this same candidate.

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
