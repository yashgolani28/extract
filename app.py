from decimal import Decimal, ROUND_HALF_UP
import re
import base64
import binascii
from io import BytesIO
import shutil
import subprocess
from threading import Lock
import pypdfium2 as pdfium
from pypdf import PdfReader
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Extract", version="0.1.0")
ocr_lock = Lock()
class Invoice(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)

CURRENCIES = {"$":"USD","₹":"INR","€":"EUR","£":"GBP"}
GROUPED_NUMBER = re.compile(r"-?(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d{1,2})?")

LABELS = {
    "vendor": r"(?:vendor|supplier)",
    "invoice_number": r"(?:invoice\s*(?:number|no\.?|#))",
    "date": r"(?:invoice date|date)",
    "subtotal": r"subtotal",
    "tax": r"(?:tax|vat|gst)",
    "total": r"(?:grand total|total|amount due)",
}
def line_items(text, issues):
    items=[]
    for i,line in enumerate(text.splitlines(),1):
        if not re.match(r"\s*item\s*:",line,re.I):
            continue
        parts=re.split(r"\|",line.split(":",1)[1])
        if len(parts)!=4:
            issues.append(f"invalid line item: {i}")
            continue
        desc,qty,unit,total=(x.strip() for x in parts)
        if not desc or len(desc)>300 or not all(re.fullmatch(r"\d{1,12}(?:\.\d{1,3})?",x) for x in (qty,unit,total)):
            issues.append(f"invalid line item: {i}")
            continue
        q,u,t=map(Decimal,(qty,unit,total))
        if q<=0 or max(-u.as_tuple().exponent,-t.as_tuple().exponent)>2:
            issues.append(f"invalid line item: {i}")
            continue
        ok=(q*u).quantize(Decimal(".01"),rounding=ROUND_HALF_UP)==t
        if not ok:
            issues.append(f"line item mismatch: {i}")
        items.append({"description":desc,"quantity":str(q),"unit_price":str(u),"total":str(t),"reconciled":ok,"line":i,"evidence":line})
    return items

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
            currency = None
            if field in {"subtotal","tax","total"}:
                amount = re.fullmatch(r"(?:(USD|INR|EUR|GBP|\$|₹|€|£)\s*)?(-?\d[\d,]*(?:\.\d{1,2})?)", raw)
                if not amount or not GROUPED_NUMBER.fullmatch(amount[2]):
                    issues.append(f"invalid amount: {field}")
                    continue
                value = str(Decimal(amount[2].replace(",","")))
                currency = CURRENCIES.get(amount[1], amount[1])
            matches.append({"value":value,"line":i,"evidence":line, **({"currency":currency} if currency else {})})
        if len(matches) == 1: fields[field] = matches[0]
        elif len(matches) > 1: issues.append(f"ambiguous field: {field}")
        else: issues.append(f"missing field: {field}")
    reconciled = None
    if all(x in fields for x in ("subtotal","tax","total")):
        values = [Decimal(fields[x]["value"]) for x in ("subtotal","tax","total")]
        currencies = {fields[x].get("currency") for x in ("subtotal","tax","total")} - {None}
        if len(currencies) > 1:
            issues.append("mixed currencies: cannot reconcile amounts")
        else:
            reconciled = values[0]+values[1] == values[2]
            if not reconciled: issues.append("subtotal + tax does not equal total")
    items=line_items(req.text,issues)
    item_reconciled=None
    if items and "subtotal" in fields:
        item_reconciled=sum(Decimal(x["total"]) for x in items)==Decimal(fields["subtotal"]["value"])
        if not item_reconciled:
            issues.append("line item totals do not equal subtotal")
    return {"fields":fields,"reconciled":reconciled,"line_items":items,"line_items_reconciled":item_reconciled,"review_required":bool(issues),"issues":issues}

class PDFInvoice(BaseModel):
    pdf_base64: str = Field(min_length=1, max_length=7_000_000)
    ocr: bool = False
    page_numbers: list[int] | None = Field(default=None,min_length=1,max_length=30)
    force_ocr_pages: list[int] = Field(default_factory=list,max_length=5)

def ocr_page(pdf, index):
    # Bound raster dimensions and subprocess duration; no shell or persistent files.
    page = pdf[index]
    try:
        width, height = page.get_size()
        if width <= 0 or height <= 0:
            raise HTTPException(422, "Invalid page dimensions")
        scale = min(3.0, 2400 / max(width, height))
        bitmap = page.render(scale=scale)
        try:
            output = BytesIO()
            bitmap.to_pil().save(output, format="PNG")
        finally:
            bitmap.close()
        try:
            proc = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6"],
                                  input=output.getvalue(), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=12, check=True)
            return proc.stdout.decode("utf-8", errors="replace")
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, FileNotFoundError):
            raise HTTPException(503, "OCR failed or timed out")
    finally:
        page.close()

@app.post("/extract/pdf")
def extract_pdf(req: PDFInvoice):
    # PDFium is not thread-safe; serialize optional raster/OCR operations.
    if req.force_ocr_pages and not req.ocr:
        raise HTTPException(422,"Force OCR requires ocr=true")
    if req.ocr:
        with ocr_lock:
            return _extract_pdf(req)
    return _extract_pdf(req)

