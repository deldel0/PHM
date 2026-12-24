"""
這是一個獨立的 Python 脚本


解析新舊 TI 測試報告，保留原版 Excel 雙層表頭、合併儲存格與格式。
"""

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter



TARGET_TI_TYPES: List[Tuple[str, str, int]] = [
    ("DES DMM Measurement", "DMM_Reading", 1),
    ("Static Test", "Vout", 2),
    ("DES DSO single Measurement", "Reading", 1),
    ("DES Turn On & Sequence DSO", "Ton", 2),
    ("DES Hold Up & Sequence DSO_61512_3Phases", "Tholdup", 2),
    ("HDC OVP Test with I2C", "OVReading", 1),
]


def decode_text(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp950", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def extract_filename_serial_no(filename: str) -> str:
    """支援舊式底線命名與新式「序號 日期 時間」命名。"""
    stem = Path(filename).stem
    m = re.match(r"^([A-Za-z0-9]+)(?:_|\s|$)", stem)
    return m.group(1) if m else ""

def extract_serial_no(report_text: str, fallback: str = "") -> str:
    m = re.search(
        r"(?i)Serial\s*No\s*[:=]\s*([A-Za-z0-9_-]+?)(?=(?:\s*(?:Test\s*Date|Elapsed\s*Time|Test\s*Result|Test\s*Program\s*Name|Step\.\d+)|={2,}|\r?\n|$))",
        report_text,
    )
    if m:
        return m.group(1).strip()
    fn_m = re.match(r"^([A-Za-z0-9]+)", fallback.strip())
    return fn_m.group(1) if fn_m else fallback.strip()


def normalize_test_date(value: str) -> str:
    """將 12 小時制轉為 YYYY/MM/DD HH:MM:SS；已是 24 小時制則保持。"""
    value = value.strip()
    for fmt in ("%Y/%m/%d %I:%M:%S %p", "%Y/%m/%d %I:%M %p",
                "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(value.upper(), fmt).strftime("%Y/%m/%d %H:%M:%S")
        except ValueError:
            continue
    return value


def extract_test_date(report_text: str) -> str:
    m = re.search(r"(?im)^\s*Date\s+Process\s*:\s*([^\r\n]+)", report_text)
    if m:
        return normalize_test_date(m.group(1))
    m = re.search(r"(?i)Test\s*Date\s*[:=]\s*(\d{4}/\d{2}/\d{2}(?:\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:AM|PM))?)?)", report_text)
    if m:
        return normalize_test_date(m.group(1))
    return ""


def extract_test_result(report_text: str) -> str:
    m = re.search(r"(?im)^\s*Test\s*Result\s*[:=]\s*(PASS|FAIL)\b", report_text)
    if m:
        return m.group(1).upper()
    m = re.search(r"(?im)^\s*Testresult\s*:\s*(PASS|FAIL)\b", report_text)
    if m:
        return m.group(1).upper()
    # 舊格式可能將整份報告連成一行，Test Result 後直接接分隔線。
    old = re.search(r"(?i)Test\s+Result\s*[:=]\s*(PASS|FAIL)(?=={2,}|\s|$)", report_text)
    if old:
        return old.group(1).upper()
    # 找不到整體測試結果時，依要求掃描整份 TXT（不區分大小寫）。
    return "FAIL" if re.search(r"fail", report_text, flags=re.I) else "PASS"

def _safe_float(token: str) -> Optional[float]:
    t = token.strip()
    if not t or re.fullmatch(r"[*-]+", t):
        return None
    try:
        return float(t)
    except ValueError:
        return None


NEW_STEP_RE = re.compile(r"(?im)^\s*STEP\.\d+\s*\(UUT\s+Test\s+seq\.\d+\)\s*:\s*")
NUMBER_RE = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def _new_table_value(segment: str, row_name: str, column: str) -> Optional[float]:
    """按表頭欄名定位 Reading / Value，僅讀取指定 Output 行。"""
    lines = segment.splitlines()
    for index, line in enumerate(lines):
        cols = line.strip().split()
        if column.lower() not in [c.lower() for c in cols]:
            continue
        # 僅接受目標測試表的標準表頭
        normalized = [c.lower() for c in cols]
        if not ("min" in normalized and "max" in normalized):
            continue
        col_index = normalized.index(column.lower())
        # DMM / DSO single 沒有 Output 欄，直接取下一個數據行
        for data_line in lines[index + 1:index + 15]:
            if re.match(r"^\s*={3,}", data_line):
                break
            tokens = data_line.split()
            if not tokens:
                continue
            if row_name:
                if tokens[0].lower() != row_name.lower():
                    continue
            else:
                if not re.fullmatch(NUMBER_RE, tokens[0]):
                    continue
            if col_index >= len(tokens):
                continue
            token = tokens[col_index]
            if re.fullmatch(NUMBER_RE, token):
                return float(token)
            return None
    return None


def extract_new_format_matches(report_text: str) -> List[Dict[str, Any]]:
    markers = list(NEW_STEP_RE.finditer(report_text))
    matches: List[Dict[str, Any]] = []
    for i, marker in enumerate(markers):
        segment = report_text[marker.end():markers[i + 1].start() if i + 1 < len(markers) else len(report_text)]
        title = segment.splitlines()[0].strip() if segment.splitlines() else ""
        for ti_name, field_key, col_cnt in TARGET_TI_TYPES:
            # Static Test. 含句點；其他 TI 以完整名稱為前綴
            if not re.match(rf"^{re.escape(ti_name)}(?=[.(\s]|$)", title, re.I):
                continue
            if ti_name == "Static Test":
                # 只依標題排除指定 TI，數值為零也保留。
                excluded = (
                    r"\bAC\s+off\b",
                    r"Check\s+output\s*@\s*PSK\s+High\b",
                    r"\b326\s*Vac\s+10%\s*Ld\b",
                )
                if any(re.search(p, title, re.I) for p in excluded):
                    break
                values = [_new_table_value(segment, "V1", "Reading"),
                          _new_table_value(segment, "12Vsb", "Reading")]
            elif ti_name == "DES DMM Measurement":
                values = [_new_table_value(segment, "", "Reading")]
            elif ti_name == "DES DSO single Measurement":
                values = [_new_table_value(segment, "", "Value")]
            elif ti_name in ("DES Turn On & Sequence DSO", "DES Hold Up & Sequence DSO_61512_3Phases"):
                values = [_new_table_value(segment, "V1", "Reading"),
                          _new_table_value(segment, "12Vsb", "Reading")]
            else:
                values = [_new_table_value(segment, "OVP", "Reading")]
                # OVP Trip 為兩詞，欄位位置需以「OVP Trip」為單一行名處理
                ovp = re.search(r"(?im)^\s*OVP\s+Trip\s+(?:\S+\s+)(" + NUMBER_RE + r")\s+", segment)
                values = [float(ovp.group(1)) if ovp else None]
            matches.append({"ti_name": ti_name, "field_key": field_key,
                            "col_cnt": col_cnt, "values": values})
            break
    return matches


def extract_sequential_matches(report_text: str) -> List[Dict[str, Any]]:
    """僅解析新版 STEP.N(UUT Test seq.N) 報告；不相容舊版 Step.N。"""
    if not NEW_STEP_RE.search(report_text):
        return []
    return extract_new_format_matches(report_text)


def build_position_slots(
    all_report_matches: List[List[Dict[str, Any]]]
) -> List[Tuple[int, str, str, int]]:
    """依「第 1 個匹配、第 2 個匹配…」建立欄位槽位。"""
    max_len = max((len(ms) for ms in all_report_matches), default=0)
    slots: List[Tuple[int, str, str, int]] = []

    for pos in range(max_len):
        chosen_ti: Optional[str] = None
        chosen_key: str = "Value"
        chosen_cnt: int = 1
        for ms in all_report_matches:
            if pos < len(ms):
                chosen_ti = ms[pos]["ti_name"]
                chosen_key = ms[pos]["field_key"]
                chosen_cnt = ms[pos]["col_cnt"]
                break
        if chosen_ti is None:
            chosen_ti, chosen_key, chosen_cnt = TARGET_TI_TYPES[0]
        slots.append((pos, chosen_ti, chosen_key, chosen_cnt))

    return slots


def parse_report(
    report_text: str,
    fallback_serial: str = "",
    filename: str = "",
) -> Dict[str, Any]:
    return {
        "filename_serial_no": extract_filename_serial_no(filename),
        "serial_no": extract_serial_no(report_text, fallback=fallback_serial),
        "test_date": extract_test_date(report_text),
        "test_result": extract_test_result(report_text),
        "matches": extract_sequential_matches(report_text),
    }


def write_excel(reports: List[Dict[str, Any]], output_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "TI_Sequential"

    navy_header = PatternFill(start_color="1E365D", end_color="1E365D", fill_type="solid")
    sub_header = PatternFill(start_color="E8EEF5", end_color="E8EEF5", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    white_fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
    pass_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fail_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    sub_font = Font(name="Calibri", size=10, bold=True, color="1E365D")
    data_font = Font(name="Calibri", size=11, color="1E293B")
    sn_font = Font(name="Calibri", size=11, bold=True, color="1E293B")
    pass_font = Font(name="Calibri", size=11, bold=True, color="166534")
    fail_font = Font(name="Calibri", size=11, bold=True, color="991B1B")

    thin = Side(style="thin", color="CBD5E1")
    med_navy = Side(style="medium", color="1E365D")
    cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_border = Border(left=thin, right=thin, top=med_navy, bottom=med_navy)

    slots = build_position_slots([r["matches"] for r in reports])

    # A 欄：檔案名稱中的產品序號；B 欄：報告內容中的 Serial No
    ws.cell(row=1, column=1, value="產品序號")
    ws.cell(row=2, column=1, value="Filename Serial No")
    ws.cell(row=1, column=2, value="序列號")
    ws.cell(row=2, column=2, value="Serial No")

    col_cursor = 3
    slot_spans: List[Tuple[int, int, int, int]] = []

    for pos_idx, ti_name, field_key, col_cnt in slots:
        s_c = col_cursor
        e_c = col_cursor + col_cnt - 1
        slot_spans.append((pos_idx, col_cnt, s_c, e_c))

        ws.cell(row=1, column=s_c, value=f"#{pos_idx + 1} {ti_name}")
        if e_c > s_c:
            ws.merge_cells(start_row=1, start_column=s_c, end_row=1, end_column=e_c)

        for i in range(col_cnt):
            sub_label = field_key if col_cnt == 1 else f"{field_key}_{i + 1}"
            ws.cell(row=2, column=s_c + i, value=sub_label)

        col_cursor += col_cnt

    date_col = col_cursor
    result_col = col_cursor + 1
    ws.cell(row=1, column=date_col, value="Test Date")
    ws.cell(row=2, column=date_col, value="測試時間")
    ws.cell(row=1, column=result_col, value="Test Result")
    ws.cell(row=2, column=result_col, value="測試結果")
    total_cols = result_col

    for c in range(1, total_cols + 1):
        c1 = ws.cell(row=1, column=c)
        c1.fill = navy_header
        c1.font = header_font
        c1.alignment = Alignment(horizontal="center", vertical="center")
        c1.border = header_border

        c2 = ws.cell(row=2, column=c)
        c2.fill = sub_header
        c2.font = sub_font
        c2.alignment = Alignment(horizontal="center", vertical="center")
        c2.border = cell_border

    ws.row_dimensions[1].height = 28
    ws.row_dimensions[2].height = 22

    for r_offset, rep in enumerate(reports):
        row_idx = 3 + r_offset
        ms = rep["matches"]

        ws.cell(row=row_idx, column=1, value=rep.get("filename_serial_no") or None)
        ws.cell(row=row_idx, column=2, value=rep.get("serial_no") or None)

        for pos_idx, col_cnt, s_c, _ in slot_spans:
            vals = ms[pos_idx]["values"] if pos_idx < len(ms) else [None] * col_cnt
            for i in range(col_cnt):
                val = vals[i] if i < len(vals) else None
                ws.cell(row=row_idx, column=s_c + i, value=val)

        ws.cell(row=row_idx, column=date_col, value=rep.get("test_date") or None)
        ws.cell(row=row_idx, column=result_col, value=rep.get("test_result") or None)

        base_fill = zebra_fill if row_idx % 2 == 1 else white_fill
        for c in range(1, total_cols + 1):
            cell = ws.cell(row=row_idx, column=c)
            cell.fill = base_fill
            cell.border = cell_border
            if c in (1, 2):
                cell.font = sn_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif c == date_col:
                cell.font = data_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif c == result_col:
                res_upper = str(cell.value or "").strip().upper()
                if res_upper == "PASS":
                    cell.fill = pass_fill
                    cell.font = pass_font
                elif res_upper == "FAIL":
                    cell.fill = fail_fill
                    cell.font = fail_font
                else:
                    cell.font = data_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.font = data_font
                cell.alignment = Alignment(horizontal="right", vertical="center")
                if isinstance(cell.value, float):
                    cell.number_format = "0.000000"
        ws.row_dimensions[row_idx].height = 24

    ws.freeze_panes = "C3"
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 20
    for c in range(3, date_col):
        ws.column_dimensions[get_column_letter(c)].width = 18
    ws.column_dimensions[get_column_letter(date_col)].width = 22
    ws.column_dimensions[get_column_letter(result_col)].width = 14

    wb.save(output_path)


if __name__ == "__main__":
    target_path = Path(
        input("請輸入測試報告 (.txt) 或資料夾路徑: ").strip().strip('"').strip("'")
    )
    files = (sorted(f for f in target_path.glob("*.txt") if not f.name.endswith("_sequential_export.txt") and f.name != "ti_sequential_export.txt")
             if target_path.is_dir() else [target_path])

    parsed_reports: List[Dict[str, Any]] = []
    for f in files:
        text = decode_text(f.read_bytes())
        if not NEW_STEP_RE.search(text):
            print(f"跳過非新版報告：{f.name}")
            continue
        parsed_reports.append(
            parse_report(
                text,
                fallback_serial=f.stem,
                filename=f.name,
            )
        )
    # 僅保留 43 個 TI 測量值的報告；加上時間及結果共 45 個數據。
    valid_reports = [r for r in parsed_reports
                     if sum(len(item["values"]) for item in r["matches"]) == 43]
    discarded = len(parsed_reports) - len(valid_reports)
    script_dir = Path(__file__).resolve().parent
    out_file = (
        script_dir / "ti_sequential_export.xlsx"
        if target_path.is_dir()
        else script_dir / f"{target_path.stem}_sequential_export.xlsx"
    )
    write_excel(valid_reports, out_file)
    print(f"處理完成：輸出 {len(valid_reports)} 份報告，跳過 {discarded} 份欄數不符的報告，檔案：{out_file}")