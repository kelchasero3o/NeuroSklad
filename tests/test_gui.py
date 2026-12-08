"""Проверки окна на тестовых данных без графического рабочего стола."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication

from gui.window import WarehouseWindow
from warehouse_eval.comparison import evaluate


FIXTURES = Path(__file__).resolve().parent / "fixtures"


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        shutil.copytree(FIXTURES / "data", root / "data")
        shutil.copytree(FIXTURES / "run", root / "run")
        shutil.copytree(root / "run" / "2026-10-05", root / "run" / "2026-10-12")
        for strategy in ("B", "C"):
            path = root / "run" / "2026-10-12" / strategy / "forecast.json"
            forecast = json.loads(path.read_text(encoding="utf-8"))
            for entry in forecast["forecast"]:
                entry["period_start"] = "2026-10-12"
                entry["period_end"] = "2026-10-19"
            path.write_text(json.dumps(forecast), encoding="utf-8")
        with patch("gui.window.ROOT", root):
            self.window = WarehouseWindow()
        self.addCleanup(self.window.close)

    def test_selected_week_controls_forecast_chart(self):
        self.assertEqual(self.window.tabs.count(), 4)
        self.assertIn("2026-10-05", self.window.forecast_chart.figure.axes[0].get_title())
        self.window.period.setDate(QDate(2026, 10, 12))
        self.assertIn("2026-10-12", self.window.forecast_chart.figure.axes[0].get_title())
        self.window.period.setDate(QDate(2026, 10, 19))
        self.assertIn("ещё не рассчитан", self.window.forecast_chart.figure.axes[0].get_title())

    def test_results_populate_route_selector_and_missing_data_is_reported(self):
        # Оставляем одну неделю с фактическими заказами для проверки маршрутов.
        shutil.rmtree(self.window.run_dir / "2026-10-12")
        result = evaluate(self.window.data_dir, self.window.run_dir)
        self.window.show_results(result)
        self.assertEqual(self.window.route_choice.count(), len(result["routes"]))
        self.window.data_dir = Path(self.tmp.name) / "missing"
        self.window.load_data()
        self.assertIn("Ошибка данных", self.window.status.text())


if __name__ == "__main__":
    unittest.main()
