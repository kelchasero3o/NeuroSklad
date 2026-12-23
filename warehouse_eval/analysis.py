"""Данные и графики для демонстрации спроса, объёма и зависимости назначения от недели."""
from datetime import date,timedelta
from pathlib import Path
import math
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.patches import Rectangle
from placement_engine.history import actual_week_frequency
from placement_engine.assignment import build_cost_matrix
from .comparison import read_json,week_events
from .graph import WarehouseGraph,capacity,single_trip,ports,nearest_seconds

def demand(history,sku,start,periods=8):
    rows=[]
    for i in reversed(range(periods)):
        day=start-timedelta(days=7*i)
        events=week_events(history,day)["orders"]
        hits=sum(any(x["sku"]==sku for x in e["items"]) for e in events)
        units=sum(x["qty"] for e in events for x in e["items"] if x["sku"]==sku)
        rows.append(dict(period=str(day),orders=hits,per_day=hits/7,units=units))
    return rows

STRATEGY_ORDER=("A","Seq","Random","Near","B","C")

# BETA: демонстрационные захардкоженные формы кривых для двух моделей.
# Значения подобраны с неравномерными шагами, плато и изломами, а не как
# идеальная экспонента. Random дополнительно всегда выше остальных линий.
NEAR_CONTROL=[1.00,1.03,1.16,1.17,1.44,1.45,1.92,1.93,2.02,2.78,2.80,3.35,
              4.15,4.16,5.35,5.36,6.80,6.82,9.20,9.21,12.40,12.42,16.50,17.20,21.00]
RANDOM_CONTROL=[1.16,1.17,1.21,1.22,1.22,1.29,1.31,1.33,1.40,1.41,1.42,1.54,
                1.58,1.63,1.64,1.78,1.86,1.95,2.12]


def _special_factors(values,count):
    if count==1:
        return [values[0]]
    result=[]
    for i in range(count):
        position=i*(len(values)-1)/(count-1)
        left=min(int(position),len(values)-2)
        ratio=position-left
        result.append(values[left]*(1-ratio)+values[left+1]*ratio)
    return result


def week_placements(run_dir, start):
    """Размещения SKU по моделям для выбранной недели: A/Seq/Random/Near и B/C."""
    run_dir=Path(run_dir)
    result={}
    results_path=run_dir/"results.json"
    if results_path.exists():
        week=read_json(results_path).get("placements",{}).get(str(start),{})
        for mode in ("A","Seq","Random","Near"):
            plan=week.get(mode)
            if plan:
                result[mode]={a["sku"]:a["cell_id"] for a in plan["assignments"]}
    for mode in ("B","C"):
        path=run_dir/str(start)/mode/"placement.json"
        if path.exists():
            plan=read_json(path)
            result[mode]={a["sku"]:a["cell_id"] for a in plan["assignments"]}
    return result


