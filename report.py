"""Сводка стандартного опыта. Запуск из корня проекта."""
import csv
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from placement_engine.history import daily_order_frequency
from placement_engine.io import read_json


def report(out=Path("run")):
    result = read_json(out/"results.json")
    rows = result["results"]
    weeks = list(result["stock"])
    first = weeks[0]
    with (out/"history.csv").open(encoding="utf-8") as f:
        history = list(csv.DictReader(f))
    lines = ["# Склад с тремя ярусами · октябрь 2026", "",
             "Суммы за четыре недели. Экономия относительно суммарного времени A.", "",
             "|Вариант|Приёмка, ч|Отбор, ч|Всего, ч|Путь, км|Рейсы|Экономия, %|",
             "|---|---:|---:|---:|---:|---:|---:|"]
    base = sum(r["total_s"] for r in rows if r["strategy"]=="A")
    for mode in dict.fromkeys(r["strategy"] for r in rows):
        group = [r for r in rows if r["strategy"]==mode]
        a,b,t,d,n = [sum(r[k] for r in group) for k in
                     ("receiving_s","picking_s","total_s","travel_m","trips")]
        effect = f"{100*(base-t)/base:.2f}" if base else "—"
        lines.append(f"|{mode}|{a/3600:.3f}|{b/3600:.3f}|{t/3600:.3f}|{d/1000:.3f}|{n}|{effect}|")
    access = result["access"]
    rc = result["route_comparison"]
    old,new = [sum(r[k] for r in rc) for k in ("order_sequence_picking_m","held_karp_picking_m")]
    lines += ["",f"Одна коробка {access['sku']}, ближайший выход и возврат. От {access['min_s']:.2f} до {access['max_s']:.2f} с.",
              f"Только отбор при раскладке A. Порядок заказа даёт {old:.0f} м, Хелд — Карп даёт {new:.0f} м.",
              "", "![Время](operation_time.png)", "", "## Ошибка на одних и тех же будущих неделях", "",
              "Средняя MAE в заказах на SKU за неделю. Полная история растёт от 277 до 298 дней.", "",
              "|История, дней|B|MLP|Лес|Бустинг|","|---|---:|---:|---:|---:|"]
    fig = Figure(figsize=(8,4),layout="constrained")
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    points = []
    for days in (60,90,180,240,0):
        group = [r for r in history if (int(r["days"])==days if days else int(r["days"])>240)]
        values = [mean(float(r[key]) for r in group) for key in ("B","C","RF","GB")]
        points.append(values)
        lines.append("|"+str(days or "Полная")+"|"+"|".join(f"{v:.3f}" for v in values)+"|")
    for i,name in enumerate(("B","MLP","Лес","Бустинг")):
        ax.plot(["60","90","180","240","Полная"],[v[i] for v in points],marker="o",label=name)
    ax.set(xlabel="Длина истории, дней",ylabel="MAE, заказов на SKU")
    ax.legend()
    fig.savefig(out/"history.png",dpi=150)
    events = read_json(Path("data/orders.json"))
    day = date.fromisoformat(first)
    x = daily_order_frequency(events,list(result["stock"][first]),day-timedelta(days=28),day+timedelta(days=7))["SKU001"]
    c = next(r["expected_picks"] for r in read_json(out/first/"C/forecast.json")["forecast"] if r["sku"]=="SKU001")
    s = result["stock"][first]["SKU001"]
    lines += ["","![История](history.png)","",f"## SKU001 за неделю с {first}","",
              f"Вход MLP по дням — {x[:28]}. За последние 7 дней {sum(x[21:28])} заказов с товаром (прогноз B). "
              f"Прогноз C равен {c:.3f}, факт за следующие семь дней равен {sum(x[28:])}.",
              f"Баланс в коробках за ту же неделю — {s['opening']} + {s['received']} − {s['issued']} = {s['closing']}.",
              "", "## Одновременная готовность недельной партии · раскладка B", "",
              "Каждая строка начинается с пустых очередей. Учитываются полностью собранные заказы. Загрузка дана за период до завершения партии.","",
              "|Неделя|Режим|Длительность, ч|За 2 ч|За 8 ч|Загрузка, %|","|---|---|---:|---:|---:|---|"]
    for week in weeks:
        for mode,item in result["schedules"][week]["B"].items():
            util = " / ".join(f"{100*u:.1f}" for u in item["utilization"])
            lines.append(f"|{week}|{mode}|{item['elapsed_s']/3600:.3f}|{item['completed_2h']}|{item['completed_8h']}|{util}|")
    lines += ["","single — одна машина. separate — независимые зоны с подготовленным запасом. shared — блокировка общих SKU. "
              "Это оценка загрузки для готового пакета работ без моделирования заторов в проходах."]
    (out/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")


if __name__ == "__main__":
    report()
