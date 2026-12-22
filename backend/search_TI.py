import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_REGISTRY_PATH = Path(__file__).with_name("ti_registry.json")
DEFAULT_REPORT_ROOT = (
    r"\\cndgnfs03.deltaww.com\dgfiles\dgfactory03\HZ_testdata"
    r"\TEST_DATA\MP"
)
MODEL_NAME = "ECD18010040-B"

if __package__:
    from .test_log_parser import (
        TestReportNotFoundError,
        find_test_reports_by_model_station_and_serial,
        list_report_stations,
    )
else:
    from test_log_parser import (
        TestReportNotFoundError,
        find_test_reports_by_model_station_and_serial,
        list_report_stations,
    )


def clean_val(token: str) -> str:
    """星號或橫線佔位符轉為空字串，其餘保留原字串數值。"""
    t = token.strip()
    if not t or re.fullmatch(r"[*-]+", t):
        return ""
    return t


def clean_ti_title(raw_ti: str) -> str:
    """清理 TI 標題列尾端的耗時括號與 PASS/FAIL 狀態字樣。"""
    s = raw_ti.strip()
    # 去掉結尾的 ---- (耗時) ---- PASS 或單純的 -- PASS / PASS
    s = re.sub(r"(?:\s*-+\s*)?\(\s*\d+'\d+\s*\)(?:\s*-+\s*(?:PASS|FAIL)\b.*)?$", "", s, flags=re.I)
    s = re.sub(r"(?:\s*-+\s*|\s+)(?:PASS|FAIL)\b\s*$", "", s, flags=re.I)
    return s.strip()


def normalize_ti(ti: str) -> str:
    """正規化 TI 字串：清掉尾端狀態、合併多餘空白並轉小寫。"""
    cleaned = clean_ti_title(ti)
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def PARSE_DES_DMM_MEASUREMENT(block: str) -> Dict[str, str]:
    """DES DMM Measurement：提取 Readings 下的 Min / Reading / Max。"""
    m = re.search(
        r"Readings:\s*\n\s*Min\s+Reading\s+Max[^\n]*\n\s*(\S+)\s+(\S+)\s+(\S+)",
        block,
    )
    if not m:
        return {"Min": "", "Reading": "", "Max": ""}
    return {
        "Min": clean_val(m.group(1)),
        "Reading": clean_val(m.group(2)),
        "Max": clean_val(m.group(3)),
    }


def PARSE_STATIC_TEST(
    block: str, signals: tuple[str, ...] = ("V1", "12Vsb")
) -> Dict[str, Dict[str, str]]:
    """Static Test：提取 Results 下第一組指定信號（V1, 12Vsb）的 Min, Reading, Max。"""
    res_section = block.split("Results:", 1)[1] if "Results:" in block else block
    out: Dict[str, Dict[str, str]] = {}
    for sig in signals:
        m = re.search(
            rf"(?m)^\s*{re.escape(sig)}\s+(\S+)\s+(\S+)\s+(\S+)\s+\S+",
            res_section,
        )
        out[sig] = (
            {
                "Min": clean_val(m.group(1)),
                "Reading": clean_val(m.group(2)),
                "Max": clean_val(m.group(3)),
            }
            if m
            else {"Min": "", "Reading": "", "Max": ""}
        )
    return out


def PARSE_DES_DSO_SINGLE_MEASUREMENT(block: str) -> Dict[str, str]:
    """DES DSO single Measurement：提取 Reading 下的 Min / Value / Max。"""
    m = re.search(
        r"\bReading\b\s*\n+\s*Min\s+Value\s+Max\s*\n\s*(\S+)\s+(\S+)\s+(\S+)",
        block,
    )
    if not m:
        return {"Min": "", "Value": "", "Max": ""}
    return {
        "Min": clean_val(m.group(1)),
        "Value": clean_val(m.group(2)),
        "Max": clean_val(m.group(3)),
    }


def _parse_sequence_dso_readings(
    block: str, signals: tuple[str, ...] = ("V1", "12Vsb")
) -> Dict[str, str]:
    """共用輔助：提取 Sequence DSO 的 Results 表格中指定信號的 Reading。"""
    res_section = block.split("Results:", 1)[1] if "Results:" in block else block
    out: Dict[str, str] = {}
    for sig in signals:
        m = re.search(
            rf"(?m)^\s*{re.escape(sig)}\s+\S+\s+\S+\s+(\S+)\s+\S+\s+\S+",
            res_section,
        )
        out[sig] = clean_val(m.group(1)) if m else ""
    return out


