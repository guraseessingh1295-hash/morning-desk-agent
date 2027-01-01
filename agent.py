"""Free Morning Desk AI Agent tailored for J.A.R.V.I.S. Workspace.

Workflow:
1. Opens DESK_URL in headless Chromium (Playwright) and signs in via /login.html.
2. Captures the Workspace landing screen.
3. Opens the Screener tab, resets saved filters (optional), reads the full
   results table, and computes exact 52-week high counts in Python.
4. Opens the Desk ("Ask the desk") tab and queries deterministic chips such as
   "Market breadth", "Top movers", and "My watchlist".
5. Optionally captures any extra tabs listed in DESK_TABS.
6. Sends all captured screenshots, text, and exact table stats to Google Gemini's
   free tier to produce a concise morning desk briefing matching your format.
7. Prints the briefing, saves it under output/, and optionally sends it to
   Telegram via the free Bot API.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout, sync_playwright


def parse_pct(raw: str) -> Optional[float]:
    cleaned = raw.replace(",", "").replace("\u2212", "-").replace("\u2013", "-")
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", cleaned)
    return float(m.group(1)) if m else None


def compute_screener_stats(page: Page) -> str:
    """Extract Screener table rows and compute exact 52W-high counts."""
    try:
        rows_data = page.evaluate(
            """() => {
                const table = document.querySelector('table');
                if (!table) return null;
                const headers = Array.from(table.querySelectorAll('thead th'))
                    .map(th => th.innerText.trim().toUpperCase());
                const rows = Array.from(table.querySelectorAll('tbody tr')).map(tr =>
                    Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim())
                );
                return { headers, rows };
            }"""
        )
    except Exception:
        return "Table parsing unavailable; rely on screenshot and screen text."

    if not rows_data or not rows_data.get("rows"):
        return "No HTML table detected on Screener tab; rely on screenshot and screen text."

    headers: List[str] = rows_data["headers"]
    rows: List[List[str]] = rows_data["rows"]

    def find_col(*keywords: str) -> Optional[int]:
        for idx, h in enumerate(headers):
            if all(k in h for k in keywords):
                return idx
        return None

    col_inst = find_col("INSTRUMENT") or 0
    col_last = find_col("LAST")
    col_1d = find_col("1D")
    col_52w = find_col("52W")

    parsed: List[Dict[str, object]] = []
    nifty_line = None

    for cells in rows:
        if not cells or col_inst >= len(cells):
            continue
        inst_text = cells[col_inst].replace("\n", " | ")
        upper = inst_text.upper()
        last_val = cells[col_last] if col_last is not None and col_last < len(cells) else ""
        chg_1d = cells[col_1d] if col_1d is not None and col_1d < len(cells) else ""
        from_52w_raw = cells[col_52w] if col_52w is not None and col_52w < len(cells) else ""
        from_52w = parse_pct(from_52w_raw)

        if "NIFTY 50" in upper and ("INDICE" in upper or "INDEX" in upper or "^NSEI" in upper):
            nifty_line = f"{inst_text} | LAST: {last_val} | 1D: {chg_1d} | FROM 52W HIGH: {from_52w_raw}"

        lines = [ln.strip() for ln in cells[col_inst].splitlines() if ln.strip()]
        display_name = lines[0] if lines else inst_text
        ticker = lines[1].split("·")[0].strip() if len(lines) > 1 else display_name
        is_nse_stock = ticker.upper().endswith(".NS")

        parsed.append(
            {
                "name": display_name,
                "ticker": ticker,
                "is_nse_stock": is_nse_stock,
                "last": last_val,
                "chg_1d": chg_1d,
                "from_52w": from_52w,
                "from_52w_raw": from_52w_raw,
            }
        )

    def summarize_group(label: str, items: List[Dict[str, object]]) -> List[str]:
        with_52w = [r for r in items if r["from_52w"] is not None]
        within_3 = [r for r in with_52w if r["from_52w"] >= -3.0]  # type: ignore[operator]
        within_1 = [r for r in with_52w if r["from_52w"] >= -1.0]  # type: ignore[operator]
        at_high = [r for r in with_52w if r["from_52w"] == 0.0]
        return [
            f"{label}: {len(with_52w)} rows with 52W% | within 3%: {len(within_3)} | "
            f"within 1%: {len(within_1)} | at high (0.0%): {len(at_high)}"
        ]

    nse_stocks = [r for r in parsed if r["is_nse_stock"]]
    summary_lines = [f"Total Screener rows parsed: {len(parsed)}"]
    if nse_stocks:
        summary_lines.extend(summarize_group("NSE stocks (.NS)", nse_stocks))
    summary_lines.extend(summarize_group("All rows", parsed))

    if nifty_line:
        summary_lines.append(f"NIFTY 50 Index row: {nifty_line}")

    target_pool = nse_stocks if nse_stocks else parsed
    with_52w = [r for r in target_pool if r["from_52w"] is not None]
    closest = sorted(with_52w, key=lambda r: float(r["from_52w"]), reverse=True)[:8]  # type: ignore[arg-type]
    if closest:
        top_str = "; ".join(
            f"{r['ticker']} ({r['name']}) {r['last']} ({r['from_52w_raw']} from 52W high, 1D {r['chg_1d']})"
            for r in closest
        )
        summary_lines.append(f"Closest to 52W high: {top_str}")

    return "\n".join(summary_lines)


def build_prompt(
    screen_date_str: str,
    tab_texts: List[Tuple[str, str]],
    screener_stats: str,
) -> str:
    combined_text = "\n\n".join(
        f"=== SCREEN / TAB: {name} ===\n{text[:15000]}" for name, text in tab_texts
    )
    return f"""You are a concise Indian equities morning desk assistant.
