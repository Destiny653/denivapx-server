# denivapx-server

FastAPI service for Denivapx. It owns Neon Auth requests, workspace data, generated API keys, image metadata, request metrics, and image storage. The Next.js dashboard is in `denivapx-app/`.

## Run

```bash
cd denivapx-server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Replace DATABASE_URL with the pooled connection string from your Neon project.
uvicorn app.main:app --reload
```

Set `DATABASE_URL` to the pooled Neon PostgreSQL connection string, `NEON_AUTH_BASE_URL` to the branch's Managed Auth URL, `PLATFORM_ADMIN_EMAIL` to the verified administrator account, and `FRONTEND_ORIGINS` to the allowed frontend origins. The service uses SQLAlchemy and psycopg 3. SQLite is supported for local development. Keep `.env` local and uncommitted; `.env.example` is the shareable template.

The auth endpoints proxy sign-up, sign-in, session, and sign-out requests to Neon Managed Auth. Browser credentials and session cookies pass through this API; the frontend does not call Neon directly. The server assigns the admin role only to the configured verified email.

The first dashboard request creates an initial workspace for a user and returns its generated API key once. Any signed-in user, including the platform admin, can create additional workspaces without an application-level count cap. Each workspace belongs to its creator and is private to that account; admins can also inspect all workspaces. Users select workspaces from the dashboard's Organizations page. API keys are workspace-scoped, persisted only as hashes, and used as bearer tokens for SDK endpoints. There is no shared API-key environment fallback.

Existing deployments created before multiple workspaces were enabled have a unique index on `organizations.owner_user_id`. Apply `migrations/20261130_allow_multiple_workspaces_per_user.sql` once to the Neon database before deploying this version; it replaces that index with a non-unique lookup index. New databases need no migration. Existing organizations retain their current owners. Organizations created by the platform admin are owned by that admin.

Dashboard data is provided by `GET /v1/dashboard`; related endpoints create organizations and keys, revoke keys, update settings, and upload/delete images. The SDK routes provide `POST /v1/images`, `POST /v1/images/bulk`, `GET /v1/images`, `DELETE /v1/images/{id}`, and `GET /v1/users/me`. Uploads enforce per-organization size and storage limits. The bulk endpoint accepts repeated `files` form fields and is capped by `MAX_BULK_UPLOAD_FILES`.

## Storage providers

- `app/services/storage_service.py` selects local filesystem storage when R2 is not fully configured, and Cloudflare R2 when it is.
- R2 requires `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`, and `R2_ENDPOINT_URL`. `R2_PUBLIC_BASE_URL` is optional; without it, the service returns a time-limited signed delivery URL.
- On Vercel, local filesystem uploads return `503` because the function filesystem is ephemeral. Configure R2 for hosted uploads.

R2 credentials belong only in the server environment and are never sent to organizations or SDK users. The application creates missing tables at startup; schema changes to existing tables require an explicit migration.

The old root-level `backend/` directory is intentionally removed. Keeping one canonical server tree avoids duplicate implementations and ambiguous import paths.