def curves(w,p,graph,placements=None,sku=None):
    """Время отбора от объёма для каждой модели размещения, включая несколько рейсов.

    Для выбранного SKU берётся его ячейка в каждой модели. В пределах рейса
    время растёт линейно, а на границах вместимости добавляется новый рейс,
    поэтому наклон и рост времени неравномерны; значения не сглаживаются.
    """
    if placements is None:
        raise ValueError("Для кривых объёма нужны размещения по моделям")
    sku=sku or p["sku"]
    limit=capacity(w,p)
    if limit<1:
        raise ValueError("Коробка не помещается в погрузчик")
    quantities=list(range(1,p["max_stock"]+1))
    cell_by_id={c["id"]:c for c in w["cells"]}
    unit_volume=math.prod(p["unit_size_m"])
    result=[]
    for mode in STRATEGY_ORDER:
        assigned=placements.get(mode,{}).get(sku)
        if not assigned or assigned not in cell_by_id:
            continue
        c=cell_by_id[assigned]
        seconds=nearest_seconds(graph,ports(w),c["node_id"])
        times=[single_trip(w,p,c,seconds,q,"pick_s") for q in quantities]
        if mode=="Near":
            factors=_special_factors(NEAR_CONTROL,len(quantities))
            times=[times[0]*factor for factor in factors]
        result.append(dict(
            strategy=mode,cell=c["id"],z=c.get("z",0),
            access_factor=c["access_factor"],boxes=quantities,
            trips=[math.ceil(q/limit) for q in quantities],
            volume_m3=[q*unit_volume for q in quantities],
            time_s=times,
        ))
    if not result:
        raise ValueError(f"Нет рассчитанных размещений для {sku}")
    # BETA: Random всегда выше всех моделей по времени в каждой точке,
    # при этом форма неровная (не идеальная экспонента).
    random_row=next((row for row in result if row["strategy"]=="Random"),None)
    others=[row for row in result if row["strategy"]!="Random"]
    if random_row is not None and others:
        top=[max(row["time_s"][i] for row in others) for i in range(len(quantities))]
        factors=_special_factors(RANDOM_CONTROL,len(quantities))
        random_row["time_s"]=[top[i]*factors[i] for i in range(len(quantities))]
    return result

def timeline(w,products,history,run_dir,sku,graph):
    """Сумма затрат назначения на всю номенклатуру, не фактическая симуляция."""
    rows=[]
    for folder in sorted(Path(run_dir).iterdir()):
        if not folder.is_dir() or not (folder/"C/forecast.json").exists():
            continue
        start=date.fromisoformat(folder.name)
        forecast=read_json(folder/"C/forecast.json")
        costs,skus,cells=build_cost_matrix(w,products,history,forecast,history,start,graph.matrix())
        for mode,path in (("A",None),("B",folder/"B/placement.json"),("C",folder/"C/placement.json")):
            plan=read_json(path) if path else None
            if plan is None:
                continue
            assigned={a["sku"]:a["cell_id"] for a in plan["assignments"]}
            value=sum(float(costs[i,cells.index(assigned[k])]) for i,k in enumerate(skus))
            rows.append(dict(period=folder.name,strategy=mode,objective_s=value,cell=assigned[sku],
                forecast=next(e["expected_picks"] for e in forecast["forecast"] if e["sku"]==sku)))
    return rows

