from decimal import Decimal
import re
from fastapi import FastAPI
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
