from decimal import Decimal
import re
import base64
import binascii
from io import BytesIO
from pypdf import PdfReader
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Extract", version="0.1.0")
class Invoice(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)

LABELS = {
    "vendor": r"(?:vendor|supplier)",
    "invoice_number": r"(?:invoice\s*(?:number|no\.?|#))",
    "date": r"(?:invoice date|date)",
    "subtotal": r"subtotal",
    "tax": r"(?:tax|vat|gst)",
    "total": r"(?:grand total|total|amount due)",
}
@app.post("/extract")
def extract(req: Invoice):
    fields, issues = {}, []
    for field, label in LABELS.items():
        matches = []
        for i, line in enumerate(req.text.splitlines(), 1):
            m = re.fullmatch(rf"\s*{label}\s*[:=]\s*(.+?)\s*", line, re.I)
            if not m: continue
            raw = m[1]
            value = raw
            if field in {"subtotal","tax","total"}:
                amount = re.fullmatch(r"(?:(USD|INR|EUR|GBP|\$|₹|€|£)\s*)?(-?\d[\d,]*(?:\.\d{1,2})?)", raw)
                if not amount:
                    issues.append(f"invalid amount: {field}")
                    continue
                value = str(Decimal(amount[2].replace(",","")))
            matches.append({"value":value,"line":i,"evidence":line})
        if len(matches) == 1: fields[field] = matches[0]
        elif len(matches) > 1: issues.append(f"ambiguous field: {field}")
        else: issues.append(f"missing field: {field}")
    reconciled = None
    if all(x in fields for x in ("subtotal","tax","total")):
        values = [Decimal(fields[x]["value"]) for x in ("subtotal","tax","total")]
        reconciled = values[0]+values[1] == values[2]
        if not reconciled: issues.append("subtotal + tax does not equal total")
    return {"fields":fields,"reconciled":reconciled,"review_required":bool(issues),"issues":issues}

class PDFInvoice(BaseModel):
    pdf_base64: str = Field(min_length=1, max_length=7_000_000)

@app.post("/extract/pdf")
def extract_pdf(req: PDFInvoice):
    try:
        data = base64.b64decode(req.pdf_base64, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, "Invalid base64 PDF")
    if len(data) > 5_000_000:
        raise HTTPException(413, "PDF exceeds 5 MB")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(422, "Invalid PDF header")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise HTTPException(422, "Encrypted PDFs are unsupported")
        if not 1 <= len(reader.pages) <= 30:
            raise HTTPException(422, "PDF must contain 1 to 30 pages")
        lines, locations, blank = [], [], []
        for page_number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            if not text.strip():
                blank.append(page_number)
            for line_number, line in enumerate(text.splitlines(), 1):
                lines.append(line)
                locations.append((page_number, line_number))
            if sum(map(len, lines)) + len(lines) > 100_000:
                raise HTTPException(413, "Extracted text exceeds limit")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "PDF could not be parsed")
    result = extract(Invoice(text="\n".join(lines) or " "))
    for field in result["fields"].values():
        page, line = locations[field["line"] - 1]
        field.update(page=page, page_line=line)
    if blank:
        result["issues"].append("Pages without extractable text require OCR or review: " + ", ".join(map(str, blank)))
        result["review_required"] = True
    return {**result, "page_count": len(reader.pages), "textless_pages": blank}
