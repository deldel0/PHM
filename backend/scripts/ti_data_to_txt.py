"""
這是一個獨立的 Python 脚本


解析 TI 測試報告，按 TI 順序輸出逗號分隔 TXT，保留測試時間（24 小時制）和測試結果。
"""

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple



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


def extract_bracket_floats(segment: str, key: str) -> List[Optional[float]]:
    pattern = rf"{re.escape(key)}(?![A-Za-z0-9_])\s*[:=]?\s*\[([^\]]*)\]"
    m = re.search(pattern, segment, flags=re.I)
    if not m:
        return []
    inner = m.group(1).strip()
    if not inner or set(inner) <= {".", "*", "-", " ", ","}:
        return []
    dec_tokens = re.findall(r"[+-]?\d+\.\d+", inner)
    tokens = dec_tokens if dec_tokens else re.findall(r"[+-]?\d+", inner)
    return [_safe_float(tok) for tok in tokens]


def extract_number_after_key(segment: str, key: str) -> Optional[float]:
    key_lower = key.lower()

    if key_lower == "reading":
        m_br = re.search(
            r"(?<![A-Za-z0-9_])(?:Success|Pass|Fail)?Reading(?![A-Za-z0-9_])\s*[:=]?\s*\[([^\]]+)\]",
            segment,
            flags=re.I,
        )
    else:
        m_br = re.search(
            rf"{re.escape(key)}(?![A-Za-z0-9_])\s*[:=]?\s*\[([^\]]+)\]",
            segment,
            flags=re.I,
        )
    if m_br:
        for tok in re.findall(r"[+-]?\d+(?:\.\d+)?", m_br.group(1)):
            val = _safe_float(tok)
            if val is not None:
                return val

    if key_lower == "reading":
        for m in re.finditer(
            r"(?<![A-Za-z0-9_])(?:Success|Pass|Fail)?Reading(?![A-Za-z0-9_])\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)",
            segment,
            flags=re.I,
        ):
            val = _safe_float(m.group(1))
            if val is not None:
                return val
        return None

    for m in re.finditer(
        rf"{re.escape(key)}(?![A-Za-z0-9_])\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)",
        segment,
        flags=re.I,
    ):
        val = _safe_float(m.group(1))
        if val is not None:
            return val

    return None


STATIC_NEAR_ZERO_THRESHOLD = 1e-3  # 接近 0 的門檻（例如 0.000051、0.000483）


def _is_zero_line_voltage_static_test(segment: str) -> bool:
    """
    若 Static Test 段落中的 Line.Voltage 為 0（如 Line.Voltage 0.000000），
    回傳 True 以捨去該 TI 不提取數據。
    """
    m = re.search(
        r"Line\.Voltage(?![A-Za-z0-9_])\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)",
        segment,
        flags=re.I,
    )
    if not m:
        return False
    val = _safe_float(m.group(1))
    return val is not None and abs(val) <= STATIC_NEAR_ZERO_THRESHOLD


def _is_near_zero_static_test(segment: str, vout_vals: List[Optional[float]]) -> bool:
    """
    綜合判斷是否為無效/零輸入的 Static Test：
    1. Line.Voltage 接近 0（<= 1e-3）
    2. 或提取到的 Vout 數值全部接近 0（abs(v) <= 1e-3，如 0.000000 / 0.000051 / 0.000483）
    """
    if _is_zero_line_voltage_static_test(segment):
        return True
    present_vals = [v for v in vout_vals if v is not None]
    if present_vals and all(abs(v) <= STATIC_NEAR_ZERO_THRESHOLD for v in present_vals):
        return True
    return False


def _segment_matches_ti(segment: str, ti_name: str) -> bool:
    header_part = re.split(r"\s*-{3,}|={3,}", segment, maxsplit=1)[0]
    header_part = re.sub(r"(?:\s*-+\s*|\s+)(?:PASS|FAIL)\b.*$", "", header_part, flags=re.I).strip()
    if re.search(rf"^{re.escape(ti_name)}(?:\s|$|\(|-|=|PASS|FAIL)", header_part, flags=re.I):
        return True
    if re.search(rf"\b{re.escape(ti_name)}\b", segment[:200], flags=re.I):
        return True
    return False


