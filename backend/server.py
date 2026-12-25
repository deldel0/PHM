import json
import os
import re
import subprocess
import sys
import time
from functools import lru_cache
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if __package__:
    from .test_log_parser import (
        LogParseError,
        TestReportNotFoundError,
        find_test_reports_by_model_station_and_serial,
        list_report_models,
        list_report_stations,
    )
else:
    from test_log_parser import (
        LogParseError,
        TestReportNotFoundError,
        find_test_reports_by_model_station_and_serial,
        list_report_models,
        list_report_stations,
    )


FRONTEND_ROOT = Path(__file__).resolve().parents[1] / "frontend"
BACKEND_ROOT = Path(__file__).resolve().parent
REALTIME_SCORE_FILE = BACKEND_ROOT / "scripts" / "ti_realtime_30x45_score.json"
REALTIME_INPUT_FILE = BACKEND_ROOT / "scripts" / "ti_realtime_30x45.txt"
REALTIME_EXTRACTOR_SCRIPT = (
    BACKEND_ROOT / "scripts" / "ti_realtime_30x45_txt_excel_headers_v7.py"
)
REALTIME_EXTRACTOR_LOG = BACKEND_ROOT / "scripts" / "ti_realtime_30x45.log"
_realtime_extractor_process: subprocess.Popen | None = None
DEFAULT_REPORT_ROOT = (
    r"\\cndgnfs03.deltaww.com\dgfiles\dgfactory03\HZ_testdata\TEST_DATA\MP"
)

print(f"PHM frontend root: {FRONTEND_ROOT}")


@lru_cache(maxsize=1)
def _load_model_scoring():
    if __package__:
        from .logreg_code_fromtxt import (
            preprocess_auto_extracted_row,
            score_preprocessed_1350_row,
        )
    else:
        from logreg_code_fromtxt import (
            preprocess_auto_extracted_row,
            score_preprocessed_1350_row,
        )
    return preprocess_auto_extracted_row, score_preprocessed_1350_row


@lru_cache(maxsize=1)
def _load_latest_realtime_model_scoring():
    if __package__:
        from .logreg_code_fromtxt import score_latest_realtime_row
    else:
        from logreg_code_fromtxt import score_latest_realtime_row
    return score_latest_realtime_row


def _normalize_station_slot(station: str) -> str:
    station = station.strip()
    match = re.fullmatch(r"([A-Za-z0-9]+)[-_]([0-9]+)[-_]([0-9]+)", station)
    if not match:
        raise ValueError("station must be in the form ATS2-2-1")
    return f"{match.group(1)}_{match.group(2)}_{match.group(3)}"

def _directory_names(path: Path) -> list[str]:
    if not path.is_dir():
        raise FileNotFoundError(f"Report directory not found: {path}")
    with os.scandir(path) as entries:
        return sorted(
            entry.name
            for entry in entries
            if entry.is_dir(follow_symlinks=False)
        )


