from fastapi.testclient import TestClient
from app import app
c=TestClient(app)
def test_valid():
 r=c.post("/extract",json={"text":"Vendor: Acme\nInvoice no: X1\nDate: 2026-12-26\nSubtotal: 100\nTax: 18\nTotal: 118"}).json()
 assert r["reconciled"] and not r["review_required"]
 assert r["fields"]["total"]["line"]==6
def test_mismatch():
 r=c.post("/extract",json={"text":"Subtotal: 10\nTax: 1\nTotal: 15"}).json()
 assert r["reconciled"] is False and r["review_required"]
def test_ambiguity():
 r=c.post("/extract",json={"text":"Total: 10\nTotal: 20"}).json()
 assert "ambiguous field: total" in r["issues"]

def pdf_bytes(*pages):
 import base64
 from io import BytesIO
 from pypdf import PdfWriter
 from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
 w=PdfWriter()
 for text in pages:
  p=w.add_blank_page(width=600,height=800)
  if text:
   font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),NameObject("/BaseFont"):NameObject("/Helvetica")})
   p[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
   stream=DecodedStreamObject()
   stream.set_data(("BT /F1 12 Tf 30 700 Td "+ " ".join("("+line+") Tj 0 -20 Td" for line in text.splitlines())+" ET").encode())
   p[NameObject("/Contents")]=w._add_object(stream)
 out=BytesIO();w.write(out)
 return base64.b64encode(out.getvalue()).decode()
def test_pdf_provenance():
 r=c.post("/extract/pdf",json={"pdf_base64":pdf_bytes("Vendor: Acme\nInvoice no: A1\nDate: 2026-12-27","Subtotal: 10\nTax: 2\nTotal: 12")})
 assert r.status_code==200,r.text
 data=r.json()
 assert data["reconciled"] and data["fields"]["total"]["page"]==2
 assert not data["review_required"]
def test_pdf_textless_and_invalid():
 r=c.post("/extract/pdf",json={"pdf_base64":pdf_bytes("")}).json()
 assert r["review_required"] and r["textless_pages"]==[1]
 assert c.post("/extract/pdf",json={"pdf_base64":"!!"}).status_code==422
