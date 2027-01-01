from datetime import datetime
import os
from pathlib import Path
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import pandas as pd
import requests
import yfinance as yf

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

LOG_PATH = Path("data/trade_log.csv")
XLSX_PATH = Path("data/accuracy_report.xlsx")

NAVY_FILL = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
SLATE_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
CARD_LABEL_FILL = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
ZEBRA_FILL = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

GREEN_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
GREEN_FONT = Font(name="Calibri", size=11, color="166534", bold=True)

RED_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
RED_FONT = Font(name="Calibri", size=11, color="991B1B", bold=True)

OPEN_FILL = PatternFill(start_color="FEF9C3", end_color="FEF9C3", fill_type="solid")
OPEN_FONT = Font(name="Calibri", size=11, color="854D0E", bold=True)

WHITE_BOLD = Font(name="Calibri", size=11, color="FFFFFF", bold=True)
BANNER_FONT = Font(name="Calibri", size=15, color="FFFFFF", bold=True)
SUB_FONT = Font(name="Calibri", size=10, color="CBD5E1", italic=True)
TEXT_FONT = Font(name="Calibri", size=11, color="0F172A")
BOLD_FONT = Font(name="Calibri", size=11, color="0F172A", bold=True)

THIN_GRAY = Side(border_style="thin", color="CBD5E1")
MED_NAVY = Side(border_style="medium", color="0F172A")
CELL_BORDER = Border(left=THIN_GRAY, right=THIN_GRAY, top=THIN_GRAY, bottom=THIN_GRAY)
HEADER_BORDER = Border(left=THIN_GRAY, right=THIN_GRAY, top=MED_NAVY, bottom=MED_NAVY)


def grade_and_price_calls(df: pd.DataFrame) -> pd.DataFrame:
    today = datetime.now().strftime("%Y-%m-%d")
    for col in ("CMP", "Price_Date"):
        if col not in df.columns:
            df[col] = ""

    for idx, row in df.iterrows():
        ticker = f"{row['Stock']}.NS"
        entry = float(row["Entry"])
        sl = float(row["SL"])
        t1 = float(row["T1"])
        t2 = float(row["T2"])
        status = str(row["Status"])

        try:
            hist = yf.download(
                ticker, period="5d", interval="1d", progress=False, auto_adjust=False
            )
            if hist.empty:
                continue
            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)

            close_series = hist["Close"].dropna()
            if close_series.empty:
                continue

            bar_date = pd.Timestamp(close_series.index[-1]).strftime("%Y-%m-%d")
            high = float(hist["High"].iloc[-1])
            low = float(hist["Low"].iloc[-1])
            close = round(float(close_series.iloc[-1]), 2)

            df.at[idx, "CMP"] = close
            df.at[idx, "Price_Date"] = bar_date

            if status == "OPEN":
                if low <= sl:
                    df.at[idx, "Status"] = "SL HIT"
                    df.at[idx, "Exit_Price"] = round(sl, 2)
                    df.at[idx, "PnL_Pct"] = round(((sl - entry) / entry) * 100, 2)
                    df.at[idx, "Updated_On"] = today
                elif high >= t2:
                    df.at[idx, "Status"] = "T2 HIT"
                    df.at[idx, "Exit_Price"] = round(t2, 2)
                    df.at[idx, "PnL_Pct"] = round(((t2 - entry) / entry) * 100, 2)
                    df.at[idx, "Updated_On"] = today
                elif high >= t1:
                    df.at[idx, "Status"] = "T1 HIT"
                    df.at[idx, "Exit_Price"] = round(t1, 2)
                    df.at[idx, "PnL_Pct"] = round(((t1 - entry) / entry) * 100, 2)
                    df.at[idx, "Updated_On"] = today
                else:
                    df.at[idx, "Exit_Price"] = ""
                    df.at[idx, "PnL_Pct"] = round(((close - entry) / entry) * 100, 2)
        except Exception as e:
            print(f"Error grading {ticker}: {e}")
    return df


