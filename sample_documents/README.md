# Sample documents

Small **synthetic** files for trying the portal. They contain no real or personal data.
More formats (DOCX, PPTX, XLSX, scanned PDF) are added with the extraction milestone.

| File | Expected result |
|---|---|
| `employee-handbook.md` | Accepted (Markdown, headings) |
| `product-inventory.csv` | Accepted (CSV, 4 columns) |
| `meeting-notes.txt` | Accepted (plain text) |
| `invalid/not-really-a.pdf` | Rejected: `FORMAT_MISMATCH` (text with a .pdf name) |
| `invalid/ragged-rows.csv` | Rejected: `CORRUPT_FILE` (inconsistent columns) |
| `invalid/empty.txt` | Rejected in the portal before upload (empty file) |
