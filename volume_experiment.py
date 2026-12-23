"""Запуск BETA-эксперимента с ростом объёма запаса и пересчётом размещения."""
from pathlib import Path

from warehouse_eval.volume_experiment import run_experiment


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    result = run_experiment(root / "data", root / "run", root / "run")
    print(f"Уровней объёма: {len(result['levels'])}; SKU: "
          + ", ".join(item["sku"] for item in result["selected_skus"]))
    print("Сохранено: run/volume_experiment.json, .csv, .png, .pdf, .txt")
