# Support

SerapeumAI is currently managed through the GitHub repository.

## Before opening an issue

Please include:

- Windows version;
- whether you ran from source or packaged executable;
- SerapeumAI commit or release artifact identity;
- visible local-assistant or review-only status, exact missing/tampered asset or error if shown;
- a sanitized error message or log excerpt without client names, project paths, document contents, credentials, or tokens;
- exact steps to reproduce;
- whether the issue affects source run, packaged run, or both.

## Collect a trial report without a terminal

For a candidate containing the trial diagnostics feature, open the affected project, click **Inspector** in the top workspace bar, then **Export trial diagnostics** in the Technical Inspector. Save the ZIP under a new filename outside the project folder (the export will not overwrite an existing file). Close the Inspector when finished. This works offline; nothing is uploaded. Check `summary.txt` and `diagnostics.json` inside the ZIP before sharing through an authorized channel.

The ZIP contains anonymized file-format/status counts, extraction reader/record counts, run status and durations where available, anonymous coverage/legacy/native/OCR hold categories and reader boundary, separate fact-build and local-assistant/project-chat states, failure categories, job and engineering-work counts, recorded interaction and request events, sampled resource maxima and a database quick check. It intentionally excludes originals, file paths, raw logs and chat text. It does not measure universal extraction accuracy, guarantee actual resource peaks, or independently detect every freeze/crash. If the app cannot open a project or freezes before export, record the last visible screen, approximate time and exact version; the ZIP alone cannot explain such a failure. Do not send a client database or project folder to compensate for missing diagnostics.

## Good issue evidence

For a packaged-user report, include the candidate version or setup hash from the candidate receipt; don't ask an engineer to install Git or run a terminal just to report a problem. Use the [clean offline acceptance checklist](CLEAN_MACHINE_README.md) only when an authorized trial is ready. For developer source checkouts, include:

```text
git status --short
git rev-parse HEAD
```

For packaged-app issues, state whether it was the approved full Offline Setup EXE, app+OCR-only candidate, or portable ZIP. Give the exact candidate receipt and describe the visible UI behavior. Do not share auth tokens, model paths, client files or the application's private evidence database. For workspace problems, include monitor resolution and Windows display scaling; name the view and say whether Inspector was opened. Do not open a duplicate of a known gate in the [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md).

## Product boundary

SerapeumAI provides engineering review assistance with evidence and provenance. The engineer remains responsible for their own professional review, approval, and contractual decisions.
