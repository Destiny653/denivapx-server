# denivapx-server

Clean Python API service boundary for Denivapx. The React dashboard remains at the repository root; this directory owns the API service.

## Run

```bash
cd denivapx-server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Replace DATABASE_URL with the pooled connection string from your Neon project.
uvicorn app.main:app --reload
```

Set `DATABASE_URL` to Neon's pooled PostgreSQL connection string (including its SSL options) and `NEON_AUTH_BASE_URL` to the Managed Auth URL from your Neon branch. Set `PLATFORM_ADMIN_EMAIL` to the email that should receive the platform-admin role, and `FRONTEND_ORIGINS` to a comma-separated list of allowed frontend origins. Neon is managed PostgreSQL; the server connects through SQLAlchemy and psycopg 3 using the ordinary `postgresql://` URL. Keep `.env` local and uncommitted; `.env.example` is the shareable template. For local-only development, `DATABASE_URL=sqlite:///./denivapx.db` is also supported.

On Vercel, relative `STORAGE_ROOT` paths are redirected to `/tmp/denivapx-storage`. This lets the function start, but Vercel's temporary filesystem is not persistent; uploaded files can disappear between invocations. The R2 provider is not wired into the image service yet, so use persistent object storage before relying on hosted image uploads.

The authentication API proxies sign-up, sign-in, session, and sign-out requests from the frontend to Neon Managed Auth. The browser sends credentials and receives the session cookie from this API; it does not call Neon Auth directly. The server checks the Neon session and assigns the platform-admin role only to the configured email (which must be email-verified); all other signed-in users receive the organization role.

The API also provides `GET /health`, authenticated `POST /v1/images`, `POST /v1/images/bulk`, `GET /v1/images`, `DELETE /v1/images/{id}`, and `GET /v1/users/me`. Image metadata is stored in the `images` table and the table is created on application startup; uploaded file contents remain in the configured storage provider. Bulk requests send repeated `files` form fields and are capped by `MAX_BULK_UPLOAD_FILES`. The image/SDK endpoints still use the temporary shared `DENIVAPX_API_KEY`; generated per-organization API keys and persistent organization records remain follow-up work and are separate from dashboard login.

## Storage providers

- `app/services/local_storage_provider.py` contains the reusable local filesystem adapter.
- `app/services/r2_storage_provider.py` contains the Cloudflare R2 S3-compatible provider boundary. Its configuration remains in `.env.example` for the planned R2 integration; the current active storage service still uses local disk.
- `app/services/storage_service.py` is the initial route-facing local provider used by the runnable slice.

The provider separation means the API routes do not need to change when local storage is replaced by R2. R2 credentials belong only in environment variables and are never sent to organizations or SDK users.

The old root-level `backend/` directory is intentionally removed. Keeping one canonical server tree avoids duplicate implementations and ambiguous import paths.
