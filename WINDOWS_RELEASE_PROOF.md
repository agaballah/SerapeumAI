# Windows Release Proof Kit

## Evidence and release boundary

The [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md) is the source of truth for the current candidate. A GitHub Windows runner is development evidence, not a clean offline engineer laptop, a user pilot, or redistribution approval. No current MVP installer is cleared for delivery.

- **Project intake:** One mounted project, visible per-file status, and a ready gate before project chat. Record empty, unsupported, corrupt and native-readable cases. A named source changed on disk must hold its affected request without using the previous version; this does not prove all implicit dependencies are detected.
- **Project and installation storage:** Confirm A → B → A with separate databases and role, discipline, stage and code pins; the single installation reference library remains physically the same. Verify a shared item is not reimported. A project backup does not carry the shared library or model.
- **Review and recovery:** The same candidate must produce its intended exact-source review and retain its separate Working and Deliverables folders, source bytes, and review data through independent GUI restoration. Technical evidence and accepted stage review do not authorize construction.
- **Distribution:** Reconcile the exact embedded versions, binary hashes and notices. No approval to use a replacement PDF reader by default, resolve outstanding distribution rights by inference, or ship a kit.

## Dashboard honesty
- Human Certified must not show `GOLDEN` when the count is zero.
- System Validated must not show `TRUSTED` when the count is zero.
- P6 quality must surface a limitation when float data is missing and critical path is therefore unknown.

## File Inspector semantics
- Tab 1: Consolidated Review
- Tab 2: Full Metadata
- Tab 3: Raw Deterministic Extraction
- Tab 4: AI Output Only

## Expert Chat
- Positive sourced answer when grounded project material exists.
- Refuse when required current evidence, an applicable adopted method, or mandatory engineering context is missing; keep independent supported work available.
- project-only retrieval on the mounted answer path.
- main visible response is answer-first.
- evidence stays behind the optional **Show Evidence** surface.
- Live chat history resets when the active project closes or changes. Project-owned saved reviews are checked separately after reopening.

## Facts review
- Facts page remains the mounted review workspace.
- Certify and Reject remain meaningful and evidence-informed.

## P6 truth
- predecessor / successor logic must be preserved.
- float and critical-path output must be materially correct when source float exists.
- if source float is absent, the limitation must be surfaced honestly.

## Packaging and runtime parity
Build with the repository’s maintained [PowerShell script](build_portable.ps1) and [PyInstaller specification](SerapeumAI_Portable.spec), then verify the exact ZIP and executable identities from the build receipt. Keep the bundle intact; a copied EXE alone is not the kit. The frozen app includes Python. Record any supplied app-local OCR assets and what happens when they are absent. No mandatory provider account; optional configured local model workflows and the automatic embedded runtime target are distinct. The same package must preserve:
- Model-independent document intake and inspection, with honest local-runtime status
- dashboard honesty
- project-only retrieval
- Facts-page review behavior
- File Inspector semantics
- answer-first Expert Chat behavior
- Show Evidence behind-the-scenes evidence view


## Clean shutdown
- Red-X close should internally close the project before destroying the app window.
- Closing the app should end the live session cleanly.
- No continued page analysis after the window is destroyed.
- No repeated Tk callback errors after close.

## Schedule interaction
- Clicking a schedule/Gantt bar must not crash.
- If linked schedule facts exist, they should be shown.
- If they do not exist, the app must degrade gracefully and say so honestly.


## Interactive responsiveness
- Interactive chat should stay responsive even when background ingest/extract work exists.
- Background backlog should yield to active chat use in the mounted workflow.


## Interactive priority over backlog
- While Expert Chat is active, background backlog should yield instead of effectively stalling the chat experience.
- Low-VRAM backoff loops from background work should not dominate the user-facing chat session.


- Mounted chat history resets when the active project closes or changes.
