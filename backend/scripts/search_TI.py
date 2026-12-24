import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_REGISTRY_PATH = Path(__file__).with_name("ti_registry.json")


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


if __name__ == "__main__":
    report_input = r"\\cndgnfs03.deltaww.com\dgfiles\dgfactory03\HZ_testdata\TEST_DATA\MP\2026\12\ECD18010040-B\ATS2_2_1\A2231108273694 2026-December-11 08-43.txt"
    session = ReportSession(report_path=report_input, registry_path=DEFAULT_REGISTRY_PATH)

    while True:
        user_input = input("請輸入 TI 序號（輸入 q 離開）: ").strip()
        if user_input.lower() == "q":
            break
        if not user_input.isdigit():
            print("請輸入數字序號，或輸入 q 離開。")
            continue
        res = session.query(int(user_input))
        print(json.dumps(res, indent=2, ensure_ascii=False))