# Employee Work Management System

A complete, deployable web application for approximately **50 employees**, managers, and administrators — where **Excel `.xlsx` workbooks inside your personal Google Drive are the ONLY persistent database**.

No SQLite, PostgreSQL, MySQL, MongoDB, Firebase, Supabase, Redis, local JSON database, or browser `localStorage` data store is used.

---

## Architecture Overview

```text
Browser (Admin / Manager / Employee Portals)
   │  HTTPS + JWT Bearer Token (ephemeral sessionStorage only)
   ▼
Render Static Site (HTML / CSS / JS)
   │  API calls to API_BASE_URL
   ▼
Render Web Service — FastAPI (ONE instance, uvicorn --workers 1)
   ├── RBAC & Auth (Argon2id hashes, JWT + Token Version revocation, rate limiter)
   ├── Single-Writer Queue (serializes ALL writes safely)
   ├── Controlled In-Memory Read Cache (TTL + immediate invalidation after writes)
   ├── Operation Journal & Startup Recovery Manager
   └── Google Drive API v3 (OAuth 2.0, least-privilege scope: drive.file)
          │
          ▼
My Personal Google Drive
Employee_Work_Management/
├── System/
│   ├── Master_Index.xlsx       (Folders, Workbooks, TaskLocationIndex, SystemMeta)
│   ├── Storage_Config.xlsx     (Configurable thresholds & app settings)
│   ├── Operation_Journal.xlsx  (Durable write-ahead log for recovery)
│   └── Activity_Log.xlsx       (Audit trail of user actions)
├── Active_Data/
│   └── Employee_Data_001.xlsx  (Employees, Users, Tasks, TaskUpdates, OperationLog)
└── Archives/
    └── Archive_001/            (Rotated Employee_Data_XXX.xlsx — never auto-deleted)
```

---

## Important Limitations & Honest Engineering Notes

Please understand these real constraints before deploying for 50 users:

1. **Not a relational database:** Excel `.xlsx` workbooks in Google Drive do **not** provide database-grade ACID transactions, row-level locking, or horizontal multi-writer scaling.
2. **Single-writer requirement:** Always run **one** Render backend instance and **one** Uvicorn worker (`--workers 1`). Never launch multiple independent writer processes against the same Drive workbooks.
3. **Write latency & bursts:** Each durable write downloads/updates/uploads Excel files via Google Drive API (typically 1–3 seconds per queued write). If 20 employees click "Save" at the exact same second, writes queue sequentially and may take 20–60 seconds to finish. Read requests are served quickly from the short-TTL memory cache (invalidated immediately on write).
4. **Remaining recovery risks:** The durable `Operation_Journal.xlsx` + workbook `OperationLog` IDs handle most crashes between upload and journal completion without double-applying operations. However:
   - If someone manually deletes rows from `OperationLog` in Google Drive, idempotency is weakened.
   - If a crash occurs *mid-HTTP-upload* before Drive finishes committing, the operation is flagged for Admin review (`NEEDS_ADMIN_ATTENTION`).
   - Do not claim or expect mathematically guaranteed zero data loss or exactly-once semantics from Google Drive + Excel.
5. **Google Drive quota:** All folders (`Active_Data`, `Archives`, `System`) inside your personal Gmail account share the **same** Google account storage quota (typically 15 GB free across Gmail, Photos, and Drive). Workbook rotation keeps individual Excel files fast and manageable — it does **not** add free storage capacity.
6. **Render Free Tier limits:**
   - Free web services sleep after ~15 minutes of inactivity and take ~30–60 seconds to wake up on the first request.
   - Render's local filesystem is ephemeral and is **never** used to store permanent application data.
   - Because Render Free can restart/spin down at any time, always store `GOOGLE_REFRESH_TOKEN` and `JWT_SECRET` in Render Environment Variables.
7. **Google OAuth Testing Mode expiration:** If your Google Cloud OAuth consent screen stays in **Testing** mode, Google **expires refresh tokens every 7 days**. Publish the app to **In production** (you can still authorize your own personal Gmail with the "unverified app" warning screen) so the refresh token continues working long-term.

---

## Project Structure

