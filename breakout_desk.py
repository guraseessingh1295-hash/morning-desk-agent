import csv
from datetime import datetime
import io
import os
from pathlib import Path
import numpy as np
import pandas as pd
import requests
import yfinance as yf

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

NSE_EQUITY_CSV = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
BATCH_SIZE = 100
MAX_TICKERS = 2500
LOG_PATH = Path("data/trade_log.csv")

FALLBACK_WATCHLIST = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "AXISBANK.NS",
    "KOTAKBANK.NS", "HINDUNILVR.NS", "BAJFINANCE.NS", "MARUTI.NS", "SUNPHARMA.NS",
    "TATAMOTORS.NS", "TITAN.NS", "ASIANPAINT.NS", "NTPC.NS", "POWERGRID.NS",
    "ULTRACEMCO.NS", "ADANIENT.NS", "ADANIPORTS.NS", "M&M.NS", "JSWSTEEL.NS",
    "TATASTEEL.NS", "TRENT.NS", "BEL.NS", "HAL.NS", "BAJAJ-AUTO.NS",
]


def load_all_nse_tickers() -> list[str]:
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://www.nseindia.com/",
    }
    try:
        r = requests.get(NSE_EQUITY_CSV, headers=headers, timeout=25)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip() for c in df.columns]
        if "SERIES" in df.columns:
            df = df[df["SERIES"].astype(str).str.strip() == "EQ"]
        symbols = (
            df["SYMBOL"].astype(str).str.strip().dropna().unique().tolist()
        )
        tickers = [f"{s}.NS" for s in symbols if s]
        if tickers:
            return tickers[:MAX_TICKERS]
    except Exception as e:
        print(f"NSE list fetch failed, using fallback: {e}")
    return FALLBACK_WATCHLIST


def calc_rsi(close: pd.Series, period: int = 14) -> float:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return float((100 - (100 / (1 + rs))).iloc[-1])


def calc_atr(df: pd.DataFrame, period: int = 14) -> float:
    hl = df["High"] - df["Low"]
    hc = (df["High"] - df["Close"].shift(1)).abs()
    lc = (df["Low"] - df["Close"].shift(1)).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return float(tr.rolling(period).mean().iloc[-1])


def extract_ticker_df(batch_df: pd.DataFrame, ticker: str) -> pd.DataFrame | None:
    if batch_df.empty:
        return None
    if isinstance(batch_df.columns, pd.MultiIndex):
        lvl0 = batch_df.columns.get_level_values(0)
        lvl1 = batch_df.columns.get_level_values(1)
        if ticker in lvl0:
            return batch_df[ticker].dropna(how="all")
        if ticker in lvl1:
            return batch_df.xs(ticker, level=1, axis=1).dropna(how="all")
        return None
    return batch_df.dropna(how="all")


