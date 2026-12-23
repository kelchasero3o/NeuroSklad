"""CLI интеграции прогнозирования и назначения с warehouse_eval."""

import argparse
import sys
from datetime import date
from pathlib import Path

from .assignment import build_cost_matrix, optimize_assignment
from .errors import PlacementError
from .forecasting import fit_mlp, make_forecasts, save_model
from .history import daily_order_frequency, first_event_day
from .io import read_json, write_json
from .validation import (
    validate_orders,
    validate_placement,
    validate_products,
    validate_travel_matrix,
    validate_warehouse,
)


MIN_HISTORY_DAYS = 180


def _parse_period(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise PlacementError(f"Дата недели должна иметь формат YYYY-MM-DD: {value}") from exc
    if parsed.isoformat() != value:
        raise PlacementError(f"Дата недели должна иметь формат YYYY-MM-DD: {value}")
    return parsed


def _validate_reachability(placement: dict, warehouse: dict, matrix: dict) -> None:
    node_index = {node: index for index, node in enumerate(matrix["node_ids"])}
    times = matrix["travel_s"]
    from warehouse_eval.graph import ports
    receiving = [node_index[n] for n in ports(warehouse,True)]
    dispatch = [node_index[n] for n in ports(warehouse)]
    cell_by_id = {cell["id"]: cell for cell in warehouse["cells"]}
    for assignment in placement["assignments"]:
        cell = cell_by_id[assignment["cell_id"]]
        index = node_index[cell["node_id"]]
        if all(times[i][index] is None for i in receiving) or all(times[i][index] is None for i in dispatch):
            raise PlacementError(
                f"Исходное размещение SKU {assignment['sku']} содержит недостижимую ячейку {cell['id']}"
            )


def prepare_period(
    data_dir: Path,
    matrix_path: Path,
    period_start: str,
    output_dir: Path,
) -> dict:
    start = _parse_period(period_start)
    warehouse = validate_warehouse(read_json(data_dir / "warehouse.json"))
    products = validate_products(read_json(data_dir / "products.json"))
    orders = validate_orders(read_json(data_dir / "orders.json"), products)
    initial = validate_placement(
        read_json(data_dir / "placement.json"), products, warehouse,
    )
    matrix = validate_travel_matrix(read_json(matrix_path), warehouse)
    _validate_reachability(initial, warehouse, matrix)

    skus = [product["sku"] for product in products["products"]]
    cell_count = len({c["node_id"] for c in warehouse["cells"]})
    if not 20 <= len(skus) <= 40:
        raise PlacementError("По ТЗ каталог должен содержать от 20 до 40 SKU")
    if not 30 <= cell_count <= 60 or cell_count < len(skus):
        raise PlacementError("По ТЗ требуется от 30 до 60 ячеек и не меньше ячеек, чем SKU")
    try:
        history_start = first_event_day(orders)
    except ValueError as exc:
        raise PlacementError("В истории нет заказов и поступлений") from exc
    available_days = (start - history_start).days
    if available_days < MIN_HISTORY_DAYS:
        raise PlacementError(
            f"До недели {start} доступно {available_days} дней истории; требуется не менее {MIN_HISTORY_DAYS}"
        )

    daily = daily_order_frequency(orders, skus, history_start, start)
    model, validation_mae = fit_mlp(daily, skus, history_start, start)
    forecast_b, forecast_c = make_forecasts(daily, skus, history_start, start, model)

    placement_b, cost_b = optimize_assignment(
        *build_cost_matrix(
            warehouse, products, orders, forecast_b, orders, start, matrix,
        )
    )
    placement_c, cost_c = optimize_assignment(
        *build_cost_matrix(
            warehouse, products, orders, forecast_c, orders, start, matrix,
        )
    )

    week_dir = output_dir / start.isoformat()
    write_json(week_dir / "B" / "forecast.json", forecast_b)
    write_json(week_dir / "B" / "placement.json", placement_b)
    write_json(week_dir / "C" / "forecast.json", forecast_c)
    write_json(week_dir / "C" / "placement.json", placement_c)
    save_model(model, week_dir / "C" / "mlp_model.joblib")

    return {
        "period_start": start.isoformat(),
        "sku_count": len(skus),
        "validation_mae": validation_mae,
        "cost_B": cost_b,
        "cost_C": cost_c,
        "output": str(week_dir),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Прогноз спроса и оптимизация размещения")
    parser.add_argument("--data", type=Path, required=True, help="Каталог общих входных JSON")
    parser.add_argument("--matrix", type=Path, required=True, help="travel_matrix.json от warehouse_eval")
    parser.add_argument("--period-start", required=True, help="Начало контрольной недели YYYY-MM-DD")
    parser.add_argument("--out", type=Path, required=True, help="Каталог результатов по неделям")
    args = parser.parse_args(argv)
    try:
        result = prepare_period(args.data, args.matrix, args.period_start, args.out)
    except (PlacementError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Ошибка размещения: {exc}", file=sys.stderr)
        return 1
    print(
        f"Неделя {result['period_start']}: {result['sku_count']} SKU; "
        f"MAE валидации MLP={result['validation_mae']:.3f}; "
        f"стоимость B={result['cost_B']:.2f}, C={result['cost_C']:.2f}; "
        f"файлы: {result['output']}"
    )
    return 0
