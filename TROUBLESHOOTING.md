# Troubleshooting

**Current candidate restriction:** The earlier clipped Technical Inspector issue was corrected and the EV132 hosted Windows package passed its exact Inspector lane. If clipping recurs on another display, record the observed resolution/scaling; it is not a model or OCR problem. Do not use a previous release as a workaround for qualifying the MVP. Record resolution/scaling and keep the exact run evidence in the [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md).

This guide covers common local runtime and release-candidate observations.

## Cannot find or start the application

Use the candidate shortcut in the desktop/Start menu, or run `SerapeumAI.exe` inside the exact install folder shown by setup (usually below `%LOCALAPPDATA%\SerapeumAI`). Do not run setup again as a launcher. The next selected-model kit must have its exact GGUF companion beside setup; leave the files together. See [Installation](INSTALL.md) for hash and memory checks. If setup failed or files are missing, report that rather than installing dependencies yourself.

## Runtime is not ready

For the full managed offline test kit, check the **Local assistant** indicator. If it reports unavailable/review mode, the app did not verify or start its supplied local runtime/model. Do not connect a cloud account, start LM Studio/Ollama or download a substitute model. Continue supported document review and report the exact status, candidate receipt, and whether the app-local files were changed. A missing runtime needed for an approved trial is an installer failure. The older explicit-provider diagnostic lane is for developers only; third-party provider setup must not satisfy the full offline kit gate.

If a result says **Re-review required**, use the exact older source for audit, not as a current result. Sync the changed source, check project context and selected editions/method, and make a new request. **Recheck current evidence** verifies the saved record without rerunning the model. A possible source discrepancy can be saved only as an unissued clarification to Working; it is not an approved Deliverable.

## Memory and performance

The selected development profile is Qwen3.5-9B Q4_K_M using the app-owned CPU runtime. It needs at least 11 GiB available RAM before startup. The earlier authorized trial's small profile is separate. Check the candidate receipt; the app shows ready or review mode and why. Close unrelated applications and restart to retry if memory is low. Do not connect a provider, switch models, or change hardware settings to force a pass. Whole-machine performance on the intended engineer laptop still requires acceptance.

## Intake does not finish or facts need review

Click **Intake** and inspect the particular file states. **Building facts** is downstream processing, not a new extraction. **Fact review required** means extraction may have succeeded but the facts are not ready. A partial-only project permits **Review a source**, not an ordinary unrestricted answer. If the screen is unresponsive or repeatedly opens a modal, note the last visible action and time; do not repeatedly restart or reinstall to make the symptom disappear. Use the privacy-safe report in [Support](SUPPORT.md) if the project opens.

## Incomplete readings or unavailable isolation

If a native reader reports archive-only, a hold, or isolated reader startup failure, preserve the original and review the File Inspector receipt. It may still provide read-only native or derived evidence; missing data is not proof of absence. Retry only after addressing the displayed problem with an approved candidate. Do not run untrusted files through a manually configured helper or bypass isolation.

Current frozen legacy Office conversion is deliberately held. Current source captures DOC main-story text, fields and header/footer stories natively; layout and interpreted tables remain held. PPT slides remain held; XLS saved cells may still be available. Do not install an external converter to bypass this hold. Where authorized, provide a separately identified modern source/export; retain the original.

## Missing OCR/PDF tools

The selected offline candidate is intended to contain local OCR and its English/Arabic language data, and the PDFium reader inside the app. A missing asset in an approved full kit is a distribution failure, not an instruction to install a global dependency or download something while offline. Verify recognition against the actual document; use review-only state if the reader cannot provide usable evidence.

## Shutdown observations

The current packaged smoke proof showed clean shutdown with no Tk post-destroy noise in the supplied tail. If you see shutdown noise, record:

- exact steps;
- sanitized visible error or privacy-safe report; no raw terminal/log tail with private data;
- whether background jobs were running;
- whether a project was open.
