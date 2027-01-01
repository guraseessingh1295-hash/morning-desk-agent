"""Free Automated Morning Desk AI Agent for J.A.R.V.I.S. — NSE Research Desktop.

Logs into your J.A.R.V.I.S. NSE Research Desktop in headless Chromium
(Playwright), extracts live data across Workspace and NSE Screener:
- Snapshot timestamp & total NSE stocks scored
- NIFTY 50, NIFTY BANK, NSE IT, Midcap 50
- Market breadth (advancing / declining)
- Watchlist summary
- Top movers (gainers & losers)
- Bullish 5-session forecast leaders
- Near 52W high count & top stocks (via Screener "Near 52W high" filter)
- Highest historical hit-rate bullish setups (via Screener filters)

Works 100% free with zero API key (deterministic Python formatter).
If GEMINI_API_KEY is also configured, uses Gemini free tier to polish the
briefing strictly from the extracted live data and screenshots.

Optionally delivers daily at 8:30 AM IST via Telegram Bot API and/or Gmail SMTP.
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


def now_ist() -> dt.datetime:
    try:
        tz = ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        tz = dt.timezone(dt.timedelta(hours=5, minutes=30), name="IST")
    return dt.datetime.now(tz)


def login_if_needed(page: Page, username: str, password: str) -> None:
    """Handle the J.A.R.V.I.S. /login.html screen when redirected there."""
    page.wait_for_load_state("networkidle", timeout=30000)

    is_login = "login" in page.url.lower() or page.get_by_role("button", name="Sign in").count() > 0
    if not is_login:
        return

    if not username or not password:
        raise RuntimeError(
            "App redirected to sign-in, but DESK_USERNAME / DESK_PASSWORD are not set."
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
    for locator in (
        page.locator("header, nav").get_by_role("button", name=label, exact=True),
        page.locator("header, nav").get_by_role("link", name=label, exact=True),
        page.get_by_role("tab", name=label, exact=True),
        page.get_by_role("button", name=label, exact=True),
    ):
        if locator.count() > 0:
            locator.first.click()
            page.wait_for_timeout(1200)
            return True
    return False


def click_visible_text_button(page: Page, label: str) -> bool:
    """Click a visible filter chip / button / option inside the active view."""
    for loc in (
        page.get_by_role("button", name=label, exact=True),
        page.get_by_text(label, exact=True),
    ):
        count = loc.count()
        for i in range(count):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    el.click()
                    page.wait_for_timeout(1200)
                    return True
            except Exception:
                continue
    return False


def read_visible_table(page: Page) -> Dict[str, object]:
    """Read the largest currently visible HTML table (skips hidden tab tables)."""
    try:
        data = page.evaluate(
            """() => {
                const tables = Array.from(document.querySelectorAll('table')).filter(t => {
                    const r = t.getBoundingClientRect();
                    return r.width > 0 && r.height > 0 && t.offsetParent !== null;
                });
                if (!tables.length) return { headers: [], rows: [] };
                // Pick the table with the most rows / columns
                tables.sort((a, b) => {
                    const sa = a.querySelectorAll('tbody tr').length * Math.max(1, a.querySelectorAll('thead th').length);
                    const sb = b.querySelectorAll('tbody tr').length * Math.max(1, b.querySelectorAll('thead th').length);
                    return sb - sa;
                });
                const t = tables[0];
                const headers = Array.from(t.querySelectorAll('thead th')).map(th => th.innerText.trim().toUpperCase());
                const rows = Array.from(t.querySelectorAll('tbody tr')).map(tr =>
                    Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim().replace(/\\s+/g, ' '))
                );
                return { headers, rows };
            }"""
        )
        return data or {"headers": [], "rows": []}
    except Exception:
        return {"headers": [], "rows": []}


def extract_match_count(text: str) -> Optional[str]:
    m = re.search(r"(\d[\d,]*)\s+stocks?\s+match", text, flags=re.IGNORECASE)
    return m.group(1) if m else None


def parse_workspace_text(text: str) -> Dict[str, object]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    def find_after(label: str, count: int = 3) -> List[str]:
        target = label.upper()
        for i, ln in enumerate(lines):
            if ln.upper() == target:
                return lines[i + 1 : i + 1 + count]
        return []

    snap_match = re.search(r"Live NSE snapshot[^\n]+", text, flags=re.IGNORECASE)
    if not snap_match:
        snap_match = re.search(r"NSE\s*·\s*\d[\d,]*\s*stocks[^\n]+", text, flags=re.IGNORECASE)
    snapshot = snap_match.group(0).strip() if snap_match else ""

    total_m = re.search(r"(\d[\d,]*)\s+stocks\s+scored", text, flags=re.IGNORECASE)
    total_stocks = total_m.group(1) if total_m else ""

    nifty = find_after("NIFTY 50", 3)
    bank = find_after("NIFTY BANK", 3)
    breadth = find_after("MARKET BREADTH", 2)
    nse_it = find_after("NSE IT", 2)

    midcap = ""
    for ln in lines:
        if ln.upper().startswith("MIDCAP 50"):
            midcap = ln
            break

    # Extract top movers (between "What changed — top movers" and "Forecast leaders")
    movers: List[str] = []
    try:
        start = next(i for i, ln in enumerate(lines) if "what changed" in ln.lower())
        end = next(i for i in range(start + 1, len(lines)) if "forecast leaders" in lines[i].lower())
        block = [ln for ln in lines[start + 1 : end] if ln.lower() != "latest session"]
        i = 0
        while i + 3 < len(block) and len(movers) < 8:
            ticker, _name, price, pct = block[i], block[i + 1], block[i + 2], block[i + 3]
            if re.match(r"^[A-Z0-9&-]{2,15}$", ticker) and "%" in pct:
                movers.append(f"{ticker} {pct} ({price})")
                i += 4
            else:
                i += 1
    except StopIteration:
        pass

    # Extract forecast leaders (between "Forecast leaders" and "Recent notes")
    leaders: List[str] = []
    try:
        start = next(i for i, ln in enumerate(lines) if "forecast leaders" in ln.lower())
        end = next(
            (i for i in range(start + 1, len(lines)) if "recent notes" in lines[i].lower()),
            min(len(lines), start + 45),
        )
        block = [ln for ln in lines[start + 1 : end] if ln.lower() != "model"]
        i = 0
        while i + 3 < len(block) and len(leaders) < 6:
            ticker, _name, move5d, hit = block[i], block[i + 1], block[i + 2], block[i + 3]
            if re.match(r"^[A-Z0-9&-]{2,15}$", ticker) and "5D" in move5d.upper():
                leaders.append(f"{ticker} {move5d} ({hit})")
                i += 4
            else:
                i += 1
    except StopIteration:
        pass

    return {
        "snapshot": snapshot,
        "total_stocks": total_stocks,
        "nifty": nifty,
        "bank": bank,
        "breadth": breadth,
        "nse_it": nse_it,
        "midcap": midcap,
        "movers": movers,
        "leaders": leaders,
    }


def format_screener_rows(table: Dict[str, object], limit: int = 6) -> List[str]:
    headers: List[str] = table.get("headers", [])  # type: ignore[assignment]
    rows: List[List[str]] = table.get("rows", [])  # type: ignore[assignment]
    if not rows:
        return []

    def col(*keys: str) -> Optional[int]:
        for idx, h in enumerate(headers):
            if any(k in h for k in keys):
                return idx
        return None

    c_stock = col("STOCK", "INSTRUMENT")
    c_stock = 0 if c_stock is None else c_stock
    c_price = col("PRICE", "LAST")
    c_1d = col("1D")
    c_52w = col("52W")
    c_sig = col("SIGNAL")
    c_fc = col("FORECAST", "5D")
    c_hit = col("HIT")

    out: List[str] = []
    for cells in rows[:limit]:
        if c_stock >= len(cells):
            continue
        # Extract short ticker from first token if uppercase
        raw_stock = cells[c_stock].strip()
        ticker = raw_stock.split()[0] if raw_stock else ""
        parts = [ticker]
        if c_price is not None and c_price < len(cells) and cells[c_price]:
            parts.append(cells[c_price])
        if c_1d is not None and c_1d < len(cells) and cells[c_1d]:
            parts.append(f"1D {cells[c_1d]}")
        if c_52w is not None and c_52w < len(cells) and cells[c_52w]:
            parts.append(f"52W {cells[c_52w]}")
        if c_fc is not None and c_fc < len(cells) and cells[c_fc]:
            parts.append(f"5D {cells[c_fc]}")
        if c_hit is not None and c_hit < len(cells) and cells[c_hit]:
            parts.append(f"hit {cells[c_hit]}")
        elif c_sig is not None and c_sig < len(cells) and cells[c_sig]:
            parts.append(cells[c_sig])
        out.append(" ".join(parts))
    return out


def format_watchlist(table: Dict[str, object]) -> List[str]:
    rows: List[List[str]] = table.get("rows", [])  # type: ignore[assignment]
    out: List[str] = []
    for cells in rows:
        if len(cells) < 3:
            continue
        ticker = cells[0].split()[0]
        price = cells[1]
        chg_1d = cells[2]
        signal = ""
        for cell in cells[3:]:
            if any(k in cell.upper() for k in ("BULLISH", "BEARISH", "FLAT")):
                signal = cell.replace("✕", "").strip()
                break
        entry = f"{ticker} {price} ({chg_1d})" + (f" [{signal}]" if signal else "")
        out.append(entry)
    return out


def collect_desk_data(page: Page, wait_seconds: float) -> Tuple[Dict[str, object], List[bytes], str]:
    page.wait_for_timeout(int(wait_seconds * 1000))
    screenshots: List[bytes] = []

    # 1. Workspace (live indices, breadth, watchlist, top movers, forecast leaders)
    ws_text = page.locator("body").inner_text()
    ws_table = read_visible_table(page)
    ws = parse_workspace_text(ws_text)
    ws["watchlist"] = format_watchlist(ws_table)
    screenshots.append(page.screenshot(full_page=True, type="png"))

    # 2. Screener -> "Near 52W high" filter
    near_52w_count = None
    near_52w_rows: List[str] = []
    hit_rate_rows: List[str] = []
    screener_text = ""

    if click_nav_tab(page, "Screener"):
        page.wait_for_timeout(1500)
        # Near 52W high
        if click_visible_text_button(page, "Near 52W high"):
            page.wait_for_timeout(1000)
            screener_text = page.locator("body").inner_text()
            near_52w_count = extract_match_count(screener_text)
            near_52w_rows = format_screener_rows(read_visible_table(page), limit=6)
            screenshots.append(page.screenshot(full_page=False, type="png"))

        # Bullish forecast sorted by Historical hit rate
        if click_visible_text_button(page, "Bullish forecast"):
            page.wait_for_timeout(800)
            # Try selecting "Historical hit rate" sort option (button or <select>)
            try:
                selects = page.locator("select")
                for i in range(selects.count()):
                    sel = selects.nth(i)
                    if sel.is_visible():
                        opts = sel.locator("option").all_inner_texts()
                        if any("hit rate" in o.lower() for o in opts):
                            match_opt = next(o for o in opts if "hit rate" in o.lower())
                            sel.select_option(label=match_opt)
                            page.wait_for_timeout(1000)
                            break
            except Exception:
                pass
            click_visible_text_button(page, "Historical hit rate")
            page.wait_for_timeout(800)
            hit_rate_rows = format_screener_rows(read_visible_table(page), limit=5)

    data = {
        **ws,
        "near_52w_count": near_52w_count,
        "near_52w_rows": near_52w_rows,
        "hit_rate_rows": hit_rate_rows,
    }
    raw_text = f"=== WORKSPACE ===\n{ws_text[:10000]}\n\n=== SCREENER ===\n{screener_text[:6000]}"
    return data, screenshots, raw_text


def build_deterministic_briefing(now: dt.datetime, data: Dict[str, object]) -> str:
    date_str = f"{now.strftime('%A')} {now.day} {now.strftime('%b %Y')}"

    nifty = data.get("nifty") or []
    bank = data.get("bank") or []
    nse_it = data.get("nse_it") or []
    breadth = data.get("breadth") or []
    midcap = data.get("midcap") or ""
    total = data.get("total_stocks") or ""
    near_count = data.get("near_52w_count")
    snapshot = data.get("snapshot") or ""

    idx_parts: List[str] = []
    if len(nifty) >= 2:
        idx_parts.append(f"NIFTY 50 {nifty[0]} ({nifty[1]})")
    if len(bank) >= 2:
        idx_parts.append(f"NIFTY BANK {bank[0]} ({bank[1]})")
    if len(nse_it) >= 2:
        idx_parts.append(f"NSE IT {nse_it[0]} ({nse_it[1]})")
    if midcap:
        idx_parts.append(midcap)

    p1 = f"Morning desk — {date_str}."
    if idx_parts:
        p1 += " " + "; ".join(idx_parts) + "."
    if breadth:
        b_line = f" Breadth: {breadth[0]} adv/dec"
        if total:
            b_line += f" across {total} stocks"
        p1 += b_line + "."
    if near_count:
        p1 += f" Near 52W high: {near_count} stocks."
    if snapshot:
        p1 += f" ({snapshot})"

    sections = [p1]

    near_rows: List[str] = data.get("near_52w_rows") or []  # type: ignore[assignment]
    if near_rows:
        sections.append("Near 52W high (top rows): " + "; ".join(near_rows) + ".")

    movers: List[str] = data.get("movers") or []  # type: ignore[assignment]
    if movers:
        sections.append("Top movers: " + "; ".join(movers) + ".")

    leaders: List[str] = data.get("leaders") or []  # type: ignore[assignment]
    if leaders:
        sections.append("Bullish 5D forecast leaders: " + "; ".join(leaders) + ".")

    hit_rows: List[str] = data.get("hit_rate_rows") or []  # type: ignore[assignment]
    if hit_rows:
        sections.append("Highest hit-rate bullish setups: " + "; ".join(hit_rows) + ".")

    watchlist: List[str] = data.get("watchlist") or []  # type: ignore[assignment]
    if watchlist:
        sections.append("Watchlist: " + "; ".join(watchlist) + ".")

    sections.append("Statistical projections from J.A.R.V.I.S. — research, not investment advice.")
    return "\n\n".join(sections)


def polish_with_gemini(
    api_key: str,
    model_name: str,
    draft: str,
    screenshots: List[bytes],
    raw_text: str,
) -> str:
    client = genai.Client(api_key=api_key)
    prompt = f"""Format the live J.A.R.V.I.S. morning desk data below into a crisp, plain-text Indian equities morning briefing.
