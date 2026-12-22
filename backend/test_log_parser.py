import os
import re
from datetime import datetime
from pathlib import Path
from pathlib import PureWindowsPath
from typing import Any


class LogParseError(ValueError):
    """Raised when a recognized test-log value cannot be parsed."""


class TestReportNotFoundError(FileNotFoundError):
    """Raised when no report matches the requested station and serial number."""


_SUPPORTED_STATIONS = {f"ATS2_2_{number}" for number in range(1, 5)}


def _validate_model_name(model_name: str) -> str:
    return _validate_directory_name(model_name, "model name")


def _validate_station_name(station: str) -> str:
    return _validate_directory_name(station, "station")


def _validate_directory_name(value: str, label: str) -> str:
    value = value.strip()
    if not value or value in {".", ".."} or any(
        char in value for char in "\\/:*?\"<>|"
    ):
        raise ValueError(f"A valid {label} is required")
    return value


def _station_directories(model_dir: Path) -> list[Path]:
    if not model_dir.is_dir():
        return []
    with os.scandir(model_dir) as entries:
        return sorted(
            Path(model_dir) / entry.name
            for entry in entries
            if entry.is_dir(follow_symlinks=False)
        )


def list_report_models(report_root: str | Path) -> list[str]:
    """List the model directories directly under the report root."""
    root = Path(report_root)
    if not root.is_dir():
        raise FileNotFoundError(f"Report directory not found: {root}")

    with os.scandir(root) as entries:
        return sorted(
            entry.name
            for entry in entries
            if entry.is_dir(follow_symlinks=False)
        )


def list_report_stations(report_root: str | Path, model_name: str) -> list[str]:
    """List station directories containing reports for the selected model."""
    model_name = _validate_model_name(model_name)
    model_dir = Path(report_root) / model_name
    if not model_dir.is_dir():
        raise TestReportNotFoundError(f"Model report directory not found: {model_dir}")
    return [station_dir.name for station_dir in _station_directories(model_dir)]


def find_test_reports_by_model_station_and_serial(
    report_root: str | Path, model_name: str, station: str, serial_no: str
) -> list[dict[str, Any]]:
    """Find all reports matching a model, station directory, and serial."""
    model_name = _validate_model_name(model_name)
    station = _validate_station_name(station)
    serial_no = serial_no.strip()
    if not serial_no or any(char in serial_no for char in "\\/:*?\"<>|"):
        raise ValueError("A valid serial number is required")

    station_dir = Path(report_root) / model_name / station
    if not station_dir.is_dir():
        raise TestReportNotFoundError(
            f"Station report directory not found: {station_dir}"
        )

    matches = []
    for path in sorted(station_dir.glob(f"{serial_no}*.txt")):
        if not path.is_file():
            continue
        record = parse_test_log(path.read_text(encoding="utf-8", errors="replace"))
        if record["model_name"] != model_name or record["serial_no"] != serial_no:
            continue
        record["station"] = record["station"] or station
        record["station_folder"] = station
        record["source_file"] = str(path)
        matches.append(record)

    if not matches:
        raise TestReportNotFoundError(
            f"No report found for model {model_name!r}, station {station!r}, "
            f"and serial number {serial_no!r}"
        )
    return sorted(
        matches,
        key=lambda record: (
            record.get("tested_at") or "",
            record.get("source_file") or "",
        ),
    )


def find_test_report_by_model_station_and_serial(
    report_root: str | Path, model_name: str, station: str, serial_no: str
) -> dict[str, Any]:
    """Find the newest report matching a model, station directory, and serial."""
    return find_test_reports_by_model_station_and_serial(
        report_root, model_name, station, serial_no
    )[-1]


def find_test_report_by_model_and_serial(
    report_root: str | Path, model_name: str, serial_no: str
) -> dict[str, Any]:
    """Find the newest matching report across the model's station directories."""
    model_name = _validate_model_name(model_name)
    matches = []
    for station in list_report_stations(report_root, model_name):
        try:
            record = find_test_report_by_model_station_and_serial(
                report_root, model_name, station, serial_no
            )
        except TestReportNotFoundError:
            continue
        matches.append(record)

    if not matches:
        raise TestReportNotFoundError(
            f"No report found for model {model_name!r} and serial number {serial_no!r}"
        )
    return max(matches, key=lambda record: record.get("tested_at") or "")


