# Review Engine demo: login, roles and plan limits

[![CI](https://github.com/Dev-Fola/review-engine-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/Dev-Fola/review-engine-demo/actions/workflows/ci.yml)

A small Flask web app around the [Review Request Engine](https://github.com/Dev-Fola/ai-automation-portfolio/blob/main/case-studies/03-review-request-engine.md)'s response drafter. Users sign in, see the drafts for their business, and, if they're an admin on a plan with drafts left today, draft new review responses grounded in the business's own past replies.

**Status:** built and tested, not yet in production with paying customers. All data is a fictional sample business.

**Live demo:** https://review-engine-demo.onrender.com (free tier: the app sleeps when idle, so the first visit can take up to 2 minutes; refresh if you see Render's loading screen)

**Try it:** `demo-admin` / DEMOPASSWORD1 · `demo-viewer` / DEMOPASSWORD2. Sample data only; the database resets on each restart.

## What it shows

| | Admin | Viewer |
|---|---|---|
| See the business's drafts and today's usage | yes | yes |
| Draft a new response | yes, within the plan's daily limit | no (403) |
| Add users, change the plan, read the audit log | yes | no (403) |

| Plan | Drafts per business per day |
|---|---|
| Free | 3 |
| Pro | 25 |

These limits are demo values, not real pricing. The admin page has a plan switch so you can watch the limit change; in a real product the plan would come from billing.

Each draft shows which past responses it was grounded on, using the [retrieval module](https://github.com/Dev-Fola/ai-automation-portfolio/tree/main/code/review-request-engine/retrieval) from the portfolio.

## Auth design

**Passwords**
- Hashed with **scrypt** (Werkzeug), salted per user. Plain passwords are never stored or logged. A test checks the database holds only hashes.
- At least 12 characters for every account, including the demo accounts.
- Demo passwords come from environment variables set in the hosting dashboard. Nothing secret is in the code or the repo.

**Login**
- **Same answer for every failure.** "Wrong username or password" whether the user exists or not, and an unknown username still runs one scrypt check, so timing doesn't reveal which usernames exist.
- **Throttling:** 5 failed attempts per username and IP address within 15 minutes locks that login out, even with the right password, until the window passes.
- **New session on login.** The old session is cleared first, which prevents session fixation.
- **No open redirects.** The `?next=` page after login must be a path on this site.

**Sessions**
- Flask's signed session cookie: `HttpOnly`, `SameSite=Lax`, `Secure` in production, expires after 8 hours.
- The app refuses to start in production without a `SECRET_KEY`. Render generates a random one.

**Authorization**
- Roles are checked on the server for every protected route, not just hidden in the page. A viewer who posts to `/drafts` directly gets a 403.
- **Every query is scoped to the signed-in user's business.** A test creates a second business and confirms it can't see the first one's drafts.

**Plan limits**
- Enforced on the server with one atomic database update ("add 1 if under the limit"), so two requests at once can't both squeeze past the last slot.
- Counted per business per UTC day.
- There's also a site-wide daily cap on AI model calls (30 by default) so a public demo can't burn through a free API quota. Past it, drafts fall back to demo mode.

**Request safety**
- Every form that changes something carries a CSRF token, checked on the server.
- A strict Content-Security-Policy (no inline scripts or styles), plus `X-Frame-Options: DENY`, `nosniff` and `no-store` caching on pages.
- An audit log records logins, failed logins, lockouts, drafts (with what they were grounded on), blocked drafts, user creation and plan changes. Admins can read their business's log.

## Limits (honest version)

- **Demo-grade, not production-grade.** Use a managed identity provider, or at least a security review, before real customers.
- **No password reset, email verification or multi-factor login.** Admins create accounts directly.
- **Throttling is in memory.** It resets when the app restarts and only works with one server process (the start command runs one).
- **The database resets.** Render's free tier has no persistent disk, so SQLite is wiped on every redeploy or restart, and the demo users are re-created from the environment variables. A real deployment needs a hosted database.
- **The free server sleeps.** Render's free tier spins down when idle, so the first visit can take a little while to load.
- **Plans are a demo switch,** not tied to payments.
- **No AI by default.** Without a `GEMINI_API_KEY`, the app runs in demo mode and shows the exact grounded prompt instead of a draft. It never fakes AI output.

## Run it locally (free)

```bash
pip install -r requirements.txt
python -m pytest -q            # 15 tests: hashing, login, lockout, CSRF, roles, plan limits, account isolation, headers

copy .env.example .env         # macOS/Linux: cp .env.example .env
# set DEMO_ADMIN_PASSWORD and DEMO_VIEWER_PASSWORD (12+ characters each) in .env
python app/main.py             # then open http://localhost:5000 and sign in as demo-admin or demo-viewer
```

## Deploy free on Render

The repo includes [`render.yaml`](render.yaml). On Render: **New → Blueprint**, pick this repo, then type the two demo passwords (and optionally a Gemini key) into the dashboard when asked. Render generates `SECRET_KEY` itself and uses the free plan.

## Layout

```
app/main.py        routes, security headers, plan gating
app/auth.py        password checks, sessions, CSRF, throttling, role decorators
app/db.py          SQLite schema, atomic usage counter, audit log, demo seed
app/drafts.py      retrieval + prompt, optional Gemini call, demo mode
app/retrieval.py   TF-IDF retrieval (from the portfolio)
app/prompt.py      grounded prompt (from the portfolio)
app/templates/     pages
data/              fictional sample business and its past responses
tests/test_app.py  15 tests
render.yaml        free Render deployment
```