Run date context: {screen_date_str}

Read the attached screenshot(s), extracted screen text, and exact Python-computed Screener stats from the J.A.R.V.I.S. Workspace app.

Write a tight, plain-text morning desk briefing matching this style:

Morning desk — <Weekday> <D Mon YYYY>. NIFTY 50 <level> (<1D pct if shown>); <X> of <Y> <universe> sit within 3% of their 52-week high, <Z> within 1%. At/near high: <TICKER> (<price>, <dist%>), ... <Snapshot date line from top bar, e.g. NSE 28 Dec 2026 / US 29 Dec 2026.>

Highlights from Desk / Screener:
<1-2 compact lines summarizing top movers / market breadth / watchlist changes strictly from the screen.>

Trade picks from the app, <close date>:
<ONLY include "Bigger targets (0.6R)" and "80%+ hit rate" lines if those exact trade-pick sections are actually visible on screen! Otherwise write one short line: "No trade picks or targets shown on this screen (deterministic EOD facts only).">

<One short status line for credits/team/plan badge if visible, e.g. Free plan / desk status.> Research, not investment advice.

Strict rules:
- Use ONLY numbers, tickers, snapshot dates, and statuses visibly present in the screenshot(s), extracted text, or Python-computed Screener stats below.
- Prefer the Python-computed Screener counts when counting rows near 52-week highs.
- Do NOT invent 0.6R targets, 80%+ hit-rate picks, stops, or credit counts if they are not on screen.
- Preserve exact decimal precision and currency symbols shown in the app.
- Plain text only (no markdown headers, no bullet points, no preamble).

Python-computed Screener stats:
{screener_stats}

