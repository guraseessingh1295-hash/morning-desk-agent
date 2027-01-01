import json
import os
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

# Point this to your app's EOD snapshot JSON
SNAPSHOT_FILE = "data/eod_snapshot.json"


def find_breakouts(instruments):
  picks = []
  for s in instruments:
    # Breakout rules using fields from your J.A.R.V.I.S. Screener
    last = float(s["last"])
    atr = float(s.get("atr14", last * 0.02))
    rsi = float(s.get("rsi14", 50))
    vol_ratio = float(s.get("vol_vs_20d", 0))
    pct_from_52h = float(s.get("pct_from_52w_high", -100))  # e.g., -5.1
    above_sma50 = s.get("above_sma50", False)

    if (
        above_sma50
        and vol_ratio >= 1.5
        and pct_from_52h >= -10.0
        and 50 <= rsi <= 72
    ):
      entry = round(last, 2)
      stop = round(last - 1.5 * atr, 2)
      t1 = round(last + 2.0 * atr, 2)
      t2 = round(last + 3.5 * atr, 2)
      picks.append({
          "model": "Breakout",
          "stock": s["symbol"],
          "side": "BUY",
          "entry": entry,
          "stop": stop,
          "t1": t1,
          "t2": t2,
      })
  return picks


def send_telegram(text):
  url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
  r = requests.post(
      url, json={"chat_id": CHAT_ID, "text": text, "parse_mode": "Markdown"}
  )
  print("Telegram status:", r.status_code, r.text)


def main():
  with open(SNAPSHOT_FILE, "r") as f:
    data = json.load(f)

  instruments = data.get("instruments", data)
  picks = find_breakouts(instruments)

  if not picks:
    send_telegram("J.A.R.V.I.S. Desk: No breakout setups matched today.")
    return

  # Format table: Model | Stock | Side | Entry | Stop | T1 | T2
  lines = [
      "*J.A.R.V.I.S. Morning Breakout Picks*",
      "```",
      (
          f"{'Model':<9} | {'Stock':<12} | {'Side':<4} | {'Entry':<8} |"
          f" {'Stop':<8} | {'T1':<8} | {'T2':<8}"
      ),
      "-" * 72,
  ]
  for p in picks:
    lines.append(
        f"{p['model']:<9} | {p['stock']:<12} | {p['side']:<4} |"
        f" {p['entry']:<8} | {p['stop']:<8} | {p['t1']:<8} | {p['t2']:<8}"
    )
  lines.append("```")
  send_telegram("\n".join(lines))


if __name__ == "__main__":
  main()
