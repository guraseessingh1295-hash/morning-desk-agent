import os
import pandas as pd
import requests
import yfinance as yf

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

# Edit this list with any NSE tickers you want to scan (add .NS at the end)
WATCHLIST = [
    "RELIANCE.NS",
    "TCS.NS",
    "HDFCBANK.NS",
    "ICICIBANK.NS",
    "INFY.NS",
    "SBIN.NS",
    "BHARTIARTL.NS",
    "ITC.NS",
    "LT.NS",
    "AXISBANK.NS",
    "KOTAKBANK.NS",
    "HINDUNILVR.NS",
    "BAJFINANCE.NS",
    "MARUTI.NS",
    "SUNPHARMA.NS",
    "TATAMOTORS.NS",
    "TITAN.NS",
    "ASIANPAINT.NS",
    "NTPC.NS",
    "POWERGRID.NS",
    "ULTRACEMCO.NS",
    "ADANIENT.NS",
    "ADANIPORTS.NS",
    "M&M.NS",
    "JSWSTEEL.NS",
    "TATASTEEL.NS",
    "TRENT.NS",
    "BEL.NS",
    "HAL.NS",
    "BAJAJ-AUTO.NS",
]


def calc_rsi(close: pd.Series, period: int = 14) -> float:
  delta = close.diff()
  gain = delta.clip(lower=0).rolling(period).mean()
  loss = (-delta.clip(upper=0)).rolling(period).mean()
  rs = gain / loss.replace(0, float("nan"))
  rsi = 100 - (100 / (1 + rs))
  return float(rsi.iloc[-1])


def calc_atr(df: pd.DataFrame, period: int = 14) -> float:
  high_low = df["High"] - df["Low"]
  high_close = (df["High"] - df["Close"].shift(1)).abs()
  low_close = (df["Low"] - df["Close"].shift(1)).abs()
  tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
  return float(tr.rolling(period).mean().iloc[-1])


def find_live_breakouts():
  picks = []
  for ticker in WATCHLIST:
    try:
      df = yf.download(
          ticker, period="1y", interval="1d", progress=False, auto_adjust=False
      )
      if df.empty or len(df) < 60:
        continue

      # Flatten MultiIndex columns if yfinance returns them
      if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

      close = df["Close"].dropna()
      vol = df["Volume"].dropna()
      last = float(close.iloc[-1])
      sma50 = float(close.rolling(50).mean().iloc[-1])
      atr14 = calc_atr(df, 14)
      rsi14 = calc_rsi(close, 14)
      vol_avg20 = float(vol.iloc[-21:-1].mean())
      vol_ratio = float(vol.iloc[-1] / vol_avg20) if vol_avg20 > 0 else 0.0
      high_52w = float(df["High"].max())
      pct_from_52h = ((last - high_52w) / high_52w) * 100.0

      if (
          last > sma50
          and vol_ratio >= 1.5
          and pct_from_52h >= -10.0
          and 50 <= rsi14 <= 72
      ):
        picks.append({
            "stock": ticker.replace(".NS", ""),
            "entry": round(last, 2),
            "stop": round(last - 1.5 * atr14, 2),
            "t1": round(last + 2.0 * atr14, 2),
            "t2": round(last + 3.5 * atr14, 2),
            "rsi": round(rsi14, 1),
            "vol_x": round(vol_ratio, 2),
        })
    except Exception as e:
      print(f"Error scanning {ticker}: {e}")
  return picks


def send_telegram(text: str):
  url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
  r = requests.post(
      url, json={"chat_id": CHAT_ID, "text": text, "parse_mode": "Markdown"}
  )
  print("Telegram status:", r.status_code, r.text)


def main():
  picks = find_live_breakouts()
  if not picks:
    send_telegram(
        "*J.A.R.V.I.S. Morning Desk*\nNo live breakout setups matched today."
    )
    return

  lines = ["*J.A.R.V.I.S. Live Breakout Picks*", ""]
  for p in picks:
    lines.append(
        f"*{p['stock']}* (BUY)\n"
        f"Entry: `{p['entry']}` | SL: `{p['stop']}`\n"
        f"T1: `{p['t1']}` | T2: `{p['t2']}`\n"
        f"RSI: {p['rsi']} | Vol: {p['vol_x']}x\n"
    )
  send_telegram("\n".join(lines))


if __name__ == "__main__":
  main()