def _extract_pdf(req: PDFInvoice):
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
        page_count = len(reader.pages)
        if not 1 <= page_count <= 200:
            raise HTTPException(422, "PDF must contain 1 to 200 pages")
        if req.page_numbers is None:
            if page_count > 30:
                raise HTTPException(422, "Select up to 30 pages for PDFs longer than 30 pages")
            selected = list(range(1,page_count+1))
        else:
            selected = sorted(set(req.page_numbers))
            if len(selected) != len(req.page_numbers) or selected[0] < 1 or selected[-1] > page_count:
                raise HTTPException(422, "Page numbers must be unique and within the PDF")
        forced=set(req.force_ocr_pages)
        if len(forced)!=len(req.force_ocr_pages) or not forced.issubset(selected):
            raise HTTPException(422,"Forced OCR pages must be unique and selected")
        lines, locations, blank, ocr_pages = [], [], [], []
        raster = None
        if req.ocr:
            if not shutil.which("tesseract"):
                raise HTTPException(503, "Tesseract is not installed")
            raster = pdfium.PdfDocument(data)
        try:
            for page_number in selected:
                page = reader.pages[page_number-1]
                text = page.extract_text() or ""
                if (not text.strip() or page_number in forced) and raster is not None:
                    if len(ocr_pages) >= 5:
                        raise HTTPException(422, "OCR limited to five pages per request")
                    text = ocr_page(raster, page_number-1)
                    ocr_pages.append(page_number)
                if not text.strip():
                    blank.append(page_number)
                for line_number, line in enumerate(text.splitlines(), 1):
                    lines.append(line)
                    locations.append((page_number, line_number))
                if sum(map(len, lines)) + len(lines) > 100_000:
                    raise HTTPException(413, "Extracted text exceeds limit")
        finally:
            if raster is not None:
                raster.close()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "PDF could not be parsed")
    result = extract(Invoice(text="\n".join(lines) or " "))
    for field in [*result["fields"].values(),*result["line_items"]]:
        page, line = locations[field["line"] - 1]
        field.update(page=page, page_line=line, source="ocr" if page in ocr_pages else "text")
    if blank:
        result["issues"].append("Pages without extractable text require OCR or review: " + ", ".join(map(str, blank)))
        result["review_required"] = True
    if ocr_pages:
        result["issues"].append("OCR-derived values require manual verification")
        result["review_required"] = True
    return {**result, "page_count": page_count, "processed_pages": selected, "textless_pages": blank, "ocr_pages": ocr_pages}

class BatchPDFItem(BaseModel):
    id: str=Field(min_length=1,max_length=100)
    pdf_base64: str=Field(min_length=1,max_length=7_000_000)
    page_numbers: list[int] | None=Field(default=None,min_length=1,max_length=30)

class BatchPDF(BaseModel):
    documents: list[BatchPDFItem]=Field(min_length=1,max_length=5)

@app.post("/extract/pdf/batch")
def extract_pdf_batch(req:BatchPDF):
    if len({d.id for d in req.documents})!=len(req.documents):
        raise HTTPException(422,"Duplicate document ID")
    if sum(len(d.pdf_base64) for d in req.documents)>7_000_000:
        raise HTTPException(413,"Batch exceeds encoded PDF budget")
    results=[]
    seen_invoices={}
    for d in req.documents:
        try:
            result=extract_pdf(PDFInvoice(pdf_base64=d.pdf_base64,page_numbers=d.page_numbers))
            fields=result["fields"]
            if "vendor" in fields and "invoice_number" in fields:
                key=tuple(" ".join(fields[k]["value"].casefold().split()) for k in ("vendor","invoice_number"))
                if all(key):
                    if key in seen_invoices:
                        result["duplicate_of"]=seen_invoices[key]
                        result["issues"].append("Possible duplicate vendor and invoice number in batch")
                        result["review_required"]=True
                    else:
                        seen_invoices[key]=d.id
            results.append({"id":d.id,"status":200,"result":result})
        except HTTPException as exc:
            results.append({"id":d.id,"status":exc.status_code,"error":exc.detail})
    return {"documents":results,"succeeded":sum(r["status"]==200 for r in results)}


class ImageInvoice(BaseModel):
    image_base64: str=Field(min_length=1,max_length=7_000_000)

@app.post("/extract/image")
def extract_image(req:ImageInvoice):
    """Local OCR for single PNG or JPEG invoice photographs."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        data=base64.b64decode(req.image_base64,validate=True)
        if len(data)>5_000_000:
            raise HTTPException(413,"Image exceeds 5 MB")
        with Image.open(BytesIO(data),formats=["PNG","JPEG"]) as image:
            if image.width*image.height>12_000_000 or getattr(image,"n_frames",1)!=1:
                raise HTTPException(422,"Image exceeds pixel limit or has multiple frames")
            normalized=ImageOps.exif_transpose(image).convert("RGB")
            normalized.thumbnail((2400,2400))
            output=BytesIO()
            normalized.save(output,format="PNG")
    except (ValueError,binascii.Error,UnidentifiedImageError,OSError,Image.DecompressionBombError):
        raise HTTPException(422,"Invalid PNG or JPEG image") from None
    if not ocr_lock.acquire(blocking=False):
        raise HTTPException(429,"OCR capacity reached",headers={"Retry-After":"1"})
    try:
        try:
            proc=subprocess.run(["tesseract","stdin","stdout","-l","eng","--psm","6"],
                input=output.getvalue(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12,check=True)
        except (subprocess.TimeoutExpired,subprocess.CalledProcessError,FileNotFoundError):
            raise HTTPException(503,"OCR failed or timed out") from None
    finally:
        ocr_lock.release()
    text=proc.stdout.decode("utf-8",errors="replace")
    if len(text)>100_000:
        raise HTTPException(422,"OCR text exceeds extraction limit")
    result=extract(Invoice(text=text or " "))
    for field in result["fields"].values():
        field["source"]="ocr"
    for item in result["line_items"]:
        item["source"]="ocr"
    result["review_required"]=True
    result["issues"].append("OCR-derived values require manual verification")
    return result

