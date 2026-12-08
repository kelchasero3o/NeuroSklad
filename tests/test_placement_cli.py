"""Интеграционная проверка CLI Б1 на воспроизводимом наборе."""

import json
import math
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from warehouse_eval.graph import WarehouseGraph

from placement_engine.cli import prepare_period
from placement_engine.io import read_json, write_json
from placement_engine.synthetic import DEFAULT_START, generate_dataset


class PlacementCliTests(unittest.TestCase):
    def test_synthetic_generation_is_reproducible(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first, second = root / "first", root / "second"
            generate_dataset(first, seed=7, days=180, sku_count=20, cell_count=30)
            generate_dataset(second, seed=7, days=180, sku_count=20, cell_count=30)
            for name in ("warehouse.json", "products.json", "orders.json", "placement.json"):
                self.assertEqual(
                    (first / name).read_bytes(),
                    (second / name).read_bytes(),
                    name,
                )

            warehouse = read_json(first / "warehouse.json")
            nodes = {node["id"]: (node["x"], node["y"]) for node in warehouse["nodes"]}
            self.assertEqual(len(set(nodes.values())), len(nodes))
            for edge in warehouse["edges"]:
                self.assertGreaterEqual(
                    edge["length_m"], math.dist(nodes[edge["u"]], nodes[edge["v"]]),
                )

    def test_outputs_match_shared_contract_and_save_model(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            out = root / "run"
            generate_dataset(data, days=187, sku_count=20, cell_count=30)
            warehouse = read_json(data / "warehouse.json")
            matrix = WarehouseGraph(warehouse).matrix()
            matrix_path = root / "travel_matrix.json"
            write_json(matrix_path, matrix)
            period = DEFAULT_START + timedelta(days=180)

            result = prepare_period(data, matrix_path, period.isoformat(), out)

            self.assertEqual(result["sku_count"], 20)
            for strategy in ("B", "C"):
                week = out / period.isoformat() / strategy
                forecast = json.loads((week / "forecast.json").read_text(encoding="utf-8"))
                placement = json.loads((week / "placement.json").read_text(encoding="utf-8"))
                self.assertEqual(len(forecast["forecast"]), 20)
                self.assertEqual(len(placement["assignments"]), 20)
                self.assertTrue(all(entry["expected_picks"] >= 0 for entry in forecast["forecast"]))
                self.assertTrue(all(
                    entry["period_start"] == period.isoformat()
                    and entry["period_end"] == (period + timedelta(days=7)).isoformat()
                    for entry in forecast["forecast"]
                ))
            self.assertTrue((out / period.isoformat() / "C" / "mlp_model.joblib").is_file())


if __name__ == "__main__":
    unittest.main()
