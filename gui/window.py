"""Окно склада: данные, маршруты, прогнозы и сравнение."""

import importlib.util
import sys
from pathlib import Path

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QDate, QProcess, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QFileDialog, QHBoxLayout, QLabel, QMainWindow,
    QMessageBox, QPushButton, QTabWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from warehouse_eval.comparison import evaluate, export, read_json


ROOT = Path(__file__).resolve().parents[1]


class EvaluationWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, data_dir: Path, run_dir: Path, parent=None):
        super().__init__(parent)
        self.data_dir, self.run_dir = data_dir, run_dir

    def run(self):
        try:
            result = evaluate(self.data_dir, self.run_dir)
            export(result, self.run_dir)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.failed.emit(str(exc))
        else:
            self.completed.emit(result)


def table(headers: list[str]) -> QTableWidget:
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setAlternatingRowColors(True)
    widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    widget.horizontalHeader().setStretchLastSection(True)
    return widget


def fill(widget: QTableWidget, rows: list[list]) -> None:
    widget.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column, value in enumerate(row):
            widget.setItem(row_index, column, QTableWidgetItem("—" if value is None else str(value)))
    widget.resizeColumnsToContents()


class WarehouseWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.data_dir = ROOT / "data"
        self.run_dir = ROOT / "run"
        self.warehouse = None
        self.result = None
        self.worker = None
        self.process = None
        self.process_stage = ""
        self.setWindowTitle("Складская логистика")
        self.resize(1250, 820)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        controls = QHBoxLayout()
        self.data_button = QPushButton("Входные данные…")
        self.run_button = QPushButton("Каталог запусков…")
        self.external_button = QPushButton("Прогноз и размещение")
        self.evaluate_button = QPushButton("Сравнить A/B/C")
        self.period = QDateEdit(QDate(2026, 10, 5))
        self.period.setCalendarPopup(True)
        self.period.setDisplayFormat("yyyy-MM-dd")
        for widget in (self.data_button, self.run_button, QLabel("Неделя:"), self.period,
                       self.external_button, self.evaluate_button):
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)

        self.location = QLabel()
        layout.addWidget(self.location)
        self.tabs = QTabWidget()
        self.tabs.tabBar().setExpanding(True)
        self.tabs.tabBar().setUsesScrollButtons(False)
        layout.addWidget(self.tabs)
        self._build_tabs()
        self.status = QLabel("Готово")
        layout.addWidget(self.status)
        self.setCentralWidget(central)

        self.data_button.clicked.connect(self.choose_data)
        self.run_button.clicked.connect(self.choose_run)
        self.external_button.clicked.connect(self.start_external)
        self.evaluate_button.clicked.connect(self.start_evaluation)
        self.period.dateChanged.connect(self.load_forecasts)
        self.route_choice.currentIndexChanged.connect(self.draw_warehouse)
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #f5f7fb; color: #17243b; font-size: 13px; }
            QPushButton { background: #2064d6; color: white; border: 0; border-radius: 7px;
                          padding: 9px 13px; font-weight: 600; }
            QPushButton:hover { background: #174ca6; }
            QPushButton:disabled { background: #aab8cf; }
            QTabWidget::pane { border: 1px solid #dce3ee; background: white; }
            QTabBar::tab { background: #e8edf5; padding: 11px 18px; margin-right: 3px; }
            QTabBar::tab:selected { background: white; color: #1558bd; font-weight: 700; }
            QTableWidget { background: white; alternate-background-color: #f4f7fc;
                           gridline-color: #e7ecf4; }
            QHeaderView::section { background: #e8edf5; padding: 7px; border: 0; }
        """)
        self.load_data()

    def _build_tabs(self):
        warehouse_page = QWidget()
        warehouse_layout = QVBoxLayout(warehouse_page)
        selector = QHBoxLayout()
        selector.addWidget(QLabel("Маршрут заказа:"))
        self.route_choice = QComboBox()
        selector.addWidget(self.route_choice)
        selector.addStretch()
        warehouse_layout.addLayout(selector)
        self.warehouse_chart = FigureCanvasQTAgg(Figure(figsize=(8, 5)))
        warehouse_layout.addWidget(self.warehouse_chart)
        self.tabs.addTab(warehouse_page, "Склад")

        products_page = QWidget()
        products_layout = QVBoxLayout(products_page)
        products_layout.addWidget(QLabel("Товары"))
        self.products_table = table(["SKU", "Название", "Масса, кг", "Отбор, с", "Размещение, с"])
        products_layout.addWidget(self.products_table)
        products_layout.addWidget(QLabel("Заказы"))
        self.orders_table = table(["Заказ", "Дата UTC", "Позиции"])
        products_layout.addWidget(self.orders_table)
        self.tabs.addTab(products_page, "Товары и заказы")

        forecasts_page = QWidget()
        forecasts_layout = QVBoxLayout(forecasts_page)
        self.forecast_table = table(["Неделя", "Стратегия", "SKU", "Ячейка", "Прогноз отборов"])
        forecasts_layout.addWidget(self.forecast_table)
        self.forecast_chart = FigureCanvasQTAgg(Figure(figsize=(8, 3)))
        forecasts_layout.addWidget(self.forecast_chart)
        self.tabs.addTab(forecasts_page, "Прогноз и размещение")

        comparison_page = QWidget()
        comparison_layout = QVBoxLayout(comparison_page)
        self.results_table = table(["Неделя", "Стратегия", "Приёмка, с", "Отбор, с",
                                    "Всего, с", "Путь, м", "MAE", "Эффект, %", "Оценка, мс"])
        comparison_layout.addWidget(self.results_table)
        self.comparison_chart = FigureCanvasQTAgg(Figure(figsize=(8, 4)))
        comparison_layout.addWidget(self.comparison_chart)
        self.tabs.addTab(comparison_page, "Сравнение")

    def choose_data(self):
        selected = QFileDialog.getExistingDirectory(self, "Каталог входных данных", str(self.data_dir))
        if selected:
            self.data_dir = Path(selected)
            self.load_data()

    def choose_run(self):
        selected = QFileDialog.getExistingDirectory(self, "Каталог запусков B/C", str(self.run_dir.parent))
        if selected:
            self.run_dir = Path(selected)
            self.load_data()

    def load_data(self):
        self.location.setText(f"Данные: {self.data_dir}     Запуски: {self.run_dir}")
        try:
            self.warehouse = read_json(self.data_dir / "warehouse.json")
            products = read_json(self.data_dir / "products.json")
            orders = read_json(self.data_dir / "orders.json")
            fill(self.products_table, [[p["sku"], p["name"], p["unit_mass_kg"], p["pick_s"], p["put_s"]]
                                       for p in products["products"]])
            fill(self.orders_table, [[o["id"], o["timestamp"],
                                      ", ".join(f"{i['sku']} × {i['qty']}" for i in o["items"])]
                                     for o in orders["orders"]])
            self.load_forecasts()
            self.draw_warehouse()
            self.status.setText("Данные загружены")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.status.setText(f"Ошибка данных: {exc}")

    def load_forecasts(self):
        rows = []
        for week in sorted(self.run_dir.iterdir()) if self.run_dir.is_dir() else []:
            if not week.is_dir():
                continue
            for strategy in ("B", "C"):
                folder = week / strategy
                placement = read_json(folder / "placement.json")
                forecast = read_json(folder / "forecast.json")
                assigned = {a["sku"]: a["cell_id"] for a in placement["assignments"]}
                rows.extend([week.name, strategy, f["sku"], assigned.get(f["sku"]), f["expected_picks"]]
                            for f in forecast["forecast"])
        fill(self.forecast_table, rows)
        fig = self.forecast_chart.figure
        fig.clear()
        ax = fig.add_subplot(111)
        selected = self.period.date().toString("yyyy-MM-dd")
        if any(row[0] == selected for row in rows):
            values = {(r[1], r[2]): r[4] for r in rows if r[0] == selected}
            skus = sorted({sku for _, sku in values})
            positions = range(len(skus))
            ax.bar([i - .2 for i in positions], [values.get(("B", sku), 0) for sku in skus],
                   width=.4, label="B", color="#2064d6")
            ax.bar([i + .2 for i in positions], [values.get(("C", sku), 0) for sku in skus],
                   width=.4, label="C", color="#21a482")
            ax.set_xticks(list(positions), skus, rotation=45, ha="right")
            ax.set_title(f"Прогноз отборов на неделю {selected}")
            ax.legend()
        else:
            ax.set_title(f"Для недели {selected} прогноз ещё не рассчитан")
        ax.set_ylabel("Ожидаемое число заказов")
        fig.tight_layout()
        self.forecast_chart.draw()

    def draw_warehouse(self, _index=None):
        if self.warehouse is None:
            return
        fig = self.warehouse_chart.figure
        fig.clear()
        ax = fig.add_subplot(111)
        nodes = {n["id"]: (n["x"], n["y"]) for n in self.warehouse["nodes"]}
        for edge in self.warehouse["edges"]:
            a, b = nodes[edge["u"]], nodes[edge["v"]]
            ax.plot([a[0], b[0]], [a[1], b[1]], color="#bdcbe0", linewidth=3, zorder=1)
        chosen = self.route_choice.currentData()
        if chosen:
            for u, v in zip(chosen["path_nodes"], chosen["path_nodes"][1:]):
                a, b = nodes[u], nodes[v]
                ax.plot([a[0], b[0]], [a[1], b[1]], color="#f07a34", linewidth=5, alpha=.7, zorder=2)
            ax.set_title(f"{chosen['order_id']}: {chosen['length_m']:g} м, {chosen['time_s']:g} с")
        cells = {}
        for cell in self.warehouse["cells"]:
            cells.setdefault(cell["node_id"], []).append(cell["id"])
        for node, (x, y) in nodes.items():
            ax.scatter(x, y, s=230, color="#2064d6", edgecolor="white", linewidth=2, zorder=3)
            label = node + ("\n" + ", ".join(cells[node]) if node in cells else "")
            ax.annotate(label, (x, y), xytext=(0, 8), textcoords="offset points",
                        ha="center", va="bottom", fontsize=8, linespacing=.9)
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(alpha=.15)
        ax.set_xlabel("x, м")
        ax.set_ylabel("y, м")
        fig.tight_layout()
        self.warehouse_chart.draw()

    def start_evaluation(self):
        if self.worker and self.worker.isRunning():
            return
        self.evaluate_button.setEnabled(False)
        self.status.setText("Считаем контрольные недели…")
        self.worker = EvaluationWorker(self.data_dir, self.run_dir, self)
        self.worker.completed.connect(self.show_results)
        self.worker.failed.connect(self.show_error)
        self.worker.finished.connect(lambda: self.evaluate_button.setEnabled(True))
        self.worker.start()

    def show_results(self, result):
        self.result = result
        rows = result["results"]
        fill(self.results_table, [
            [r["period"], r["strategy"], f"{r['receiving_s']:.2f}", f"{r['picking_s']:.2f}",
             f"{r['total_s']:.2f}", f"{r['travel_m']:.2f}",
             None if r["MAE"] is None else f"{r['MAE']:.3f}",
             None if r["improvement_percent"] is None else f"{r['improvement_percent']:.2f}",
             f"{r['runtime_ms']:.3f}"] for r in rows
        ])
        fig = self.comparison_chart.figure
        fig.clear()
        ax = fig.add_subplot(111)
        labels = [f"{r['period']} / {r['strategy']}" for r in rows]
        ax.bar(labels, [r["total_s"] for r in rows], color=["#64748b" if r["strategy"] == "A" else
               "#2064d6" if r["strategy"] == "B" else "#21a482" for r in rows])
        ax.set_ylabel("Общее время, с")
        ax.tick_params(axis="x", labelrotation=25)
        fig.tight_layout()
        self.comparison_chart.draw()
        self.route_choice.clear()
        for r in result["routes"]:
            self.route_choice.addItem(f"{r['period']} / {r['strategy']} / {r['order_id']}", r)
        self.load_forecasts()
        self.status.setText(f"Готово: {len(rows) // 3} нед. Файлы: {self.run_dir / 'results.json'} и summary.csv")
        self.tabs.setCurrentIndex(3)

    def show_error(self, message):
        self.status.setText(f"Ошибка: {message}")
        QMessageBox.warning(self, "Ошибка расчёта", message)

    def start_external(self):
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            return
        if importlib.util.find_spec("placement_engine") is None:
            self.show_error("Модуль placement_engine пока не подключён. Для сравнения выберите каталог с готовыми B/C.")
            return
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(ROOT))
        self.process.finished.connect(self.external_finished)
        self.process_stage = "matrix"
        self.external_button.setEnabled(False)
        self.status.setText("Создаём матрицу для оптимизатора…")
        self.process.start(sys.executable, ["-m", "warehouse_eval", "matrix", "--data", str(self.data_dir),
                                            "--out", str(self.run_dir / "travel_matrix.json")])

    def external_finished(self, exit_code, _status):
        if exit_code != 0:
            message = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace").strip()
            self.external_button.setEnabled(True)
            self.show_error(message or f"Внешняя команда завершилась с кодом {exit_code}")
            return
        if self.process_stage == "matrix":
            self.process_stage = "placement"
            self.status.setText("Строим прогноз и размещение…")
            self.process.start(sys.executable, ["-m", "placement_engine", "--data", str(self.data_dir),
                                                "--matrix", str(self.run_dir / "travel_matrix.json"),
                                                "--period-start", self.period.date().toString("yyyy-MM-dd"),
                                                "--out", str(self.run_dir)])
        else:
            self.external_button.setEnabled(True)
            self.load_data()
            self.status.setText("Прогноз и размещение готовы. Нажмите «Сравнить A/B/C».")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.status.setText("Дождитесь завершения расчёта перед закрытием окна")
            event.ignore()
            return
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(2000)
        event.accept()
