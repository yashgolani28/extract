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
