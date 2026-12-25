import re
import os
import json
import sys
import time
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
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


def write_txt(reports: List[Dict[str, Any]], output_path: Path) -> None:
    """僅輸出 45 欄（43 個 TI 測量值 + 時間 + 結果），英文逗號分隔。"""
    lines = []
    for report in reports:
        values = []
        for match in report["matches"]:
            for value in match["values"]:
                # 空值以單一空格佔位，輸出為「 ,」，避免欄位錯位。
                values.append(format(value, ".15g") if value is not None else " ")
        # 45 欄 = 43 個 TI 測量值 + 測試時間 + 測試結果。
        if len(values) != 43:
            continue
        values.append(report.get("test_date") or " ")
        values.append(report.get("test_result") or "PASS")
        lines.append(",".join(values))
    output_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")



# 來源嚴格只讀；僅在腳本所在資料夾建立輸出與進度檔。
SOURCE_DIRS = (
    r"\\cndgnfs03.deltaww.com\dgfiles\dgfactory03\HZ_testdata\TEST_DATA\MP\2026\12\ECD18010040-B\ATS2_2_1",
    r"\\cndgnfs03.deltaww.com\dgfiles\dgfactory03\HZ_testdata\TEST_DATA\MP\2026\12\FAILED DATA\ECD18010040-B\ATS2_2_1",
)
POLL_SECONDS = 10
WINDOW_SIZE = 30
FIELDS_PER_FILE = 45
ROOT = Path(__file__).resolve().parent
OUTPUT_FILE = ROOT / "ti_realtime_30x45.txt"
REALTIME_SCORE_FILE = ROOT / "ti_realtime_30x45_score.json"
EXCEL_FILE = ROOT / "ti_realtime_30x45.xlsx"
STATE_FILE = ROOT / "ti_realtime_30x45_state.json"


def publish_model_score(source_path):
    try:
        backend_dir = Path(__file__).resolve().parents[1]
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        from logreg_code_fromtxt import score_latest_realtime_row

        source_dir = Path(source_path).parent
        model = source_dir.parent.name
        station = source_dir.name.replace("_", "-")
        result = score_latest_realtime_row(OUTPUT_FILE)
        payload = {
            "score_id": f"{OUTPUT_FILE.stat().st_size}:{time.time_ns()}",
            "model": model,
            "station": station,
            "slot": source_dir.name,
            "health_pct": result["health_pct"],
            "status": result["status"],
            "scored_at": datetime.now().astimezone().isoformat(),
        }
        temporary_file = REALTIME_SCORE_FILE.with_suffix(".tmp")
        temporary_file.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temporary_file, REALTIME_SCORE_FILE)
        print(
            f"即時模型分數已更新：{model} / {station} "
            f"{payload['health_pct']}% ({payload['status']})",
            flush=True,
        )
    except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"即時模型評分失敗，TXT 已輸出但分數未更新：{exc}", flush=True)


def scan_files():
    """合併兩個資料夾，按檔名測試時間排序；若無時間則按修改時間。"""
    result = []
    for folder in SOURCE_DIRS:
        try:
            for path in Path(folder).iterdir():
                if not path.is_file() or path.suffix.lower() != ".txt":
                    continue
                st = path.stat()
                match = re.search(r"(\d{4}-[A-Za-z]+-\d{2} \d{2}-\d{2})(?:-\d{2})?$", path.stem)
                try:
                    stamp = datetime.strptime(match.group(1), "%Y-%B-%d %H-%M").timestamp() if match else st.st_mtime
                except ValueError:
                    stamp = st.st_mtime
                result.append({"path": str(path), "time": stamp, "size": st.st_size,
                               "mtime_ns": st.st_mtime_ns})
        except OSError as exc:
            print(f"來源無法讀取，本輪取消：{folder}，{exc}", flush=True)
            return None
    result.sort(key=lambda x: (x["time"], x["path"].casefold()))
    return result


def key(file):
    return file["path"].casefold()


def extract_fields(path):
    try:
        text = decode_text(Path(path).read_bytes())
        if not NEW_STEP_RE.search(text):
            return None
        report = parse_report(text, fallback_serial=Path(path).stem, filename=Path(path).name)
        raw = [value for match in report["matches"] for value in match["values"]]
        if len(raw) != 43:
            return None
        fields = [format(v, ".15g") if v is not None else " " for v in raw]
        fields += [report.get("test_date") or " ", report.get("test_result") or "PASS"]
        return fields if len(fields) == FIELDS_PER_FILE else None
    except (OSError, ValueError) as exc:
        print(f"報告讀取失敗：{path} ({exc})", flush=True)
        return None


