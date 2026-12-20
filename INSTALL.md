# Install and run SerapeumAI

**No current MVP trial installer has been approved for delivery.** Hosted Windows verified [project switching, selected-source review, and independent project recovery](https://github.com/agaballah/SerapeumAI/actions/runs/50644740749/job/156273898945). This is not acceptance on a clean offline engineer laptop or distribution approval. See the [current execution gate](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md). [Historical packages](RELEASE_NOTES.md) are not substitutes.

## When a verified Windows trial is cleared

1. Use the exact artifact and checksum named in its trial receipt. For a portable ZIP, extract the whole folder and keep `_internal` and companion folders beside `SerapeumAI.exe`. A detached EXE is not the portable kit. For the per-user installer, keep the complete approved offline kit together.
2. Start on a supported Windows test installation, preferably a disposable VM first. The frozen app contains Python; do not install Python separately just to start it. If present in the approved kit, the app-local Tesseract option supplies English and Arabic OCR without a separate installer, Internet download or machine-wide PATH changes. Validate OCR on an actual document; installation alone does not prove recognition.
3. Open a disposable project folder with copies of authorized originals. Review the intake results and set Project Context before engineering work. Do not use the only copy of a live project. Confirm that the originals remain in place, the candidate separates Working from Deliverables, and Inspector is readable but not needed for ordinary tasks. Keep reviewed stage records separate from any approval for construction.
4. Test one source-to-reviewed-output workflow, then close and reopen; verify an independent backup restores into a separate folder. The backup is not a backup of the global reference library or local model.
5. The app can ingest and inspect without a model. Model-backed work requires the supported and configured local provider/model. Use approved local assets; if unavailable, stop the affected model-backed task, not all document work. The old release's prerequisites are not proof for this candidate.

The [hosted isolated installer proof](https://github.com/agaballah/SerapeumAI/actions/runs/50646112839/job/156278310401) verifies refusal over an occupied folder and a scoped uninstall that preserves project files and app state. The candidate does not perform a full cleanup: it deliberately retains internal components and project data. No installer is cleared for redistribution.

## Source development

Use the [developer test bootstrap](docs/internal/DEVELOPER_TEST_BOOTSTRAP.md) and candidate workflow dependency lane for the checkout. `python run.py` from the repository root starts the source app once its dependencies are installed; it neither builds nor approves an EXE. Development setup is not a trial instruction.

For missing tools, display scaling or runtime diagnostics, see [Troubleshooting](TROUBLESHOOTING.md). The offline kit is the MVP target; a network-assisted installer is a later option, not a prerequisite.