def find_test_report(
    report_root: str | Path, station: str, serial_no: str
) -> dict[str, Any]:
    """Find a station report by serial number and return its parsed data.

    ``report_root`` is the directory containing the station directories, for
    example ``...\\ECD18010040-B``. Report filenames may include timestamps.
    """
    station = station.strip()
    serial_no = serial_no.strip()
    if station not in _SUPPORTED_STATIONS:
        raise ValueError(f"Unsupported station: {station!r}")
    if not serial_no or any(char in serial_no for char in "\\/:*?\"<>|"):
        raise ValueError("A valid serial number is required")

    station_dir = Path(report_root) / station
    if not station_dir.is_dir():
        raise TestReportNotFoundError(f"Station report directory not found: {station_dir}")

    matches = sorted(
        path
        for path in station_dir.glob(f"{serial_no}*.txt")
        if path.is_file()
    )
    for path in matches:
        text = path.read_text(encoding="utf-8", errors="replace")
        record = parse_test_log(text)
        if record["serial_no"] == serial_no:
            record["source_file"] = str(path)
            return record

    raise TestReportNotFoundError(
        f"No report found for station {station!r} and serial number {serial_no!r}"
    )


_FIELD_ALIASES = {
    "testprogram": ("test_program", "testprogram"),
    "serialno": ("serial_no", "text"),
    "modelname": ("model_name", "text"),
    "dateprocess": ("tested_at", "datetime"),
    "testdate": ("tested_at", "datetime"),
    "testresult": ("result", "text"),
}
_DATE_FORMATS = (
    "%Y/%m/%d %I:%M:%S %p",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
)
# Sequence headers: "(UUT Test seq.17) : desc ---- (1'265) ---- FAIL" and
# "STEP.14(UUT Test seq.14) : desc ... FAIL" where STEP.n is a report line number.
_SEQUENCE_HEADER = re.compile(
    r"^\s*(?:STEP\.\d+)?\s*\((?:Pre Test|UUT Test) seq\.(?P<sequence>\d+)\)\s*:\s*(?P<rest>.*)$"
)
_SEQUENCE_VERDICT = re.compile(r"\b(?P<verdict>PASS|FAIL)\s*$")
_SEQUENCE_DURATION = re.compile(r"\(\s*\d+'\d+\s*\)?$")
_STEP_LINE = re.compile(r"^\s*Step:\s*(?P<step>\d+)")


def _normalize_label(label: str) -> str:
    return re.sub(r"[\W_]+", "", label.casefold())


def _parse_datetime(value: str, label: str) -> str:
    for date_format in _DATE_FORMATS:
        try:
            return datetime.strptime(value, date_format).isoformat()
        except ValueError:
            continue
    raise LogParseError(f"Invalid {label}: {value!r}")


def _parse_testprogram(
    value: str,
) -> tuple[str, str | None, str | None, str | None]:
    """Split program, optional line, station group, and station from Testprogram.

    A trailing token such as "CD02_ATS2-2-4" includes the line; the station
    group is every station segment but the last ("ATS2-2").
    """
    tokens = value.split()
    if not tokens:
        return "", None, None, None

    program = tokens[0]
    if len(tokens) < 2:
        return program, None, None, None

    station = tokens[1]
    line = None
    line_station = re.match(r"^(?P<line>[A-Z]{2}\d{2})_(?P<station>.+)$", station)
    if line_station:
        line = line_station.group("line")
        station = line_station.group("station")

    segments = re.split(r"[-_]", station)
    if len(segments) >= 3:
        station_group = "-".join(segments[:-1])
        return program, line, station_group, station
    if len(segments) == 2:
        return program, line, station, None
    return program, line, None, None


def _strip_sequence_tail(text: str) -> str:
    """Drop the "---- (1'265)" padding and duration tail of a sequence header."""
    text = text.rstrip(" \t-")
    text = _SEQUENCE_DURATION.sub("", text)
    return text.rstrip(" \t-")


def _find_step(lines: list[str], start: int) -> int | None:
    """Read the "Step:   N" line that follows a sequence header, if present."""
    for line in lines[start : start + 2]:
        if _SEQUENCE_HEADER.match(line) or line.startswith("====="):
            break
        match = _STEP_LINE.match(line)
        if match:
            return int(match.group("step"))
    return None


