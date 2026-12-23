"""Строгая проверка общего JSON-контракта склада."""

import math
from datetime import datetime, timedelta

from .errors import PlacementError


def _object(value, label: str) -> dict:
    if not isinstance(value, dict):
        raise PlacementError(f"{label} должен быть объектом")
    return value


def _list(value, label: str) -> list:
    if not isinstance(value, list):
        raise PlacementError(f"{label} должен быть массивом")
    return value


def _identifier(value, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlacementError(f"{label} должен быть непустой строкой")
    return value


def _number(value, label: str, *, minimum: float = 0, strict: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise PlacementError(f"{label} должен быть конечным числом")
    if value < minimum or (strict and value == minimum):
        operator = ">" if strict else ">="
        raise PlacementError(f"{label} должен быть {operator} {minimum}")
    return float(value)


def _positive_vector(value, label: str) -> list[float]:
    values = _list(value, label)
    if len(values) != 3:
        raise PlacementError(f"{label} должен содержать 3 размера [длина, ширина, высота]")
    return [_number(item, f"{label}[{index}]", minimum=0, strict=True)
            for index, item in enumerate(values)]


def parse_utc_timestamp(value, label: str) -> datetime:
    if not isinstance(value, str):
        raise PlacementError(f"{label}: timestamp должен быть строкой ISO 8601 в UTC")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PlacementError(f"{label}: некорректный timestamp {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise PlacementError(f"{label}: timestamp должен содержать часовой пояс UTC")
    return parsed


def validate_warehouse(warehouse: dict) -> dict:
    warehouse = _object(warehouse, "warehouse.json")
    nodes = _list(warehouse.get("nodes"), "warehouse.nodes")
    if not nodes:
        raise PlacementError("В warehouse.nodes должен быть хотя бы один узел")
    node_ids = []
    for index, raw in enumerate(nodes):
        node = _object(raw, f"warehouse.nodes[{index}]")
        node_id = _identifier(node.get("id"), f"warehouse.nodes[{index}].id")
        if node_id in node_ids:
            raise PlacementError(f"Повторяется id узла {node_id}")
        node_ids.append(node_id)
        _number(node.get("x"), f"узел {node_id}.x", minimum=-math.inf)
        _number(node.get("y"), f"узел {node_id}.y", minimum=-math.inf)
    node_set = set(node_ids)

    edges = _list(warehouse.get("edges"), "warehouse.edges")
    seen_edges = set()
    for index, raw in enumerate(edges):
        edge = _object(raw, f"warehouse.edges[{index}]")
        u = _identifier(edge.get("u"), f"ребро {index}.u")
        v = _identifier(edge.get("v"), f"ребро {index}.v")
        if u not in node_set or v not in node_set:
            raise PlacementError(f"Ребро {u}—{v} ссылается на неизвестный узел")
        if u == v:
            raise PlacementError(f"Ребро {u}—{v} не может соединять узел с самим собой")
        key = frozenset((u, v))
        if key in seen_edges:
            raise PlacementError(f"Повторяется ребро {u}—{v}")
        seen_edges.add(key)
        _number(edge.get("length_m"), f"длина ребра {u}—{v}", minimum=0, strict=True)

    cells = _list(warehouse.get("cells"), "warehouse.cells")
    if not cells:
        raise PlacementError("В warehouse.cells должна быть хотя бы одна ячейка")
    cell_ids = set()
    for index, raw in enumerate(cells):
        cell = _object(raw, f"warehouse.cells[{index}]")
        cell_id = _identifier(cell.get("id"), f"warehouse.cells[{index}].id")
        if cell_id in cell_ids:
            raise PlacementError(f"Повторяется id ячейки {cell_id}")
        cell_ids.add(cell_id)
        node_id = _identifier(cell.get("node_id"), f"ячейка {cell_id}.node_id")
        if node_id not in node_set:
            raise PlacementError(f"Ячейка {cell_id} ссылается на неизвестный узел {node_id}")
        _number(cell.get("max_mass_kg"), f"ячейка {cell_id}.max_mass_kg", minimum=0, strict=True)
        _positive_vector(cell.get("size_m"), f"ячейка {cell_id}.size_m")
        _number(cell.get("access_factor"), f"ячейка {cell_id}.access_factor",
                minimum=0, strict=True)

    for field in ("receiving_node", "dispatch_node"):
        value = _identifier(warehouse.get(field), f"warehouse.{field}")
        if value not in node_set:
            raise PlacementError(f"warehouse.{field} ссылается на неизвестный узел {value}")
    for kind in ("receiving","dispatch"):
        key = kind+"_nodes"
        if key in warehouse:
            values = warehouse[key]
            if (not isinstance(values,list) or not values or
                any(not isinstance(n,str) or n not in node_set for n in values) or
                len(set(values)) != len(values) or warehouse[kind+"_node"] not in values):
                raise PlacementError(f"Недопустимые порты {key}")
    if set(warehouse.get("receiving_nodes",[warehouse["receiving_node"]])) & set(warehouse.get("dispatch_nodes",[warehouse["dispatch_node"]])):
        raise PlacementError("Входы и выходы должны быть различны")
    _number(warehouse.get("speed_m_s"), "warehouse.speed_m_s", minimum=0, strict=True)
    if "building" in warehouse or "equipment" in warehouse:
        b = _object(warehouse.get("building"), "building")
        eq = _object(warehouse.get("equipment"), "equipment")
        for field in ("workers", "trucks"):
            if type(eq.get(field)) is not int or eq[field] != 1:
                raise PlacementError("Основной сценарий требует одного оператора и погрузчика")
        for field in ("levels", "aisles", "racks", "sections"):
            if type(b.get(field)) is not int or b[field] < 1:
                raise PlacementError(f"Недопустимый параметр {field}")
        for field in ("aisle_width_m","pitch_m","aisle_pitch_m"):
            _number(b.get(field),field,strict=True)
        for k in ("up_m_s","down_m_s","capacity_kg","capacity_m3"):
            _number(eq.get(k),k,strict=True)
        _number(eq.get("grab_s"),"grab_s")
        for key in ("length_m","width_m","height_m"):
            _number(b.get(key),key,strict=True)
        positions=set()
        for c in cells:
            z=_number(c.get("z"),"z")
            if type(c.get("level")) is not int:
                raise PlacementError("Не задан номер яруса")
            for axis,lower,span,extent in zip("xy",(-7,-1),("length_m","width_m"),c["size_m"]):
                center=_number(c.get(axis),axis,minimum=-math.inf)
                if center-extent/2<lower or center+extent/2>lower+b[span]:
                    raise PlacementError("Ячейка вне здания")
            key=(c["x"],c["y"],z)
            if key in positions or z+c["size_m"][2]>b["height_m"] or not 1<=c["level"]<=b["levels"]:
                raise PlacementError("Ошибочная позиция ячейки")
            positions.add(key)
    return warehouse


def validate_products(products: dict) -> dict:
    products = _object(products, "products.json")
    entries = _list(products.get("products"), "products.products")
    if not entries:
        raise PlacementError("Каталог products.json пуст")
    skus = set()
    for index, raw in enumerate(entries):
        product = _object(raw, f"products[{index}]")
        sku = _identifier(product.get("sku"), f"products[{index}].sku")
        if sku in skus:
            raise PlacementError(f"Повторяется SKU {sku}")
        skus.add(sku)
        if not isinstance(product.get("name"), str) or not product["name"].strip():
            raise PlacementError(f"Название SKU {sku} должно быть непустой строкой")
        _number(product.get("unit_mass_kg"), f"SKU {sku}.unit_mass_kg",
                minimum=0, strict=True)
        _positive_vector(product.get("unit_size_m"), f"SKU {sku}.unit_size_m")
        stock = product.get("max_stock")
        if isinstance(stock, bool) or not isinstance(stock, int) or stock <= 0:
            raise PlacementError(f"SKU {sku}.max_stock должен быть положительным целым")
        _number(product.get("pick_s"), f"SKU {sku}.pick_s")
        _number(product.get("put_s"), f"SKU {sku}.put_s")
    return products


def validate_orders(orders: dict, products: dict) -> dict:
    orders = _object(orders, "orders.json")
    sku_set = {product["sku"] for product in products["products"]}
    for group in ("orders", "receipts"):
        entries = _list(orders.get(group), f"orders.{group}")
        ids = set()
        for index, raw in enumerate(entries):
            event = _object(raw, f"orders.{group}[{index}]")
            event_id = _identifier(event.get("id"), f"{group}[{index}].id")
            if event_id in ids:
                raise PlacementError(f"Повторяется id {group[:-1]} {event_id}")
            ids.add(event_id)
            parse_utc_timestamp(event.get("timestamp"), f"{group}[{index}]")
            if group == "orders":
                items = _list(event.get("items"), f"заказ {event_id}.items")
                if not 1 <= len(items) <= 6:
                    raise PlacementError(f"Заказ {event_id} должен содержать от 1 до 6 позиций")
                for item_index, raw_item in enumerate(items):
                    item = _object(raw_item, f"заказ {event_id}.items[{item_index}]")
                    sku = _identifier(item.get("sku"), f"заказ {event_id}.sku")
                    if sku not in sku_set:
                        raise PlacementError(f"Заказ {event_id} ссылается на неизвестный SKU {sku}")
                    qty = item.get("qty")
                    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
                        raise PlacementError(f"Количество SKU {sku} в заказе {event_id} должно быть положительным целым")
            else:
                sku = _identifier(event.get("sku"), f"поступление {event_id}.sku")
                if sku not in sku_set:
                    raise PlacementError(f"Поступление {event_id} ссылается на неизвестный SKU {sku}")
                qty = event.get("qty")
                if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
                    raise PlacementError(f"Количество SKU {sku} в поступлении {event_id} должно быть положительным целым")
    return orders


def placement_pair_is_feasible(product: dict, cell: dict) -> bool:
    unit_size = product["unit_size_m"]
    cell_size = cell["size_m"]
    unit_volume = math.prod(unit_size)
    cell_volume = math.prod(cell_size)
    return (
        product["max_stock"] * product["unit_mass_kg"] <= cell["max_mass_kg"]
        and all(unit <= bound for unit, bound in zip(unit_size, cell_size))
        and product["max_stock"] * unit_volume <= cell_volume + 1e-12
        and product["max_stock"] <= math.prod(int(s/u+1e-10) for s,u in zip(cell_size,unit_size))
    )


def validate_placement(placement: dict, products: dict, warehouse: dict) -> dict:
    placement = _object(placement, "placement.json")
    assignments = _list(placement.get("assignments"), "placement.assignments")
    product_by_sku = {product["sku"]: product for product in products["products"]}
    cell_by_id = {cell["id"]: cell for cell in warehouse["cells"]}
    by_sku = {}
    used_cells = set()
    for index, raw in enumerate(assignments):
        assignment = _object(raw, f"assignments[{index}]")
        sku = _identifier(assignment.get("sku"), f"assignments[{index}].sku")
        cell_id = _identifier(assignment.get("cell_id"), f"assignments[{index}].cell_id")
        if sku in by_sku:
            raise PlacementError(f"В размещении повторяется SKU {sku}")
        if sku not in product_by_sku:
            raise PlacementError(f"Размещение содержит неизвестный SKU {sku}")
        if cell_id not in cell_by_id:
            raise PlacementError(f"Для SKU {sku} указана неизвестная ячейка {cell_id}")
        if cell_id in used_cells:
            raise PlacementError(f"Ячейка {cell_id} назначена нескольким SKU")
        if not placement_pair_is_feasible(product_by_sku[sku], cell_by_id[cell_id]):
            raise PlacementError(f"Недопустимое назначение SKU {sku} в ячейку {cell_id}")
        by_sku[sku] = cell_id
        used_cells.add(cell_id)
    missing = set(product_by_sku) - set(by_sku)
    if missing:
        raise PlacementError(f"В размещении отсутствуют SKU: {', '.join(sorted(missing))}")
    return placement


def validate_travel_matrix(matrix: dict, warehouse: dict) -> dict:
    matrix = _object(matrix, "travel_matrix.json")
    node_ids = _list(matrix.get("node_ids"), "travel_matrix.node_ids")
    if not node_ids or any(not isinstance(node, str) or not node for node in node_ids):
        raise PlacementError("travel_matrix.node_ids должен содержать непустые id узлов")
    if len(set(node_ids)) != len(node_ids):
        raise PlacementError("В travel_matrix.node_ids повторяются узлы")
    if set(node_ids) != {node["id"] for node in warehouse["nodes"]}:
        raise PlacementError("Узлы travel_matrix не совпадают с warehouse.nodes")
    size = len(node_ids)
    indexes = {node: index for index, node in enumerate(node_ids)}
    matrices = {}
    for field in ("distance_m", "travel_s"):
        rows = _list(matrix.get(field), f"travel_matrix.{field}")
        if len(rows) != size:
            raise PlacementError(f"travel_matrix.{field} должна быть квадратной матрицей {size}×{size}")
        parsed = []
        for row_index, raw_row in enumerate(rows):
            row = _list(raw_row, f"travel_matrix.{field}[{row_index}]")
            if len(row) != size:
                raise PlacementError(f"Строка {row_index} в {field} имеет неверную длину")
            parsed_row = []
            for column, value in enumerate(row):
                if value is None:
                    parsed_row.append(None)
                else:
                    parsed_row.append(_number(value, f"{field}[{row_index}][{column}]"))
            parsed.append(parsed_row)
        matrices[field] = parsed
    distances, times = matrices["distance_m"], matrices["travel_s"]
    speed = warehouse["speed_m_s"]
    for i in range(size):
        if distances[i][i] != 0 or times[i][i] != 0:
            raise PlacementError(f"Диагональ матрицы расстояний и времени должна быть нулевой (узел {node_ids[i]})")
        for j in range(size):
            distance, travel_time = distances[i][j], times[i][j]
            if (distance is None) != (travel_time is None):
                raise PlacementError("Недостижимость должна совпадать в distance_m и travel_s")
            if distance is not None:
                if distances[j][i] is None or times[j][i] is None:
                    raise PlacementError("Матрица недостижимости должна быть симметричной")
                if not math.isclose(distance, distances[j][i], rel_tol=1e-9, abs_tol=1e-9):
                    raise PlacementError("Матрица distance_m должна быть симметричной")
                if not math.isclose(travel_time, times[j][i], rel_tol=1e-9, abs_tol=1e-9):
                    raise PlacementError("Матрица travel_s должна быть симметричной")
                if not math.isclose(travel_time, distance / speed, rel_tol=1e-7, abs_tol=1e-8):
                    raise PlacementError("travel_s не соответствует distance_m / speed_m_s")
    for node in (warehouse["receiving_node"], warehouse["dispatch_node"]):
        if node not in indexes:
            raise PlacementError(f"Узел {node} отсутствует в travel_matrix")
    return matrix
