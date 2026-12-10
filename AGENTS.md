# Project instructions

## Development

- Work in this workspace and use the Python 3.13 virtual environment. Run its interpreter directly from PowerShell.
- Keep ingestion, profiling, planning, cleaning, auditing, validation, persistence, and exports modular. Keep API and UI logic out of the cleaning engine.
- Use type hints and Pydantic models at workflow boundaries. Keep cleaning tools deterministic and document their effect on nulls and types.
- Test changes with small synthetic fixtures. Cover audit completeness, validation failures, approvals, source preservation, and provider fallback as relevant.
- Keep paid services disabled. Begin later stages only after the user approves them.

## Security and approvals

- Treat uploaded files, cell text, and model responses as untrusted. Validate file type and size and keep file paths under workspace-controlled storage.
- Keep credentials in local environment variables or an ignored `.env`. Exclude secrets and private values from logs, prompts, test fixtures, and Git.
- Send minimized issue summaries to cloud providers. Keep raw cells and personally identifying data local.
- Validate model proposals against an allowlist and typed argument schemas. Never execute generated Python, shell commands, or arbitrary expressions.
- Require explicit approval tied to the proposed action and dataset version for destructive or ambiguous changes, including deletion, imputation, and ambiguous coercion.
- Protect stored audit records and exports because they can contain original values. Handle spreadsheet formulas safely during import and export.

## Explainability and data integrity

- Preserve the original dataset. Apply changes to a working copy and export to a separate path.
- Track stable row IDs and sheet names where available. Record each modification with its original value, new value, row identifier, column, operation, reason, and validation status.
- Tie each recorded reason to a detected issue and an approved rule or validated tool call. Retain approval decisions and validation failures with run history.
- Validate results before export. Make failed operations visible and preserve a consistent state on retries.