Extracted screen text:
{combined_text}
"""


def login_if_needed(page: Page, username: str, password: str) -> None:
    """Handle the J.A.R.V.I.S. /login.html screen when redirected there."""
    page.wait_for_load_state("networkidle", timeout=30000)

    is_login = "login" in page.url.lower() or page.get_by_role("button", name="Sign in").count() > 0
    if not is_login:
        return

    if not username or not password:
        raise RuntimeError(
            "App redirected to the sign-in page, but DESK_USERNAME / DESK_PASSWORD "
            "are not set in your .env file."
        )

    user_input = page.get_by_label("Username")
    if user_input.count() == 0:
        user_input = page.locator("input[type='text'], input[name*='user' i]").first

    pass_input = page.get_by_label("Password")
    if pass_input.count() == 0:
        pass_input = page.locator("input[type='password']").first

    user_input.fill(username)
    pass_input.fill(password)

    sign_in_btn = page.get_by_role("button", name="Sign in")
    if sign_in_btn.count() == 0:
        sign_in_btn = page.locator("button[type='submit'], input[type='submit']").first

    sign_in_btn.click()
    page.wait_for_url(lambda url: "login" not in url.lower(), timeout=20000)
    page.wait_for_load_state("networkidle", timeout=30000)


def click_nav_tab(page: Page, label: str) -> bool:
    """Click a top navigation tab or button by exact label."""
    for locator in (
        page.locator("header, nav").get_by_role("link", name=label, exact=True),
        page.locator("header, nav").get_by_role("button", name=label, exact=True),
        page.get_by_role("tab", name=label, exact=True),
        page.get_by_role("button", name=label, exact=True),
        page.get_by_text(label, exact=True),
    ):
        if locator.count() > 0:
            locator.first.click()
            page.wait_for_timeout(1200)
            return True
    return False


def capture_workspace(
    page: Page,
    reset_screener: bool,
    desk_prompts: List[str],
    extra_tabs: List[str],
    wait_seconds: float,
) -> Tuple[List[bytes], List[Tuple[str, str]], str]:
    """Capture Workspace, Screener (with exact Python stats), Desk prompts, and extra tabs."""
    page.wait_for_timeout(int(wait_seconds * 1000))

    screenshots: List[bytes] = []
    tab_texts: List[Tuple[str, str]] = []
    screener_stats = "Screener tab not captured."

    def grab(label: str) -> None:
        screenshots.append(page.screenshot(full_page=True, type="png"))
        body_text = page.locator("body").inner_text()
        tab_texts.append((label, body_text))

    # 1. Landing / Workspace screen
    grab("Workspace")
    try:
        diag = page.evaluate(
            """() => {
                const navItems = Array.from(document.querySelectorAll('header a, header button, nav a, nav button, [role="tab"]'))
                    .map(el => el.innerText.trim().replace(/\\s+/g, ' '))
                    .filter(Boolean);
                const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
                    .map(el => el.innerText.trim().replace(/\\s+/g, ' '))
                    .filter(Boolean);
                const tables = Array.from(document.querySelectorAll('table')).map((t, i) => ({
                    i,
                    headers: Array.from(t.querySelectorAll('thead th')).map(th => th.innerText.trim()),
                    rowCount: t.querySelectorAll('tbody tr').length
                }));
                return {
                    url: location.href,
                    title: document.title,
                    navItems: [...new Set(navItems)].slice(0, 40),
                    headings: [...new Set(headings)].slice(0, 30),
                    tables
                };
            }"""
        )
        print(f"[diag] url={diag['url']} title={diag['title']}", file=sys.stderr)
        print(f"[diag] nav={diag['navItems']}", file=sys.stderr)
        print(f"[diag] headings={diag['headings']}", file=sys.stderr)
        print(f"[diag] tables={diag['tables']}", file=sys.stderr)
        landing_text = tab_texts[0][1] if tab_texts else ""
        print("[diag] landing_text_start\n" + landing_text[:3500] + "\n[diag] landing_text_end", file=sys.stderr)
    except Exception as exc:
        print(f"[diag] error: {exc}", file=sys.stderr)

    # 2. Screener tab
    if click_nav_tab(page, "Screener"):
        if reset_screener:
            reset_btn = page.get_by_role("button", name="Reset", exact=True)
            if reset_btn.count() > 0:
                reset_btn.first.click()
                page.wait_for_timeout(800)
                run_btn = page.get_by_role("button", name="Run screen", exact=True)
                if run_btn.count() > 0:
                    run_btn.first.click()
                    page.wait_for_timeout(1200)
        screener_stats = compute_screener_stats(page)
        grab("Screener")
    else:
        print("[warn] Screener tab not found.", file=sys.stderr)

    # 3. Desk ("Ask the desk") tab with deterministic quick-ask queries
    if click_nav_tab(page, "Desk"):
        for prompt in desk_prompts:
            prompt = prompt.strip()
            if not prompt:
                continue
            try:
                chip = page.get_by_role("button", name=prompt, exact=True)
                if chip.count() > 0:
                    chip.first.click()
                    page.wait_for_timeout(1200)
                    continue

                input_box = page.locator(
                    "input[placeholder*='Ask about' i], textarea[placeholder*='Ask about' i]"
                ).first
                if input_box.count() > 0:
                    input_box.fill(prompt)
                    ask_btn = page.get_by_role("button", name="Ask", exact=True)
                    if ask_btn.count() > 0:
                        ask_btn.first.click()
                    else:
                        input_box.press("Enter")
                    page.wait_for_timeout(1200)
            except PlaywrightTimeout:
                print(f"[warn] Timed out querying Desk prompt: {prompt}", file=sys.stderr)
        grab("Desk")
    else:
        print("[warn] Desk tab not found.", file=sys.stderr)

    # 4. Optional extra tabs (useful if ?v=13 has additional tabs like Trade Desk / Scanner)
    for tab in extra_tabs:
        tab = tab.strip()
        if not tab or tab in {"Workspace", "Screener", "Desk"}:
            continue
        try:
            if click_nav_tab(page, tab):
                grab(tab)
            else:
                print(f"[warn] Extra tab not found on screen: {tab}", file=sys.stderr)
        except PlaywrightTimeout:
            print(f"[warn] Timed out switching to tab: {tab}", file=sys.stderr)

    return screenshots, tab_texts, screener_stats


def now_ist() -> dt.datetime:
    try:
        tz = ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        tz = dt.timezone(dt.timedelta(hours=5, minutes=30), name="IST")
    return dt.datetime.now(tz)


def build_deterministic_briefing(
    now: dt.datetime,
    tab_texts: List[Tuple[str, str]],
    screener_stats: str,
) -> str:
    date_label = f"{now.strftime('%A')} {now.day} {now.strftime('%b %Y')}"
    text_by_tab = dict(tab_texts)

    # Pull snapshot date line from top bar text if present
    snapshot_line = ""
    for body in text_by_tab.values():
        m = re.search(r"EOD snapshot[^\n]{0,80}", body, flags=re.IGNORECASE)
        if m:
            snapshot_line = m.group(0).strip()
            break

    lines = [f"Morning desk — {date_label}.", "", screener_stats.strip()]
    if snapshot_line:
        lines.append(snapshot_line)

    desk_body = text_by_tab.get("Desk", "").strip()
    if desk_body:
        # Keep the concise answer portion after the heading/intro when available
        lines.extend(["", "Desk highlights:", desk_body[:1500].strip()])

    lines.extend(["", "Research, not investment advice."])
    return "\n".join(lines).strip()


def generate_briefing(
    api_key: str,
    model_name: str,
    screenshots: List[bytes],
    tab_texts: List[Tuple[str, str]],
    screener_stats: str,
) -> str:
    client = genai.Client(api_key=api_key)
    now = now_ist()
    today_str = f"{now.strftime('%A')} {now.day} {now.strftime('%b %Y')} (IST)"
    prompt = build_prompt(today_str, tab_texts, screener_stats)

    contents: List[object] = [prompt]
    for png in screenshots:
        contents.append(types.Part.from_bytes(data=png, mime_type="image/png"))

    response = client.models.generate_content(
        model=model_name,
        contents=contents,
    )
    return (response.text or "").strip()


def send_telegram(bot_token: str, chat_id: str, message: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    max_len = 4000
    chunks = [message[i : i + max_len] for i in range(0, len(message), max_len)] or [message]
    for chunk in chunks:
        resp = requests.post(
            url,
            json={"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True},
            timeout=20,
        )
        resp.raise_for_status()


def send_email(
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_pass: str,
    email_to: str,
    subject: str,
    body: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_user
    msg["To"] = email_to
    msg.set_content(body)

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)


def main() -> int:
    load_dotenv()

    desk_url = os.getenv("DESK_URL", "").strip()
    username = os.getenv("DESK_USERNAME", "").strip()
    password = os.getenv("DESK_PASSWORD", "").strip()
    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
    wait_seconds = float(os.getenv("DESK_WAIT_SECONDS", "3"))
    reset_screener = os.getenv("RESET_SCREENER_FILTERS", "true").lower() == "true"
    desk_prompts = [
        p.strip()
        for p in os.getenv("DESK_PROMPTS", "Market breadth,Top movers,My watchlist").split(",")
        if p.strip()
    ]
    extra_tabs = [t.strip() for t in os.getenv("DESK_TABS", "").split(",") if t.strip()]
    headless = os.getenv("HEADLESS", "true").lower() != "false"
    save_debug = os.getenv("SAVE_DEBUG_SCREENSHOT", "false").lower() == "true"

    telegram_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "465").strip() or "465")
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    email_to = os.getenv("EMAIL_TO", "").strip() or smtp_user

    if not desk_url:
        print("Error: DESK_URL is missing in .env / environment", file=sys.stderr)
        return 1

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        try:
            page.goto(desk_url, wait_until="domcontentloaded", timeout=30000)
            login_if_needed(page, username, password)
            screenshots, tab_texts, screener_stats = capture_workspace(
                page, reset_screener, desk_prompts, extra_tabs, wait_seconds
            )
        finally:
            browser.close()

    out_dir = Path("output")
    out_dir.mkdir(exist_ok=True)
    now = now_ist()
    stamp = now.strftime("%Y-%m-%d_%H%M_IST")

    if save_debug:
        for idx, (png, (label, _)) in enumerate(zip(screenshots, tab_texts), start=1):
            safe_label = re.sub(r"[^a-zA-Z0-9_-]+", "_", label.lower())
            (out_dir / f"screen_{stamp}_{idx}_{safe_label}.png").write_bytes(png)

    if gemini_api_key:
        briefing = generate_briefing(
            gemini_api_key, gemini_model, screenshots, tab_texts, screener_stats
        )
    else:
        print("[info] GEMINI_API_KEY not set; using deterministic Python briefing.", file=sys.stderr)
        briefing = build_deterministic_briefing(now, tab_texts, screener_stats)

    out_file = out_dir / f"briefing_{stamp}.txt"
    out_file.write_text(briefing + "\n", encoding="utf-8")

    print(briefing)

    delivered: List[str] = []
    if telegram_token and telegram_chat_id:
        send_telegram(telegram_token, telegram_chat_id, briefing)
        delivered.append("Telegram")
    if smtp_user and smtp_pass and email_to:
        subject = f"Morning Desk — {now.strftime('%a')} {now.day} {now.strftime('%b %Y')}"
        send_email(smtp_host, smtp_port, smtp_user, smtp_pass, email_to, subject, briefing)
        delivered.append(f"Email ({email_to})")

    if delivered:
        print(f"\n[ok] Sent via {', '.join(delivered)} and saved to {out_file}", file=sys.stderr)
    else:
        print(
            f"\n[warn] No Telegram or Email credentials set; only saved to {out_file}",
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
