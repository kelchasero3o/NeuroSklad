"""Воспроизводимая синтетическая модель склада и история спроса."""

import math
import random
from datetime import date, timedelta
from pathlib import Path

from .io import write_json


DEFAULT_SEED = 42
DEFAULT_START = date(2026, 1, 1)
DEFAULT_DAYS = 305


def generate_dataset(
    output: Path,
    *,
    seed: int = DEFAULT_SEED,
    start: date = DEFAULT_START,
    days: int = DEFAULT_DAYS,
    sku_count: int = 30,
    cell_count: int = 40,
) -> None:
    if not 20 <= sku_count <= 40:
        raise ValueError("По ТЗ требуется от 20 до 40 SKU")
    if not 30 <= cell_count <= 60 or cell_count < sku_count:
        raise ValueError("По ТЗ требуется от 30 до 60 ячеек, не меньше числа SKU")
    if days < 180:
        raise ValueError("По ТЗ история должна покрывать не менее 180 дней")
    rng = random.Random(seed)
    output.mkdir(parents=True, exist_ok=True)

    # Выдача находится в шести метрах над N40 и не совпадает с узлом сетки.
    nodes = [{"id": "R", "x": -6, "y": 0}, {"id": "D", "x": 24, "y": 51}]
    node_grid = []
    for aisle in range(6):
        row_nodes = []
        for row in range(10):
            node_id = f"N{aisle * 10 + row + 1:02d}"
            row_nodes.append(node_id)
            nodes.append({"id": node_id, "x": aisle * 8, "y": row * 5})
        node_grid.append(row_nodes)

    edges = []
    for aisle, row_nodes in enumerate(node_grid):
        for row in range(9):
            edges.append({"u": row_nodes[row], "v": row_nodes[row + 1], "length_m": 5})
        if aisle < 5:
            for row in range(10):
                edges.append({"u": row_nodes[row], "v": node_grid[aisle + 1][row], "length_m": 8})
    edges.extend((
        {"u": "R", "v": "N01", "length_m": 6},
        {"u": "D", "v": "N40", "length_m": 6},
    ))

    cell_count_nodes = [f"N{index + 1:02d}" for index in range(cell_count)]
    cells = [
        {
            "id": f"C{index + 1:03d}",
            "node_id": node_id,
            "max_mass_kg": 150,
            "size_m": [1.0, 1.0, 1.0],
            "access_factor": round(1.0 + (index % 5) * 0.12, 2),
        }
        for index, node_id in enumerate(cell_count_nodes)
    ]
    warehouse = {
        "nodes": nodes,
        "edges": edges,
        "cells": cells,
        "receiving_node": "R",
        "dispatch_node": "D",
        "speed_m_s": 1.2,
    }

    warehouse["building"] = dict(length_m=50, width_m=55, height_m=4,
        aisles=6, aisle_width_m=3, racks=math.ceil(cell_count/10), sections=cell_count,
        levels=3, pitch_m=5, aisle_pitch_m=8)
    warehouse["equipment"] = dict(up_m_s=.5, down_m_s=.6, grab_s=2,
                                   capacity_kg=18, capacity_m3=.12, workers=1, trucks=1)
    coords = {n["id"]: n for n in nodes}
    warehouse["cells"] = [
        dict(c, id=f"C{level*cell_count+i:03d}", level=level+1,
             x=coords[c["node_id"]]["x"]+2, y=coords[c["node_id"]]["y"], z=level)
        for level in range(3) for i,c in enumerate(cells,1)
    ]
    skus = [f"SKU{index + 1:03d}" for index in range(sku_count)]
    products = []
    for sku in skus:
        stock = rng.randint(8, 14)
        products.append({
            "sku": sku,
            "name": f"Промышленная деталь {sku[-3:]}",
            "unit_mass_kg": round(rng.uniform(0.2, 3.5), 3),
            "unit_size_m": [
                round(rng.uniform(0.12, 0.35), 3),
                round(rng.uniform(0.12, 0.35), 3),
                round(rng.uniform(0.12, 0.35), 3),
            ],
            "max_stock": stock,
            "pick_s": round(rng.uniform(2.0, 12.0), 2),
            "put_s": round(rng.uniform(2.0, 10.0), 2),
        })
    for p in products:
        p.update(max_stock=60, initial_stock=60, unit_size_m=[.2,.2,.2],
                 unit_mass_kg=min(p["unit_mass_kg"],2.5))
    initial = {
        "assignments": [
            {"sku": sku, "cell_id": cells[index]["id"]}
            for index, sku in enumerate(skus)
        ]
    }

    base_weights = [rng.uniform(0.6, 2.0) for _ in skus]
    orders = []
    receipts = []
    order_id = receipt_id = 1
    for day_index in range(days):
        current = start + timedelta(days=day_index)
        phase = day_index // 45
        active_group = phase % max(1, math.ceil(sku_count / 5))
        weights = []
        for index, base in enumerate(base_weights):
            popularity = 2.4 if index // 5 == active_group else 0.65
            seasonal = 1.0 + 0.3 * math.sin((day_index + index * 3) * math.tau / 45)
            weights.append(base * popularity * seasonal)
        for serial in range(rng.randint(8, 14)):
            positions = rng.randint(1, min(6, sku_count))
            chosen = rng.choices(skus, weights=weights, k=positions * 3)
            unique = list(dict.fromkeys(chosen))
            if len(unique) < positions:
                remaining = [sku for sku in skus if sku not in unique]
                unique.extend(rng.sample(remaining, positions - len(unique)))
            selected = unique[:positions]
            hour = rng.randint(7, 17)
            minute = rng.randint(0, 59)
            orders.append({
                "id": f"O{order_id:06d}",
                "timestamp": f"{current.isoformat()}T{hour:02d}:{minute:02d}:{serial:02d}Z",
                "items": [
                    {"sku": sku, "qty": rng.randint(1, 4)}
                    for sku in selected
                ],
            })
            order_id += 1

    # Пополняем до максимума перед следующим заказом при остатке <= 20.
    balance = {sku:60 for sku in skus}
    for order in sorted(orders,key=lambda o:o["timestamp"]):
        for line in order["items"]:
            sku=line["sku"]
            if int(sku[-3:]) % 2:
                line["qty"] = (line["qty"]+1)//2
            if balance[sku] <= 20:
                receipts.append(dict(id=f"I{receipt_id:06d}",timestamp=order["timestamp"],
                                     sku=sku,qty=60-balance[sku]))
                receipt_id+=1
                balance[sku]=60
            balance[sku]-=line["qty"]

    warehouse["nodes"] += [dict(id="R2",x=42,y=0),dict(id="D2",x=0,y=51)]
    warehouse["edges"] += [dict(u="R2",v="N51",length_m=2),dict(u="D2",v="N10",length_m=6)]
    warehouse["receiving_nodes"]=["R","R2"]
    warehouse["dispatch_nodes"]=["D","D2"]
    write_json(output / "warehouse.json", warehouse)
    write_json(output / "products.json", {"products": products})
    write_json(output / "orders.json", {"orders": orders, "receipts": receipts})
    write_json(output / "placement.json", initial)


def default_control_weeks() -> list[str]:
    """Четыре понедельника для набора с датой начала 2026-01-01 и 305 днями."""
    return ["2026-10-05", "2026-10-12", "2026-10-19", "2026-10-26"]
