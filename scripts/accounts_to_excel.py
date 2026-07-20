"""Merge all accounts_*.txt files into a single Excel workbook.

Format of each input line:  email----password----sso
Output: accounts_all.xlsx  with columns [Source File, Email, Password, SSO Token]

Run from repo root:
    python scripts/accounts_to_excel.py
"""
from __future__ import annotations

import datetime
import glob
import os
import sys

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATTERN = os.path.join(REPO_ROOT, "accounts_*.txt")
OUT_PATH = os.path.join(REPO_ROOT, "accounts_all.xlsx")

DELIM = "----"
HEADERS = ["Source File", "Email", "Password", "SSO Token"]


def parse_line(line: str):
    """Return (email, password, sso) or None if malformed."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    parts = line.split(DELIM)
    if len(parts) < 3:
        return None
    email, password = parts[0], parts[1]
    # SSO itself may theoretically contain `----`, rejoin the tail
    sso = DELIM.join(parts[2:])
    if not email or not password:
        return None
    return email, password, sso


def main() -> int:
    files = sorted(glob.glob(PATTERN))
    if not files:
        print("No accounts_*.txt files found under", REPO_ROOT)
        return 1

    wb = Workbook()
    ws = wb.active
    ws.title = "Accounts"

    # Header row styling
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill("solid", fgColor="4F46E5")
    for col_idx, header in enumerate(HEADERS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    total = 0
    skipped = 0
    ws.row_dimensions[1].height = 20

    for fpath in files:
        fname = os.path.basename(fpath)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except (OSError, UnicodeDecodeError) as e:
            print(f"[warn] skip {fname}: {e}")
            continue

        for lineno, raw in enumerate(lines, start=1):
            parsed = parse_line(raw)
            if parsed is None:
                if raw.strip():
                    skipped += 1
                    print(f"[warn] {fname}:{lineno} malformed, skipped")
                continue
            email, password, sso = parsed
            total += 1
            ws.append([fname, email, password, sso])

    # Auto-fit column widths (rough: min of content length, capped)
    max_widths = [26, 36, 28, 80]
    for col_idx, cap in enumerate(max_widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = cap

    # Freeze header row
    ws.freeze_panes = "A2"
    # Auto-filter on all columns
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{ws.max_row}"

    wb.save(OUT_PATH)

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[ok] wrote {OUT_PATH}")
    print(f"     files: {len(files)}")
    print(f"     rows:  {total}")
    print(f"     skipped: {skipped}")
    print(f"     time:  {stamp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