```text
employee-work-management/
├── frontend/
│   ├── index.html              # Smart role-based router
│   ├── login.html              # Login + Forgot Password / Admin Reset Request
│   ├── setup.html              # First-Time Setup Wizard
│   ├── build-config.js         # Injects API_BASE_URL at Render build time
│   ├── admin/index.html        # Admin Console (12 live views)
│   ├── manager/index.html      # Manager Portal (7 live views)
│   ├── employee/index.html     # Employee Workspace (4 live views)
│   ├── css/styles.css          # Modern responsive design system
│   └── js/                     # config.js, api.js, ui.js, login.js, setup.js, admin.js, manager.js, employee.js
├── backend/
│   ├── main.py                 # FastAPI entrypoint
│   ├── config.py               # Env-backed settings
│   ├── auth/                   # Argon2id, JWT, RBAC deps, rate limiter
│   ├── api/                    # setup, auth, admin, tasks, portals, reports routes
│   ├── drive/                  # Google OAuth 2.0 & Drive API v3 client
│   ├── storage/                # schemas, openpyxl I/O, cache, engine + rotation
│   ├── queue/                  # Single-writer asyncio queue
│   ├── recovery/               # Startup journal recovery manager
│   ├── reports/                # .xlsx report generators
│   └── utils/                  # IDs, UTC dates, validation + formula-injection protection
├── scripts/
│   └── get_refresh_token.py    # Optional local CLI helper to get GOOGLE_REFRESH_TOKEN
├── tests/
│   └── test_end_to_end.py      # Full integration tests (in-memory mock Drive for tests only)
├── requirements.txt
├── requirements-dev.txt
├── render.yaml
├── .env.example
└── .gitignore
```

---

## Step-by-Step Deployment Guide (Beginner Friendly)

Every step requiring **your action** is marked with **[YOUR ACTION]**.

### Part 1: Set Up Google Cloud Console (Personal Gmail)

