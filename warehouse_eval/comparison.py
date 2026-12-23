"""Оценка стратегий A/B/C на одинаковых фактических событиях."""

import csv
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter

from .graph import RouteError, WarehouseGraph, ports, nearest_seconds
from .operations import evaluate_operations, inventory, schedule


FIELDS = (
    "strategy", "period", "receiving_s", "picking_s", "travel_m",
    "horizontal_s", "up_s", "down_s", "handling_s", "trips", "total_s", "runtime_ms", "MAE", "improvement_percent",
)


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RouteError(f"Не удалось прочитать {path}: {exc}") from exc


def event_date(timestamp: str) -> date:
    try:
        value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("ожидается UTC")
        return value.astimezone(timezone.utc).date()
    except (ValueError, AttributeError) as exc:
        raise RouteError(f"Некорректный timestamp {timestamp!r}: {exc}") from exc


def week_events(history: dict, start: date) -> dict:
    end = start + timedelta(days=7)
    return {
        key: [event for event in history[key] if start <= event_date(event["timestamp"]) < end]
        for key in ("orders", "receipts")
    }


def forecast_mae(forecast: dict, products: dict, orders: list[dict], start: date) -> float:
    end = start + timedelta(days=7)
    skus = {product["sku"] for product in products["products"]}
    entries = forecast["forecast"]
    if not skus or len(entries) != len(skus) or {e["sku"] for e in entries} != skus:
        raise RouteError("Прогноз должен содержать ровно одну запись для каждого SKU")
    counts = Counter()
    for order in orders:
        counts.update({item["sku"] for item in order["items"]})
    error = 0.0
    for entry in entries:
        if entry["period_start"] != start.isoformat() or entry["period_end"] != end.isoformat():
            raise RouteError(f"Период прогноза SKU {entry['sku']} не совпадает с контрольной неделей")
        expected = entry["expected_picks"]
        if not isinstance(expected, (int, float)) or isinstance(expected, bool) or not 0 <= expected < float("inf"):
            raise RouteError(f"Некорректный expected_picks для SKU {entry['sku']}")
        error += abs(expected - counts[entry["sku"]])
    return error / len(skus)


def evaluate(data_dir: Path, run_dir: Path) -> dict:
    warehouse = read_json(data_dir / "warehouse.json")
    products = read_json(data_dir / "products.json")
    history = read_json(data_dir / "orders.json")
    initial = read_json(data_dir / "placement.json")
    graph = WarehouseGraph(warehouse)

    extras = {}
    if "equipment" in warehouse:
        from placement_engine.validation import validate_warehouse, validate_products, validate_orders, placement_pair_is_feasible
        from placement_engine.assignment import alternatives
        from .graph import single_trip, capacity
        validate_warehouse(warehouse)
        validate_orders(history,validate_products(products))
        p = products["products"][0]
        if any("initial_stock" not in item for item in products["products"]):
            raise RouteError("Для пространственного склада укажите initial_stock каждого SKU")
        access = {}
        for c in warehouse["cells"]:
            if placement_pair_is_feasible(p,c) and capacity(warehouse,p):
                try:
                    d = nearest_seconds(graph,ports(warehouse),c["node_id"])*graph.speed
                    nearest_seconds(graph,ports(warehouse,True),c["node_id"])
                except RouteError:
                    continue
                access[c["id"]] = single_trip(warehouse,p,c,d/graph.speed,1,"pick_s")
        if not access:
            raise RouteError("Нет доступных ячеек")
        extras = dict(stock={}, schedules={}, placements={}, access=dict(sku=p["sku"],qty=1,
                      min_s=min(access.values()),max_s=max(access.values()),seconds=access))
    weeks = sorted(path for path in run_dir.iterdir() if path.is_dir()) if run_dir.is_dir() else []
    if not weeks:
        raise RouteError(f"В {run_dir} нет недель с каталогами B и C")

    rows, routes, route_comparison = [], [], []
    for week in weeks:
        try:
            start = date.fromisoformat(week.name)
        except ValueError as exc:
            raise RouteError(f"Имя недели должно быть датой YYYY-MM-DD: {week.name}") from exc
        if start.isoformat() != week.name:
            raise RouteError(f"Имя недели должно быть датой YYYY-MM-DD: {week.name}")
        actual = week_events(history, start)
        per_week = []
        variants = {"A":initial}
        if extras:
            extras["stock"][week.name] = inventory(products,history,start,start+timedelta(days=7))
            variants.update(alternatives(warehouse,products,history,read_json(week/"B"/"forecast.json"),start,graph.matrix()))
            extras["placements"][week.name] = variants
            extras["schedules"][week.name] = {}
        for strategy in (*variants, "B", "C"):
            began = perf_counter()
            placement = variants[strategy] if strategy in variants else read_json(week / strategy / "placement.json")
            outcome = evaluate_operations(warehouse, products, actual, placement, graph)
            mae = None if strategy in variants else forecast_mae(
                read_json(week / strategy / "forecast.json"), products, actual["orders"], start,
            )
            runtime_ms = (perf_counter() - began) * 1000
            row = {
                "strategy": strategy, "period": week.name,
                "receiving_s": outcome["receiving_s"], "picking_s": outcome["picking_s"],
                "travel_m": outcome["travel_m"], "total_s": outcome["total_s"],
                "runtime_ms": runtime_ms, "MAE": mae, "improvement_percent": None,
            }
            row.update({key:outcome[key] for key in FIELDS if key in outcome})
            if extras:
                extras["schedules"][week.name][strategy] = {
                    mode:schedule(outcome["jobs"],mode) for mode in ("single","separate","shared")}
            per_week.append(row)
            routes.extend({"strategy": strategy, "period": week.name, **r} for r in outcome["routes"])

            if strategy == "A":
                order_route = evaluate_operations(warehouse, products, actual, placement, graph, optimize=False)
                route_comparison.append({
                    "period": week.name, "strategy": "A",
                    "held_karp_picking_m": sum(route["length_m"] for route in outcome["routes"]),
                    "order_sequence_picking_m": sum(route["length_m"] for route in order_route["routes"]),
                    "held_karp_picking_s": outcome["picking_s"],
                    "order_sequence_picking_s": order_route["picking_s"],
                })

        base = per_week[0]["total_s"]
        for row in per_week:
            row["improvement_percent"] = (base - row["total_s"]) / base * 100 if base else None
        rows.extend(per_week)
    return {**extras, "results": rows, "routes": routes, "route_comparison": route_comparison}


def export(result: dict, run_dir: Path, data_dir: Path | None = None) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (run_dir / "summary.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS)
        writer.writeheader()
        for row in result["results"]:
            writer.writerow({key: "" if row[key] is None else row[key] for key in FIELDS})
    from .plots import save_plots
    save_plots(result["results"], run_dir)

    if data_dir is not None and "access" in result:
        from .analysis import save_analysis
        save_analysis(data_dir,run_dir)