def PARSE_DES_TURN_ON_AND_SEQUENCE_DSO(
    block: str, signals: tuple[str, ...] = ("V1", "12Vsb")
) -> Dict[str, str]:
    """DES Turn On & Sequence DSO：提取 V1, 12Vsb 的 Reading 值。"""
    return _parse_sequence_dso_readings(block, signals)


def PARSE_DES_HOLD_UP_AND_SEQUENCE_DSO_61512_3PHASES(
    block: str, signals: tuple[str, ...] = ("V1", "12Vsb")
) -> Dict[str, str]:
    """DES Hold Up & Sequence DSO_61512_3Phases：提取 V1, 12Vsb 的 Reading 值。"""
    return _parse_sequence_dso_readings(block, signals)


def PARSE_HDC_OVP_TEST_WITH_I2C(block: str) -> Dict[str, Dict[str, str]]:
    """HDC OVP Test with I2C：提取 Results 下 Min / Reading / Max。"""
    res_section = block.split("Results:", 1)[1] if "Results:" in block else block
    m = re.search(
        r"(?m)^\s*(\S+(?:\s+\S+)?)\s+(\S+)\s+(\S+)\s+(\S+)\s+(?:VDC|VAC|msec|V|mV)\s*$",
        res_section,
    )
    if not m:
        return {}
    label = m.group(1).strip()
    return {
        label: {
            "Min": clean_val(m.group(2)),
            "Reading": clean_val(m.group(3)),
            "Max": clean_val(m.group(4)),
        }
    }


PARSERS_BY_BASE_NAME = {
    "DES DMM Measurement": PARSE_DES_DMM_MEASUREMENT,
    "Static Test": PARSE_STATIC_TEST,
    "DES DSO single Measurement": PARSE_DES_DSO_SINGLE_MEASUREMENT,
    "DES Turn On & Sequence DSO": PARSE_DES_TURN_ON_AND_SEQUENCE_DSO,
    "DES Hold Up & Sequence DSO_61512_3Phases": PARSE_DES_HOLD_UP_AND_SEQUENCE_DSO_61512_3PHASES,
    "HDC OVP Test with I2C": PARSE_HDC_OVP_TEST_WITH_I2C,
}


def extract_base_test_name(full_ti: str) -> str:
    """從完整 TI 字串擷取主測試名稱，例如 'Static Test.(Set 240Vac 100%Ld)' -> 'Static Test'。"""
    head = full_ti.split("(", 1)[0].strip()
    return head.rstrip(".")


def extract_duration(header_line: str) -> str:
    """從 STEP 標題列提取測試耗時，例如 ---- (5'437) --- PASS -> '5'437'；沒有則回傳 ''。"""
    m = re.search(r"\(\s*(\d+'\d+)\s*\)", header_line)
    return m.group(1).strip() if m else ""


def extract_all_steps(report_text: str) -> List[Dict[str, Any]]:
    """依報告實際順序擷取所有 Step。"""
    step_pattern = re.compile(
        r"(?m)^(STEP\.(\d+)\([^)]*\)\s*:\s*([^\r\n]+))(?:[^\r\n]*)?\n(.*?)(?=^STEP\.\d+\b|\Z)",
        re.S,
    )
    raw_items: List[Dict[str, Any]] = []
    occ_counter: Dict[str, int] = {}

    for m in step_pattern.finditer(report_text):
        full_header = m.group(1)
        raw_step_num = int(m.group(2))
        full_ti = clean_ti_title(m.group(3))
        block = m.group(4)

        duration = extract_duration(full_header)
        base_name = extract_base_test_name(full_ti)
        norm_key = normalize_ti(full_ti)

        occ_counter[norm_key] = occ_counter.get(norm_key, 0) + 1
        occ = occ_counter[norm_key]

        parser = PARSERS_BY_BASE_NAME.get(base_name)
        data = parser(block) if parser else None

        raw_items.append(
            {
                "raw_step": f"STEP.{raw_step_num}",
                "raw_step_num": raw_step_num,
                "ti": full_ti,
                "norm_ti": norm_key,
                "base_name": base_name,
                "occurrence": occ,
                "duration": duration,
                "data": data,
            }
        )

    for i, item in enumerate(raw_items):
        item["prev_ti"] = raw_items[i - 1]["ti"] if i > 0 else None
        item["next_ti"] = raw_items[i + 1]["ti"] if i + 1 < len(raw_items) else None

    return raw_items


