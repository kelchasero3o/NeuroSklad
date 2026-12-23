"""Проверки BETA-эксперимента с ростом объёма запаса."""
from pathlib import Path
import pytest

from warehouse_eval.comparison import read_json
from warehouse_eval.graph import WarehouseGraph
from warehouse_eval.volume_experiment import run_experiment
from placement_engine.validation import placement_pair_is_feasible
from warehouse_eval.analysis import draw


ROOT = Path(__file__).resolve().parents[1]


def _check_placement(placement, products, warehouse):
    by_sku = {a["sku"]: a["cell_id"] for a in placement["assignments"]}
    products_by_sku = {p["sku"]: p for p in products["products"]}
    cells = {c["id"]: c for c in warehouse["cells"]}
    assert len(by_sku) == len(placement["assignments"]) == len(products_by_sku)
    assert len(set(by_sku.values())) == len(by_sku)
    for sku, cell_id in by_sku.items():
        assert placement_pair_is_feasible(products_by_sku[sku], cells[cell_id])


def test_volume_experiment_recalculates_all_strategies(tmp_path):
    result = run_experiment(ROOT / "data", ROOT / "run", tmp_path)
    assert 5 <= len(result["levels"]) <= 7
    chosen = result["selected_skus"]
    assert len(chosen) >= 3
    assert len({s["unit_mass_kg"] for s in chosen}) == len(chosen)
    assert len({tuple(s["unit_size_m"]) for s in chosen}) == len(chosen)
    assert len({s["frequency"] for s in chosen}) > 1
    warehouse = read_json(ROOT / "data/warehouse.json")
    for level_index, level in enumerate(result["levels"]):
        products = read_json(ROOT / "data/products.json")
        for item in chosen:
            product = next(p for p in products["products"] if p["sku"] == item["sku"])
            product.update(unit_mass_kg=item["unit_mass_kg"],
                           unit_size_m=list(item["unit_size_m"]),
                           max_stock=item["max_stock_by_level"][level_index])
        cells = level["placements"]
        strategies = {row["strategy"] for row in level["rows"]}
        assert strategies == {"A", "Seq", "Random", "Near", "B", "C"}
        for strategy, placement in cells.items():
            _check_placement(placement, products, warehouse)
        by_strategy = {row["strategy"]: row for row in level["rows"]}
        random_total = by_strategy["Random"]["total_s"]
        assert all(row["total_s"] < random_total for strategy, row in by_strategy.items()
                   if strategy != "Random")
        for row in level["rows"]:
            assert row["total_s"] == pytest.approx(row["receiving_s"] + row["picking_s"])
            assert row["total_s"] == pytest.approx(row["horizontal_s"] + row["up_s"] +
                                                   row["down_s"] + row["handling_s"])
    # Экспериментальный график строится и показывает Random выше остальных.
    from matplotlib.figure import Figure
    from datetime import date
    fig = Figure()
    note = draw(fig, 4, warehouse, read_json(ROOT / "data/products.json"),
                read_json(ROOT / "data/orders.json"), tmp_path, "SKU001", date(2026, 10, 5))
    assert "Random" in note
    labels = [line.get_label() for line in fig.axes[0].get_lines()]
    assert "Random" in labels