# 新格式的步驟標題必須錨定行首，避免內文「Step: 10」造成錯誤切段。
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
                # 舊版功能：AC off / 零輸入的 Static Test 不輸出
                inp = re.search(r"(?im)^\s*Input\s*:\s*(" + NUMBER_RE + r")\s*V\b", segment)
                if inp and abs(float(inp.group(1))) <= STATIC_NEAR_ZERO_THRESHOLD:
                    break
                values = [_new_table_value(segment, "V1", "Reading"),
                          _new_table_value(segment, "12Vsb", "Reading")]
                if _is_near_zero_static_test(segment, values):
                    break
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
    """依報告中找到的先後順序逐一收集匹配到的 TI（第 1 個、第 2 個、第 3 個…）。"""
    if NEW_STEP_RE.search(report_text):
        return extract_new_format_matches(report_text)
    step_markers = list(re.finditer(r"(?:^|(?<=[^A-Za-z0-9_]))Step\.\d+\s*:\s*", report_text))
    if step_markers:
        segments = [
            report_text[
                sm.end() : (step_markers[i + 1].start() if i + 1 < len(step_markers) else len(report_text))
            ]
            for i, sm in enumerate(step_markers)
        ]
    else:
        segments = [report_text]

    matches: List[Dict[str, Any]] = []
    for seg in segments:
        for ti_name, field_key, col_cnt in TARGET_TI_TYPES:
            if not _segment_matches_ti(seg, ti_name):
                continue
            if ti_name == "Static Test" and _is_zero_line_voltage_static_test(seg):
                continue
            if col_cnt == 1:
                vals = [extract_number_after_key(seg, field_key)]
            else:
                raw_list = extract_bracket_floats(seg, field_key)
                vals = [raw_list[i] if i < len(raw_list) else None for i in range(col_cnt)]
            if ti_name == "Static Test" and _is_near_zero_static_test(seg, vals):
                continue
            matches.append(
                {
                    "ti_name": ti_name,
                    "field_key": field_key,
                    "col_cnt": col_cnt,
                    "values": vals,
                }
            )
    return matches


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


def write_txt(reports: List[Dict[str, Any]], output_path: Path) -> None:
    """每份報告一行：TI 數據、測試時間、測試結果；英文逗號分隔，空值為單一空格。"""
    lines = []
    for report in reports:
        values = []
        for match in report["matches"]:
            for value in match["values"]:
                # 空值以單一空格佔位，輸出為「 ,」，避免欄位錯位。
                values.append(format(value, ".15g") if value is not None else " ")
        # 日期時間本身含空格，保留原始測試時間格式。
        values.append(report.get("test_date") or " ")
        values.append(report.get("test_result") or "PASS")
        lines.append(",".join(values))
    output_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


if __name__ == "__main__":
    target_path = Path(
        input("請輸入測試報告 (.txt) 或資料夾路徑: ").strip().strip('"').strip("'")
    )
    files = (sorted(f for f in target_path.glob("*.txt") if not f.name.endswith("_sequential_export.txt") and f.name != "ti_sequential_export.txt")
             if target_path.is_dir() else [target_path])

    parsed_reports: List[Dict[str, Any]] = []
    for f in files:
        text = decode_text(f.read_bytes())
        parsed_reports.append(
            parse_report(
                text,
                fallback_serial=f.stem,
                filename=f.name,
            )
        )
    script_dir = Path(__file__).resolve().parent
    out_file = (
        script_dir / "ti_sequential_export.txt"
        if target_path.is_dir()
        else script_dir / f"{target_path.stem}_sequential_export.txt"
    )
    write_txt(parsed_reports, out_file)
    print(f"處理完成：共 {len(parsed_reports)} 份報告，已輸出至 {out_file}")