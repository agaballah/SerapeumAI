# Troubleshooting

**Current candidate restriction:** The earlier clipped Technical Inspector issue was corrected and the EV132 hosted Windows package passed its exact Inspector lane. If clipping recurs on another display, record the observed resolution/scaling; it is not a model or OCR problem. Do not use a previous release as a workaround for qualifying the MVP. Record resolution/scaling and keep the exact run evidence in the [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md).

This guide covers common local runtime and release-candidate observations.

## Runtime is not ready

For the full managed offline test kit, check the **Local assistant** indicator. If it reports unavailable/review mode, the app did not verify or start its supplied local runtime/model. Do not connect a cloud account, start LM Studio/Ollama or download a substitute model. Continue supported document review and report the exact status, candidate receipt, and whether the app-local files were changed. A missing runtime needed for an approved trial is an installer failure. The older explicit-provider diagnostic lane is for developers only; third-party provider setup must not satisfy the full offline kit gate.

If a result says **Re-review required**, use the exact older source for audit, not as a current result. Sync the changed source, check project context and selected editions/method, and make a new request. **Recheck current evidence** verifies the saved record without rerunning the model. A possible source discrepancy can be saved only as an unissued clarification to Working; it is not an approved Deliverable.

## GPU, VRAM, or thermal warnings

On constrained laptops, especially around 8 GB VRAM, you may see:

- GPU temperature warnings;
- VRAM-limited model routing downgrade;
- embedding model loading on CPU;
- analysis model downgraded to chat model.

These are performance/runtime caveats. They do not automatically invalidate deterministic extraction or stored facts.

## Page-level model output parse retries

Some pages may produce model-output parse retries during AI-assisted analysis.

Interpretation:

- deterministic extraction can still succeed;
- Facts and File Inspector evidence lanes may still be valid;
- AI Output Only remains non-governing unless promoted through review/certification;
- retry or inspect the affected page when analysis quality matters.

## Missing OCR/PDF tools

Some document-processing paths may require tools such as Tesseract OCR or Poppler/PDF utilities. If they are missing, PDF/OCR processing may be limited.

## Shutdown observations

The current packaged smoke proof showed clean shutdown with no Tk post-destroy noise in the supplied tail. If you see shutdown noise, record:

- exact steps;
- terminal/log tail;
- whether background jobs were running;
- whether a project was open.
