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

def test_ocr_opt_in(monkeypatch):
 import app as module
 monkeypatch.setattr(module.shutil,"which",lambda name:"tesseract")
 monkeypatch.setattr(module,"ocr_page",lambda pdf,i:"Vendor: Acme\nInvoice no: A1\nDate: 2026-12-28\nSubtotal: 10\nTax: 2\nTotal: 12")
 r=c.post("/extract/pdf",json={"pdf_base64":pdf_bytes(""),"ocr":True}).json()
 assert r["ocr_pages"]==[1] and r["fields"]["total"]["source"]=="ocr"
 assert r["reconciled"] and r["review_required"] and not r["textless_pages"]

def test_ocr_missing_binary(monkeypatch):
 import app as module
 monkeypatch.setattr(module.shutil,"which",lambda name:None)
 assert c.post("/extract/pdf",json={"pdf_base64":pdf_bytes(""),"ocr":True}).status_code==503

def test_real_scanned_invoice():
 import shutil, base64
 from io import BytesIO
 from PIL import Image, ImageDraw, ImageFont
 if not shutil.which("tesseract"):
  import pytest
  pytest.skip("Install Tesseract to exercise local OCR")
 im=Image.new("RGB",(1200,1000),"white")
 font=ImageFont.truetype("DejaVuSans.ttf",45)
 ImageDraw.Draw(im).multiline_text((65,60),"Vendor: Acme\nInvoice no: A1\nDate: 2026-12-28\nSubtotal: 10\nTax: 2\nTotal: 12",font=font,fill="black",spacing=24)
 raw=BytesIO()
 im.save(raw,format="PDF",resolution=150)
 r=c.post("/extract/pdf",json={"pdf_base64":base64.b64encode(raw.getvalue()).decode(),"ocr":True})
 assert r.status_code==200
 data=r.json()
 assert data["reconciled"] and data["review_required"]
 assert data["fields"]["total"]["value"]=="12" and data["fields"]["total"]["source"]=="ocr"

def test_currency_reconciliation_and_grouping():
 data=c.post("/extract",json={"text":"Subtotal: INR 1,20,000\nTax: ₹ 21,600\nTotal: INR 1,41,600"}).json()
 assert data["reconciled"] and data["fields"]["total"]["currency"]=="INR"
 data=c.post("/extract",json={"text":"Subtotal: USD 100\nTax: EUR 10\nTotal: USD 110"}).json()
 assert data["reconciled"] is None and "mixed currencies: cannot reconcile amounts" in data["issues"]
 data=c.post("/extract",json={"text":"Total: 1,2,3"}).json()
 assert "invalid amount: total" in data["issues"] and "total" not in data["fields"]

def test_selected_pdf_pages_keep_original_provenance():
 payload={"pdf_base64":pdf_bytes("Total: 99","Subtotal: 10\nTax: 2","Total: 12"),"page_numbers":[3,2]}
 r=c.post("/extract/pdf",json=payload)
 assert r.status_code==200,r.text
 data=r.json()
 assert data["reconciled"] and data["processed_pages"]==[2,3] and data["page_count"]==3
 assert data["fields"]["total"]["page"]==3
 for pages in ([2,2],[0],[4]):
  assert c.post("/extract/pdf",json={**payload,"page_numbers":pages}).status_code==422
 large=pdf_bytes(*([""]*31))
 assert c.post("/extract/pdf",json={"pdf_base64":large}).status_code==422
 assert c.post("/extract/pdf",json={"pdf_base64":large,"page_numbers":[31]}).json()["textless_pages"]==[31]

