# denivapx-server

Clean Python API service boundary for Denivapx. The React dashboard remains at the repository root; this directory owns the API service.

## Run

```bash
cd denivapx-server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Set `DENIVAPX_BASE_URL` in `.env` to change the API origin. The `.env` file is local configuration and must not be committed; `.env.example` is the shareable template.

The first vertical slice provides `GET /health`, authenticated `POST /v1/images`, `POST /v1/images/bulk`, `GET /v1/images`, `DELETE /v1/images/{id}`, and `GET /v1/users/me`. Bulk requests send repeated `files` form fields and are capped by `MAX_BULK_UPLOAD_FILES`. Authentication currently uses the development bearer key from `.env`; production organization credentials, durable SQL models, quota accounting, R2 switching, audit logs, and background jobs remain follow-up work.

## Storage providers

- `app/services/local_storage_provider.py` contains the reusable local filesystem adapter.
- `app/services/r2_storage_provider.py` contains the Cloudflare R2 S3-compatible provider boundary.
- `app/services/storage_service.py` is the initial route-facing local provider used by the runnable slice.

The provider separation means the API routes do not need to change when local storage is replaced by R2. R2 credentials belong only in environment variables and are never sent to organizations or SDK users.

The old root-level `backend/` directory is intentionally removed. Keeping one canonical server tree avoids duplicate implementations and ambiguous import paths.
