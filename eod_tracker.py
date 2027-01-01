from datetime import datetime
import os
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill
import pandas as pd
import requests
import yfinance as yf

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

LOG_PATH = Path("data/trade_log.csv")
XLSX_PATH = Path("data/accuracy_report.xlsx")

GREEN_FILL = PatternFill(start_color="D1FAE5", end_color="D1FAE5", fill_type="solid")
GREEN_FONT = Font(color="065F46", bold=True)
RED_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
RED_FONT = Font(color="991B1B", bold=True)
GRAY_FILL = PatternFill(start_color="F3F4F6", end_color="F3F4F6", fill_type="solid")
GRAY_FONT = Font(color="374151", bold=True)
HEADER_FILL = PatternFill(start_color="111827", end_color="111827", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True)


def grade_open_calls(df: pd.DataFrame) -> pd.DataFrame:
    today = datetime.now().strftime("%Y-%m-%d")
    for idx, row in df.iterrows():
        if str(row["Status"]) != "OPEN":
            continue
        ticker = f"{row['Stock']}.NS"
        try:
            hist = yf.download(
                ticker, period="5d", interval="1d", progress=False, auto_adjust=False
            )
            if hist.empty:
                continue
            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)
            high = float(hist["High"].iloc[-1])
            low = float(hist["Low"].iloc[-1])
            close = float(hist["Close"].iloc[-1])
            entry = float(row["Entry"])
            sl = float(row["SL"])
            t1 = float(row["T1"])
            t2 = float(row["T2"])

            if low <= sl:
                df.at[idx, "Status"] = "SL HIT"
                df.at[idx, "Exit_Price"] = round(sl, 2)
                df.at[idx, "PnL_Pct"] = round(((sl - entry) / entry) * 100, 2)
            elif high >= t2:
                df.at[idx, "Status"] = "T2 HIT"
                df.at[idx, "Exit_Price"] = round(t2, 2)
                df.at[idx, "PnL_Pct"] = round(((t2 - entry) / entry) * 100, 2)
            elif high >= t1:
                df.at[idx, "Status"] = "T1 HIT"
                df.at[idx, "Exit_Price"] = round(t1, 2)
                df.at[idx, "PnL_Pct"] = round(((t1 - entry) / entry) * 100, 2)
            else:
                df.at[idx, "Exit_Price"] = round(close, 2)
                df.at[idx, "PnL_Pct"] = round(((close - entry) / entry) * 100, 2)
            df.at[idx, "Updated_On"] = today
        except Exception as e:
            print(f"Error grading {ticker}: {e}")
    return df


def style_workbook(path: Path, df: pd.DataFrame):
    wb = openpyxl.load_workbook(path)
    ws = wb["Summary"]

    # Style Summary block (A1:B8)
    for col in (1, 2):
        cell = ws.cell(row=1, column=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT

    # Add Stock Breakdown table starting at row 11
    start_row = 11
    headers = ["Stock", "Call Result", "Delta %", "Entry", "Exit_Price", "Status"]
    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=c_idx, value=h)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT

    for i, (_, row) in enumerate(df.iterrows(), start=start_row + 1):
        status = str(row.get("Status", "OPEN"))
        pnl = pd.to_numeric(row.get("PnL_Pct"), errors="coerce")
        pnl_val = 0.0 if pd.isna(pnl) else float(pnl)

        if status in ("T1 HIT", "T2 HIT"):
            result = "RIGHT"
            fill, font = GREEN_FILL, GREEN_FONT
        elif status == "SL HIT":
            result = "WRONG"
            fill, font = RED_FILL, RED_FONT
        else:
            result = "OPEN"
            fill, font = GRAY_FILL, GRAY_FONT

        vals = [
            str(row.get("Stock", "")),
            result,
            round(pnl_val, 2),
            row.get("Entry", ""),
            row.get("Exit_Price", ""),
            status,
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=i, column=c_idx, value=val)
            if c_idx in (1, 2, 3):
                cell.fill = fill
                cell.font = font

    # Auto-fit columns across sheets
    for sheet in wb.worksheets:
        for column_cells in sheet.columns:
            col_letter = openpyxl.utils.get_column_letter(column_cells[0].column)
            max_len = max(
                len(str(c.value)) for c in column_cells if c.value is not None
            )
            sheet.column_dimensions[col_letter].width = min(max(max_len + 4, 14), 28)

    wb.save(path)


def build_excel(df: pd.DataFrame) -> dict:
    closed = df[df["Status"].isin(["T1 HIT", "T2 HIT", "SL HIT"])]
    wins = closed[closed["Status"].isin(["T1 HIT", "T2 HIT"])]
    accuracy = (len(wins) / len(closed) * 100) if len(closed) > 0 else 0.0
    avg_pnl = (
        float(pd.to_numeric(closed["PnL_Pct"], errors="coerce").mean())
        if len(closed) > 0
        else 0.0
    )

    summary = pd.DataFrame([
        {"Metric": "Total Signals Logged", "Value": len(df)},
        {"Metric": "Open Calls", "Value": int((df["Status"] == "OPEN").sum())},
        {"Metric": "Closed Calls", "Value": len(closed)},
        {"Metric": "Wins (T1 / T2 Hit)", "Value": len(wins)},
        {"Metric": "Losses (SL Hit)", "Value": int((df["Status"] == "SL HIT").sum())},
        {"Metric": "Accuracy %", "Value": round(accuracy, 2)},
        {"Metric": "Avg Closed PnL %", "Value": round(avg_pnl, 2)},
    ])

    XLSX_PATH.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(XLSX_PATH, engine="openpyxl") as writer:
        summary.to_excel(writer, sheet_name="Summary", index=False)
        df.to_excel(writer, sheet_name="Trade Log", index=False)

    style_workbook(XLSX_PATH, df)

    return {
        "total": len(df),
        "closed": len(closed),
        "wins": len(wins),
        "accuracy": round(accuracy, 2),
        "avg_pnl": round(avg_pnl, 2),
    }


def send_excel_to_telegram(caption: str):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
    with open(XLSX_PATH, "rb") as f:
        r = requests.post(
            url,
            data={"chat_id": CHAT_ID, "caption": caption},
            files={"document": (XLSX_PATH.name, f)},
            timeout=30,
        )
    print("Telegram document status:", r.status_code, r.text)


def main():
    if not LOG_PATH.exists():
        print("No trade_log.csv found yet.")
        return
    df = pd.read_csv(LOG_PATH)
    df = grade_open_calls(df)
    df.to_csv(LOG_PATH, index=False)
    stats = build_excel(df)
    caption = (
        "J.A.R.V.I.S. EOD Accuracy Report\n"
        f"Total: {stats['total']} | Closed: {stats['closed']} | Wins: {stats['wins']}\n"
        f"Accuracy: {stats['accuracy']}% | Avg Closed PnL: {stats['avg_pnl']}%"
    )
    send_excel_to_telegram(caption)


if __name__ == "__main__":
    main()
