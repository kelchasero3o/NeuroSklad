"""Экспорт графиков сравнения без графической среды."""

from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure


def save_plots(results: list[dict], output: Path) -> None:
    weeks = list(dict.fromkeys(row["period"] for row in results))
    by_week = {(row["period"], row["strategy"]): row for row in results}
    colors = {"A": "#64748b", "B": "#2064d6", "C": "#21a482"}

    figure = Figure(figsize=(max(7, len(weeks) * 2), 4), layout="constrained")
    FigureCanvasAgg(figure)
    ax = figure.subplots()
    strategies = list(dict.fromkeys(r["strategy"] for r in results))
    colors.update(Random="#b76a45",Seq="#9584b9",Near="#177e89")
    width = .84/len(strategies)
    for index,strategy in enumerate(strategies):
        ax.plot(range(len(weeks)),[by_week[(week,strategy)]["total_s"] for week in weeks],
                marker="o",ms=4,label=strategy,color=colors[strategy])
    ax.set_xticks(range(len(weeks)), weeks, rotation=30, ha="right")
    ax.set_ylabel("Время операций, с")
    ax.legend()
    figure.savefig(output / "operation_time.png", dpi=150)

    figure = Figure(figsize=(max(7, len(weeks) * 2), 4), layout="constrained")
    FigureCanvasAgg(figure)
    ax = figure.subplots()
    for offset, strategy in ((-.14, "B"), (.14, "C")):
        ax.plot(range(len(weeks)),[by_week[(week,strategy)]["MAE"] for week in weeks],
                marker="o",ms=4,label=strategy,color=colors[strategy])
    ax.set_xticks(range(len(weeks)), weeks, rotation=30, ha="right")
    ax.set_ylabel("MAE, заказов на SKU")
    ax.legend()
    figure.savefig(output / "forecast_mae.png", dpi=150)
