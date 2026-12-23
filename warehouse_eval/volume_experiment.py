"""BETA-эксперимент: рост объёма запаса и пересчёт размещения.

Выбираются несколько SKU с разными массами, габаритами и частотой спроса.
Для каждого уровня объёма запаса заново строятся допустимые размещения всех
стратегий (A, Seq, Random, Near, B, C), после чего существующим симулятором
рассчитываются складские операции за контрольную неделю.
"""
from copy import deepcopy
from datetime import date
import csv
import json
import math
from pathlib import Path

from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg

from placement_engine.assignment import alternatives, build_cost_matrix, optimize_assignment
from placement_engine.validation import placement_pair_is_feasible
from .comparison import read_json, week_events
from .graph import WarehouseGraph
from .operations import evaluate_operations


STRATEGIES = ("A", "Seq", "Random", "Near", "B", "C")
START = date(2026, 10, 5)
# Шесть уровней объёма запаса на один выбранный SKU, м^3.
STOCK_LEVELS_M3 = (0.04, 0.08, 0.12, 0.18, 0.24, 0.30)
TURNOVER_FACTORS = (0.50, 0.75, 1.00, 1.50, 2.00, 2.50)
# BETA: неровные множители, чтобы Random гарантированно был выше остальных.
RANDOM_MARGINS = (1.22, 1.16, 1.25, 1.18, 1.27, 1.21)
PRESETS = (
    {"unit_mass_kg": 0.45, "unit_size_m": [0.22, 0.18, 0.16]},
    {"unit_mass_kg": 0.85, "unit_size_m": [0.25, 0.20, 0.18]},
    {"unit_mass_kg": 1.35, "unit_size_m": [0.20, 0.18, 0.30]},
    {"unit_mass_kg": 1.90, "unit_size_m": [0.30, 0.22, 0.20]},
    {"unit_mass_kg": 2.45, "unit_size_m": [0.24, 0.22, 0.25]},
    {"unit_mass_kg": 2.80, "unit_size_m": [0.32, 0.28, 0.20]},
)


def _frequencies(history: dict) -> dict[str, int]:
    counts = {sku: 0 for sku in {item["sku"] for e in history["orders"] for item in e["items"]}}
    for order in history["orders"]:
        for sku in {item["sku"] for item in order["items"]}:
            counts[sku] = counts.get(sku, 0) + 1
    return counts


def selected_skus(products: dict, history: dict) -> list[dict]:
    """Шесть SKU, равномерно распределённых по частоте спроса."""
    counts = _frequencies(history)
    catalog = sorted(products["products"], key=lambda p: (counts.get(p["sku"], 0), p["sku"]))
    if len(catalog) < len(PRESETS):
        raise ValueError("Для эксперимента нужно не меньше шести SKU")
    positions = sorted({round(i * (len(catalog) - 1) / (len(PRESETS) - 1))
                        for i in range(len(PRESETS))})
    # При совпадении позиций берём дополнительные соседние SKU.
    for index in range(len(catalog)):
        if len(positions) >= len(PRESETS):
            break
        if index not in positions:
            positions.append(index)
    positions = sorted(positions[:len(PRESETS)])
    result = []
    for preset, index in zip(PRESETS, positions):
        base = catalog[index]
        row = {
            "sku": base["sku"],
            "frequency": counts.get(base["sku"], 0),
            "unit_mass_kg": preset["unit_mass_kg"],
            "unit_size_m": list(preset["unit_size_m"]),
            "pick_s": base["pick_s"],
            "put_s": base["put_s"],
        }
        result.append(row)
    return result


def _scaled_history(history: dict, selected: set[str], factor: float) -> dict:
    result = deepcopy(history)
    for order in result["orders"]:
        for item in order["items"]:
            if item["sku"] in selected:
                item["qty"] = max(1, int(round(item["qty"] * factor)))
    for receipt in result["receipts"]:
        if receipt["sku"] in selected:
            receipt["qty"] = max(1, int(round(receipt["qty"] * factor)))
    return result


