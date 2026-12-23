"""Оптимальное допустимое назначение SKU ячейкам."""

import math
from datetime import date, timedelta

import numpy as np
from warehouse_eval.graph import capacity, single_trip, ports
from scipy.optimize import linear_sum_assignment

from .errors import PlacementError
from .history import mean_pick_quantities, mean_receipt_quantities, prior_week_receipt_counts
from .validation import placement_pair_is_feasible


def _forecast_by_sku(forecast: dict, skus: list[str], start: date) -> dict[str, float]:
    entries = forecast.get("forecast")
    if not isinstance(entries, list) or len(entries) != len(skus):
        raise PlacementError("Прогноз должен содержать ровно одну запись для каждого SKU")
    result = {}
    expected_end = (start + timedelta(days=7)).isoformat()
    for entry in entries:
        if not isinstance(entry, dict):
            raise PlacementError("Запись прогноза должна быть объектом")
        sku = entry.get("sku")
        if sku not in skus or sku in result:
            raise PlacementError(f"В прогнозе неизвестный или повторный SKU {sku!r}")
        if entry.get("period_start") != start.isoformat() or entry.get("period_end") != expected_end:
            raise PlacementError(f"Период прогноза SKU {sku} должен быть [{start}, {expected_end})")
        value = entry.get("expected_picks")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise PlacementError(f"Некорректный expected_picks для SKU {sku}")
        result[sku] = float(value)
    if set(result) != set(skus):
        raise PlacementError("Прогноз должен содержать каждый SKU ровно один раз")
    return result


def build_cost_matrix(
    warehouse: dict,
    products: dict,
    orders: dict,
    forecasts: dict,
    receipts: dict,
    period_start: date,
    travel_matrix: dict,
) -> tuple[np.ndarray, list[str], list[str]]:
    """Стоимость пары = прогноз отборов × время отбора + поступления × время приёмки."""
    product_list = products["products"]
    cells = warehouse["cells"]
    skus = [product["sku"] for product in product_list]
    cell_ids = [cell["id"] for cell in cells]
    demand = _forecast_by_sku(forecasts, skus, period_start)
    receipt_count = prior_week_receipt_counts(receipts["receipts"], skus, period_start)
    pick_qty = mean_pick_quantities(orders["orders"], skus, period_start)
    put_qty = mean_receipt_quantities(receipts["receipts"], skus, period_start)

    node_ids = travel_matrix["node_ids"]
    node_index = {node: index for index, node in enumerate(node_ids)}
    times = travel_matrix["travel_s"]
    receiving_indices = [node_index[n] for n in ports(warehouse,True)]
    dispatch_indices = [node_index[n] for n in ports(warehouse)]
    costs = np.full((len(product_list), len(cells)), np.inf, dtype=float)

    for row, product in enumerate(product_list):
        for column, cell in enumerate(cells):
            if not placement_pair_is_feasible(product, cell):
                continue
            cell_index = node_index[cell["node_id"]]
            picking = [times[i][cell_index] for i in dispatch_indices if times[i][cell_index] is not None]
            receiving = [times[i][cell_index] for i in receiving_indices if times[i][cell_index] is not None]
            if not picking or not receiving:
                continue
            dispatch_time, receiving_time = min(picking), min(receiving)
            if not capacity(warehouse,product):
                continue
            pick_trip = single_trip(warehouse,product,cell,dispatch_time,pick_qty[product["sku"]],"pick_s")
            receiving_trip = single_trip(warehouse,product,cell,receiving_time,put_qty[product["sku"]],"put_s")
            costs[row, column] = (
                demand[product["sku"]] * pick_trip
                + receipt_count[product["sku"]] * receiving_trip
            )
    return costs, skus, cell_ids


def optimize_assignment(costs: np.ndarray, skus: list[str], cell_ids: list[str]) -> tuple[dict, float]:
    if costs.ndim != 2 or costs.shape != (len(skus), len(cell_ids)):
        raise PlacementError("Размер матрицы стоимости не совпадает с SKU и ячейками")
    if not skus:
        raise PlacementError("Нельзя назначить пустой список SKU")
    if len(skus) > len(cell_ids):
        raise PlacementError("Ячеек меньше, чем SKU; полного назначения не существует")
    if np.any(np.all(~np.isfinite(costs), axis=1)):
        row = int(np.flatnonzero(np.all(~np.isfinite(costs), axis=1))[0])
        raise PlacementError(f"Для SKU {skus[row]} нет ни одной допустимой ячейки")
    try:
        rows, columns = linear_sum_assignment(costs)
    except ValueError as exc:
        raise PlacementError(f"Невозможно назначить все SKU допустимым ячейкам: {exc}") from exc
    if len(rows) != len(skus) or set(rows.tolist()) != set(range(len(skus))):
        raise PlacementError("Оптимизатор не назначил каждый SKU")
    if any(not math.isfinite(float(costs[row, column])) for row, column in zip(rows, columns)):
        raise PlacementError("Для полного назначения недостаточно допустимых ячеек")
    assignments = [
        {"sku": skus[row], "cell_id": cell_ids[column]}
        for row, column in sorted(zip(rows.tolist(), columns.tolist()))
    ]
    return {"assignments": assignments}, float(sum(costs[row, column] for row, column in zip(rows, columns)))


def alternatives(w, products, history, forecast, start, matrix):
    """Три контрольных правила с проверкой возможности достроить назначение."""
    costs, skus, cells = build_cost_matrix(w,products,history,forecast,history,start,matrix)
    rng = np.random.default_rng(42)
    demand = _forecast_by_sku(forecast,skus,start)
    qty = mean_pick_quantities(history["orders"], skus, start)
    ranks = sorted(range(len(skus)), key=lambda i:-demand[skus[i]]*qty[skus[i]]
                   *np.prod(products["products"][i]["unit_size_m"]))
    result = {}
    for mode in ("Random","Seq","Near"):
        free = list(range(len(cells)))
        if mode == "Random":
            rng.shuffle(free)
        order = ranks if mode=="Near" else list(range(len(skus)))
        assigned = []
        for pos,i in enumerate(order):
            options = sorted(free,key=lambda j:costs[i,j]) if mode=="Near" else free[:]
            for j in options:
                if not np.isfinite(costs[i,j]):
                    continue
                rest = [k for k in free if k!=j]
                try:
                    linear_sum_assignment(costs[np.ix_(order[pos+1:],rest)])
                except ValueError:
                    continue
                free.remove(j)
                assigned.append(dict(sku=skus[i],cell_id=cells[j]))
                break
            else:
                raise PlacementError("Нет допустимого полного назначения")
        result[mode] = dict(assignments=assigned)
    return result