def build_styled_excel(df: pd.DataFrame) -> dict:
    closed = df[df["Status"].isin(["T1 HIT", "T2 HIT", "SL HIT"])]
    wins = closed[closed["Status"].isin(["T1 HIT", "T2 HIT"])]
    losses = closed[closed["Status"] == "SL HIT"]
    open_calls = df[df["Status"] == "OPEN"]

    accuracy = (len(wins) / len(closed) * 100) if len(closed) > 0 else 0.0
    avg_pnl = (
        float(pd.to_numeric(closed["PnL_Pct"], errors="coerce").mean())
        if len(closed) > 0
        else 0.0
    )

    XLSX_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()

    ws = wb.active
    ws.title = "Summary"
    ws.views.sheetView[0].showGridLines = True

    ws.merge_cells("A1:G1")
    ws["A1"] = "J.A.R.V.I.S. EOD Accuracy & Live Price Report"
    ws["A1"].fill = NAVY_FILL
    ws["A1"].font = BANNER_FONT
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 30

    latest_bar = (
        str(df["Price_Date"].dropna().astype(str).replace("", pd.NA).dropna().max())
        if "Price_Date" in df.columns and not df.empty
        else "N/A"
    )
    ws.merge_cells("A2:G2")
    ws["A2"] = (
        f"Generated: {datetime.now().strftime('%d %b %Y, %I:%M %p IST')}  |  "
        f"Candle Date: {latest_bar}  |  Universe: NSE Equity"
    )
    ws["A2"].fill = SLATE_FILL
    ws["A2"].font = SUB_FONT
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 20

    kpis = [
        ("Total Signals", len(df), "0"),
        ("Open Calls", len(open_calls), "0"),
        ("Closed Calls", len(closed), "0"),
        ("Right (T1/T2)", len(wins), "0"),
        ("Wrong (SL Hit)", len(losses), "0"),
        ("Accuracy %", round(accuracy / 100, 4), "0.00%"),
        ("Avg Closed PnL", round(avg_pnl / 100, 4), "+0.00%;-0.00%;0.00%"),
    ]
    ws.row_dimensions[4].height = 22
    ws.row_dimensions[5].height = 26
    for col_idx, (label, val, num_fmt) in enumerate(kpis, start=1):
        lbl_cell = ws.cell(row=4, column=col_idx, value=label)
        lbl_cell.fill = CARD_LABEL_FILL
        lbl_cell.font = BOLD_FONT
        lbl_cell.border = HEADER_BORDER
        lbl_cell.alignment = Alignment(horizontal="center", vertical="center")

        val_cell = ws.cell(row=5, column=col_idx, value=val)
        val_cell.font = BOLD_FONT
        val_cell.border = CELL_BORDER
        val_cell.number_format = num_fmt
        val_cell.alignment = Alignment(horizontal="center", vertical="center")
        if label == "Right (T1/T2)":
            val_cell.fill = GREEN_FILL
            val_cell.font = GREEN_FONT
        elif label == "Wrong (SL Hit)":
            val_cell.fill = RED_FILL
            val_cell.font = RED_FONT
        elif label == "Avg Closed PnL":
            if avg_pnl > 0:
                val_cell.fill = GREEN_FILL
                val_cell.font = GREEN_FONT
            elif avg_pnl < 0:
                val_cell.fill = RED_FILL
                val_cell.font = RED_FONT

    headers = ["Stock", "Result", "Entry", "CMP", "Exit Price", "Delta %", "Status"]
    ws.row_dimensions[8].height = 24
    for col_idx, h in enumerate(headers, start=1):
        c = ws.cell(row=8, column=col_idx, value=h)
        c.fill = NAVY_FILL
        c.font = WHITE_BOLD
        c.border = HEADER_BORDER
        c.alignment = Alignment(
            horizontal="left" if col_idx in (1, 7) else ("center" if col_idx == 2 else "right"),
            vertical="center",
        )

    for r_offset, (_, row) in enumerate(df.iterrows(), start=9):
        ws.row_dimensions[r_offset].height = 21
        status = str(row.get("Status", "OPEN"))
        entry = float(pd.to_numeric(row.get("Entry"), errors="coerce") or 0.0)
        cmp_num = pd.to_numeric(row.get("CMP"), errors="coerce")
        has_cmp = pd.notna(cmp_num)
        cmp_price = float(cmp_num) if has_cmp else None

        exit_num = pd.to_numeric(row.get("Exit_Price"), errors="coerce")
        exit_price = float(exit_num) if pd.notna(exit_num) else None

        if status in ("T1 HIT", "T2 HIT"):
            result = "RIGHT"
            badge_fill, badge_font = GREEN_FILL, GREEN_FONT
            ref_price = exit_price if exit_price is not None else cmp_price
            delta_pct = ((ref_price - entry) / entry) if (ref_price is not None and entry) else 0.0
            exit_cell_val = round(exit_price, 2) if exit_price is not None else "—"
        elif status == "SL HIT":
            result = "WRONG"
            badge_fill, badge_font = RED_FILL, RED_FONT
            ref_price = exit_price if exit_price is not None else cmp_price
            delta_pct = ((ref_price - entry) / entry) if (ref_price is not None and entry) else 0.0
            exit_cell_val = round(exit_price, 2) if exit_price is not None else "—"
        else:
            result = "OPEN"
            badge_fill, badge_font = OPEN_FILL, OPEN_FONT
            delta_pct = ((cmp_price - entry) / entry) if (cmp_price is not None and entry) else 0.0
            exit_cell_val = "—"

        row_fill = ZEBRA_FILL if r_offset % 2 == 1 else PatternFill(fill_type=None)
        values = [
            str(row.get("Stock", "")),
            result,
            round(entry, 2),
            round(cmp_price, 2) if cmp_price is not None else "—",
            exit_cell_val,
            round(delta_pct, 4) if cmp_price is not None or exit_price is not None else "—",
            status,
        ]

        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=r_offset, column=col_idx, value=val)
            cell.border = CELL_BORDER
            cell.font = TEXT_FONT
            if row_fill.fill_type:
                cell.fill = row_fill

            if col_idx == 1:
                cell.font = badge_font
                cell.fill = badge_fill
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif col_idx == 2:
                cell.font = badge_font
                cell.fill = badge_fill
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_idx in (3, 4, 5):
                if isinstance(val, (int, float)):
                    cell.number_format = "₹#,##0.00"
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_idx == 6:
                if isinstance(val, (int, float)):
                    cell.number_format = "+0.00%;-0.00%;0.00%"
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                    if val > 0:
                        cell.font = GREEN_FONT
                    elif val < 0:
                        cell.font = RED_FONT
                else:
                    cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    ws.freeze_panes = "A9"
    col_widths = {1: 16, 2: 12, 3: 13, 4: 13, 5: 13, 6: 12, 7: 13}
    for col_idx, width in col_widths.items():
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

    ws2 = wb.create_sheet(title="Trade Log")
    ws2.views.sheetView[0].showGridLines = True
    log_cols = list(df.columns)
    for col_idx, col_name in enumerate(log_cols, start=1):
        c = ws2.cell(row=1, column=col_idx, value=col_name)
        c.fill = NAVY_FILL
        c.font = WHITE_BOLD
        c.border = HEADER_BORDER
        c.alignment = Alignment(horizontal="center", vertical="center")
    ws2.row_dimensions[1].height = 24

    for r_idx, (_, row) in enumerate(df.iterrows(), start=2):
        for col_idx, col_name in enumerate(log_cols, start=1):
            val = row[col_name]
            c = ws2.cell(row=r_idx, column=col_idx, value="" if pd.isna(val) else val)
            c.font = TEXT_FONT
            c.border = CELL_BORDER
            if r_idx % 2 == 1:
                c.fill = ZEBRA_FILL

    for col_idx in range(1, len(log_cols) + 1):
        letter = openpyxl.utils.get_column_letter(col_idx)
        max_len = max(
            len(str(ws2.cell(row=r, column=col_idx).value or ""))
            for r in range(1, ws2.max_row + 1)
        )
        ws2.column_dimensions[letter].width = min(max(max_len + 4, 13), 24)
    ws2.freeze_panes = "A2"

    wb.save(XLSX_PATH)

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
    df = grade_and_price_calls(df)
    df.to_csv(LOG_PATH, index=False)
    stats = build_styled_excel(df)
    caption = (
        "J.A.R.V.I.S. EOD Accuracy Report\n"
        f"Total: {stats['total']} | Closed: {stats['closed']} | Right: {stats['wins']}\n"
        f"Accuracy: {stats['accuracy']}% | Avg Closed PnL: {stats['avg_pnl']}%"
    )
    send_excel_to_telegram(caption)


if __name__ == "__main__":
    main()
