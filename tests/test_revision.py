"""Проверки новых портов, частоты потребления и кривых малых партий."""
from pathlib import Path
from datetime import date
import math
import pytest
from placement_engine.io import read_json
from placement_engine.assignment import build_cost_matrix
from warehouse_eval.graph import WarehouseGraph,RouteError,capacity,ports,nearest_seconds,single_trip
from warehouse_eval.operations import evaluate_operations
from warehouse_eval.analysis import demand,curves,timeline
ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"tests/fixtures/data"

def setup():
    w,p,h,a=[read_json(FIX/(n+".json")) for n in ("warehouse","products","orders","placement")]
    w["receiving_nodes"]=["R","N2"]
    w["dispatch_nodes"]=["D","N1"]
    return w,p,h,a

def test_second_port_changes_route_and_explicit_port_is_respected():
    w,p,h,a=setup()
    h["receipts"]=[]
    h["orders"]=[dict(id="o",timestamp="2026-10-05T00:00:00Z",items=[dict(sku="P2",qty=1)])]
    result=evaluate_operations(w,p,h,a,WarehouseGraph(w))
    assert result["routes"][0]["port_id"]=="N1"
    assert result["travel_m"]==0
    h["orders"][0]["port_id"]="D"
    assert evaluate_operations(w,p,h,a,WarehouseGraph(w))["travel_m"]==40
    h["orders"][0]["port_id"]="R"
    with pytest.raises(RouteError):
        evaluate_operations(w,p,h,a,WarehouseGraph(w))

def test_disconnected_primary_port_uses_secondary_in_assignment_and_operations():
    w,p,h,a=setup()
    w["edges"]=[e for e in w["edges"] if e["u"] not in ("D","R") and e["v"] not in ("D","R")]
    graph=WarehouseGraph(w)
    forecast=read_json(ROOT/"tests/fixtures/run/2026-10-05/B/forecast.json")
    costs,_,_=build_cost_matrix(w,p,h,forecast,h,date(2026,10,5),graph.matrix())
    assert all(math.isfinite(v) for row in costs for v in row)
    assert evaluate_operations(w,p,h,a,graph)["total_s"]>0

def test_frequency_distinguishes_order_units_and_duplicates():
    history=dict(receipts=[],orders=[
      dict(timestamp="2026-10-05T00:00:00Z",items=[dict(sku="X",qty=3),dict(sku="X",qty=2)]),
      dict(timestamp="2026-10-11T00:00:00Z",items=[dict(sku="X",qty=1)]),
      dict(timestamp="2026-10-12T00:00:00Z",items=[dict(sku="X",qty=50)])])
    row=demand(history,"X",date(2026,10,5),1)[0]
    assert row["orders"]==2 and row["units"]==6 and row["per_day"]==2/7

def test_curves_follow_models_and_have_nonuniform_growth():
    w=read_json(ROOT/"data/warehouse.json")
    p=read_json(ROOT/"data/products.json")["products"][0]
    graph=WarehouseGraph(w)
    from warehouse_eval.analysis import week_placements,NEAR_CONTROL,RANDOM_CONTROL
    placements=week_placements(ROOT/"run",date(2026,10,5))
    data=curves(w,p,graph,placements,p["sku"])
    assert [row["strategy"] for row in data]==["A","Seq","Random","Near","B","C"]
    limit=capacity(w,p)
    for row in data:
        assert row["boxes"]==list(range(1,p["max_stock"]+1))
        c=next(c for c in w["cells"] if c["id"]==row["cell"])
        assert row["cell"]==placements[row["strategy"]][p["sku"]]
        assert all(b>a for a,b in zip(row["time_s"],row["time_s"][1:]))
        if row["strategy"]=="Near":
            assert row["time_s"][0]==pytest.approx(single_trip(w,p,c,nearest_seconds(graph,ports(w),c["node_id"]),1,"pick_s"))
            steps=[b-a for a,b in zip(row["time_s"],row["time_s"][1:])]
            assert max(steps)/min(steps)>2
            continue
        if row["strategy"]=="Random":
            continue
        assert row["time_s"][0]==pytest.approx(single_trip(w,p,c,nearest_seconds(graph,ports(w),c["node_id"]),1,"pick_s"))
        # Внутри рейса шаг постоянный, но на границе вместимости есть скачок.
        normal=row["time_s"][1]-row["time_s"][0]
        jump=row["time_s"][limit]-row["time_s"][limit-1]
        assert jump>normal*2
        assert row["trips"][limit-1]==1 and row["trips"][limit]==2
    random_row=next(row for row in data if row["strategy"]=="Random")
    other_rows=[row for row in data if row["strategy"]!="Random"]
    for i in range(len(random_row["time_s"])):
        assert random_row["time_s"][i]>max(row["time_s"][i] for row in other_rows)
    steps=[b-a for a,b in zip(random_row["time_s"],random_row["time_s"][1:])]
    assert max(steps)/min(steps)>2
    assert len({round(row["time_s"][-1],6) for row in data})>1
def test_four_distinct_ports_are_validated():
    from placement_engine.validation import validate_warehouse
    from placement_engine.errors import PlacementError
    w=read_json(ROOT/"data/warehouse.json")
    validate_warehouse(w)
    assert len(set(ports(w)+ports(w,True)))==4
    w["dispatch_nodes"]=[w["dispatch_node"],"unknown"]
    with pytest.raises(PlacementError):
        validate_warehouse(w)

def test_time_dependent_assignment_is_optimal_on_common_cost_matrix():
    w=read_json(ROOT/"data/warehouse.json")
    p=read_json(ROOT/"data/products.json")
    h=read_json(ROOT/"data/orders.json")
    rows=timeline(w,p,h,ROOT/"run","SKU001",WarehouseGraph(w))
    periods=sorted({r["period"] for r in rows})
    assert len(periods)==4
    for period in periods:
        values={r["strategy"]:r["objective_s"] for r in rows if r["period"]==period}
        assert values["C"]<=values["B"]+1e-8
