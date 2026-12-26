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

Text-first invoices; OCR and PDF layout parsing are not implemented.

## Next milestones

- Add production-grade identity, observability and secure configuration where applicable.
- Add domain-specific integration and evaluation against representative data.
- Publish a reproducible end-to-end demo and measured results.

Built with Python and FastAPI. All examples use synthetic data.
