"""Interactively read the duration of UUT Test seq.1 through seq.9.

Run this script with --report-root set to a model directory containing station
directories, for example:
python test_item_duration.py --report-root "D:\\reports\\2026\\12\\ECD18010040-B"
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path


_UUT_HEADER = re.compile(
    r"^\s*(?:STEP\.\d+\s*)?\(UUT Test seq\.(?P<sequence>\d+)\)\s*:\s*(?P<rest>.*)$"
)
_DURATION = re.compile(r"-{2,}\s*\(\s*(?P<duration>\d+'\d{3})\s*\)")
_SERIAL_NUMBER = re.compile(r"^\s*Serial No\s*:\s*(?P<serial>\S+)", re.IGNORECASE)
_TESTED_AT = re.compile(r"^\s*Date Process\s*:\s*(?P<date>.+?)\s*$", re.IGNORECASE)
_DATE_FORMAT = "%Y/%m/%d %I:%M:%S %p"


def parse_uut_durations(text: str) -> dict[int, tuple[str, str | None]]:
    """Return sequence descriptions and durations for UUT Test seq.1 through 9."""
    items = {}
    for line in text.splitlines():
        header = _UUT_HEADER.match(line)
        if header is None:
            continue

        sequence = int(header.group("sequence"))
        if not 1 <= sequence <= 9:
            continue

        rest = header.group("rest")
        duration_match = _DURATION.search(rest)
        description = (
            rest[: duration_match.start()].rstrip(" \t-")
            if duration_match
            else rest.strip()
        )
        duration = duration_match.group("duration") if duration_match else None
        items[sequence] = (description, duration)
    return items


def _read_report(path: Path) -> tuple[str | None, datetime | None, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    serial = None
    tested_at = None
    for line in text.splitlines():
        if serial is None:
            serial_match = _SERIAL_NUMBER.match(line)
            if serial_match:
                serial = serial_match.group("serial")
        if tested_at is None:
            date_match = _TESTED_AT.match(line)
            if date_match:
                try:
                    tested_at = datetime.strptime(date_match.group("date"), _DATE_FORMAT)
                except ValueError:
                    pass
        if serial is not None and tested_at is not None:
            break
    return serial, tested_at, text


def _choose(options: list[str], prompt: str) -> str:
    for index, option in enumerate(options, start=1):
        print(f"  {index}. {option}")
    while True:
        answer = input(prompt).strip()
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1]
        print(f"請輸入 1 到 {len(options)} 之間的選項。")


def _select_report_root(argument: str | None) -> Path:
    value = argument or input("請輸入機種報告目錄（其下包含站別資料夾）: ").strip()
    root = Path(value).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"報告目錄不存在或不是資料夾: {root}")
    return root


def run(report_root: Path) -> str:
    station_dirs = sorted(path for path in report_root.iterdir() if path.is_dir())
    if not station_dirs:
        raise FileNotFoundError(f"找不到站別資料夾: {report_root}")
    station = _choose([path.name for path in station_dirs], "請選擇站別: ")
    station_dir = report_root / station

    while True:
        serial = input("請輸入序列號: ").strip()
        if not serial:
            print("序列號不可為空，請重新輸入。")
            continue

        candidates = sorted(
            path
            for path in station_dir.iterdir()
            if path.is_file()
            and path.suffix.casefold() == ".txt"
            and path.name.startswith(serial)
        )
        reports = []
        for path in candidates:
            report_serial, tested_at, text = _read_report(path)
            if report_serial == serial:
                reports.append((path, tested_at, text))
        if reports:
            break
        print(f"找不到序列號 {serial!r}，請確認後重新輸入。")
    report_path, _, report_text = max(
        reports,
        key=lambda report: (
            report[1] or datetime.min,
            report[0].stat().st_mtime,
        ),
    )

    items = parse_uut_durations(report_text)
    if not items:
        raise ValueError(f"報告中找不到 UUT Test seq.1 至 seq.9: {report_path}")

    while True:
        answer = input("請輸入測項序號 (1-9): ").strip()
        if not answer.isdigit() or not 1 <= int(answer) <= 9:
            print("測項序號需為 1 到 9。")
            continue
        sequence = int(answer)
        if sequence not in items:
            print(f"報告中找不到 UUT Test seq.{sequence}，請重新輸入。")
            continue
        break

    duration = items[sequence][1]
    if duration is None:
        raise ValueError(f"UUT Test seq.{sequence} 沒有可解析的執行耗時")

    print(f"duration: {duration}")
    return duration


def main() -> int:
    parser = argparse.ArgumentParser(
        description="互動選擇站別、序列號與 UUT Test seq.1 至 seq.9 並讀取執行耗時。"
    )
    parser.add_argument(
        "--report-root",
        help="機種報告目錄；目錄下應包含各站別資料夾",
    )
    args = parser.parse_args()
    try:
        run(_select_report_root(args.report_root))
    except (FileNotFoundError, ValueError) as error:
        print(f"錯誤: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
