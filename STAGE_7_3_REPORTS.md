# Stage 7.3 reporting enhancement

The React reporting center offers seven A4 business PDFs, inline preview, and a masked Excel change-history workbook. Technical JSON remains available from the same run. The workbook reads the complete workspace-scoped change ledger, and a separate complete masked audit JSON reads the complete event ledger. The existing exporters and Streamlit workflow still use their original formats and routes.

## Dependencies

| Use | Version verified |
| --- | --- |
| ReportLab, PDF generation | 4.5.1, added to requirements |
| Matplotlib, quality charts | 3.11.2, already installed |
| OpenPyXL, masked Excel | Existing runtime dependency |
| pypdf, PDF regression checks | 6.21.4, added to test requirements |
| pypdfium2, local visual inspection | 5.15.2, verification environment only |

## Evidence and availability

- The dataset-level quality PDF requires a completed profile. Run reports use the run's recorded profile and governance history. For an original run with the matching profile revision, the quality report uses original detailed statistics. Archived or iterative runs can use their own post-cleaning profile when available, with the evidence stage identified.
- A previewed plan supports recommendations before execution. A before-and-after comparison requires the recorded comparison. A consolidated report generated before execution marks execution and comparative results unavailable.
- Masked change values and positional column labels are used throughout. Dataset and run references are abbreviated in the PDFs. The Excel details sheet includes the full IDs.
- The PDF shows up to 100 change records, audit events, or grouped findings in the corresponding sections and states coverage where details are summarized. Use the Excel workbook or the complete masked audit JSON for the full recorded rows and events. Historic JSON retains its original format and limits.
- Rollback reports describe the recorded execution before rollback and identify the current run as rolled back. A browser without embedded PDF support can open the preview in a separate tab or download it.

## Browser-generated sample reports

The following artifacts were downloaded through React from a synthetic CSV run. The dataset contained 1,001 source records and three columns. The approved operation removed one duplicate record.

| Report | Download |
| --- | --- |
| Complete Consolidated Data Intelligence | [PDF](data/stage73-report-samples/dataclean-complete.pdf) |
| Data Quality | [PDF](data/stage73-report-samples/dataclean-profile.pdf) |
| Cleaning Comparison | [PDF](data/stage73-report-samples/dataclean-quality.pdf) |
| AI Recommendation | [PDF](data/stage73-report-samples/dataclean-plan.pdf) |
| Explainable AI | [PDF](data/stage73-report-samples/dataclean-decisions.pdf) |
| Masked Audit | [PDF](data/stage73-report-samples/dataclean-audit.pdf) |
| Run Summary | [PDF](data/stage73-report-samples/dataclean-summary.pdf) |
| Masked Change History | [Excel workbook](data/stage73-report-samples/dataclean-changes.xlsx) |

[Reports page screenshot](data/stage73-report-samples/reports-light.png) · [Chrome PDF preview](data/stage73-report-samples/reports-preview.png) · [Rendered PDF pages for visual inspection](data/stage73-report-samples/pdf-visual-review.png)

## Verification

- Python regression suite: **138 passed in 67.57 seconds**. `pip check` reported no broken requirements.
- TypeScript and the Vite production build passed. Vitest passed four tests.
- The full Chrome suite passed all seven cases in 1.4 minutes. The focused browser workflow passed again after visual layout adjustments, regenerating the linked samples.
- The Python regression suite includes every PDF type, the consolidated report, worksheet export, metrics, privacy masking, wrong-workspace and wrong-dataset rejection, incomplete state availability, and original JSON compatibility. PDF parsing verifies repeated table headings and numbered pages. The detailed Excel test writes and reads all 50,000 synthetic masked changes, including inert formula-like text.
- Playwright checks report download bytes, the Chrome PDF preview, the technical JSON download and the existing seven localhost workflows. An independent PDF renderer was used to inspect the document pages, including quality charts and page breaks.
