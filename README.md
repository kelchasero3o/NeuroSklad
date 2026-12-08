# Интеллектуальная оптимизация складских операций

Единое учебное приложение: `placement_engine/` проверяет данные, строит прогнозы B/C и оптимизирует размещение; `warehouse_eval/` и `gui/` рассчитывают маршруты, операции, сравнение и интерфейс.

## Установка

Требуется Python 3.12. `requirements-dev.txt` устанавливает зависимости вычислительной подсистемы и GUI.

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python check_environment.py
```

### macOS / Linux

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python check_environment.py
```

## Данные и эксперимент

В `data/` лежит воспроизводимый демонстрационный набор: 30 SKU, 40 ячеек, 305 дней синтетической истории (seed `42`). Контрольные недели: `2026-10-05`, `2026-10-12`, `2026-10-19`, `2026-10-26`. Генератор записывает четыре общих входных JSON и **перезаписывает** файлы в указанном каталоге:

```powershell
python tools/generate_synthetic_data.py --out data
```

Для каждой недели создаются B (частота предыдущих 7 дней) и C (общая MLPRegressor: 28 дневных входов, один скрытый слой из 32 нейронов, прогноз на 7 дней). Для каждого C сохраняется использованная модель `mlp_model.joblib`. Обучение и статистика размещения используют только события до начала прогнозируемой недели. Оценивание ведётся по последовательным контрольным неделям: для очередного прогноза модель обучается заново и вправе использовать предыдущие уже прошедшие недели. Текущая и будущие контрольные недели в её обучение не попадают. Внутри доступной истории последние 28 дней отводятся на хронологическую валидацию; после измерения ошибки модель для прогноза обучается повторно на всей доступной истории.

Запуск полного расчёта из корня проекта в Windows PowerShell:

```powershell
python -m pytest -q
python -m warehouse_eval matrix --data data --out run/travel_matrix.json
$weeks = @("2026-10-05", "2026-10-12", "2026-10-19", "2026-10-26")
foreach ($week in $weeks) {
    python -m placement_engine --data data --matrix run/travel_matrix.json --period-start $week --out run
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
python -m warehouse_eval evaluate --data data --run run
python main.py
```

В macOS и Linux те же действия выполняются в терминале так:

```bash
python -m pytest -q
python -m warehouse_eval matrix --data data --out run/travel_matrix.json
python -m placement_engine --data data --matrix run/travel_matrix.json --period-start 2026-10-05 --out run
python -m placement_engine --data data --matrix run/travel_matrix.json --period-start 2026-10-12 --out run
python -m placement_engine --data data --matrix run/travel_matrix.json --period-start 2026-10-19 --out run
python -m placement_engine --data data --matrix run/travel_matrix.json --period-start 2026-10-26 --out run
python -m warehouse_eval evaluate --data data --run run
python main.py
```

Для проверки одной недели достаточно одного запуска `placement_engine`; итоговому сравнению нужны все четыре. GUI запускает расчёт выбранной недели и сравнивает готовые B/C. Матрицу путей строит `warehouse_eval`; оптимизатор её только читает. В таблице «Сравнение» столбец «Оценка, мс» показывает время оценки операций и маршрутов для одной стратегии, без обучения MLP и назначения ячеек; его значения зависят от компьютера.

## Проверки и структура

- `python check_environment.py` — версия Python и основные зависимости.
- `python -m pytest -q` — тесты обеих бригад.
- `placement_engine/` — валидация, история, MLP, задача линейного назначения и CLI.
- `warehouse_eval/`, `gui/`, `main.py` — маршрутизация, оценка и приложение.
- `tests/fixtures/data/` — маленький образец для регрессионных тестов; не заменять его рабочими данными.
- Поля JSON, единицы и порядок интеграции зафиксированы в `INTEGRATION.md`.
