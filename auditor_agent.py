import os
from datetime import datetime, timezone
import pandas as pd
import requests

NSE_LOG = "data/trade_log.csv"
CRYPTO_LOG = "data/crypto_log.csv"
MACRO_LOG = "data/macro_log.csv"
REPORT_FILE = "data/weekly_report.md"

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")


def safe_read_csv(path):
    if not os.path.exists(path):
        return pd.DataFrame()
    try:
        df = pd.read_csv(path)
        return df if df is not None else pd.DataFrame()
    except Exception as e:
        print(f"Read error for {path}: {e}")
        return pd.DataFrame()


def summarize_nse(df):
    if df.empty:
        return {"label": "NSE Desk", "total": 0, "open": 0, "closed": 0, "wins": 0, "losses": 0, "wr": "—", "avg_pnl": "—"}
    status = df["Status"].astype(str).str.strip() if "Status" in df.columns else pd.Series(dtype=str)
    closed_mask = status.isin(["T1 HIT", "T2 HIT", "SL HIT"])
    wins = int(status.isin(["T1 HIT", "T2 HIT"]).sum())
    losses = int((status == "SL HIT").sum())
    closed = int(closed_mask.sum())
    open_cnt = int((status == "OPEN").sum())
    wr = f"{(wins / closed * 100):.1f}%" if closed else "—"

    avg_pnl = "—"
    if "PnL_Pct" in df.columns and closed:
        pnl = pd.to_numeric(df.loc[closed_mask, "PnL_Pct"], errors="coerce").dropna()
        if not pnl.empty:
            avg_pnl = f"{pnl.mean():+.2f}%"

    return {"label": "NSE Desk", "total": len(df), "open": open_cnt, "closed": closed, "wins": wins, "losses": losses, "wr": wr, "avg_pnl": avg_pnl}


def summarize_crypto(df):
    if df.empty:
        return {"label": "Crypto 4H", "total": 0, "open": 0, "closed": 0, "wins": 0, "losses": 0, "wr": "—", "avg_pnl": "—"}
    res = df["Result"].astype(str).str.strip() if "Result" in df.columns else pd.Series(dtype=str)
    wins = int((res == "RIGHT").sum())
    losses = int((res == "WRONG").sum())
    closed = wins + losses
    open_cnt = int((res == "OPEN").sum())
    wr = f"{(wins / closed * 100):.1f}%" if closed else "—"

    avg_pnl = "—"
    if "Delta_Pct" in df.columns:
        delta = pd.to_numeric(df["Delta_Pct"].astype(str).str.replace("%", "", regex=False), errors="coerce").dropna()
        if not delta.empty:
            avg_pnl = f"{delta.mean():+.2f}%"

    return {"label": "Crypto 4H", "total": len(df), "open": open_cnt, "closed": closed, "wins": wins, "losses": losses, "wr": wr, "avg_pnl": avg_pnl}


def latest_macro_regime(df):
    if df.empty or "Regime" not in df.columns:
        return "N/A"
    return str(df["Regime"].iloc[-1]).strip()


def send_telegram(text):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram credentials missing; skipping alert.")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        requests.post(
            url,
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "Markdown"},
            timeout=15,
        )
    except Exception as e:
        print(f"Telegram send failed: {e}")


def main():
    os.makedirs("data", exist_ok=True)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    nse = summarize_nse(safe_read_csv(NSE_LOG))
    crypto = summarize_crypto(safe_read_csv(CRYPTO_LOG))
    regime = latest_macro_regime(safe_read_csv(MACRO_LOG))

    streak_note = "Sample too small (<5 closed trades) — hold sizing discipline."
    if (nse["closed"] + crypto["closed"]) >= 5:
        total_wins = nse["wins"] + crypto["wins"]
        total_closed = nse["closed"] + crypto["closed"]
        combined_wr = total_wins / total_closed * 100
        if combined_wr < 40:
            streak_note = "Below 40% win rate — audit entries & cut risk to 0.5%."
        elif combined_wr >= 55:
            streak_note = "Healthy hit rate — maintain rules & avoid over-sizing."

    report_md = "\n".join([
        f"# J.A.R.V.I.S. Weekly Performance Audit",
        f"_Generated: {now_str}_",
        "",
        f"- **Latest Macro Regime:** {regime}",
        f"- **NSE Desk:** Total {nse['total']} | Open {nse['open']} | W/L {nse['wins']}/{nse['losses']} | WR {nse['wr']} | Avg PnL {nse['avg_pnl']}",
        f"- **Crypto 4H:** Total {crypto['total']} | Open {crypto['open']} | W/L {crypto['wins']}/{crypto['losses']} | WR {crypto['wr']} | Avg Delta {crypto['avg_pnl']}",
        f"- **Action Note:** {streak_note}",
    ])
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(report_md + "\n")

    msg = "\n".join([
        "📋 *J.A.R.V.I.S. — Weekly Performance Auditor*",
        f"_{now_str}_",
        "",
        f"*Latest Regime:* `{regime}`",
        f"• *NSE:* {nse['total']} total ({nse['open']} open) | W/L `{nse['wins']}/{nse['losses']}` | WR `{nse['wr']}` | Avg `{nse['avg_pnl']}`",
        f"• *Crypto 4H:* {crypto['total']} total ({crypto['open']} open) | W/L `{crypto['wins']}/{crypto['losses']}` | WR `{crypto['wr']}` | Avg `{crypto['avg_pnl']}`",
        "",
        f"*Audit Note:* {streak_note}",
    ])
    send_telegram(msg)
    print(msg)


if __name__ == "__main__":
    main()
