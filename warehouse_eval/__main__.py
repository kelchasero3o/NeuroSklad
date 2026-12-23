"""Консольные команды матрицы и сравнения стратегий."""

import argparse
import json
import sys
from pathlib import Path

from .graph import RouteError, WarehouseGraph
from .comparison import evaluate, export, read_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Оценка складских маршрутов")
    commands = parser.add_subparsers(dest="command", required=True)
    matrix = commands.add_parser("matrix", help="Рассчитать кратчайшие пути")
    matrix.add_argument("--data", type=Path, required=True, help="Каталог входных JSON")
    matrix.add_argument("--out", type=Path, required=True, help="Файл travel_matrix.json")
    comparison = commands.add_parser("evaluate", help="Сравнить A/B/C на контрольных неделях")
    comparison.add_argument("--data", type=Path, required=True, help="Каталог входных JSON")
    comparison.add_argument("--run", type=Path, required=True, help="Каталог недель B/C и итоговых файлов")
    args = parser.parse_args(argv)
    try:
        if args.command == "matrix":
            result = WarehouseGraph(read_json(args.data / "warehouse.json")).matrix()
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Матрица записана: {args.out} ({len(result['node_ids'])} узлов)")
        else:
            result = evaluate(args.data, args.run)
            export(result, args.run, args.data)
            print(f"Оценено {len(result['route_comparison'])} недель; результаты: {args.run / 'results.json'}, {args.run / 'summary.csv'}")
    except (OSError, ValueError, KeyError, TypeError, RouteError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
