"""OpenPyXL read/write helpers operating purely in memory (BytesIO).

Applies crisp, lightweight Excel formatting:
- Clear column headings
- Frozen header rows
- Auto-filter enabled
- Readable column widths
- Date formatting hints
- ZIP/workbook integrity verification before returning bytes for upload
"""

from __future__ import annotations

import io
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.storage.schemas import COLUMN_WIDTH_HINTS, DATE_COLUMN_KEYWORDS

_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
_HEADER_ALIGN = Alignment(horizontal="left", vertical="center", wrap_text=False)


def _format_sheet_header(ws: Any, headers: List[str]) -> None:
    ws.append(headers)
    ws.freeze_panes = "A2"
    last_col = get_column_letter(max(1, len(headers)))
    ws.auto_filter.ref = f"A1:{last_col}1"
    ws.row_dimensions[1].height = 22
    for idx, heading in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGN
        col_letter = get_column_letter(idx)
        width = COLUMN_WIDTH_HINTS.get(heading, max(14, min(28, len(heading) + 5)))
        ws.column_dimensions[col_letter].width = width


def _apply_date_format_if_needed(ws: Any, row_idx: int, headers: List[str]) -> None:
    for col_idx, heading in enumerate(headers, start=1):
        if any(k in heading for k in DATE_COLUMN_KEYWORDS):
            ws.cell(row=row_idx, column=col_idx).number_format = "yyyy-mm-dd hh:mm:ss" if "Timestamp" in heading or "Login" in heading else "@"


def create_workbook_bytes(sheets_spec: Dict[str, List[str]], initial_rows: Optional[Dict[str, List[List[Any]]]] = None) -> bytes:
    """Create a brand new formatted .xlsx workbook and return its raw bytes."""
    wb = Workbook()
    first = True
    for sheet_name, headers in sheets_spec.items():
        if first:
            ws = wb.active
            ws.title = sheet_name
            first = False
        else:
            ws = wb.create_sheet(title=sheet_name)
        _format_sheet_header(ws, headers)
        rows = (initial_rows or {}).get(sheet_name, [])
        for r in rows:
            ws.append(r)
        ws.auto_filter.ref = f"A1:{get_column_letter(max(1, len(headers)))}{max(1, len(rows) + 1)}"

    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    verify_workbook_bytes(data, list(sheets_spec.keys()))
    return data


def verify_workbook_bytes(data: bytes, expected_sheets: Optional[List[str]] = None) -> None:
    """Verify ZIP integrity and readable worksheet names before upload."""
    if not data or len(data) < 200:
        raise ValueError("Generated Excel workbook bytes are empty or unexpectedly small.")
    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"Corrupt ZIP entry in Excel workbook: {bad}")
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        names = set(wb.sheetnames)
        if expected_sheets:
            missing = [s for s in expected_sheets if s not in names]
            if missing:
                raise ValueError(f"Workbook missing expected sheets: {missing}")
    finally:
        wb.close()