def _context_score(rule: Dict[str, Any], candidate: Dict[str, Any]) -> int:
    score = 0
    if rule.get("prev_ti") and candidate.get("prev_ti"):
        if normalize_ti(candidate["prev_ti"]) == normalize_ti(rule["prev_ti"]):
            score += 2
    if rule.get("next_ti") and candidate.get("next_ti"):
        if normalize_ti(candidate["next_ti"]) == normalize_ti(rule["next_ti"]):
            score += 2
    if rule.get("occurrence") == candidate.get("occurrence"):
        score += 1
    return score


def load_registry(
    registry_path: str | Path = DEFAULT_REGISTRY_PATH,
) -> Dict[str, Dict[str, Any]]:
    """載入 JSON 對照表。"""
    path = Path(registry_path)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_registry(
    registry: Dict[str, Dict[str, Any]],
    registry_path: str | Path = DEFAULT_REGISTRY_PATH,
) -> None:
    """儲存 JSON 對照表。"""
    Path(registry_path).write_text(
        json.dumps(registry, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def sync_registry_with_text(
    report_text: str,
    registry_path: str | Path = DEFAULT_REGISTRY_PATH,
    persist: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """
    以最新報告內容同步對照表：
    - 既有 seq_num 保持不變
    - 刪減的 TI 標記 status='removed'
    - 新增的 TI 優先使用其原始 raw_step_num 作為 seq_num；若已被佔用則自動往後找空號
    """
    registry = load_registry(registry_path)
    for item in registry.values():
        if isinstance(item.get("ti"), str):
            item["ti"] = clean_ti_title(item["ti"])

    steps = extract_all_steps(report_text)
    used_step_indices: set[int] = set()

    for key in sorted(registry.keys(), key=lambda x: int(x)):
        item = registry[key]
        target_norm = normalize_ti(item["ti"])
        candidates = [
            (idx, s)
            for idx, s in enumerate(steps)
            if idx not in used_step_indices and s["norm_ti"] == target_norm
        ]

        if not candidates:
            item["status"] = "removed"
            continue

        best_idx, best_step = max(
            candidates, key=lambda pair: _context_score(item, pair[1])
        )
        used_step_indices.add(best_idx)

        item["status"] = "active"
        item["ti"] = best_step["ti"]
        item["occurrence"] = best_step["occurrence"]
        item["prev_ti"] = best_step["prev_ti"]
        item["next_ti"] = best_step["next_ti"]

    used_seqs = {int(k) for k in registry.keys()}
    fallback_seq = max(used_seqs, default=0) + 1

    for idx, step in enumerate(steps):
        if idx in used_step_indices:
            continue

        preferred_seq = int(step["raw_step_num"])
        if preferred_seq not in used_seqs:
            assigned_seq = preferred_seq
        else:
            while fallback_seq in used_seqs:
                fallback_seq += 1
            assigned_seq = fallback_seq
            fallback_seq += 1

        used_seqs.add(assigned_seq)
        registry[str(assigned_seq)] = {
            "seq_num": assigned_seq,
            "ti": step["ti"],
            "occurrence": step["occurrence"],
            "prev_ti": step["prev_ti"],
            "next_ti": step["next_ti"],
            "status": "active",
        }

    if persist:
        save_registry(registry, registry_path)
    return registry


class ReportSession:
    """讀取測試報告後，依序號查詢測試耗時與指定解析數據。"""

    def __init__(
        self,
        report_path: str | Path,
        registry_path: str | Path = DEFAULT_REGISTRY_PATH,
        auto_sync: bool = True,
    ) -> None:
        self.report_path = Path(report_path)
        self.registry_path = Path(registry_path)
        self.report_text = self.report_path.read_text(encoding="utf-8", errors="replace")
        self.steps = extract_all_steps(self.report_text)
        self.registry = (
            sync_registry_with_text(self.report_text, self.registry_path, persist=True)
            if auto_sync
            else load_registry(self.registry_path)
        )
        self.bound_by_seq = self._bind_steps()

    def _bind_steps(self) -> Dict[int, Optional[Dict[str, Any]]]:
        used_indices: set[int] = set()
        bound: Dict[int, Optional[Dict[str, Any]]] = {}

        for key in sorted(self.registry.keys(), key=lambda x: int(x)):
            seq_num = int(key)
            rule = self.registry[key]
            target_norm = normalize_ti(rule["ti"])
            candidates = [
                (idx, s)
                for idx, s in enumerate(self.steps)
                if idx not in used_indices and s["norm_ti"] == target_norm
            ]

            if not candidates:
                bound[seq_num] = None
                continue

            best_idx, best_step = max(
                candidates, key=lambda pair: _context_score(rule, pair[1])
            )
            used_indices.add(best_idx)
            bound[seq_num] = best_step

        return bound

    def query(self, seq_num: int | str) -> Dict[str, Any]:
        """輸入序號，輸出測試耗時與（若有）指定類型測試數據。"""
        num = int(str(seq_num).strip())
        key = str(num)
        rule = self.registry.get(key)
        if not rule:
            return {
                "seq_num": num,
                "found": False,
                "ti": "",
                "duration": "",
            }

        step = self.bound_by_seq.get(num)
        if not step:
            return {
                "seq_num": num,
                "found": False,
                "status": rule.get("status", "removed"),
                "ti": rule["ti"],
                "duration": "",
            }

        output: Dict[str, Any] = {
            "seq_num": num,
            "found": True,
            "raw_step": step["raw_step"],
            "ti": step["ti"],
            "duration": step["duration"],
        }
        if step["data"] is not None:
            output["data"] = step["data"]
        return output


def _period_directories(report_root: Path) -> List[Path]:
    if not report_root.is_dir():
        raise FileNotFoundError(f"Report directory not found: {report_root}")

    periods = []
    for year_dir in report_root.iterdir():
        if not year_dir.is_dir() or not re.fullmatch(r"\d{4}", year_dir.name):
            continue
        for month_dir in year_dir.iterdir():
            if month_dir.is_dir() and re.fullmatch(
                r"(?:0?[1-9]|1[0-2])", month_dir.name
            ):
                periods.append(month_dir)
    return periods


def _list_stations(report_root: Path, model: str) -> List[str]:
    stations: set[str] = set()
    for period_dir in _period_directories(report_root):
        try:
            stations.update(list_report_stations(period_dir, model))
        except TestReportNotFoundError:
            continue
    return sorted(stations)


def _find_latest_report(
    report_root: Path, model: str, station: str, serial_no: str
) -> Path:
    if not serial_no or any(char in serial_no for char in '\\/:*?"<>|'):
        raise ValueError("請輸入有效的序列號。")

    reports = []
    for period_dir in _period_directories(report_root):
        try:
            reports.extend(
                find_test_reports_by_model_station_and_serial(
                    period_dir, model, station, serial_no
                )
            )
        except TestReportNotFoundError:
            continue

    if not reports:
        raise TestReportNotFoundError(
            f"找不到機種 {model}、工位 {station}、序列號 {serial_no} 的報告。"
        )
    latest = max(
        reports,
        key=lambda report: (
            report.get("tested_at") or "",
            report.get("source_file") or "",
        ),
    )
    return Path(latest["source_file"])


def _choose_option(prompt: str, options: List[str]) -> Optional[str]:
    while True:
        print(prompt)
        for index, option in enumerate(options, start=1):
            print(f"{index}. {option}")
        answer = input("請輸入選項編號（輸入 q 離開）: ").strip()
        if answer.lower() == "q":
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1]
        print("選項無效，請重新輸入。")


def main() -> None:
    report_root = Path(os.environ.get("PHM_REPORT_ROOT", DEFAULT_REPORT_ROOT))
    try:
        print(f"固定機種：{MODEL_NAME}")
        stations = _list_stations(report_root, MODEL_NAME)
        if not stations:
            raise TestReportNotFoundError(f"機種 {MODEL_NAME} 沒有可用的工位。")
        station = _choose_option("請選擇工位：", stations)
        if station is None:
            return

        serial_no = input("請輸入序列號（輸入 q 離開）: ").strip()
        if serial_no.lower() == "q":
            return
        report_path = _find_latest_report(
            report_root, MODEL_NAME, station, serial_no
        )
        print(f"使用報告：{report_path}")
        session = ReportSession(
            report_path=report_path,
            registry_path=DEFAULT_REGISTRY_PATH,
        )

        while True:
            user_input = input("請輸入 TI 序號（輸入 q 離開）: ").strip()
            if user_input.lower() == "q":
                break
            if not user_input.isdigit():
                print("請輸入數字序號，或輸入 q 離開。")
                continue
            res = session.query(int(user_input))
            print(json.dumps(res, indent=2, ensure_ascii=False))
    except (FileNotFoundError, OSError, ValueError) as error:
        print(f"錯誤：{error}")


if __name__ == "__main__":
    main()