def test_force_ocr_on_mixed_text_page(monkeypatch):
 import app as module
 monkeypatch.setattr(module.shutil,"which",lambda name:"tesseract")
 monkeypatch.setattr(module,"ocr_page",lambda pdf,i:"Subtotal: 10\nTax: 2\nTotal: 12")
 payload={"pdf_base64":pdf_bytes("Total: 999","Total: 20"),"page_numbers":[1],"force_ocr_pages":[1]}
 assert c.post("/extract/pdf",json=payload).status_code==422
 r=c.post("/extract/pdf",json={**payload,"ocr":True}).json()
 assert r["reconciled"] and r["ocr_pages"]==[1] and r["fields"]["total"]["source"]=="ocr"
 assert c.post("/extract/pdf",json={**payload,"ocr":True,"force_ocr_pages":[2]}).status_code==422

def test_structured_line_items_and_pdf_provenance():
 text="Vendor: Demo\nInvoice no: X\nDate: today\nSubtotal: 12\nTax: 0\nTotal: 12\nItem: Bolt | 3 | 4 | 12"
 r=c.post("/extract",json={"text":text}).json()
 assert r["line_items_reconciled"] and r["line_items"][0]["reconciled"]
 p=c.post("/extract/pdf",json={"pdf_base64":pdf_bytes(text)}).json()
 assert p["line_items"][0]["page"]==1 and p["line_items"][0]["source"]=="text"
 bad=c.post("/extract",json={"text":text.replace("3 | 4 | 12","3 | 4 | 11")}).json()
 assert bad["review_required"] and not bad["line_items_reconciled"] and not bad["line_items"][0]["reconciled"]

def test_pdf_batch_preserves_order_and_isolates_document_failure():
 text="Vendor: Demo\nInvoice no: X\nDate: today\nSubtotal: 10\nTax: 2\nTotal: 12"
 docs=[{"id":"first","pdf_base64":pdf_bytes(text)},{"id":"bad","pdf_base64":"!!"},{"id":"last","pdf_base64":pdf_bytes(text)}]
 r=c.post("/extract/pdf/batch",json={"documents":docs}).json()
 assert r["succeeded"]==2
 assert [d["id"] for d in r["documents"]]==["first","bad","last"]
 assert [d["status"] for d in r["documents"]]==[200,422,200]
 assert r["documents"][0]["result"]["fields"]["total"]["page"]==1
 assert c.post("/extract/pdf/batch",json={"documents":[docs[0],docs[0]]}).status_code==422

def test_batch_duplicate_invoices(monkeypatch):
    import app as module
    def fake(req):
        vendor=" ACME  Ltd " if req.pdf_base64=="a" else "acme ltd"
        return {"fields":{"vendor":{"value":vendor},"invoice_number":{"value":"INV-1"}},"issues":[],"review_required":False}
    monkeypatch.setattr(module,"extract_pdf",fake)
    result=module.extract_pdf_batch(module.BatchPDF(documents=[{"id":"first","pdf_base64":"a"},{"id":"second","pdf_base64":"b"}]))
    assert result["succeeded"]==2
    assert "duplicate_of" not in result["documents"][0]["result"]
    duplicate=result["documents"][1]["result"]
    assert duplicate["duplicate_of"]=="first" and duplicate["review_required"]


def test_real_image_invoice():
    import base64,shutil
    from io import BytesIO
    from PIL import Image,ImageDraw,ImageFont
    if not shutil.which("tesseract"):
        import pytest
        pytest.skip("Install Tesseract to exercise local OCR")
    im=Image.new("RGB",(1200,1000),"white")
    font=ImageFont.truetype("DejaVuSans.ttf",45)
    ImageDraw.Draw(im).multiline_text((65,60),"Vendor: Acme\nInvoice no: A1\nDate: 2026-12-28\nSubtotal: 10\nTax: 2\nTotal: 12",font=font,fill="black",spacing=24)
    raw=BytesIO()
    im.save(raw,format="PNG")
    response=c.post("/extract/image",json={"image_base64":base64.b64encode(raw.getvalue()).decode()})
    assert response.status_code==200,response.text
    result=response.json()
    assert result["reconciled"] and result["review_required"] and result["fields"]["total"]["source"]=="ocr"
    assert c.post("/extract/image",json={"image_base64":"!!"}).status_code==422