def load_state():
    if not STATE_FILE.exists():
        return None
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(state.get("known"), list) or not isinstance(state.get("history"), list):
            raise ValueError("進度檔欄位錯誤")
        return state
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"進度檔無法讀取，請檢查 {STATE_FILE}: {exc}")


def save_state(state):
    temp = STATE_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, STATE_FILE)


def initialize(files):
    """首次只讀取現有資料中最後29份有效報告，不輸出任何行。"""
    history = []
    for file in reversed(files):
        fields = extract_fields(file["path"])
        if fields is not None:
            history.append({"path": file["path"], "fields": fields, "time": file["time"]})
            if len(history) == WINDOW_SIZE - 1:
                break
    history.reverse()
    state = {"known": [key(f) for f in files], "history": history,
             "pending": {}}
    save_state(state)
    print(f"首次建立基準：已有 {len(files)} 份文件，快取 {len(history)} 份有效歷史報告，不輸出。", flush=True)
    return state


# 與原 Excel 雙層 TI 表頭相同的 43 個測量欄位配置（每份另加日期與結果）。
TI_HEADER_SLOTS = [('DES DMM Measurement', 'DMM_Reading', 1), ('Static Test', 'Vout', 2), ('DES DMM Measurement', 'DMM_Reading', 1), ('DES DMM Measurement', 'DMM_Reading', 1), ('DES DSO single Measurement', 'Reading', 1), ('DES Turn On & Sequence DSO', 'Ton', 2), ('DES Turn On & Sequence DSO', 'Ton', 2), ('DES Turn On & Sequence DSO', 'Ton', 2), ('DES Turn On & Sequence DSO', 'Ton', 2), ('DES DMM Measurement', 'DMM_Reading', 1), ('Static Test', 'Vout', 2), ('DES Hold Up & Sequence DSO_61512_3Phases', 'Tholdup', 2), ('Static Test', 'Vout', 2), ('HDC OVP Test with I2C', 'OVReading', 1), ('Static Test', 'Vout', 2), ('DES DMM Measurement', 'DMM_Reading', 1), ('Static Test', 'Vout', 2), ('DES DMM Measurement', 'DMM_Reading', 1), ('HDC OVP Test with I2C', 'OVReading', 1), ('Static Test', 'Vout', 2), ('Static Test', 'Vout', 2), ('Static Test', 'Vout', 2), ('Static Test', 'Vout', 2), ('Static Test', 'Vout', 2), ('DES DSO single Measurement', 'Reading', 1), ('DES DSO single Measurement', 'Reading', 1), ('DES DSO single Measurement', 'Reading', 1), ('DES DSO single Measurement', 'Reading', 1)]


def apply_original_headers(ws):
    navy = PatternFill("solid", fgColor="1E365D")
    pale = PatternFill("solid", fgColor="E8EEF5")
    border = Border(left=Side(style="thin", color="CBD5E1"),
                    right=Side(style="thin", color="CBD5E1"),
                    top=Side(style="thin", color="CBD5E1"),
                    bottom=Side(style="thin", color="CBD5E1"))
    for group in range(WINDOW_SIZE):
        col = group * FIELDS_PER_FILE + 1
        for position, (name, key, count) in enumerate(TI_HEADER_SLOTS, 1):
            ws.cell(1, col, f"#{position} {name}")
            if count > 1:
                ws.merge_cells(start_row=1, start_column=col,
                               end_row=1, end_column=col + count - 1)
            for j in range(count):
                ws.cell(2, col + j, key if count == 1 else f"{key}_{j + 1}")
            col += count
        ws.cell(1, col, "Test Date")
        ws.cell(2, col, "測試時間")
        ws.cell(1, col + 1, "Test Result")
        ws.cell(2, col + 1, "測試結果")
    for row in (1, 2):
        for col in range(1, WINDOW_SIZE * FIELDS_PER_FILE + 1):
            cell = ws.cell(row, col)
            cell.fill = navy if row == 1 else pale
            cell.font = Font(name="Calibri", size=11 if row == 1 else 10,
                             bold=True, color="FFFFFF" if row == 1 else "1E365D")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = border
    ws.row_dimensions[1].height = 28
    ws.row_dimensions[2].height = 22
    ws.freeze_panes = "A3"


