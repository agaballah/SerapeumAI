# Troubleshooting

**Current candidate restriction:** The earlier clipped Technical Inspector issue was corrected and the EV132 hosted Windows package passed its exact Inspector lane. If clipping recurs on another display, record the observed resolution/scaling; it is not a model or OCR problem. Do not use a previous release as a workaround for qualifying the MVP. Record resolution/scaling and keep the exact run evidence in the [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md).

This guide covers common local runtime and release-candidate observations.

## Runtime is not ready

For the full managed offline test kit, check the **Local assistant** indicator. If it reports unavailable/review mode, the app did not verify or start its supplied local runtime/model. Do not connect a cloud account, start LM Studio/Ollama or download a substitute model. Continue supported document review and report the exact status, candidate receipt, and whether the app-local files were changed. A missing runtime needed for an approved trial is an installer failure. The older explicit-provider diagnostic lane is for developers only; third-party provider setup must not satisfy the full offline kit gate.

If a result says **Re-review required**, use the exact older source for audit, not as a current result. Sync the changed source, check project context and selected editions/method, and make a new request. **Recheck current evidence** verifies the saved record without rerunning the model. A possible source discrepancy can be saved only as an unissued clarification to Working; it is not an approved Deliverable.

## Memory and performance

The selected development profile is Qwen3.5-9B Q4_K_M using the app-owned CPU runtime. It needs at least 11 GiB available RAM before startup. The earlier authorized trial's small profile is separate. Check the candidate receipt; the app shows ready or review mode and why. Close unrelated applications and restart to retry if memory is low. Do not connect a provider, switch models, or change hardware settings to force a pass. Whole-machine performance on the intended engineer laptop still requires acceptance.

## Incomplete readings or unavailable isolation

If a native reader reports archive-only, a hold, or isolated reader startup failure, preserve the original and review the File Inspector receipt. It may still provide read-only native or derived evidence; missing data is not proof of absence. Retry only after addressing the displayed problem with an approved candidate. Do not run untrusted files through a manually configured helper or bypass isolation.

## Missing OCR/PDF tools

The selected offline candidate is intended to contain local OCR and its English/Arabic language data, and the PDFium reader inside the app. A missing asset in an approved full kit is a distribution failure, not an instruction to install a global dependency or download something while offline. Verify recognition against the actual document; use review-only state if the reader cannot provide usable evidence.

## Shutdown observations

The current packaged smoke proof showed clean shutdown with no Tk post-destroy noise in the supplied tail. If you see shutdown noise, record:

- exact steps;
- terminal/log tail;
- whether background jobs were running;
- whether a project was open.
