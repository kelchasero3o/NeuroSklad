"""Контрольные расчёты пространственной модели и сквозной опыт."""
from datetime import date
from itertools import permutations
from pathlib import Path
import numpy as np
import pytest
from placement_engine.assignment import optimize_assignment
from placement_engine.io import read_json
from placement_engine.validation import validate_warehouse
from placement_engine.errors import PlacementError
from warehouse_eval.graph import WarehouseGraph, RouteError, single_trip, capacity
from warehouse_eval.operations import evaluate_operations, inventory, schedule
from warehouse_eval.comparison import evaluate

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests/fixtures/data"


def case():
    w, p, h, a = [read_json(FIX / (key+".json"))
                  for key in ("warehouse","products","orders","placement")]
    w["equipment"] = dict(capacity_kg=10, capacity_m3=1, grab_s=0, up_m_s=.5, down_m_s=.5)
    w["cells"][0].update(z=0)
    w["cells"][1].update(node_id="N1",z=2,access_factor=1)
    h["orders"] = h["orders"][:1]
    h["receipts"] = []
    return w,p,h,a


def test_access_example():
    w,p,_,_ = case()
    low,high = w["cells"]
    box = p["products"][0]
    def time(cell,d):
        return single_trip(w,box,cell,d,1,"put_s")
    assert time(high,5) == time(low,9) == 22
    assert time(high,5) > time(low,5)


def test_same_node_two_levels_and_split():
    w,p,h,a = case()
    def run():
        return evaluate_operations(w,p,h,a,WarehouseGraph(w))
    result = run()
    assert result["total_s"] == 40 + 8 + 11
    assert result["routes"][0]["visit_order"] == ["D","N1","D"]
    w["equipment"]["capacity_kg"] = 2
    assert run()["total_s"] == 80 + 8 + 11
    w["equipment"].update(capacity_kg=10,capacity_m3=.006)
    assert capacity(w,p["products"][1]) == 1
    assert run()["trips"] == 2
    w["equipment"]["capacity_m3"] = .001
    with pytest.raises(RouteError):
        run()


def test_bounds_and_unique_locations():
    w = read_json(ROOT/"data/warehouse.json")
    validate_warehouse(w)
    assert len({(c["x"],c["y"],c["z"]) for c in w["cells"]}) == 120
    w["cells"][-1]["z"] = 4
    with pytest.raises(PlacementError):
        validate_warehouse(w)


def test_stock_order_and_limits():
    _,p,h,_ = case()
    for item in p["products"]:
        item["initial_stock"] = 1
    def totals():
        return inventory(p,h,date(2026,10,5),date(2026,10,12))
    with pytest.raises(RouteError):
        totals()
    h["receipts"] = [dict(timestamp=h["orders"][0]["timestamp"],sku="P1",qty=9)]
    assert totals()["P1"]["closing"] == 8
    h["receipts"][0]["qty"] = 10
    with pytest.raises(RouteError):
        totals()


def test_locks_and_deadlines():
    jobs = [("1",False,5000,{"X"}),("2",True,4000,{"X"})]
    assert schedule(jobs,"single")["elapsed_s"] == 9000
    assert schedule(jobs,"separate")["elapsed_s"] == 5000
    assert schedule(jobs,"shared")["completed_2h"] == 0
    assert schedule(jobs,"shared")["completed_8h"] == 1
    jobs[1] = ("2",True,4000,{"Y"})
    assert schedule(jobs,"shared")["elapsed_s"] == 5000


def test_three_cargo_example():
    costs = np.array([[142,232,230],[140,200,220],[np.inf,np.inf,50]])
    _,total = optimize_assignment(costs,list("ABC"),list("123"))
    assert total == min(sum(costs[i,j] for i,j in enumerate(perm))
                        for perm in permutations(range(3))) == 392


def test_full_comparison():
    r = evaluate(ROOT/"data",ROOT/"run")
    assert len(r["results"]) == 24
    for row in r["results"]:
        assert row["total_s"] == pytest.approx(sum(row[k] for k in
            ("horizontal_s","up_s","down_s","handling_s")))
        assert r["schedules"][row["period"]][row["strategy"]]["single"]["elapsed_s"] == pytest.approx(row["total_s"])
    for variants in r["placements"].values():
        for plan in variants.values():
            assert len({a["cell_id"] for a in plan["assignments"]}) == 30
    for stock in r["stock"].values():
        for s in stock.values():
            assert s["opening"]+s["received"]-s["issued"] == s["closing"]


def test_axonometry():
    from PySide6.QtWidgets import QApplication
    from gui.window import WarehouseWindow
    app = QApplication.instance() or QApplication([])
    win = WarehouseWindow()
    try:
        win.show_results(read_json(ROOT/"run/results.json"))
        assert win.stock_table.rowCount() == 30
        win.cell_choice.setCurrentText("C120")
        win.view.setCurrentIndex(1)
        app.processEvents()
        ax = win.warehouse_chart.figure.axes[0]
        assert ax.name == "3d" and "C120" in ax.get_title()
    finally:
        win.close()


def test_box_packing():
    from placement_engine.validation import placement_pair_is_feasible
    w,p,_,_ = case()
    box = p["products"][0]
    box.update(unit_size_m=[.6,.6,.6],max_stock=2)
    cell = dict(w["cells"][0],size_m=[1,1,1])
    assert not placement_pair_is_feasible(box,cell)
