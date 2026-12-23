"""Воспроизведение четырёх недель и отдельный опыт с глубиной истории."""
from datetime import date,timedelta
from pathlib import Path
import csv
import numpy as np
from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
from placement_engine.cli import prepare_period
from placement_engine.history import daily_order_frequency, training_arrays, latest_inputs, event_day
from placement_engine.forecasting import fit_mlp,make_forecasts
from placement_engine.synthetic import default_control_weeks
from placement_engine.io import read_json,write_json
from warehouse_eval.comparison import evaluate,export,forecast_mae,week_events
from warehouse_eval.graph import WarehouseGraph


def study(history,products,start,days):
    first=start-timedelta(days=days)
    skus=[p["sku"] for p in products["products"]]
    series=daily_order_frequency(history,skus,first,start)
    x,y,v,t=training_arrays(series,skus,first,start)
    model,val=fit_mlp(series,skus,first,start)
    b,c=make_forecasts(series,skus,first,start,model)
    actual=week_events(history,start)["orders"]
    row=dict(period=str(start),days=days,sku=len(skus),train_windows=len(x),
             valid_windows=len(v),test_windows=len(skus),validation_mae=val,
             B=forecast_mae(b,products,actual,start),C=forecast_mae(c,products,actual,start))
    boundary=start-timedelta(days=min(28,days-35))
    for label,a,z in (("train",first,boundary),("valid",boundary,start),("test",start,start+timedelta(days=7))):
        row[label+"_days"]=(z-a).days
        for key in ("orders","receipts"):
            row[label+"_"+key]=sum(a<=event_day(e)<z for e in history[key])
    for key,reg in (("RF",RandomForestRegressor(n_estimators=40,random_state=42)),
                    ("GB",GradientBoostingRegressor(n_estimators=40,random_state=42))):
        reg.fit(np.vstack([x,v]),np.r_[y,t])
        predictions=reg.predict(latest_inputs(series,skus,first,start))
        forecast={"forecast":[dict(e,expected_picks=max(0.,float(pred))) for e,pred in zip(c["forecast"],predictions)]}
        row[key]=forecast_mae(forecast,products,actual,start)
    return row


if __name__=="__main__":
    data,out=Path("data"),Path("run")
    matrix=out/"travel_matrix.json"
    write_json(matrix,WarehouseGraph(read_json(data/"warehouse.json")).matrix())
    for week in default_control_weeks():
        print(prepare_period(data,matrix,week,out),flush=True)
    result=evaluate(data,out)
    export(result,out)
    print(len(result["results"]),len(result["routes"]),flush=True)
    history=read_json(data/"orders.json")
    products=read_json(data/"products.json")
    with (out/"history.csv").open("w",encoding="utf-8",newline="") as stream:
        writer=None
        for week in default_control_weeks():
            start=date.fromisoformat(week)
            for days in (60,90,180,240,(start-date(2026,1,1)).days):
                row=study(history,products,start,days)
                if writer is None:
                    writer=csv.DictWriter(stream,fieldnames=row)
                    writer.writeheader()
                writer.writerow(row)
                stream.flush()
                print(week,days,row["C"],flush=True)

    from report import report
    report(out)
    from warehouse_eval.analysis import save_analysis
    save_analysis(data,out)