1. **[YOUR ACTION]** Go to [Google Cloud Console](https://console.cloud.google.com/) and sign in with your **personal Gmail account**.
2. **[YOUR ACTION]** Create a new project (e.g., `employee-work-mgmt`).
3. **[YOUR ACTION]** Open **APIs & Services → Library**, search for **Google Drive API**, and click **Enable**.
4. **[YOUR ACTION]** Open **APIs & Services → OAuth consent screen**:
   - User Type: **External** (required for personal Gmail).
   - Fill in App name (e.g., `Employee Work Management`), User support email (your Gmail), and Developer contact email (your Gmail).
   - Click **Save and Continue**.
   - **Scopes**: Click **Add or Remove Scopes** and select **`https://www.googleapis.com/auth/drive.file`** (minimum necessary scope — the app can only see files it creates itself).
   - **Test users**: Add your personal Gmail address.
   - **Important for long-term use**: After confirming the app works, return here and click **Publish App** (move from *Testing* to *In production*) so Google stops expiring your refresh token every 7 days! You do **not** need Google verification just to connect your own personal Gmail — click *Advanced → Go to [App Name] (unsafe)* once when authorizing yourself.
5. **[YOUR ACTION]** Open **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - Application type: **Web application**.
   - Name: `EWM Render Backend`.
   - Leave **Authorized redirect URIs** open — you will add your Render backend URL after Step 2 (or add `http://localhost:8000/api/setup/oauth/callback` if testing locally).
   - Copy your **Client ID** (`GOOGLE_CLIENT_ID`) and **Client Secret** (`GOOGLE_CLIENT_SECRET`). Save them privately — **never commit them to GitHub or share them in chat**.

### Part 2: Push Code to GitHub

1. **[YOUR ACTION]** Create a **private** repository on GitHub (recommended).
2. **[YOUR ACTION]** Extract the project ZIP, open a terminal inside `employee-work-management/`, and run:
   ```bash
   git init
   git add .
   git commit -m "Initial commit: Employee Work Management System"
   git branch -M main
   git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPO.git
   git push -u origin main
   ```
   (Verify `.env`, `*.xlsx`, and any credentials are ignored by `.gitignore`.)

### Part 3: Deploy Frontend + Backend Together as ONE Render Web Service (Free Tier)

This project is pre-configured so **one FastAPI Web Service** serves **both** the API (`/api/*`) and the frontend web app (`/`, `/login.html`, `/setup.html`, `/admin/`, `/manager/`, `/employee/`) from a **single URL** — no separate Static Site, no `API_BASE_URL`, and no CORS setup needed!

1. **[YOUR ACTION]** Sign in at [Render](https://render.com/) and connect your GitHub repository.
2. Click **New → Web Service** and select your repo:
   - Runtime: **Python 3**
   - Root Directory: *(leave blank; or `employee-work-management` if your repo has an outer folder)*
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT --workers 1`
   - Plan: **Free**
   - Health Check Path: `/api/health`
3. Add Environment Variables (do NOT commit secrets to Git):
   - `APP_ENV` = `production`
   - `JWT_SECRET` = *(generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"`)*
   - `SETUP_TOKEN` = *(generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`)*
   - `GOOGLE_CLIENT_ID` = *(from Google Cloud Console)*
   - `GOOGLE_CLIENT_SECRET` = *(from Google Cloud Console)*
   - `GOOGLE_REDIRECT_URI` = `https://hasper-employee-work-management-system.onrender.com/api/setup/oauth/callback`
   - `GOOGLE_REFRESH_TOKEN` = *(fill in during Part 4 below)*
4. **[YOUR ACTION]** Go back to **Google Cloud Console → Credentials → your OAuth Client ID** and configure:
   - **Authorized JavaScript origins:**
     ```text
     https://hasper-employee-work-management-system.onrender.com
     ```
   - **Authorized redirect URIs:**
     ```text
     https://hasper-employee-work-management-system.onrender.com/api/setup/oauth/callback
     ```
   Save changes.

*(Optional: If you ever want to host the frontend separately on a Render Static Site, set `API_BASE_URL` on the Static Site with build command `node build-config.js`, and set `FRONTEND_ORIGINS` on the backend.)*

### Part 4: Connect Google Drive & Create First Admin Account

1. **[YOUR ACTION]** Open `https://hasper-employee-work-management-system.onrender.com/setup.html` in your browser.
2. **[YOUR ACTION]** Enter your `SETUP_TOKEN` and click **Connect Google Account**.
3. **[YOUR ACTION]** Sign in with your personal Gmail account and grant access. (If you see "Google hasn't verified this app", click *Advanced → Go to [App Name]*.)
4. **[YOUR ACTION]** The callback page displays your **`GOOGLE_REFRESH_TOKEN` ONCE**. Copy it immediately and paste it into **Render → Backend Service → Environment → `GOOGLE_REFRESH_TOKEN`**, then save (Render will redeploy with the token permanently stored in environment variables).
5. **[YOUR ACTION]** Return to `/setup.html`, click **Create Drive Folders & Workbooks**. Confirm you see `Employee_Work_Management/` appear inside your Google Drive!
   - *(Optional)* Copy the printed `Root Folder ID` into `DRIVE_ROOT_FOLDER_ID` on Render for faster cold-start discovery.
6. **[YOUR ACTION]** Complete **Step 3: Create First Administrator Account** with a strong password. Once created, Step 3 **permanently locks**.
7. **[YOUR ACTION]** Sign in at `/login.html`, add your employees and managers, assign team members to managers, and start tracking work!

---

## Local Development (Optional)

```bash
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env      # Edit with your local Google OAuth credentials
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Then open `http://localhost:8000/setup.html`.

Run the automated test suite (uses an isolated in-memory mock Drive strictly inside tests):

```bash
pytest -v
```

---

## Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `Google Drive authorization expired or was revoked` | Your OAuth consent screen is probably in **Testing** mode (7-day refresh token expiration). Publish it to **In production**, reconnect via `/setup.html`, and update `GOOGLE_REFRESH_TOKEN` in Render. |
| `No Refresh Token Returned` | Google only issues a refresh token on first consent or when forced. Go to Google Account → Security → Third-party apps, remove this app, then reconnect via `/setup.html`. |
| `CORS error` in browser console | Ensure `FRONTEND_ORIGINS` on Render Backend matches your exact Static Site URL (`https://...`, no trailing slash). |
| `API_BASE_URL is not configured` | Ensure `API_BASE_URL` is set on the Render **Static Site** and `buildCommand` is `node build-config.js`, then trigger a manual redeploy. |
| `Cannot reach the backend server` | Render Free Tier sleeps after inactivity. Wait 30–60 seconds and refresh. |
| `Google Drive storage critically low` | Free up space in your personal Google account (empty Google Drive Trash, clean up large files/Gmail attachments/Photos), then retry. |
| `NEEDS_ADMIN_ATTENTION` in Workbooks & Recovery | Review the operation ID and message in **Admin → Workbooks & Recovery**, inspect the corresponding `.xlsx` file in Google Drive, and click **Run Recovery Check** if transient. |
| `Invalid setup token` | Enter the exact `SETUP_TOKEN` configured in Render → Backend → Environment Variables. |
