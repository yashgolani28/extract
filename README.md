# Extract
**Document intelligence | MVP v0.1**

Extract structured invoice fields with line-level evidence and arithmetic validation.

## Run locally

```bash
python -m venv .venv
# Activate the environment for your OS.
pip install -r requirements.txt
uvicorn app:app --reload
```

Open http://127.0.0.1:8000/docs for an interactive API. Use `POST /extract` with the sample request in `example.json`.

```bash
python -m pytest -q
```

## Scope

Text-first invoices and text-layer PDFs. Opt-in English OCR for textless pages is supported using local Tesseract; PDF layout parsing is not implemented. Submit a base64-encoded PDF (maximum 5 MB and 30 pages) to `POST /extract/pdf` as `{"pdf_base64":"..."}`. Field evidence includes page and page-local line. Textless pages trigger review rather than guessed data. Use only trusted PDFs in this local MVP; compressed PDF streams are not isolated in a sandbox.

## Next milestones

- Add production-grade identity, observability and secure configuration where applicable.
- Add domain-specific integration and evaluation against representative data.
- Publish a reproducible end-to-end demo and measured results.

Built with Python and FastAPI. All examples use synthetic data.

Set `ocr: true` in the PDF request to recognize up to five textless pages. Install Tesseract and its English language data locally (Ubuntu: `sudo apt-get install tesseract-ocr tesseract-ocr-eng`). OCR fields carry `source: "ocr"` and require review even when arithmetic reconciles. Recognition is bounded by page count, raster size and a per-page timeout. It is not an accuracy guarantee or an untrusted-file sandbox.

Currency-prefixed amounts retain normalized currency codes. Mixed explicit currencies are flagged rather than reconciled; comma grouping must be valid international or Indian notation. Unmarked amounts are assumed to use the invoice currency.

For bundled PDFs, optionally supply `page_numbers: [2, 3]` to process only those original 1-based pages. Up to 30 selected pages from a 200-page PDF are supported (same 5 MB and five OCR-page limits); `processed_pages` identifies the subset, while field provenance preserves original page numbers.

For PDFs with a misleading or partial text layer, opt in with `ocr: true, force_ocr_pages: [1]`. Forced pages replace the text layer with OCR output, preserve original page provenance, and share the five-page OCR budget.

Explicit structured lines `Item: Bolt | 3 | 4.00 | 12.00` (description, quantity, unit price, total) are extracted with row evidence and PDF page provenance. Row totals use decimal half-up rounding and are checked against the subtotal. This is a conservative labelled-row format, not arbitrary table-layout recognition.

`POST /extract/pdf/batch` accepts up to five uniquely identified text-layer PDFs (7 MB total encoded input), with optional selected pages per document. Results retain input order and individual success/error status, so one bad PDF does not discard the other documents. OCR remains opt-in through the single-document endpoint.

Batch PDF responses flag later invoices with the same case-insensitive, whitespace-normalized vendor and invoice number as possible duplicates, preserving all documents and identifying the first via `duplicate_of`. Manual review remains necessary.

`POST /extract/image` accepts `{"image_base64":"..."}` for a single PNG/JPEG photo. It runs local Tesseract with bounded size (5 MB, 12 MP), EXIF orientation correction, and a 12-second OCR timeout. Returned evidence is marked OCR-derived and always requires review.
