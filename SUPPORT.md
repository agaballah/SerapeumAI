# Support

SerapeumAI is currently managed through the GitHub repository.

## Before opening an issue

Please include:

- Windows version;
- whether you ran from source or packaged executable;
- SerapeumAI commit or release artifact identity;
- local runtime state;
- a sanitized error message or log excerpt without client names, project paths, document contents, credentials, or tokens;
- exact steps to reproduce;
- whether the issue affects source run, packaged run, or both.

## Good issue evidence

For a packaged-user report, include the candidate version or setup hash from the candidate receipt; don't ask an engineer to install Git or run a terminal just to report a problem. Use the [clean offline acceptance checklist](CLEAN_MACHINE_README.md) only when an authorized trial is ready. For developer source checkouts, include:

```text
git status --short
git rev-parse HEAD
```

For packaged-app issues, include:

```text
dist\SerapeumAI_Portable\SerapeumAI.exe
```

and describe the visible UI behavior. For workspace problems, include monitor resolution and Windows display scaling; name the view and say whether Inspector was opened. Do not open a duplicate of a known gate in the [execution plan](docs/internal/SERAPEUMAI_EXECUTION_PLAN.md).

## Product boundary

SerapeumAI provides engineering review assistance with evidence and provenance. The engineer remains responsible for their own professional review, approval, and contractual decisions.