Keep every number, ticker, percentage, and date 100% identical to the draft/raw text — do NOT invent any price, stop, target, or pick.
Keep it compact (no markdown headers, no bullet lists). End with: "Research, not investment advice."

Draft summary:
{draft}

Raw app excerpt:
{raw_text[:8000]}
"""
    contents: List[object] = [prompt]
    for png in screenshots[:2]:
        contents.append(types.Part.from_bytes(data=png, mime_type="image/png"))
    resp = client.models.generate_content(model=model_name, contents=contents)
    return (resp.text or draft).strip()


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
            data, screenshots, raw_text = collect_desk_data(page, wait_seconds)
        finally:
            browser.close()

    now = now_ist()
    out_dir = Path("output")
    out_dir.mkdir(exist_ok=True)
    stamp = now.strftime("%Y-%m-%d_%H%M_IST")

    if save_debug:
        for idx, png in enumerate(screenshots, start=1):
            (out_dir / f"screen_{stamp}_{idx}.png").write_bytes(png)

    briefing = build_deterministic_briefing(now, data)
    if gemini_api_key:
        try:
            briefing = polish_with_gemini(gemini_api_key, gemini_model, briefing, screenshots, raw_text)
        except Exception as exc:
            print(f"[warn] Gemini polish failed, using deterministic briefing: {exc}", file=sys.stderr)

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
        print(f"\n[info] Saved to {out_file} (add Telegram or Email secrets to auto-send).", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
