"""Расчёт приёмки и комплектации по фактическим событиям."""

import math

from .graph import capacity, vertical, ports, nearest_seconds, RouteError, WarehouseGraph
from .routing import route


def evaluate_operations(
    warehouse: dict,
    products: dict,
    orders: dict,
    placement: dict,
    graph: WarehouseGraph,
    *,
    optimize: bool = True,
) -> dict:
    product_by_sku = {p["sku"]: p for p in products["products"]}
    cell_by_id = {c["id"]: c for c in warehouse["cells"]}
    if len(product_by_sku) != len(products["products"]) or len(cell_by_id) != len(warehouse["cells"]):
        raise RouteError("Повторяется SKU или идентификатор ячейки")
    assignments = placement["assignments"]
    by_sku = {a["sku"]: a["cell_id"] for a in assignments}
    if len(by_sku) != len(assignments) or len(set(by_sku.values())) != len(by_sku):
        raise RouteError("Повторяется SKU или ячейка в размещении")
    if set(by_sku) != set(product_by_sku):
        raise RouteError("Размещение должно содержать ровно один раз каждый SKU каталога")
    for sku, cell_id in by_sku.items():
        if cell_id not in cell_by_id:
            raise RouteError(f"Неизвестная ячейка {cell_id} для SKU {sku}")
        cell, product = cell_by_id[cell_id], product_by_sku[sku]
        unit_size, size = product["unit_size_m"], cell["size_m"]
        if len(unit_size) != 3 or len(size) != 3:
            raise RouteError(f"Размеры SKU {sku} и ячейки {cell_id} должны содержать 3 числа")
        positive = [*unit_size, *size, product["unit_mass_kg"], cell["max_mass_kg"], cell["access_factor"]]
        times = [product["pick_s"], product["put_s"]]
        if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in positive) or
            any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in times) or
            not isinstance(product["max_stock"], int) or isinstance(product["max_stock"], bool) or product["max_stock"] <= 0):
            raise RouteError(f"Некорректные параметры SKU {sku} или ячейки {cell_id}")
        unit_volume = unit_size[0] * unit_size[1] * unit_size[2]
        cell_volume = size[0] * size[1] * size[2]
        if (product["max_stock"] * product["unit_mass_kg"] > cell["max_mass_kg"] or
            any(unit > bound for unit, bound in zip(unit_size, size)) or
            product["max_stock"] * unit_volume > cell_volume + 1e-12 or
            product["max_stock"] > math.prod(int(s/u+1e-10) for s,u in zip(size,unit_size))):
            raise RouteError(f"Недопустимое назначение SKU {sku} в ячейку {cell_id}")
        nearest_seconds(graph, ports(warehouse, True), cell["node_id"])
        nearest_seconds(graph, ports(warehouse), cell["node_id"])

    def item(sku: str, qty: int):
        if sku not in product_by_sku:
            raise RouteError(f"Неизвестный SKU: {sku}")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            raise RouteError(f"Количество SKU {sku} должно быть положительным целым")
        cell = cell_by_id[by_sku[sku]]
        return product_by_sku[sku], cell

    eq = warehouse.get("equipment", {})
    totals = dict(receiving_s=0., picking_s=0., travel_m=0., horizontal_s=0.,
                  up_s=0., down_s=0., handling_s=0., trips=0)
    routes, jobs = [], []
    for receive, events in ((True, orders["receipts"]), (False, orders["orders"])):
        available = ports(warehouse, receive)
        for event in events:
            selected_port = event.get("port_id")
            if selected_port is not None and selected_port not in available:
                raise RouteError(f"Недопустимый порт {selected_port}")
            lines = [event] if receive else event["items"]
            loads = [[]]
            mass = volume = 0.
            for line in lines:
                p,c = item(line["sku"],line["qty"])
                if not capacity(warehouse,p):
                    raise RouteError("Коробка превышает возможности погрузчика")
                m,v = p["unit_mass_kg"],math.prod(p["unit_size_m"])
                remaining = line["qty"]
                while remaining:
                    count = min(remaining, int((eq.get("capacity_kg",1e14)-mass)/m+1e-10),
                                int((eq.get("capacity_m3",1e14)-volume)/v+1e-10))
                    if count <= 0:
                        if not loads[-1]:
                            raise RouteError("Недопустимый груз")
                        loads.append([])
                        mass = volume = 0.
                        continue
                    loads[-1].append((p,c,count))
                    remaining -= count
                    mass += count*m
                    volume += count*v
            duration = 0.
            for number,load in enumerate(loads,1):
                candidates = []
                for depot in [selected_port] if selected_port else available:
                    try:
                        candidates.append((route(graph,depot,[c["node_id"] for _,c,_ in load],optimize),depot))
                    except RouteError:
                        continue
                if not candidates:
                    raise RouteError("Нет порта для всех точек рейса")
                trip,depot = min(candidates,key=lambda pair:(pair[0]["length_m"],pair[1]))
                height = sum(c.get("z",0) for _,c,_ in load)
                up = height/eq.get("up_m_s",1)
                down = height/eq.get("down_m_s",1)
                handling = sum(eq.get("grab_s",0)+n*p["put_s" if receive else "pick_s"]*c["access_factor"]
                               for p,c,n in load)
                elapsed = trip["time_s"] + up + down + handling
                duration += elapsed
                totals["trips"] += 1
                totals["travel_m"] += trip["length_m"]
                totals["horizontal_s"] += trip["time_s"]
                totals["up_s"] += up
                totals["down_s"] += down
                totals["handling_s"] += handling
                if not receive:
                    routes.append(dict(order_id=event["id"],trip=number,trip_count=len(loads),
                                       cells=[c["id"] for _,c,_ in load],port_id=depot,up_s=up,down_s=down,
                                       handling_s=handling,total_s=elapsed,**trip))
            totals["receiving_s" if receive else "picking_s"] += duration
            jobs.append((event.get("timestamp",""),not receive,duration,{l["sku"] for l in lines}))
    totals["total_s"] = totals["receiving_s"] + totals["picking_s"]
    return dict(**totals,routes=routes,jobs=jobs)


