import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