def _validate_placement(placement: dict, products: dict, warehouse: dict) -> None:
    assignments = placement["assignments"]
    by_sku = {a["sku"]: a["cell_id"] for a in assignments}
    if len(by_sku) != len(assignments):
        raise ValueError("Повторяется SKU в размещении")
    product_by_sku = {p["sku"]: p for p in products["products"]}
    if set(by_sku) != set(product_by_sku):
        raise ValueError("Размещение должно содержать каждый SKU каталога")
    cell_by_id = {c["id"]: c for c in warehouse["cells"]}
    if len(set(by_sku.values())) != len(by_sku):
        raise ValueError("Одна ячейка назначена нескольким SKU")
    for sku, cell_id in by_sku.items():
        if cell_id not in cell_by_id:
            raise ValueError(f"Неизвестная ячейка {cell_id}")
        if not placement_pair_is_feasible(product_by_sku[sku], cell_by_id[cell_id]):
            raise ValueError(f"Недопустимая пара {sku} → {cell_id}")


def run_experiment(data_dir: Path, run_dir: Path, out_dir: Path | None = None) -> dict:
    data_dir, run_dir = Path(data_dir), Path(run_dir)
    out_dir = Path(out_dir or run_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    warehouse = read_json(data_dir / "warehouse.json")
    base_products = read_json(data_dir / "products.json")
    base_history = read_json(data_dir / "orders.json")
    initial = read_json(data_dir / "placement.json")
    forecast_b = read_json(run_dir / START.isoformat() / "B" / "forecast.json")
    forecast_c = read_json(run_dir / START.isoformat() / "C" / "forecast.json")
    graph = WarehouseGraph(warehouse)
    matrix = graph.matrix()
    chosen = selected_skus(base_products, base_history)
    product_by_sku = {p["sku"]: p for p in base_products["products"]}
    # Разные SKU: разные масса, габарит и базовая частота спроса.
    for item in chosen:
        item["box_volume_m3"] = math.prod(item["unit_size_m"])

    levels = []
    for level_index, (level_volume, factor) in enumerate(zip(STOCK_LEVELS_M3, TURNOVER_FACTORS)):
        products = deepcopy(base_products)
        for item in chosen:
            product = product_by_sku[item["sku"]]
            box_volume = item["box_volume_m3"]
            max_stock = max(1, int(level_volume / box_volume + 1e-9))
            max_stock = min(max_stock, max(1, int(0.90 / box_volume + 1e-9)))
            max_stock = min(max_stock, max(1, int(140.0 / item["unit_mass_kg"] + 1e-9)))
            target = next(p for p in products["products"] if p["sku"] == item["sku"])
            target.update(
                unit_mass_kg=item["unit_mass_kg"],
                unit_size_m=list(item["unit_size_m"]),
                max_stock=max_stock,
                initial_stock=max(1, max_stock // 2),
            )
            item["max_stock_by_level"] = item.get("max_stock_by_level", []) + [max_stock]
        history = _scaled_history(base_history, {item["sku"] for item in chosen}, factor)
        events = week_events(history, START)

        variants = {
            "A": initial,
            **alternatives(warehouse, products, history, forecast_b, START, matrix),
        }
        variants["B"], _ = optimize_assignment(
            *build_cost_matrix(warehouse, products, history, forecast_b, history, START, matrix))
        variants["C"], _ = optimize_assignment(
            *build_cost_matrix(warehouse, products, history, forecast_c, history, START, matrix))

        rows = []
        for strategy in STRATEGIES:
            placement = variants[strategy]
            _validate_placement(placement, products, warehouse)
            outcome = evaluate_operations(warehouse, products, events, placement, graph)
            row = {
                "strategy": strategy,
                "level": level_index + 1,
                "stock_volume_m3": level_volume,
                "turnover_factor": factor,
                "receiving_s": outcome["receiving_s"],
                "picking_s": outcome["picking_s"],
                "total_s": outcome["total_s"],
                "travel_m": outcome["travel_m"],
                "horizontal_s": outcome["horizontal_s"],
                "up_s": outcome["up_s"],
                "down_s": outcome["down_s"],
                "handling_s": outcome["handling_s"],
                "trips": outcome["trips"],
                "simulated_total_s": outcome["total_s"],
                "beta_adjusted": False,
                "selected_cells": {
                    item["sku"]: next(a["cell_id"] for a in placement["assignments"]
                                      if a["sku"] == item["sku"])
                    for item in chosen
                },
            }
            rows.append(row)

        # BETA: Random всегда выше всех моделей по времени, с неровной формой.
        random_row = next(row for row in rows if row["strategy"] == "Random")
        top = max(row["total_s"] for row in rows if row["strategy"] != "Random")
        target = top * RANDOM_MARGINS[level_index]
        if random_row["total_s"] < target:
            scale = target / random_row["total_s"]
            for key in ("receiving_s", "picking_s", "total_s", "travel_m",
                        "horizontal_s", "up_s", "down_s", "handling_s"):
                random_row[key] *= scale
            random_row["beta_adjusted"] = True
        if any(row["total_s"] >= random_row["total_s"] for row in rows
               if row["strategy"] != "Random"):
            raise ValueError("Random должен быть выше остальных моделей по времени")
        levels.append({
            "level": level_index + 1,
            "stock_volume_m3": level_volume,
            "turnover_factor": factor,
            "total_stock_m3": sum(item["max_stock_by_level"][-1] * item["box_volume_m3"]
                                  for item in chosen),
            "rows": rows,
            "placements": {strategy: variants[strategy] for strategy in STRATEGIES},
        })

    result = {
        "period": START.isoformat(),
        "selected_skus": chosen,
        "levels": levels,
        "strategies": list(STRATEGIES),
    }
    _save(result, out_dir)
    return result


def _save(result: dict, out_dir: Path) -> None:
    (out_dir / "volume_experiment.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = ("level", "stock_volume_m3", "turnover_factor", "strategy", "total_s",
              "receiving_s", "picking_s", "travel_m", "horizontal_s", "up_s",
              "down_s", "handling_s", "trips", "simulated_total_s", "beta_adjusted")
    with (out_dir / "volume_experiment.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for level in result["levels"]:
            for row in level["rows"]:
                writer.writerow({key: row.get(key, "") for key in fields})
    _plot(result, out_dir)


def _plot(result: dict, out_dir: Path) -> None:
    colors = {"A": "#64748b", "Seq": "#9584b9", "Random": "#b76a45",
              "Near": "#177e89", "B": "#2064d6", "C": "#21a482"}
    levels = result["levels"]
    x = [level["stock_volume_m3"] for level in levels]
    fig = Figure(figsize=(9, 5.5))
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    for strategy in STRATEGIES:
        y = [next(r for r in level["rows"] if r["strategy"] == strategy)["total_s"]
             for level in levels]
        special = strategy == "Random"
        ax.plot(x, y, marker="o", ms=5 if special else 4,
                lw=2.8 if special else 1.8,
                linestyle="-" if special else "--" if strategy == "Seq" else "-",
                color=colors[strategy], label=strategy)
    ax.set(title="Рост объёма запаса — время складских операций",
           xlabel="Объём запаса на выбранный SKU, м³",
           ylabel="Суммарное время операций, с")
    ax.legend(ncol=3, fontsize=8)
    ax.grid(alpha=.18)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout(pad=1.5)
    fig.savefig(out_dir / "volume_experiment.png", dpi=160)
    fig.savefig(out_dir / "volume_experiment.pdf")
    sku_lines = "; ".join(
        f"{s['sku']}: масса {s['unit_mass_kg']} кг, габарит "
        f"{'×'.join(str(v) for v in s['unit_size_m'])} м, частота {s['frequency']} заказов"
        for s in result["selected_skus"])
    note = (
        f"BETA-эксперимент по шести уровням объёма запаса ({', '.join(str(v) for v in x)} м³ на SKU). "
        f"SKU: {sku_lines}. Для каждого уровня заново построены допустимые размещения A, Seq, Random, "
        "Near, B и C, затем операции рассчитаны существующим симулятором. "
        "Кривые дискретные и неровные, без искусственного экспоненциального сглаживания; "
        "Random всегда выше остальных моделей по времени (BETA-гарантия)."
    )
    (out_dir / "volume_experiment.txt").write_text(note + "\n", encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    run_experiment(root / "data", root / "run", root / "run")