def scan_candidates(limit: int = 8) -> list[dict]:
    tickers = load_all_nse_tickers()
    print(f"Scanning {len(tickers)} NSE tickers in batches of {BATCH_SIZE}...")
    scored = []

    for i in range(0, len(tickers), BATCH_SIZE):
        batch = tickers[i : i + BATCH_SIZE]
        try:
            batch_df = yf.download(
                batch,
                period="1y",
                interval="1d",
                group_by="ticker",
                threads=True,
                progress=False,
                auto_adjust=False,
            )
        except Exception as e:
            print(f"Batch {i // BATCH_SIZE + 1} failed: {e}")
            continue

        for ticker in batch:
            try:
                df = extract_ticker_df(batch_df, ticker)
                if df is None or len(df) < 60:
                    continue

                close = df["Close"].dropna()
                vol = df["Volume"].dropna()
                if len(close) < 60 or len(vol) < 25:
                    continue

                last = float(close.iloc[-1])
                vol_avg20 = float(vol.iloc[-21:-1].mean())
                if last < 50 or vol_avg20 < 200_000:
                    continue

                sma50 = float(close.rolling(50).mean().iloc[-1])
                pos_50d = ((last - sma50) / sma50) * 100.0 if sma50 else 0.0
                atr14 = calc_atr(df, 14)
                rsi14 = calc_rsi(close, 14)
                vol_x = float(vol.iloc[-1] / vol_avg20) if vol_avg20 > 0 else 0.0
                high_52w = float(df["High"].max())
                pct_from_52h = ((last - high_52w) / high_52w) * 100.0
                ret_5d = (
                    ((last - float(close.iloc[-6])) / float(close.iloc[-6])) * 100.0
                )

                bullish = (
                    last > sma50 and 48 <= rsi14 <= 75 and pct_from_52h >= -15.0
                )
                if not bullish:
                    continue

                score = (
                    max(0.0, 15.0 + pct_from_52h) * 1.4
                    + min(vol_x, 3.5) * 12.0
                    + max(0.0, pos_50d) * 1.2
                    + max(-5.0, min(ret_5d, 10.0))
                )
                scored.append({
                    "stock": ticker.replace(".NS", ""),
                    "entry": round(last, 2),
                    "stop": round(last - 1.5 * atr14, 2),
                    "t1": round(last + 2.0 * atr14, 2),
                    "t2": round(last + 3.5 * atr14, 2),
                    "rsi": round(rsi14, 1),
                    "pos_50d": round(pos_50d, 1),
                    "vol_x": round(vol_x, 2),
                    "pct_52h": round(pct_from_52h, 1),
                    "score": round(score, 1),
                })
            except Exception:
                continue

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:limit]


def log_signals(picks: list[dict]):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    file_exists = LOG_PATH.exists()
    today = datetime.now().strftime("%Y-%m-%d")
    with open(LOG_PATH, "a", newline="") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow([
                "Date", "Stock", "Entry", "SL", "T1", "T2",
                "Score", "Status", "Exit_Price", "PnL_Pct", "Updated_On",
            ])
        for p in picks:
            writer.writerow([
                today, p["stock"], p["entry"], p["stop"], p["t1"], p["t2"],
                p["score"], "OPEN", "", "", today,
            ])


def ai_agent_brief(candidates: list[dict]) -> str | None:
    if not GEMINI_API_KEY or not candidates:
        return None
    prompt = (
        "You are JARVIS, an NSE breakout desk analyst. Given these top bullish "
        "candidates from the full NSE scan, pick the 4-6 highest-probability "
        "next breakout setups and write a concise Telegram brief (no disclaimers, "
        "keep numbers exact):\n"
        f"{candidates}"
    )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )
    r = requests.post(
        url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=25
    )
    if r.ok:
        parts = (
            r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
        )
        if parts:
            return parts[0].get("text", "").strip()
    return None


def send_telegram(text: str):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for start in range(0, len(text), 3900):
        chunk = text[start : start + 3900]
        r = requests.post(
            url,
            json={"chat_id": CHAT_ID, "text": chunk, "parse_mode": "Markdown"},
            timeout=20,
        )
        print("Telegram status:", r.status_code, r.text)


def main():
    picks = scan_candidates(limit=8)
    if not picks:
        send_telegram(
            "*J.A.R.V.I.S. Desk*\nNo bullish breakout candidates matched today."
        )
        return

    log_signals(picks)

    ai_note = ai_agent_brief(picks)
    if ai_note:
        send_telegram(f"*J.A.R.V.I.S. AI Breakout Agent (All NSE)*\n\n{ai_note}")
        return

    lines = ["*J.A.R.V.I.S. Full-NSE Breakout Watchlist*", ""]
    for i, p in enumerate(picks, 1):
        lines.append(
            f"{i}. *{p['stock']}* (Score {p['score']})\n"
            f"   Entry `{p['entry']}` | SL `{p['stop']}` | T1 `{p['t1']}` | T2 `{p['t2']}`\n"
            f"   RSI {p['rsi']} | 50D +{p['pos_50d']}% | 52W {p['pct_52h']}% | Vol {p['vol_x']}x"
        )
    send_telegram("\n".join(lines))


if __name__ == "__main__":
    main()
