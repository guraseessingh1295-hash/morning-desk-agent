import csv
import os
from datetime import datetime, timezone
import pandas as pd
import requests
import yfinance as yf

# --- CONFIG ---
INDICATORS = {
    "Nifty 50": "^NSEI",
    "India VIX": "^INDIAVIX",
    "S&P 500": "^GSPC",
    "DXY (USD)": "DX-Y.NYB",
    "US 10Y Yield": "^TNX",
    "Gold": "GC=F",
    "Crude Oil": "CL=F",
}
LOG_FILE = "data/macro_log.csv"

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

FIELDNAMES = [
    "Date_UTC", "Regime", "Sizing_Hint", "Risk_Score",
    "Nifty_Chg", "India_VIX", "SP500_Chg", "DXY_Chg", "US10Y", "Gold_Chg", "Oil_Chg",
]


def ensure_csv():
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(LOG_FILE):
        with open(LOG_FILE, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()


def fetch_snapshot(ticker):
    try:
        df = yf.download(ticker, period="10d", interval="1d", progress=False)
        if df is None or df.empty:
            return None, None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        close = df["Close"].dropna()
        if len(close) < 2:
            return float(close.iloc[-1]), 0.0
        last = float(close.iloc[-1])
        prev = float(close.iloc[-2])
        chg_pct = ((last - prev) / prev) * 100 if prev else 0.0
        return last, chg_pct
    except Exception as e:
        print(f"Fetch error for {ticker}: {e}")
        return None, None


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


def fmt_chg(chg):
    if chg is None:
        return "N/A"
    return f"{chg:+.2f}%"


def main():
    ensure_csv()
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    snap = {}
    for name, sym in INDICATORS.items():
        snap[name] = fetch_snapshot(sym)

    # Simple, transparent regime scoring (-3 to +3)
    score = 0
    vix_val = snap["India VIX"][0]
    sp_chg = snap["S&P 500"][1]
    dxy_chg = snap["DXY (USD)"][1]
    nifty_chg = snap["Nifty 50"][1]
    us10y = snap["US 10Y Yield"][0]

    if vix_val is not None:
        if vix_val < 14:
            score += 1
        elif vix_val > 18:
            score -= 2
        elif vix_val > 15:
            score -= 1

    if sp_chg is not None:
        if sp_chg > 0.3:
            score += 1
        elif sp_chg < -0.5:
            score -= 1

    if dxy_chg is not None:
        if dxy_chg < -0.2:
            score += 1
        elif dxy_chg > 0.4:
            score -= 1

    if nifty_chg is not None and nifty_chg < -1.0:
        score -= 1

    if score >= 2:
        regime = "RISK-ON"
        sizing = "Full size (1.0% risk/trade)"
        emoji = "🟢"
    elif score <= -2:
        regime = "RISK-OFF"
        sizing = "Defensive / Half size (0.5%) or skip weak setups"
        emoji = "🔴"
    else:
        regime = "CAUTION"
        sizing = "Selective / Normal-to-half size (0.5–0.75%)"
        emoji = "🟡"

    row = {
        "Date_UTC": now_str,
        "Regime": regime,
        "Sizing_Hint": sizing,
        "Risk_Score": score,
        "Nifty_Chg": fmt_chg(nifty_chg),
        "India_VIX": f"{vix_val:.2f}" if vix_val is not None else "N/A",
        "SP500_Chg": fmt_chg(sp_chg),
        "DXY_Chg": fmt_chg(dxy_chg),
        "US10Y": f"{us10y:.2f}%" if us10y is not None else "N/A",
        "Gold_Chg": fmt_chg(snap["Gold"][1]),
        "Oil_Chg": fmt_chg(snap["Crude Oil"][1]),
    }

    with open(LOG_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writerow(row)

    msg = "\n".join([
        f"{emoji} *J.A.R.V.I.S. — Macro & Risk Sentinel*",
        f"_{now_str}_",
        "",
        f"*Regime:* `{regime}` (Score: {score:+d})",
        f"*Sizing Hint:* {sizing}",
        "",
        f"• *Nifty 50:* {row['Nifty_Chg']}",
        f"• *India VIX:* `{row['India_VIX']}`",
        f"• *S&P 500:* {row['SP500_Chg']}",
        f"• *DXY (USD):* {row['DXY_Chg']}",
        f"• *US 10Y:* `{row['US10Y']}`",
        f"• *Gold:* {row['Gold_Chg']} | *Crude:* {row['Oil_Chg']}",
    ])
    send_telegram(msg)
    print(msg)


if __name__ == "__main__":
    main()