def _parse_fail_items(
    text: str, normalized_fields: dict[str, str]
) -> list[dict[str, Any]]:
    """Keep only the first failed sequence, or an explicit "Fail Item" label."""
    lines = text.splitlines()

    for index, line in enumerate(lines):
        header = _SEQUENCE_HEADER.match(line)
        if header is None:
            continue
        verdict = _SEQUENCE_VERDICT.search(header.group("rest"))
        if verdict is None or verdict.group("verdict") != "FAIL":
            continue
        return [
            {
                "sequence": int(header.group("sequence")),
                "step": _find_step(lines, index + 1),
                "description": _strip_sequence_tail(
                    header.group("rest")[: verdict.start()]
                ),
            }
        ]

    for label, value in normalized_fields.items():
        is_fail_item = "fail" in label and (
            "item" in label or "測項" in label or label.endswith("項")
        )
        if is_fail_item and value:
            return [{"sequence": None, "step": None, "description": value}]

    return []


def parse_folder_context(relative_path: str) -> dict[str, str]:
    """Read line, station group, and station from LINE\\GROUP\\STATION\\file.txt."""
    parts = PureWindowsPath(relative_path).parts
    if len(parts) != 4 or not parts[-1].lower().endswith(".txt"):
        raise LogParseError(
            "Expected a relative path in LINE\\GROUP\\STATION\\file.txt format"
        )

    return {
        "line": parts[0],
        "station_group": parts[1],
        "station": parts[2],
    }


def parse_test_log(text: str, relative_path: str | None = None) -> dict[str, Any]:
    """Parse a key/value ATE text log into JSON-serializable normalized data."""
    normalized_fields: dict[str, str] = {}

    for line in text.splitlines():
        if ":" not in line:
            continue
        label, value = line.split(":", 1)
        label = label.strip()
        value = value.strip()
        if not label:
            continue

        normalized_fields[_normalize_label(label)] = value

    record: dict[str, Any] = {
        "schema_version": 2,
        "test_program": None,
        "serial_no": None,
        "model_name": None,
        "tested_at": None,
        "result": None,
        "line": None,
        "station_group": None,
        "station": None,
        "fail_items": [],
    }

    for label, (field_name, parser) in _FIELD_ALIASES.items():
        value = normalized_fields.get(label)
        if value is None or value == "":
            continue
        if parser == "testprogram":
            program, line, station_group, station = _parse_testprogram(value)
            record["test_program"] = program or None
            record["line"] = line
            record["station_group"] = station_group
            record["station"] = station
        elif parser == "datetime":
            record[field_name] = _parse_datetime(value, label)
        else:
            record[field_name] = value

    record["fail_items"] = _parse_fail_items(text, normalized_fields)

    if relative_path is not None:
        context = parse_folder_context(relative_path)
        record["line"] = record["line"] or context["line"]
        record["station_group"] = record["station_group"] or context["station_group"]
        record["station"] = record["station"] or context["station"]
        record["source_file"] = relative_path

    return record

# if __name__ == "__main__":
#     with open(
#         r"D:\dove\A2230206846570-02-36-18-November-2026.txt",
#         encoding="utf-8",
#         errors="ignore",
#     ) as report_file:
#         text = report_file.read()

#     record = parse_test_log(
#         text,
#         r"CD02\ATS2-2\ATS2-2-4\A2230206846570-02-36-18-November-2026.txt",
#     )
#     print(json.dumps(record, ensure_ascii=False, indent=2))


# result formatting example:
# {
#   "schema_version": 2,
#   "test_program": "ECD18010040-B-00-FAT-05",
#   "serial_no": "A2230206846570",
#   "model_name": "ECD18010040-B",
#   "tested_at": "2026-11-18T02:36:26",
#   "result": "FAIL",
#   "line": "CD02",
#   "station_group": "ATS2-2",
#   "station": "ATS2-2-4",
#   "fail_items": [
#     {
#       "sequence": 17,
#       "step": 17,
#       "description": "DES DMM Measurement(5.3 Check Present after UUT1 insert)"
#     }
#   ],
#   "source_file": "CD02\\ATS2-2\\ATS2-2-4\\A2230206846570-02-36-18-November-2026.txt"
# }