import csv
import os
from datetime import datetime, timezone
import pandas as pd
import requests
import yfinance as yf

# --- CONFIG ---
UNIVERSE = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "CRUDE": "CL=F",
    "NATGAS": "NG=F",
    "COPPER": "HG=F",
    "PLATINUM": "PL=F",
}
LOG_FILE = "data/comm_log.csv"
RSI_MIN, RSI_MAX = 50, 72
VOL_SURGE_MIN = 1.2
ATR_SL_MULT = 2.0
T1_R = 1.8
T2_R = 3.0
MAX_OPEN_TRADES = 4

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

FIELDNAMES = [
    "Date_UTC", "Commodity", "Ticker", "Result", "Entry", "CMP", "Exit",
    "SL", "T1", "T2", "Delta_Pct", "MFE_Pct", "MAE_Pct", "Notes",
]


def ensure_csv():
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(LOG_FILE):
        with open(LOG_FILE, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()


def load_rows():
    ensure_csv()
    with open(LOG_FILE, "r", newline="") as f:
        return list(csv.DictReader(f))


def save_rows(rows):
    with open(LOG_FILE, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def compute_indicators(df):
    close = df["Close"].squeeze()
    high = df["High"].squeeze()
    low = df["Low"].squeeze()
    vol = df["Volume"].squeeze()

    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))

    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()

    hh20 = high.rolling(20).max().shift(1)
    vol_avg20 = vol.rolling(20).mean().shift(1)
    ema20 = close.ewm(span=20, adjust=False).mean()

    return pd.DataFrame({
        "Close": close,
        "High": high,
        "Low": low,
        "Volume": vol,
        "RSI": rsi,
        "ATR": atr,
        "HH20": hh20,
        "VolAvg20": vol_avg20,
        "EMA20": ema20,
    }).dropna()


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


def fmt_price(p):
    return f"{p:.3f}" if p < 10 else f"{p:.2f}"


def main():
    rows = load_rows()
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    open_names = {r["Commodity"] for r in rows if r["Result"] == "OPEN"}

    market_data = {}
    for name, sym in UNIVERSE.items():
        try:
            df = yf.download(sym, period="6mo", interval="1d", progress=False)
            if df is None or df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            if len(df) >= 35:
                market_data[name] = (sym, compute_indicators(df))
        except Exception as e:
            print(f"Fetch error for {name} ({sym}): {e}")

    graded_updates = []
    for r in rows:
        if r["Result"] != "OPEN":
            continue
        name = r["Commodity"]
        if name not in market_data:
            continue
        _, ind = market_data[name]
        last = ind.iloc[-1]
        entry = float(r["Entry"])
        sl = float(r["SL"])
        t1 = float(r["T1"])
        cmp_val = float(last["Close"])
        hi = float(last["High"])
        lo = float(last["Low"])

        delta_pct = ((cmp_val - entry) / entry) * 100
        prev_mfe = float(r["MFE_Pct"]) if r["MFE_Pct"] else 0.0
        prev_mae = float(r["MAE_Pct"]) if r["MAE_Pct"] else 0.0
        mfe = max(prev_mfe, ((hi - entry) / entry) * 100)
        mae = min(prev_mae, ((lo - entry) / entry) * 100)

        r["CMP"] = fmt_price(cmp_val)
        r["Delta_Pct"] = f"{delta_pct:.2f}%"
        r["MFE_Pct"] = f"{mfe:.2f}"
        r["MAE_Pct"] = f"{mae:.2f}"

        if lo <= sl:
            r["Result"] = "WRONG"
            r["Exit"] = fmt_price(sl)
            r["Notes"] = f"SL hit ({now_str})"
            graded_updates.append(f"❌ {name} hit SL ({fmt_price(sl)})")
        elif hi >= t1:
            r["Result"] = "RIGHT"
            r["Exit"] = fmt_price(t1)
            r["Notes"] = f"T1 hit ({now_str})"
            graded_updates.append(f"✅ {name} hit T1 ({fmt_price(t1)})")

    open_names = {r["Commodity"] for r in rows if r["Result"] == "OPEN"}

    new_picks = []
    for name, (sym, ind) in market_data.items():
        if name in open_names or len(open_names) >= MAX_OPEN_TRADES:
            continue
        last = ind.iloc[-1]
        close_p = float(last["Close"])
        hh20 = float(last["HH20"])
        ema20 = float(last["EMA20"])
        rsi = float(last["RSI"])
        atr = float(last["ATR"])
        vol_avg = float(last["VolAvg20"])
        vol_ratio = float(last["Volume"]) / vol_avg if vol_avg > 0 else 1.0

        is_breakout = (
            close_p > hh20
            and close_p > ema20
            and RSI_MIN <= rsi <= RSI_MAX
            and vol_ratio >= VOL_SURGE_MIN
            and atr > 0
        )
        if is_breakout:
            sl = close_p - (ATR_SL_MULT * atr)
            risk = close_p - sl
            t1 = close_p + (T1_R * risk)
            t2 = close_p + (T2_R * risk)
            row = {
                "Date_UTC": now_str,
                "Commodity": name,
                "Ticker": sym,
                "Result": "OPEN",
                "Entry": fmt_price(close_p),
                "CMP": fmt_price(close_p),
                "Exit": "—",
                "SL": fmt_price(sl),
                "T1": fmt_price(t1),
                "T2": fmt_price(t2),
                "Delta_Pct": "0.00%",
                "MFE_Pct": "0.00",
                "MAE_Pct": "0.00",
                "Notes": f"1D BO | RSI {rsi:.1f} | Vol {vol_ratio:.2f}x",
            }
            rows.append(row)
            open_names.add(name)
            new_picks.append(
                f"• *{name}* (`{sym}`) | Entry `{row['Entry']}` | SL `{row['SL']}` | T1 `{row['T1']}`"
            )

    save_rows(rows)

    msg = [f"🪙 *J.A.R.V.I.S. — Commodities Desk (1D)*\n_{now_str}_"]
    if graded_updates:
        msg.append("\n*Closed This Run:*\n" + "\n".join(graded_updates))
    if new_picks:
        msg.append("\n*New Breakouts:*\n" + "\n".join(new_picks))
    else:
        msg.append("\nNo new daily commodity breakouts met filters this run.")
    msg.append(f"\nOpen Commodity Positions: *{len(open_names)}/{MAX_OPEN_TRADES}*")
    send_telegram("\n".join(msg))
    print("\n".join(msg))


if __name__ == "__main__":
    main()
