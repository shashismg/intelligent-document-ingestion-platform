# Sample documents

Small **synthetic** files for trying the portal. They contain no real or personal data.
The PDF and Office files are generated: `cd backend && uv run python -m tests.fixtures.documents ../sample_documents`.

| File | Expected result |
|---|---|
| `employee-handbook.md` | Accepted (Markdown, headings) |
| `product-inventory.csv` | Accepted (CSV, 4 columns) |
| `meeting-notes.txt` | Accepted (plain text) |
| `annual-report.pdf` | Accepted (text PDF with headings and a table) |
| `scanned-delivery-note.pdf` | Accepted (image only, read with OCR) |
| `travel-policy.docx` | Accepted (headings, list, table; one image is reported as skipped) |
| `project-kickoff.pptx` | Accepted (slides, speaker notes, table) |
| `department-budget.xlsx` | Accepted (several sheets and tables; a hidden sheet is reported as skipped) |
| `invalid/not-really-a.pdf` | Rejected: `FORMAT_MISMATCH` (text with a .pdf name) |
| `invalid/ragged-rows.csv` | Rejected: `CORRUPT_FILE` (inconsistent columns) |
| `invalid/empty.txt` | Rejected in the portal before upload (empty file) |