def sync_excel_from_txt():
    """從輸出 TXT 生成完全同順序的 Excel（無表頭，每行1350欄）。"""
    if not OUTPUT_FILE.exists():
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "TI_30x45"
    ws.sheet_view.showGridLines = False
    apply_original_headers(ws)
    with OUTPUT_FILE.open("r", encoding="utf-8") as stream:
        for line in stream:
            tokens = line.rstrip("\r\n").split(",")
            if len(tokens) != WINDOW_SIZE * FIELDS_PER_FILE:
                raise ValueError("TXT 中有非1350欄的資料行")
            row = []
            for index, token in enumerate(tokens):
                if token == " ":
                    row.append(None)
                elif index % FIELDS_PER_FILE in (43, 44):
                    row.append(token)
                else:
                    try:
                        row.append(float(token))
                    except ValueError:
                        row.append(token)
            ws.append(row)
            current_row = ws.max_row
            for col, value in enumerate(row, 1):
                cell = ws.cell(current_row, col)
                cell.fill = PatternFill("solid", fgColor="F8FAFC" if current_row % 2 else "FFFFFF")
                cell.font = Font(name="Calibri", size=11, color="1E293B")
                cell.alignment = Alignment(horizontal="right" if isinstance(value, float) else "center")
                if isinstance(value, float):
                    cell.number_format = "0.000000"
                if col % FIELDS_PER_FILE == 0 and value in ("PASS", "FAIL"):
                    cell.fill = PatternFill("solid", fgColor="DCFCE7" if value == "PASS" else "FEE2E2")
                    cell.font = Font(name="Calibri", size=11, bold=True,
                                     color="166534" if value == "PASS" else "991B1B")
    temp = EXCEL_FILE.with_name(EXCEL_FILE.stem + ".tmp.xlsx")
    wb.save(temp)
    os.replace(temp, EXCEL_FILE)


def run_once(state):
    files = scan_files()
    if files is None:
        return state
    if state is None:
        return initialize(files)
    if OUTPUT_FILE.exists() and (not EXCEL_FILE.exists() or
            EXCEL_FILE.stat().st_mtime_ns < OUTPUT_FILE.stat().st_mtime_ns):
        try:
            sync_excel_from_txt()
        except (OSError, ValueError) as exc:
            print(f"Excel同步失敗：{exc}", flush=True)
            return state

    known = set(state["known"])
    pending = state.setdefault("pending", {})
    # 只處理首次基準之後出現的新檔；不因舊檔修改而重複觸發。
    for file in files:
        identity = key(file)
        if identity in known:
            continue
        signature = f"{file['size']}:{file['mtime_ns']}"
        if pending.get(identity) != signature:
            pending[identity] = signature
            continue  # 至少兩輪掃描相同，避免讀到正在寫入的 TXT

        fields = extract_fields(file["path"])
        if fields is None:
            print(f"不是45欄，丟棄、不更新窗口：{file['path']}", flush=True)
            known.add(identity)
            state["known"].append(identity)
            pending.pop(identity, None)
            save_state(state)
            continue

        # 新報告必須有29份較早的有效報告，不能使用時間較晚的資料。
        older = [entry for entry in state["history"] if
                 (entry["time"], entry["path"].casefold()) <
                 (file["time"], file["path"].casefold())]
        older = older[-(WINDOW_SIZE - 1):]
        if len(older) == WINDOW_SIZE - 1:
            flat = [v for entry in older for v in entry["fields"]] + fields
            if len(flat) == WINDOW_SIZE * FIELDS_PER_FILE:
                with OUTPUT_FILE.open("a", encoding="utf-8", newline="") as out:
                    out.write(",".join(flat) + "\n")
                    out.flush()
                    os.fsync(out.fileno())
                publish_model_score(file["path"])
                sync_excel_from_txt()
                print(f"TXT和Excel各新增1行 {len(flat)} 欄：{Path(file['path']).name}", flush=True)
        else:
            print(f"有效歷史不足29份，丟棄、不輸出：{file['path']}", flush=True)

        # 新檔本身有效才更新快取；快取保留最後29份有效報告。
        history = state["history"] + [{"path": file["path"], "fields": fields, "time": file["time"]}]
        history.sort(key=lambda e: (e["time"], e["path"].casefold()))
        state["history"] = history[-(WINDOW_SIZE - 1):]
        known.add(identity)
        state["known"].append(identity)
        pending.pop(identity, None)
        save_state(state)
    save_state(state)
    return state


if __name__ == "__main__":
    state = load_state()
    print("監控啟動：僅在兩個來源新增有效 TXT 時追加一行30×45數據。Ctrl+C停止。", flush=True)
    try:
        while True:
            state = run_once(state)
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        print("監控已停止。")
