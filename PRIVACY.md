# Privacy

SerapeumAI is designed as a local-first desktop review workspace.

## Default posture

- Project documents are processed in the local project workspace.
- App state and archived evidence stay local in application/project `.serapeum` locations. Explicit dossier exports are separate files in the selected project's Working or Deliverables folders. Pick a non-synced folder if you need the files to remain only on this device; the app does not control OS or third-party folder sync.
- The current release-candidate workflow uses a local runtime path for model-backed features.
- SerapeumAI does not require a cloud service for the proven packaged workflow.

## Local runtime note

If a user configures external providers or non-default endpoints in the future, that provider may have its own data-handling behavior. The current release-candidate public docs do not claim external-provider privacy guarantees.

## Optional public reference discovery

The Documents UI checks selected local references first. If none matches, you can separately approve sending a public title, code or DOI to Crossref. This sends only the exact text shown in the confirmation, not project files, history, credentials or project identifiers. Do not enter confidential or personal text. Publisher-deposited metadata is recorded locally as a proposed source; the original and its terms require separate review and selection. The model-facing web tool has no automatic network access. Offline or missing responses hold the affected work rather than inventing a source.

## Private historical reuse

The Private reuse library is an optional installation-local collection, separate from general reference search. Publishing copies only the explicitly selected source's original bytes into a private archive and retains reviewed metadata or an approved historical outcome. No quote or decision becomes a current price or approval. Revoking excludes a record from active comparisons but retains immutable history and source evidence. These records belong to the current installation's local user; protect the installation folder and its backup separately from project backups. There is no automatic company or other-user sharing.

## Project data

Users are responsible for deciding what project documents they import and for protecting confidential project files according to their own project, employer, and client requirements.

## Product boundary

SerapeumAI provides review assistance with evidence and provenance. It does not provide guaranteed legal, contractual, regulatory, or compliance approval.