def _start_realtime_extractor() -> None:
    global _realtime_extractor_process
    if os.environ.get("PHM_START_REALTIME_EXTRACTOR", "1").strip() == "0":
        print("即時擷取器自動啟動已停用。", flush=True)
        return
    if (
        _realtime_extractor_process is not None
        and _realtime_extractor_process.poll() is None
    ):
        return

    try:
        with REALTIME_EXTRACTOR_LOG.open("a", encoding="utf-8") as log:
            _realtime_extractor_process = subprocess.Popen(
                [sys.executable, str(REALTIME_EXTRACTOR_SCRIPT)],
                cwd=str(REALTIME_EXTRACTOR_SCRIPT.parent),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except OSError as error:
        _realtime_extractor_process = None
        print(f"無法啟動即時擷取器：{error}", flush=True)
        return

    print(
        "即時擷取器已啟動，"
        f"PID={_realtime_extractor_process.pid}，日誌：{REALTIME_EXTRACTOR_LOG}",
        flush=True,
    )


def _stop_realtime_extractor() -> None:
    process = _realtime_extractor_process
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class PHMRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND_ROOT), **kwargs)

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return

    @property
    def report_root(self) -> str:
        return os.environ.get("PHM_REPORT_ROOT", DEFAULT_REPORT_ROOT)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _score_model(self, raw_text: str | None, station: str) -> dict:
        preprocess, score = _load_model_scoring()
        df_1350 = preprocess(raw_text)
        result = score(df_1350)
        return {
            "station": station,
            "slot": _normalize_station_slot(station),
            **result,
        }

    def _stream_realtime_scores(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        last_signature = None
        last_heartbeat = time.monotonic()
        extractor_error_sent = False
        try:
            while True:
                signature = last_signature
                try:
                    if REALTIME_SCORE_FILE.is_file():
                        stat = REALTIME_SCORE_FILE.stat()
                        signature = (stat.st_mtime_ns, stat.st_size)
                        if signature != last_signature:
                            payload = json.loads(
                                REALTIME_SCORE_FILE.read_text(encoding="utf-8")
                            )
                            if not isinstance(payload, dict):
                                raise ValueError("Realtime score must be a JSON object")
                            message = (
                                "event: score\n"
                                f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                            )
                            self.wfile.write(message.encode("utf-8"))
                            self.wfile.flush()
                            last_signature = signature
                    if (
                        _realtime_extractor_process is not None
                        and _realtime_extractor_process.poll() is not None
                        and not extractor_error_sent
                    ):
                        message = json.dumps(
                            {
                                "error": (
                                    "即時擷取器已停止，請檢查 "
                                    f"{REALTIME_EXTRACTOR_LOG}"
                                )
                            },
                            ensure_ascii=False,
                        )
                        self.wfile.write(
                            f"event: score-error\ndata: {message}\n\n".encode("utf-8")
                        )
                        self.wfile.flush()
                        extractor_error_sent = True
                    now = time.monotonic()
                    if now - last_heartbeat >= 15:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        last_heartbeat = now
                except (OSError, ValueError) as error:
                    message = json.dumps({"error": str(error)}, ensure_ascii=False)
                    self.wfile.write(
                        f"event: score-error\ndata: {message}\n\n".encode("utf-8")
                    )
                    self.wfile.flush()
                    last_signature = signature
                time.sleep(0.5)
        except OSError:
            return

    def _query_value(self, query: dict[str, list[str]], name: str) -> str:
        values = query.get(name, [])
        if not values or not values[0].strip():
            raise ValueError(f"{name} is required")
        return values[0]

    def _year_directory(self, query: dict[str, list[str]]) -> Path:
        year = self._query_value(query, "year")
        if not re.fullmatch(r"\d{4}", year):
            raise ValueError("year must contain four digits")
        year_dir = Path(self.report_root) / year
        if not year_dir.is_dir():
            raise TestReportNotFoundError(f"Year report directory not found: {year_dir}")
        return year_dir

    def _period_directory(self, query: dict[str, list[str]]) -> Path:
        year_dir = self._year_directory(query)
        month = self._query_value(query, "month")
        if not re.fullmatch(r"(?:0?[1-9]|1[0-2])", month):
            raise ValueError("month must be between 1 and 12")
        month_dir = year_dir / month
        if not month_dir.is_dir():
            raise TestReportNotFoundError(
                f"Month report directory not found: {month_dir}"
            )
        return month_dir

    def _report_type(self, query: dict[str, list[str]]) -> str:
        report_type = query.get("report_type", ["normal"])[0].strip() or "normal"
        if report_type not in {"normal", "failed_data"}:
            raise ValueError(f"Unsupported report type: {report_type!r}")
        return report_type

    def _data_directory(self, query: dict[str, list[str]]) -> Path:
        month_dir = self._period_directory(query)
        report_type = self._report_type(query)
        if report_type == "normal":
            return month_dir
        failed_data_dir = month_dir / "failed data"
        if not failed_data_dir.is_dir():
            raise TestReportNotFoundError(
                f"Failed Data directory not found: {failed_data_dir}"
            )
        return failed_data_dir

    def do_GET(self) -> None:
        parsed_url = urlsplit(self.path)
        query = parse_qs(parsed_url.query, keep_blank_values=True)
        try:
            if parsed_url.path == "/api/model/realtime-score/events":
                self._stream_realtime_scores()
                return
            if parsed_url.path == "/api/model/realtime-score":
                if not REALTIME_SCORE_FILE.is_file():
                    self.send_response(204)
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                try:
                    payload = json.loads(
                        REALTIME_SCORE_FILE.read_text(encoding="utf-8")
                    )
                    if not isinstance(payload, dict):
                        raise ValueError("Realtime score must be a JSON object")
                except (OSError, ValueError) as error:
                    self._send_json(
                        500,
                        {"error": f"Could not read realtime model score: {error}"},
                    )
                    return
                self._send_json(200, payload)
                return
            if parsed_url.path == "/api/model/score":
                station = query.get("station", ["ATS2-2-1"])[0].strip() or "ATS2-2-1"
                input_path = query.get("input_path", [None])[0]
                if input_path:
                    requested = (BACKEND_ROOT / input_path).resolve()
                    if requested.parent != BACKEND_ROOT.resolve():
                        raise ValueError("input_path must reference a file in the backend directory")
                    if not requested.is_file():
                        raise FileNotFoundError(f"Model input file not found: {requested}")
                    payload = self._score_model(str(requested), station)
                else:
                    if not REALTIME_INPUT_FILE.is_file():
                        self._send_json(
                            404,
                            {"error": "No realtime extracted data file is available yet"},
                        )
                        return
                    result = _load_latest_realtime_model_scoring()(REALTIME_INPUT_FILE)
                    payload = {
                        "station": station,
                        "slot": _normalize_station_slot(station),
                        **result,
                    }
                self._send_json(200, payload)
                return
            if parsed_url.path == "/api/reports/years":
                years = [
                    name
                    for name in _directory_names(Path(self.report_root))
                    if re.fullmatch(r"\d{4}", name)
                ]
                self._send_json(200, {"years": years})
                return
            if parsed_url.path == "/api/reports/months":
                year_dir = self._year_directory(query)
                months = [
                    name
                    for name in _directory_names(year_dir)
                    if re.fullmatch(r"(?:0?[1-9]|1[0-2])", name)
                ]
                months.sort(key=int)
                self._send_json(200, {"months": months})
                return
            if parsed_url.path == "/api/reports/models":
                report_type = self._report_type(query)
                report_root = self._data_directory(query)
                models = list_report_models(report_root)
                if report_type == "normal":
                    models = [name for name in models if name.casefold() != "failed data"]
                self._send_json(200, {"models": models})
                return
            if parsed_url.path == "/api/reports/stations":
                report_root = self._data_directory(query)
                model_name = self._query_value(query, "model_name")
                stations = list_report_stations(report_root, model_name)
                self._send_json(200, {"stations": stations})
                return
            if parsed_url.path == "/api/reports/search":
                report_root = self._data_directory(query)
                model_name = self._query_value(query, "model_name")
                station = self._query_value(query, "station")
                serial_no = self._query_value(query, "serial_no")
                reports = find_test_reports_by_model_station_and_serial(
                    report_root, model_name, station, serial_no
                )
                self._send_json(200, {"reports": reports})
                return
        except TestReportNotFoundError as error:
            self._send_json(404, {"error": str(error)})
            return
        except LogParseError as error:
            self._send_json(422, {"error": str(error)})
            return
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        except ModuleNotFoundError as error:
            self._send_json(500, {"error": f"Model dependency unavailable: {error.name}"})
            return
        except OSError as error:
            self._send_json(500, {"error": f"Could not read report data: {error}"})
            return

        self.path = "/dashboard.html" if parsed_url.path == "/" else parsed_url.path
        super().do_GET()

    def do_POST(self) -> None:
        parsed_url = urlsplit(self.path)
        if parsed_url.path != "/api/model/score":
            self._send_json(404, {"error": "API endpoint not found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0:
                raise ValueError("Request body is required")
            if content_length > 5 * 1024 * 1024:
                raise ValueError("Request body exceeds 5 MB")
            body = json.loads(self.rfile.read(content_length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("JSON request body must be an object")

            raw_text = body.get("raw_text")
            if raw_text is None:
                raw_text = body.get("text")
            if raw_text is None:
                raw_text = body.get("input")
            if not isinstance(raw_text, str) or not raw_text.strip():
                raise ValueError("raw_text is required")

            station = str(body.get("station", "ATS2-2-1")).strip() or "ATS2-2-1"
            payload = self._score_model(raw_text, station)
            self._send_json(200, payload)
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON request body"})
        except (LogParseError, TestReportNotFoundError):
            self._send_json(422, {"error": "Could not process model input"})
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
        except ModuleNotFoundError as error:
            self._send_json(500, {"error": f"Model dependency unavailable: {error.name}"})
        except Exception as error:
            self._send_json(500, {"error": f"Model scoring failed: {error}"})


def main() -> None:
    host = os.environ.get("PHM_HOST", "127.0.0.1")
    port = int(os.environ.get("PHM_PORT", "5678"))
    server = ThreadingHTTPServer((host, port), PHMRequestHandler)
    print(f"PHM dashboard: http://{host}:{port}")
    _start_realtime_extractor()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        _stop_realtime_extractor()


if __name__ == "__main__":
    main()