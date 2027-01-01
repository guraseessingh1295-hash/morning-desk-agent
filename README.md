# Morning Desk Free AI Agent (Daily 8:30 AM IST)

Automatically logs into your **J.A.R.V.I.S. Workspace** every morning at **8:30 AM IST (`03:00 UTC`)**, reads `Workspace`, resets and parses `Screener` for exact 52-week-high counts, runs quick-ask queries on `Desk` (`Market breadth`, `Top movers`, `My watchlist`), generates a concise briefing using **Google Gemini's free API tier**, and sends it to you via **Telegram** and/or **Email (Gmail)** — completely free, even when your computer is off.

## Option A: Free Cloud Automation via GitHub Actions (Recommended)

GitHub Actions free tier gives private repositories 2,000 minutes/month (this agent uses ~1–2 minutes/day ≈ 45 minutes/month).

1. **Create a private GitHub repo** and upload/push this folder (`morning_desk_agent/`) to the repo root (make sure `.github/workflows/morning_desk.yml` is at the root of the repo, and do **not** upload `.env`).
2. **Add Repository Secrets** (*Settings → Secrets and variables → Actions → New repository secret*):
   - Required:
     - `DESK_URL` — your current app URL (update anytime if the sandbox URL changes)
     - `DESK_USERNAME` — your J.A.R.V.I.S. login username
     - `DESK_PASSWORD` — your J.A.R.V.I.S. login password
     - `GEMINI_API_KEY` — free key from [Google AI Studio](https://aistudio.google.com/apikey)
   - Delivery — set **Telegram**, **Email**, or both:
     - **Telegram (free & instant):**
       - `TELEGRAM_BOT_TOKEN` — create a bot with `@BotFather` in Telegram
       - `TELEGRAM_CHAT_ID` — message your bot once, then visit `https://api.telegram.org/bot<TOKEN>/getUpdates` to copy your `chat.id`
     - **Email (free Gmail SMTP):**
       - `SMTP_USER` — your Gmail address
       - `SMTP_PASS` — a 16-character [Gmail App Password](https://myaccount.google.com/apppasswords) (not your normal Gmail password)
       - `EMAIL_TO` — recipient email (defaults to `SMTP_USER` if omitted)
   - Optional overrides: `GEMINI_MODEL`, `RESET_SCREENER_FILTERS`, `DESK_PROMPTS`, `DESK_TABS`.
3. **Test it once manually:** Go to the **Actions** tab → **Morning Desk 8:30 AM IST** → **Run workflow**.
4. From then on, it runs automatically every day at **03:00 UTC (8:30 AM IST)**.
   - Want weekdays only (Mon–Fri)? Change `cron: "0 3 * * *"` to `cron: "0 3 * * 1-5"` in [morning_desk.yml](.github/workflows/morning_desk.yml).

*(Note: GitHub Actions scheduled cron runs can occasionally start a few minutes after the exact minute during peak UTC hours.)*

## Option B: Run Locally on Your Computer

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env        # fill in credentials locally
python agent.py
```

Schedule daily at 8:30 AM IST (if your system timezone is IST):
- **Linux / macOS (`crontab -e`):**
  ```cron
  30 8 * * * cd /path/to/morning_desk_agent && .venv/bin/python agent.py
  ```
- **Windows:** Task Scheduler → Daily at `08:30` → run `.venv\Scripts\python.exe agent.py`.

> Note: This agent summarizes only dated facts visibly shown on your app screen — research, not investment advice.