def inventory(products, history, start, end):
    """Проверка с начала истории, затем срез на границах недели."""
    from .comparison import event_date
    catalog = {p["sku"]:p for p in products["products"]}
    if not any("initial_stock" in p for p in catalog.values()):
        return {}
    stock = {k:p.get("initial_stock") for k,p in catalog.items()}
    for k,n in stock.items():
        if type(n) is not int or not 0 <= n <= catalog[k]["max_stock"]:
            raise RouteError(f"Недопустимый начальный остаток {k}")
    rows = {k:dict(opening=n,received=0,issued=0) for k,n in stock.items()}
    events = [(e["timestamp"],kind,i,e) for kind,key in enumerate(("receipts","orders"))
              for i,e in enumerate(history[key])]
    from datetime import datetime
    for stamp,kind,_,e in sorted(events,key=lambda x:(datetime.fromisoformat(x[0]),x[1],x[2])):
        day = event_date(stamp)
        if day >= end:
            break
        for line in e["items"] if kind else [e]:
            k,n = line["sku"],line["qty"]
            if type(n) is not int or n<=0:
                raise RouteError("Некорректная партия")
            stock[k] += -n if kind else n
            if not 0 <= stock[k] <= catalog[k]["max_stock"]:
                raise RouteError(f"Нарушен остаток {k} в {stamp}")
            if day < start:
                rows[k]["opening"] = stock[k]
            else:
                rows[k]["issued" if kind else "received"] += n
    for k,row in rows.items():
        row["closing"] = stock[k]
        row["closing_m3"] = stock[k]*math.prod(catalog[k]["unit_size_m"])
    return rows


def schedule(jobs, mode):
    """Пакет готов к началу смены. Очереди приёмки и выдачи в порядке событий."""
    clocks = [0.] if mode == "single" else [0.,0.]
    busy = [0.]*len(clocks)
    locks = {}
    done = early = 0
    for _,pick,seconds,skus in sorted(jobs,key=lambda j:j[:2]):
        worker = int(pick) if len(clocks)>1 else 0
        start = max([clocks[worker]]+[locks.get(k,0.) for k in skus])
        finish = start + seconds
        clocks[worker] = finish
        busy[worker] += seconds
        if mode == "shared":
            locks.update(dict.fromkeys(skus,finish))
        early += int(pick and finish<=7200)
        done += int(pick and finish<=28800)
    span=max(clocks)
    return dict(elapsed_s=span,completed_2h=early,completed_8h=done,
                utilization=[v/span if span else 0 for v in busy])
