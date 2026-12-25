import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from unittest.mock import patch
from urllib.request import urlopen

from backend.server import PHMRequestHandler


class ReportServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.report_root = Path(self.temp_dir.name)
        station_dir = (
            self.report_root / "2026" / "12" / "Model-A" / "CUSTOM_STATION"
        )
        station_dir.mkdir(parents=True)
        (self.report_root / "2026" / "11").mkdir()
        (station_dir / "SN-001-report.txt").write_text(
            "Testprogram: PROGRAM CD02_ATS2-2-1\n"
            "Model Name: Model-A\n"
            "Serial No: SN-001\n"
            "Date Process: 2026/12/09 10:00:00 AM\n"
            "Testresult: PASS\n",
            encoding="utf-8",
        )
        failed_station_dir = (
            self.report_root / "2026" / "12" / "failed data"
            / "Model-Failed" / "FAIL_STATION"
        )
        failed_station_dir.mkdir(parents=True)
        failed_reports = (
            ("01", "09:00:00 AM"),
            ("02", "11:00:00 AM"),
            ("03", "01:00:00 PM"),
        )
        for suffix, tested_at in failed_reports:
            (failed_station_dir / f"SN-FAIL-{suffix}-report.txt").write_text(
                "Model Name: Model-Failed\n"
                "Serial No: SN-FAIL\n"
                f"Date Process: 2026/12/09 {tested_at}\n"
                "Testresult: FAIL\n",
                encoding="utf-8",
            )

        self.previous_report_root = os.environ.get("PHM_REPORT_ROOT")
        os.environ["PHM_REPORT_ROOT"] = str(self.report_root)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), PHMRequestHandler
        )
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp_dir.cleanup()
        if self.previous_report_root is None:
            os.environ.pop("PHM_REPORT_ROOT", None)
        else:
            os.environ["PHM_REPORT_ROOT"] = self.previous_report_root

    def _get_json(self, path: str) -> dict:
        url = f"http://127.0.0.1:{self.server.server_port}{path}"
        with urlopen(url) as response:
            return json.load(response)

    def test_selects_year_month_model_station_and_searches_serial(self) -> None:
        years = self._get_json("/api/reports/years")
        months = self._get_json("/api/reports/months?year=2026")
        models = self._get_json("/api/reports/models?year=2026&month=12")
        failed_models = self._get_json(
            "/api/reports/models?year=2026&month=12&report_type=failed_data"
        )
        stations = self._get_json(
            "/api/reports/stations?year=2026&month=12&model_name=Model-A"
        )
        failed_stations = self._get_json(
            "/api/reports/stations?year=2026&month=12&model_name=Model-Failed"
            "&report_type=failed_data"
        )
        result = self._get_json(
            "/api/reports/search?year=2026&month=12&model_name=Model-A"
            "&station=CUSTOM_STATION&serial_no=SN-001"
        )
        failed_result = self._get_json(
            "/api/reports/search?year=2026&month=12&model_name=Model-Failed"
            "&station=FAIL_STATION&serial_no=SN-FAIL&report_type=failed_data"
        )

        self.assertEqual(years["years"], ["2026"])
        self.assertEqual(months["months"], ["11", "12"])
        self.assertEqual(models["models"], ["Model-A"])
        self.assertEqual(failed_models["models"], ["Model-Failed"])
        self.assertEqual(stations["stations"], ["CUSTOM_STATION"])
        self.assertEqual(failed_stations["stations"], ["FAIL_STATION"])
        self.assertEqual(len(result["reports"]), 1)
        self.assertEqual(result["reports"][0]["result"], "PASS")
        self.assertEqual(result["reports"][0]["line"], "CD02")
        self.assertEqual(len(failed_result["reports"]), 3)
        self.assertEqual(
            [report["tested_at"] for report in failed_result["reports"]],
            [
                "2026-12-09T09:00:00",
                "2026-12-09T11:00:00",
                "2026-12-09T13:00:00",
            ],
        )

    def test_reads_latest_realtime_model_score(self) -> None:
        score_file = Path(self.temp_dir.name) / "latest-score.json"
        score_file.write_text(
            json.dumps({
                "score_id": "1352",
                "model": "ECD18010040-B",
                "station": "ATS2-2-1",
                "slot": "ATS2_2_1",
                "health_pct": 96.5,
                "status": "HEALTHY",
            }),
            encoding="utf-8",
        )
        with patch("backend.server.REALTIME_SCORE_FILE", score_file):
            payload = self._get_json("/api/model/realtime-score")

        self.assertEqual(payload["model"], "ECD18010040-B")
        self.assertEqual(payload["slot"], "ATS2_2_1")
        self.assertEqual(payload["health_pct"], 96.5)

    def test_realtime_score_stream_sends_latest_score_once(self) -> None:
        score_file = Path(self.temp_dir.name) / "latest-score.json"
        score_file.write_text(
            json.dumps({"score_id": "new-1", "health_pct": 96.5}),
            encoding="utf-8",
        )
        url = f"http://127.0.0.1:{self.server.server_port}/api/model/realtime-score/events"
        with patch("backend.server.REALTIME_SCORE_FILE", score_file):
            with urlopen(url, timeout=5) as response:
                event = response.readline().decode("utf-8").strip()
                data = response.readline().decode("utf-8").strip()
                years = self._get_json("/api/reports/years")

        self.assertEqual(event, "event: score")
        self.assertIn('"score_id": "new-1"', data)
        self.assertEqual(years["years"], ["2026"])

    def test_model_score_without_input_path_uses_realtime_txt(self) -> None:
        realtime_input = Path(self.temp_dir.name) / "ti_realtime_30x45.txt"
        realtime_input.write_text("row one\nlatest row\n", encoding="utf-8")
        scorer = lambda path: {
            "health_pct": 91.25,
            "status": "HEALTHY",
        }
        with (
            patch("backend.server.REALTIME_INPUT_FILE", realtime_input),
            patch(
                "backend.server._load_latest_realtime_model_scoring",
                return_value=scorer,
            ),
        ):
            payload = self._get_json("/api/model/score?station=ATS2-2-1")

        self.assertEqual(payload["health_pct"], 91.25)
        self.assertEqual(payload["slot"], "ATS2_2_1")


if __name__ == "__main__":
    unittest.main()
