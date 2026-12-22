import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from backend import search_TI


class SearchTIInteractiveTests(unittest.TestCase):
    def test_selects_station_serial_and_queries_latest_report(self) -> None:
        serial_no = "A2231108273694"
        report_text = (
            "Model Name: ECD18010040-B\n"
            f"Serial No: {serial_no}\n"
            "Date Process: 2026/12/11 08:43:00 AM\n"
            "STEP.1(UUT Test seq.1) : Static Test.(Newest report) "
            "---- (1'234) ---- PASS\n"
            "Results:\n"
            "V1 0.1 1.2 2.3 -\n"
            "12Vsb 0.1 1.2 2.3 -\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            report_root = Path(temp_dir)
            older_report = (
                report_root / "2026" / "11" / "ECD18010040-B"
                / "ATS2_2_1" / f"{serial_no} older.txt"
            )
            latest_report = (
                report_root / "2026" / "12" / "ECD18010040-B"
                / "ATS2_2_1" / f"{serial_no} latest.txt"
            )
            older_report.parent.mkdir(parents=True)
            latest_report.parent.mkdir(parents=True)
            older_report.write_text(
                f"Model Name: ECD18010040-B\nSerial No: {serial_no}\n"
                "Date Process: 2026/11/11 08:43:00 AM\n",
                encoding="utf-8",
            )
            latest_report.write_text(report_text, encoding="utf-8")
            registry_path = report_root / "ti_registry.json"
            user_inputs = ["1", serial_no, "1", "q"]
            output = io.StringIO()

            with patch.dict(os.environ, {"PHM_REPORT_ROOT": str(report_root)}):
                with patch.object(search_TI, "DEFAULT_REGISTRY_PATH", registry_path):
                    with patch("builtins.input", side_effect=user_inputs):
                        with redirect_stdout(output):
                            search_TI.main()

            printed = output.getvalue()
            self.assertIn("固定機種：ECD18010040-B", printed)
            self.assertIn(str(latest_report), printed)
            self.assertIn("Static Test.(Newest report)", printed)
            self.assertIn('"Reading": "1.2"', printed)
            self.assertTrue(registry_path.is_file())
            registry = json.loads(registry_path.read_text(encoding="utf-8"))
            self.assertIsInstance(registry, dict)


if __name__ == "__main__":
    unittest.main()