def read_workbook_sheets(data: bytes, sheet_names: Optional[List[str]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """Read worksheets into lists of dictionaries using row 1 as headers (read_only mode for low RAM)."""
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    result: Dict[str, List[Dict[str, Any]]] = {}
    try:
        targets = sheet_names if sheet_names is not None else wb.sheetnames
        for name in targets:
            if name not in wb.sheetnames:
                result[name] = []
                continue
            ws = wb[name]
            rows_iter = ws.iter_rows(values_only=True)
            header_row = next(rows_iter, None)
            if not header_row:
                result[name] = []
                continue
            headers = [str(h).strip() if h is not None else f"Col{i+1}" for i, h in enumerate(header_row)]
            records: List[Dict[str, Any]] = []
            for row in rows_iter:
                if row is None or all(v is None or str(v).strip() == "" for v in row):
                    continue
                rec: Dict[str, Any] = {}
                for i, h in enumerate(headers):
                    val = row[i] if i < len(row) else None
                    rec[h] = "" if val is None else val
                records.append(rec)
            result[name] = records
    finally:
        wb.close()
    return result


def sheet_to_records(ws: Any) -> Tuple[List[str], List[Dict[str, Any]]]:
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return [], []
    headers = [str(h).strip() if h is not None else f"Col{i+1}" for i, h in enumerate(rows[0])]
    records: List[Dict[str, Any]] = []
    for row in rows[1:]:
        if row is None or all(v is None or str(v).strip() == "" for v in row):
            continue
        rec = {h: ("" if (i >= len(row) or row[i] is None) else row[i]) for i, h in enumerate(headers)}
        records.append(rec)
    return headers, records


def replace_sheet_records(ws: Any, headers: List[str], records: List[Dict[str, Any]]) -> None:
    """Safely rewrite worksheet rows preserving header formatting and auto-filter."""
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row - 1)
    # Ensure header row matches expected headers
    for col_idx, heading in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=heading)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGN
        col_letter = get_column_letter(col_idx)
        if not ws.column_dimensions[col_letter].width:
            ws.column_dimensions[col_letter].width = COLUMN_WIDTH_HINTS.get(
                heading, max(14, min(28, len(heading) + 5))
            )
    ws.freeze_panes = "A2"
    for rec in records:
        row_values = [rec.get(h, "") for h in headers]
        ws.append(row_values)
    last_col = get_column_letter(max(1, len(headers)))
    ws.auto_filter.ref = f"A1:{last_col}{max(1, len(records) + 1)}"


def ensure_sheets_present(wb: Any, sheets_spec: Dict[str, List[str]]) -> None:
    """Ensure every expected sheet exists with proper headers (handles schema evolution cleanly)."""
    for sheet_name, headers in sheets_spec.items():
        if sheet_name not in wb.sheetnames:
            ws = wb.create_sheet(title=sheet_name)
            _format_sheet_header(ws, headers)
        else:
            ws = wb[sheet_name]
            existing_headers = [
                str(ws.cell(row=1, column=c).value or "").strip() for c in range(1, ws.max_column + 1)
            ]
            # Append any newly introduced columns at the end without breaking existing data
            col_cursor = len(existing_headers)
            for h in headers:
                if h not in existing_headers:
                    col_cursor += 1
                    cell = ws.cell(row=1, column=col_cursor, value=h)
                    cell.font = _HEADER_FONT
                    cell.fill = _HEADER_FILL
                    cell.alignment = _HEADER_ALIGN


def mutate_workbook_bytes(
    data: bytes,
    sheets_spec: Dict[str, List[str]],
    mutator: Callable[[Any], Any],
) -> Tuple[bytes, Any]:
    """Load workbook, ensure schema, run mutator, save to bytes, and verify integrity."""
    wb = load_workbook(io.BytesIO(data))
    try:
        ensure_sheets_present(wb, sheets_spec)
        result = mutator(wb)
        buf = io.BytesIO()
        wb.save(buf)
        new_bytes = buf.getvalue()
    finally:
        wb.close()
    verify_workbook_bytes(new_bytes, list(sheets_spec.keys()))
    return new_bytes, result


def build_report_workbook_bytes(sheets: Dict[str, Tuple[List[str], List[List[Any]]]]) -> bytes:
    """Build a polished downloadable Excel report workbook."""
    wb = Workbook()
    first = True
    for sheet_name, (headers, rows) in sheets.items():
        safe_title = sheet_name[:31]
        if first:
            ws = wb.active
            ws.title = safe_title
            first = False
        else:
            ws = wb.create_sheet(title=safe_title)
        _format_sheet_header(ws, headers)
        for r in rows:
            ws.append(r)
        last_col = get_column_letter(max(1, len(headers)))
        ws.auto_filter.ref = f"A1:{last_col}{max(1, len(rows) + 1)}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