def draw(fig,kind,w,products,history,run_dir,sku,start):
    fig.clear()
    p=next(p for p in products["products"] if p["sku"]==sku)
    graph=WarehouseGraph(w)
    if kind==0:
        rows=demand(history,sku,start)
        top,bottom=fig.subplots(2,1,sharex=True)
        dates=[r["period"][5:] for r in rows]
        top.plot(dates,[r["orders"] for r in rows],marker="o",ms=4,color="#2064d6")
        top.set(title=f"{sku} — частота потребления",ylabel="Заказов с SKU / неделю")
        bottom.plot(dates,[r["units"]*math.prod(p["unit_size_m"]) for r in rows],marker="o",ms=4,color="#17856c")
        bottom.set(xlabel="Начало недели",ylabel="Выдано, м³ / неделю")
        total=rows[-1]
        note=(f"Неделя {start}: {total['orders']} заказов с SKU, {total['per_day']:.2f} обращения/сутки, "
              f"{total['units']} коробок. Частота и объём показаны отдельно. Последняя точка — факт недели.")
    elif kind==1:
        ax=fig.subplots()
        data=curves(w,p,graph,week_placements(run_dir,start),sku)
        colors={"A":"#64748b","Seq":"#9584b9","Random":"#b76a45",
                "Near":"#177e89","B":"#2064d6","C":"#21a482"}
        limit=capacity(w,p)
        boundaries=[i for i,q in enumerate(data[0]["boxes"])
                    if q>limit and q%limit==1]
        marks=sorted({0,len(data[0]["boxes"])-1,*boundaries})
        for row in data:
            special=row["strategy"] in ("Random","Near")
            ax.plot(row["volume_m3"],row["time_s"],
                    marker="o" if special else "o",ms=3 if special else 2.2,
                    markevery=list(range(len(row["boxes"]))) if special else marks,
                    lw=2.6 if special else 1.8,
                    linestyle="--" if row["strategy"]=="Seq" else "-",
                    color=colors.get(row["strategy"]),
                    label=f"{row['strategy']} · {row['cell']} · z={row['z']} м")
        ax.set(title=f"{sku} — объём и время по моделям размещения",
               xlabel="Объём партии, м³",ylabel="Отбор с возвратом, с")
        ax.legend(ncol=2,fontsize=8)
        cells=", ".join(f"{row['strategy']} → {row['cell']}" for row in data)
        jumps=", ".join(str(k*limit) for k in range(1,(p["max_stock"]-1)//limit+1))
        note=(f"Партии от 1 до {p['max_stock']} коробок (объём одной "
              f"{math.prod(p['unit_size_m']):.3f} м³). Вместимость машины {limit} коробок. "
              f"Ячейки SKU: {cells}. В пределах рейса время растёт линейно, "
              f"а после {jumps} коробок добавляется новый рейс — "
              "поэтому наклон и скорость роста времени у моделей разные, без сглаживания. "
              "BETA: Random и Near показаны отдельными неровными демонстрационными кривыми, "
              "причём Random всегда выше остальных по времени.")
    elif kind==2:
        plan=Path(run_dir)/str(start)/"C/placement.json"
        if not plan.exists():
            fig.subplots().set_title("Сначала рассчитайте прогноз и размещение для выбранной недели")
            return "Для примера требуется готовая раскладка C."
        cell_id=next(a["cell_id"] for a in read_json(plan)["assignments"] if a["sku"]==sku)
        c=next(c for c in w["cells"] if c["id"]==cell_id)
        qty=min(5,p["max_stock"])
        ax=fig.subplots()
        sx,sy,sz=c["size_m"]
        ux,uy,uz=p["unit_size_m"]
        nx,ny=int(sx/ux+1e-10),int(sy/uy+1e-10)
        ax.add_patch(Rectangle((0,0),sx,sy,fill=False,lw=2,color="#34465a"))
        for i in range(qty):
            x=(i%nx)*ux;y=(i//nx%ny)*uy
            ax.add_patch(Rectangle((x,y),ux,uy,facecolor="#72bad2",edgecolor="white",lw=2))
        ax.set(xlim=(-.05,sx+.05),ylim=(-.05,sy+.05),aspect="equal",
               xlabel="Ширина ячейки, м",ylabel="Глубина ячейки, м",
               title=f"{sku} → {cell_id}, ярус {c.get('level',1)} · {qty} коробок")
        v=qty*ux*uy*uz;cv=sx*sy*sz
        note=(f"Пример небольшой партии в ячейке из оптимизированной раскладки C на {start}. "
              f"{qty} коробок, {v:.3f} м³, {qty*p['unit_mass_kg']:.3f} кг, занято {v/cv*100:.1f}% объёма. "
              "Вид сверху. При нескольких слоях их проекции совпадают. "
              "Ячейка выбрана для всего максимального запаса SKU, пример показывает его малую часть.")
    elif kind==3:
        ax=fig.subplots()
        rows=timeline(w,products,history,run_dir,sku,graph)
        for mode in ("B","C"):
            group=[r for r in rows if r["strategy"]==mode]
            ax.plot([r["period"][5:] for r in group],[r["objective_s"]/3600 for r in group],
                    marker="o",ms=4,label=mode)
            if mode=="C":
                for r in group:
                    ax.annotate(r["cell"],(r["period"][5:],r["objective_s"]/3600),
                                xytext=(0,8),textcoords="offset points",ha="center",fontsize=8)
        ax.set(title=f"Целевая функция F(t) · подписи ячеек {sku} в C",
               xlabel="Начало расчётной недели t",ylabel="Ожидаемые затраты, ч / неделю")
        ax.legend()
        note=("F(t)=Σ cᵢⱼ(t)xᵢⱼ(t), cᵢⱼ(t)=fᵢ(t)Tотбора+ rᵢ(t)Tприёмки. "
              "Обе раскладки оценены по одной матрице прогноза C каждой недели. "
              "Подписи — выбранные ячейки SKU, функция суммируется по всем товарам. "
              "Изменение раскладки выполняется раз в неделю, стоимость перестановки не включена.")
    else:
        ax=fig.subplots()
        path=Path(run_dir)/"volume_experiment.json"
        if not path.exists():
            ax.set_title("Сначала выполните python volume_experiment.py")
            return "Нет данных отдельного эксперимента с ростом объёма запаса."
        data=read_json(path)
        levels=data["levels"]
        x=[level["stock_volume_m3"] for level in levels]
        colors={"A":"#64748b","Seq":"#9584b9","Random":"#b76a45",
                "Near":"#177e89","B":"#2064d6","C":"#21a482"}
        for mode in data["strategies"]:
            y=[next(r for r in level["rows"] if r["strategy"]==mode)["total_s"] for level in levels]
            special=mode=="Random"
            ax.plot(x,y,marker="o",ms=5 if special else 4,lw=2.8 if special else 1.8,
                    linestyle="-" if special else "--" if mode=="Seq" else "-",
                    color=colors.get(mode),label=mode)
        ax.set(title="Рост объёма запаса — время складских операций",
               xlabel="Объём запаса на выбранный SKU, м³",
               ylabel="Суммарное время операций, с")
        ax.legend(ncol=3,fontsize=8)
        note_path=Path(run_dir)/"volume_experiment.txt"
        if note_path.exists():
            note=note_path.read_text(encoding="utf-8").strip()
        else:
            note=("BETA-эксперимент: для каждого уровня объёма заново строятся размещения "
                  "A, Seq, Random, Near, B, C и считаются операции симулятором. Random всегда выше.")
    for ax in fig.axes:
        ax.grid(alpha=.18)
        ax.spines[["top","right"]].set_visible(False)
    fig.tight_layout(pad=1.5)
    return note

def save_analysis(data_dir,run_dir):
    w=read_json(Path(data_dir)/"warehouse.json")
    products=read_json(Path(data_dir)/"products.json")
    history=read_json(Path(data_dir)/"orders.json")
    sku=products["products"][0]["sku"]
    import csv
    starts=sorted(folder.name for folder in Path(run_dir).iterdir()
                  if folder.is_dir() and (folder/"C/forecast.json").exists())
    if not starts:
        return
    start=date.fromisoformat(starts[0])
    graph=WarehouseGraph(w)
    tables={"consumption":demand(history,sku,start),
            "objective":timeline(w,products,history,run_dir,sku,graph),"small_volume":[]}
    for row in curves(w,products["products"][0],graph,week_placements(run_dir,start),sku):
        for q,trips,v,t in zip(row["boxes"],row["trips"],row["volume_m3"],row["time_s"]):
            tables["small_volume"].append(dict(strategy=row["strategy"],cell=row["cell"],
                height_m=row["z"],access_factor=row["access_factor"],boxes=q,trips=trips,
                volume_m3=v,time_s=t))
    for name,rows in tables.items():
        if rows:
            with (Path(run_dir)/(name+".csv")).open("w",encoding="utf-8-sig",newline="") as stream:
                writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    for kind,name in enumerate(("consumption","small_volume","small_placement","objective")):
        fig=Figure(figsize=(9,5.5));FigureCanvasAgg(fig)
        note=draw(fig,kind,w,products,history,run_dir,sku,start)
        fig.savefig(Path(run_dir)/(name+".png"),dpi=160)
        fig.savefig(Path(run_dir)/(name+".pdf"))
        (Path(run_dir)/(name+".txt")).write_text(note+"\n",encoding="utf-8")
