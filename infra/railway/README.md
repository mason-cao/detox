# Detox API — Railway runbook

The hosted FastAPI service runs on Railway. One project, three services:

- **api** — this repo, built from `api/Dockerfile` per `railway.toml`.
- **postgres** — Railway's managed Postgres add-on. Source of truth for users, sessions, blocks, goals, settings, rewards.
- **redis** — Railway's managed Redis add-on. Backs the `/v1/ingest` rate limiter and `/v1/rules` etag cache.

The Mac agent and the web dashboard call this service at its Railway URL, currently `https://api-production-ab65.up.railway.app` (the agent's default; override with `DETOX_CLOUD_API_BASE`). A custom domain is optional; see below.

## One-time setup

```bash
# 1. Install + log in.
brew install railway
railway login

# 2. Create the project, then add the api service from this repo.
railway init                           # in the repo root
railway link                           # if linking an existing project

# 3. Add Postgres and Redis from the dashboard:
#    railway.app → New → Database → PostgreSQL
#    railway.app → New → Database → Redis
#    Both add-ons live in the same project as the api service.
```

## Wire the env vars

The api reads `DETOX_*` env names; Railway's Postgres/Redis plugins expose `DATABASE_URL` and `REDIS_URL`. Use Railway variable references so the api always points at the live add-on URL:

```bash
railway variables set \
    DETOX_AUTH_MODE=supabase \
    SUPABASE_URL=https://xxx.supabase.co \
    SUPABASE_JWKS_URL=https://xxx.supabase.co/auth/v1/keys \
    DETOX_DEVICE_JWT_SECRET="$(openssl rand -hex 32)" \
    API_CORS_ORIGINS="https://app.detox.app" \
    DETOX_DATABASE_URL='${{Postgres.DATABASE_URL}}' \
    DETOX_REDIS_URL='${{Redis.REDIS_URL}}' \
    DETOX_INGEST_RATE_LIMIT_PER_MINUTE=60
```

Optional:

- `SUPABASE_JWT_ISSUER`: the expected `iss` of Supabase tokens. Normally derived from `SUPABASE_JWKS_URL` (`https://xxx.supabase.co/auth/v1`); set it only if that derivation is wrong for your project, or every sign-in will fail with 401.
- `DETOX_PAIR_CLAIM_RATE_LIMIT_PER_MINUTE` (default 10 per address) and `DETOX_PAIR_CLAIM_GLOBAL_LIMIT_PER_MINUTE` (default 300).
- `API_DOCS=1` publishes `/docs`, `/redoc` and `/openapi.json`. Leave it unset in production.

`${{Postgres.DATABASE_URL}}` and `${{Redis.REDIS_URL}}` are Railway's reference syntax — set the actual add-on names in the dashboard if Railway picked different ones. Keep all secrets (Supabase keys, the device JWT secret) in Railway, never in the repo.

## Deploy + migrate

```bash
# Push the latest commit (Railway auto-deploys on git push when GitHub is wired).
railway up                             # one-shot deploy from local

# Run alembic against the deployed db (alembic.ini expects to run from api/).
railway run --service api -- sh -c 'cd api && alembic upgrade head'
```

Run the migration before deploying code that needs it. Migrations 0006 and 0007 add columns the API reads on every agent request; without them those requests fail.

The healthcheck path is `/healthz` (configured in `railway.toml`); Railway holds traffic until it returns 200.

## Database role (Supabase)

Don't point `DETOX_DATABASE_URL` at `postgres`. On Supabase that role has `BYPASSRLS`, so the per-user row policies never apply. The api connects as `detox_api`, a login role without `BYPASSRLS` that owns the tables (the same setup CI tests). Owners are still bound by the policies because the user tables use `FORCE ROW LEVEL SECURITY`. Because it owns the tables, `alembic upgrade head` runs as `detox_api` too.

Supabase also grants `anon` and `authenticated` full access to every table in `public` by default, and the anon key ships in `/config.js`. The dashboard only uses Supabase for sign-in, so take that access away.

Run once as `postgres` (SQL editor), with a long random password:

```sql
CREATE ROLE detox_api LOGIN PASSWORD '<password>'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
GRANT detox_api TO postgres;
GRANT USAGE, CREATE ON SCHEMA public TO detox_api;
-- repeat for every table in public, alembic_version included:
ALTER TABLE public.<table> OWNER TO detox_api;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon, authenticated;
```

Through the pooler the user name is `detox_api.<project-ref>`, so `DETOX_DATABASE_URL` looks like `postgresql+psycopg://detox_api.<project-ref>:<password>@aws-1-<region>.pooler.supabase.com:6543/postgres`.

## Custom domain

In the api service → **Settings → Networking → Custom Domain**, add your domain (for example `api.detox.app`). Railway provisions the cert. Point the DNS at the CNAME Railway gives you, then update `DEFAULT_CLOUD_API_BASE` in `agent/config.py` and `scripts/pair-cloud.sh`.

## Cost note

The $5/mo Hobby plan covers ~500 execution hours/month and 1 GB Postgres + 256 MB Redis storage. The api's Postgres footprint at v1 is tiny (sessions/usage/pickups in the low MB range per active user). Watch the dashboard's usage meter once real traffic shows up.

## Local-stack equivalent

For development the same shape runs out of `infra/docker-compose.dev.yml` (Postgres on `:5432`, Redis on `:6379`). Set `DETOX_DATABASE_URL=postgresql://detox:detox@localhost:5432/detox` and `DETOX_REDIS_URL=redis://localhost:6379/0` and the api boots identically.
