# Deploying online on free tiers

This guide puts the whole stack online using only free hosting. The only thing you pay for is the OpenAI API (Realtime voice, embeddings, and evals if you run them).

For running everything locally with Docker Compose, see [README.md](README.md).

## Where each piece runs

| Piece | Local (compose) | Online | Free-tier catch |
|---|---|---|---|
| React SPA | `frontend` (Vite dev server) | **Netlify** (static build) | none that matters |
| FastAPI backend | `backend` | **Render** free web service (Docker) | sleeps after ~15 min idle; first request then takes ~30–60 s |
| Postgres + pgvector | `db` | **Supabase** free project | pauses after ~1 week with no activity; 500 MB |
| WebRTC media server | `livekit` (self-hosted) | **LiveKit Cloud** "Build" plan | 5,000 participant minutes a month (check [pricing](https://livekit.com/pricing)) |
| Agent worker | `agent` | **LiveKit Cloud Agents** (same plan) | 1 deployment, 5 concurrent calls, 1,000 agent minutes a month; scales to zero (+10–20 s on the first call) |
| Google sign-in | Google Cloud Console | same | free |
| OpenAI | | | **paid** |

Free-tier limits change. Check each provider's pricing page before you rely on these numbers.

```mermaid
flowchart LR
    B[Browser] -- "https://site.netlify.app" --> N[Netlify<br/>SPA + /api proxy]
    N -- "/api/* (proxied, same origin)" --> R[Render<br/>FastAPI backend]
    B -- WebRTC audio --> LK[LiveKit Cloud]
    LK -- job dispatch --> AG[LiveKit Cloud Agents<br/>agent worker]
    AG -- "/internal/v1 + token" --> R
    AG -- Realtime WebSocket --> O[(OpenAI)]
    R -- "SQL (session pooler, TLS)" --> S[(Supabase Postgres<br/>+ pgvector)]
    R -- embeddings --> O
    R -- OIDC --> G[(Google)]
```

### Why Netlify proxies `/api`

The SPA calls `/api/v1/...` on its own origin. The backend uses a `SameSite=Lax` session cookie and a CSRF check that compares `Origin` with `FRONTEND_ORIGIN`. Netlify forwards `/api/*` to Render ([netlify.toml](netlify.toml) plus [frontend/scripts/netlify-redirects.mjs](frontend/scripts/netlify-redirects.mjs)), so the browser only ever talks to `https://<site>.netlify.app`. That keeps the cookie first-party, and no code changes are needed. Only `/api/*` is proxied, so the internal API is not reachable through the Netlify domain.

### Deployment files in this repo

| File | Used by | Purpose |
|---|---|---|
| [render.yaml](render.yaml) | Render | Blueprint for the backend: Docker build from the repo root, free plan, Singapore region, health check, environment variable list |
| [netlify.toml](netlify.toml) | Netlify | Builds `frontend/`, writes the `/api` proxy rule from `BACKEND_URL`, SPA fallback |
| [Dockerfile](Dockerfile) (repo root) | `lk agent create` / `lk agent deploy` | Agent image for LiveKit Cloud. The `lk` CLI always builds `./Dockerfile` and uses the current directory as the build context, so this file lives at the root. Compose still uses `agent/Dockerfile` |
| [requirements.txt](requirements.txt) (repo root) | `lk agent deploy`, root Dockerfile | Installs `./agent`. The `lk` CLI also refuses to deploy from a directory without a Python/Node manifest, and this file is that manifest |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | backend | Connection pool size. The default is 5 + 5, which fits Supabase's free session pooler (~15 connections) |
| `$PORT` | backend entrypoint | uvicorn listens on `$PORT` when the host sets it, and on 8000 otherwise |

## Before you start

1. **Push the repo to GitHub.** Render and Netlify deploy from it. Make sure `.env` is not committed (it's in `.gitignore`).
2. **Create accounts:** [Supabase](https://supabase.com), [LiveKit Cloud](https://cloud.livekit.io), [Render](https://render.com), [Netlify](https://netlify.com). You also need an OpenAI API key with Realtime access.
3. **Pick your Netlify site name now**, for example `nivara-advisor`, which gives `https://nivara-advisor.netlify.app`. Render needs this URL as `FRONTEND_ORIGIN`, and Netlify needs the Render URL, so choosing the name first avoids going back and forth. If the name is taken later, update `FRONTEND_ORIGIN` on Render.
4. **Install the LiveKit CLI** (`lk`): see the [LiveKit CLI reference](https://docs.livekit.io/reference/cli/). On Linux: `curl -sSL https://get.livekit.io/cli | bash`.

Follow the steps in order. Each step needs values from the ones before it.

---

## 1. Database: Supabase

1. **New project.** Region: **Southeast Asia (Singapore)**, the same as the Render backend. Save the database password somewhere safe.
2. **Enable pgvector:** Dashboard → **Database → Extensions** → search `vector` → enable. The first migration runs `CREATE EXTENSION IF NOT EXISTS vector`, so enabling it here first avoids permission surprises.
3. **Get the connection string:** click **Connect** at the top of the dashboard → **Session pooler**. Copy the URI, then change it to the asyncpg form:

   ```
   postgresql+asyncpg://postgres.<project-ref>:<PASSWORD>@aws-0-<region>.pooler.supabase.com:5432/postgres?ssl=require
   ```

   - Use the **session pooler on port 5432**. Don't use the direct host `db.<ref>.supabase.co`: on the free plan it has only an IPv6 address, and Render can't reach it. Don't use the transaction pooler on port 6543 either: it breaks asyncpg's prepared statements.
   - Keep `?ssl=require`.
   - If the password has characters like `@ : / ? #`, percent-encode them (for example, `@` becomes `%40`).

You don't need to create any tables. The backend runs `alembic upgrade head` and seeds the cards and knowledge base every time it starts.

## 2. Media server: LiveKit Cloud

1. In [cloud.livekit.io](https://cloud.livekit.io), create a project.
2. Go to **Settings → API keys** and note:
   - **URL**: `wss://<project>.livekit.cloud`
   - **API key** and **API secret**

The backend uses these to sign join tokens. Each token also dispatches the agent named `nivara-sales` into the call room. The agent you deploy in step 4 must be in **this same project**.

## 3. Backend: Render

### Option A: Blueprint (recommended)

1. Render → **New → Blueprint** → connect your GitHub repo. Render reads [render.yaml](render.yaml).
2. Fill in the values it asks for:

   | Key | Value |
   |---|---|
   | `DATABASE_URL` | the Supabase session pooler URL from step 1 |
   | `OPENAI_API_KEY` | your key |
   | `LIVEKIT_PUBLIC_URL` | `wss://<project>.livekit.cloud` |
   | `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | from step 2 |
   | `FRONTEND_ORIGIN` | `https://<site>.netlify.app`, exactly, with **no trailing slash** |
   | `ADMIN_EMAILS` | your email (comma-separated for several) |
   | `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | leave empty for now (step 6) |

   `JWT_SECRET` and `INTERNAL_API_TOKEN` are generated by Render. `APP_ENV=production`, `COOKIE_SECURE=true` and the pool sizes are already set.

### Option B: manual

Render → **New → Web Service** → your repo, then:
- **Language:** Docker
- **Dockerfile path:** `./backend/Dockerfile`
- **Docker build context:** `.`
- **Instance type:** Free
- **Region:** Singapore
- **Health check path:** `/healthz`

Add every environment variable from the blueprint. Generate the two secrets yourself with `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`.

### Check it

1. Watch the deploy logs. You should see the Alembic migration, then the seed step (cards plus knowledge-base embeddings, a few cents of OpenAI), then uvicorn starting.
2. Open `https://<your-backend>.onrender.com/readyz`. It should report cards seeded and the knowledge base embedded.
3. Copy **`INTERNAL_API_TOKEN`** from Render → Environment. The agent needs it in step 4.

`/docs` is turned off when `APP_ENV=production`. That's expected.

## 4. Agent worker: LiveKit Cloud Agents

1. Log the CLI in and link it to the project from step 2:

   ```bash
   lk cloud auth
   ```

2. At the **repo root**, create `.env.agent`. Both `.gitignore` and the `lk` CLI skip `.env.*` files, so it won't be committed or baked into the image:

   ```bash
   OPENAI_API_KEY=sk-...
   INTERNAL_API_TOKEN=<the value from Render, step 3>
   BACKEND_INTERNAL_URL=https://<your-backend>.onrender.com
   AGENT_NAME=nivara-sales
   # Optional overrides; leave out to use the plugin defaults
   # OPENAI_REALTIME_MODEL=
   # OPENAI_REALTIME_VOICE=
   ```

   Don't set `LIVEKIT_URL`, `LIVEKIT_API_KEY` or `LIVEKIT_API_SECRET`. LiveKit Cloud provides these to hosted agents.

3. Create and deploy the agent **from the repo root**. The CLI builds the root [Dockerfile](Dockerfile) with the repo as context:

   > Do **not** run `lk` inside `agent/`. It would build `agent/Dockerfile` (the local Docker Compose image) without the `ai/` folder, and the build fails with `"/ai/...": not found`.

   ```bash
   lk agent create --secrets-file .env.agent
   ```

   When prompted, pick the region nearest your callers. Add `--region <region>` to skip the prompt.

   This writes `livekit.toml` (project subdomain and agent id). Commit it, so later deploys know which agent to update.

4. Check the agent:

   ```bash
   lk agent status
   lk agent logs      # live tail; you should see the worker register as "nivara-sales"
   ```

Later commands:

| Task | Command |
|---|---|
| Redeploy after changing `agent/` or `ai/prompts/` | `lk agent deploy` |
| Change secrets (triggers a rolling restart) | `lk agent update-secrets --secrets-file .env.agent --overwrite` |
| List secret names | `lk agent secrets` |
| Restart | `lk agent restart` |

## 5. Frontend: Netlify

1. Netlify → **Add new site → Import an existing project** → your GitHub repo. Use the site name you picked earlier. Netlify reads [netlify.toml](netlify.toml) for the build settings (base `frontend`, command, publish `dist`, Node 22). Leave those fields as they are.
2. **Site configuration → Environment variables:** add

   ```
   BACKEND_URL=https://<your-backend>.onrender.com
   ```

   The build fails with a clear message if this is missing or not `https`.
3. Deploy. The build log should end with `Wrote dist/_redirects: /api/* -> https://<your-backend>.onrender.com/api/:splat`.
4. If the final site URL is different from the one you put in `FRONTEND_ORIGIN`, update it on Render. Render redeploys automatically.

No other frontend variables are needed. The browser gets the LiveKit URL from the backend when a call starts.

## 6. Google sign-in (optional)

The **Continue with Google** button appears only when both Google variables are set on the backend.

1. In [Google Cloud Console](https://console.cloud.google.com/) → **APIs & Services → Credentials**, open your OAuth client (type *Web application*), or create one as described in the README.
2. **Authorised JavaScript origins:** add `https://<site>.netlify.app`.
3. **Authorised redirect URIs:** add `https://<site>.netlify.app/api/v1/auth/google/callback`. The callback goes through the Netlify proxy so the cookie is set on the SPA's origin. Leave `GOOGLE_REDIRECT_URI` empty on Render; the backend derives it from `FRONTEND_ORIGIN`.
4. If the consent screen is in **Testing** mode, add every account that will sign in as a test user, or publish the app.
5. Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` on Render.

## 7. Smoke test

1. Open `https://<site>.netlify.app` and wait for the first load if the backend was asleep.
2. **Sign up** with the email from `ADMIN_EMAILS`. In DevTools → Application → Cookies, you should see `nb_session` on the **netlify.app** domain, marked `Secure`.
3. **Talk to Aria**: allow the mic. The first call after idle can take a while: the Render cold start plus 10–20 s for the agent to start. Aria should greet you by first name.
4. Ask an FAQ question, such as "Is there a fee for adding a family member's card?". This exercises pgvector search.
5. Ask for a callback to create a lead.
6. Open `/admin`. The call should be there with its transcript and tool trace, and the lead should appear under Leads.

If any step fails, see the troubleshooting section below.

## Day-to-day

- **Push to the main branch:** Render and Netlify redeploy on their own.
- **Agent or prompt changes:** run `lk agent deploy` from the repo root. Pushing to GitHub does not redeploy the agent.
- **Database migrations:** they run on every backend start, so a new Alembic revision is applied on the next deploy.
- **Evals:** keep running them locally (`make eval`). They aren't part of the online deployment.
- **Keeping Supabase awake:** a free project pauses after about a week with no activity. Restore it from the dashboard. The data is kept.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `403 csrf_failed` on login or sign-up | `FRONTEND_ORIGIN` doesn't exactly match the site URL (trailing slash, http vs https, preview URL) | Set it to `https://<site>.netlify.app` exactly. Use the production URL, not a deploy-preview URL |
| Logged in, but the next page says you're logged out | Opening the backend directly on `onrender.com`, or `COOKIE_SECURE` not `true` | Always use the Netlify URL; check `COOKIE_SECURE=true` |
| Backend deploy fails: `ModuleNotFoundError: No module named 'psycopg2'` | `DATABASE_URL` starts with `postgresql://` or `postgres://`, so SQLAlchemy picks the psycopg2 driver, which isn't installed | Use `postgresql+asyncpg://...`. Since the fix below, the backend also rewrites the plain form itself, so redeploying the latest commit is enough |
| Backend deploy fails: `Network is unreachable` / connection timeout | Using the direct `db.<ref>.supabase.co` host (IPv6 only) | Use the **session pooler** URL |
| `prepared statement "..." does not exist` | Using the transaction pooler (port 6543) | Switch to the session pooler (port 5432) |
| `remaining connection slots are reserved` / pool errors | Pool larger than the free pooler allows | Keep `DB_POOL_SIZE` + `DB_MAX_OVERFLOW` at about 10 or less |
| `permission denied to create extension "vector"` | Extension not enabled | Enable `vector` under Database → Extensions, then redeploy |
| Agent build: `"/ai/datasets/eval_scenarios.yaml": not found` / `"/ai/evaluators": not found` | `lk agent create` was run inside `agent/`, so it built `agent/Dockerfile` without the `ai/` folder | Move `agent/livekit.toml` (and `agent/.env.agent`) to the repo root, delete the generated `agent/.dockerignore`, then run `lk agent deploy` from the root. Don't run `create` again: that makes a second agent |
| `lk agent deploy`: `no agent project detected in the current directory` | No `requirements.txt`/`pyproject.toml` in the directory `lk` runs in | Run from the repo root and make sure the root [requirements.txt](requirements.txt) exists (it's part of the repo) |
| `lk agent deploy`: `package livekit-agents not found in any project files` | The CLI reads the `livekit-agents` version from the root `requirements.txt` and doesn't follow `./agent` | Keep the `livekit-agents[openai]~=1.9` line in the root [requirements.txt](requirements.txt), in sync with `agent/pyproject.toml` |
| Call starts but Aria never joins | Agent in a different LiveKit project, `AGENT_NAME` mismatch, or agent not running | `lk agent status`; check the backend's `LIVEKIT_*` values belong to the same project as `lk cloud auth`; `AGENT_NAME=nivara-sales` on both sides |
| Agent logs show `401` from `/internal/v1` | `INTERNAL_API_TOKEN` differs between Render and the agent | Copy the Render value into `.env.agent`, then `lk agent update-secrets --secrets-file .env.agent --overwrite` |
| Agent logs show timeouts calling the backend | Backend asleep, or `BACKEND_INTERNAL_URL` wrong | Check the URL is `https://<backend>.onrender.com`, with no `/internal` suffix |
| Google: `redirect_uri_mismatch` | Redirect URI not registered exactly | Register `https://<site>.netlify.app/api/v1/auth/google/callback` |
| Netlify build: `BACKEND_URL is not set` | Missing site environment variable | Add it, then trigger a redeploy |
| Mic prompt never appears | Page not on HTTPS | Use the `https://` Netlify URL |

## Security notes for this setup

- **The internal API is on the public internet.** The agent runs on LiveKit Cloud and the backend on Render, so `/internal/v1` sits on `https://<backend>.onrender.com`, protected only by `INTERNAL_API_TOKEN` (compared in constant time). Keep the token long and random, never put it in the frontend, and rotate it on both sides if it leaks. A private network between agent and backend needs a paid plan or a single host.
- **Secrets live in three places:** Render environment, LiveKit agent secrets, and your local `.env.agent`. None of them is in git.
- **API docs (`/docs`) are off** in production.
- **OpenAI spend** is limited by the app's own quotas (`CALLS_PER_DAY`, the 10-minute `CALL_MAX_MINUTES` cap). Also set a monthly budget limit in the OpenAI dashboard.

## Free fallback if a tier disappears

An [Oracle Cloud Always Free](https://www.oracle.com/cloud/free/) Arm VM can run the existing `docker compose` stack almost as it is, including self-hosted LiveKit with UDP. You'd then manage TLS (for example, Caddy), firewall rules for LiveKit's ports (7880, 7881, 7882/udp), and `LIVEKIT_NODE_IP`/`LIVEKIT_PUBLIC_URL` yourself. Oracle asks for a card to verify your identity.
