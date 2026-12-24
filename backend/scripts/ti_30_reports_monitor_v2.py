"""
這是一個獨立的 Python 脚本


解析 TI 測試報告，按 TI 順序輸出逗號分隔 TXT，保留測試時間（24 小時制）和測試結果。
"""

import re
from datetime import datetime
from pathlib import Path
import json
import time
import os
import sys
from datetime import datetime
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



# 只讀取來源資料夾；輸出和進度檔均儲存在本腳本所在資料夾。
SOURCE_DIRS = (
    r"\\cndgnfs03.deltaww.com\dgfiles\dgfactory03\HZ_testdata\TEST_DATA\MP\2026\12\ECD18010040-B\ATS2_2_1",
    r"\\cndgnfs03.deltaww.com\dgfiles\dgfactory03\HZ_testdata\TEST_DATA\MP\2026\12\FAILED DATA\ECD18010040-B\ATS2_2_1",
)
POLL_SECONDS = 60
ROOT = Path(__file__).resolve().parent
OUTPUT_FILE = ROOT / "ti_30_reports_export.txt"
STATE_FILE = ROOT / "ti_30_reports_state.json"


def list_reports():
    """跨兩個資料夾合併排序。mtime_ns 是檔案最後修改時間。"""
    found = []
    for folder in SOURCE_DIRS:
        path = Path(folder)
        try:
            entries = list(path.iterdir())
        except OSError as exc:
            print(f"來源無法讀取：{path} ({exc})", flush=True)
            # 防止斷線時誤判只剩一個資料夾，暫停本輪處理。
            return None
        for file in entries:
            if not file.is_file() or file.suffix.lower() != ".txt":
                continue
            try:
                stat = file.stat()
                match = re.search(r"(\d{4}-[A-Za-z]+-\d{2} \d{2}-\d{2})$", file.stem)
                try:
                    stamp = datetime.strptime(match.group(1), "%Y-%B-%d %H-%M").timestamp() if match else stat.st_mtime
                except ValueError:
                    stamp = stat.st_mtime
                found.append((stamp, str(file).lower(), file, stat.st_size, stat.st_mtime_ns))
            except OSError:
                return None
    return sorted(found, key=lambda item: (item[0], item[1]))


def report_values(path):
    try:
        text = decode_text(path.read_bytes())
        if not NEW_STEP_RE.search(text):
            return None
        report = parse_report(text, fallback_serial=path.stem, filename=path.name)
        values = [v for match in report["matches"] for v in match["values"]]
        if len(values) != 43:
            return None
        fields = [format(v, ".15g") if v is not None else " " for v in values]
        fields += [report.get("test_date") or " ", report.get("test_result") or "PASS"]
        return fields if len(fields) == 45 else None
    except (OSError, ValueError) as exc:
        print(f"讀取失敗：{path} ({exc})", flush=True)
        return None


def load_state():
    if not STATE_FILE.exists():
        return {"processed": []}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data.get("processed"), list) else {"processed": []}
    except (OSError, ValueError):
        raise RuntimeError("進度檔損壞，為避免重複輸出請先檢查 ti_30_reports_state.json")


def save_state(state):
    temp = STATE_FILE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, STATE_FILE)


def key_of(item):
    # 用來源完整路徑和檔案版本識別新檔；避免兩路徑同名互相覆蓋。
    return f"{item[2]}|{item[3]}|{item[4]}"


def run_once(state):
    items = list_reports()
    if items is None:
        return
    seen = set(state["processed"])
    for idx, item in enumerate(items):
        key = key_of(item)
        if key in seen:
            continue
        # 首次掃描亦會將現有報告逐個視為新事件，從第30份開始形成窗口。
        window = items[max(0, idx - 29):idx + 1]
        if len(window) != 30:
            print(f"不足30份，暫不輸出：{item[2].name}", flush=True)
        else:
            parsed = [report_values(entry[2]) for entry in window]
            if all(row is not None for row in parsed):
                line = ",".join(field for row in parsed for field in row)
                assert len(line.split(",")) == 1350
                with OUTPUT_FILE.open("a", encoding="utf-8", newline="") as out:
                    out.write(line + "\n")
                    out.flush()
                    os.fsync(out.fileno())
                print(f"已新增1行（30份 × 45欄）：{item[2].name}", flush=True)
            else:
                print(f"窗口中有非新版/非45欄/無法讀取報告，跳過：{item[2].name}", flush=True)
                continue  # 保留重試機會，避免文件尚未寫完就永久丟棄
        # 記錄已處理事件，避免下次掃描重複寫入。
        state["processed"].append(key)
        seen.add(key)
        save_state(state)


if __name__ == "__main__":
    state = load_state()
    print("監控兩個來源資料夾（只讀），Ctrl+C 停止。", flush=True)
    try:
        while True:
            run_once(state)
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        print("已停止監控。")
