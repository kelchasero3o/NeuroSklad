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
from warehouse_eval.graph import ports
from warehouse_eval.analysis import draw as draw_analysis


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
            export(result, self.run_dir, self.data_dir)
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
        self.evaluate_button = QPushButton("Сравнить стратегии")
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
        self.route_choice.setMinimumContentsLength(29)
        self.route_choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        selector.addWidget(self.route_choice)
        self.view = QComboBox()
        self.view.addItems(["План","Аксонометрия"])
        self.cell_choice = QComboBox()
        selector.addWidget(self.view)
        selector.addWidget(QLabel("Ячейка"))
        selector.addWidget(self.cell_choice)
        self.view.currentIndexChanged.connect(self.draw_warehouse)
        self.cell_choice.currentIndexChanged.connect(self.draw_warehouse)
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
        self.stock_table = table(["SKU", "В начале, шт.", "Поступило", "Выдано", "Осталось", "Объём, м³"])
        products_layout.addWidget(QLabel("Остатки за выбранную неделю после сравнения"))
        products_layout.addWidget(self.stock_table)
        self.stock_table.hide()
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
                                    "Всего, с", "Путь, м", "MAE", "Эффект, %", "Оценка, мс","Ход, с","Вверх, с","Вниз, с","Обработка, с","Рейсы"])
        self.metrics = QLabel()
        comparison_layout.addWidget(self.metrics)
        comparison_layout.addWidget(self.results_table)
        self.comparison_chart = FigureCanvasQTAgg(Figure(figsize=(8, 4)))
        comparison_layout.addWidget(self.comparison_chart)
        self.tabs.addTab(comparison_page, "Сравнение")
        analysis_page = QWidget()
        analysis_layout = QVBoxLayout(analysis_page)
        selection = QHBoxLayout()
        self.sku_choice = QComboBox()
        self.analysis_kind = QComboBox()
        self.analysis_kind.addItems(["Частота потребления", "Объём и время", "Малая партия в ячейке", "Целевая функция по неделям", "Рост объёма запаса"])
        selection.addWidget(QLabel("Товар"))
        selection.addWidget(self.sku_choice)
        selection.addWidget(self.analysis_kind)
        selection.addStretch()
        analysis_layout.addLayout(selection)
        self.analysis_chart = FigureCanvasQTAgg(Figure(figsize=(9,5)))
        analysis_layout.addWidget(self.analysis_chart)
        self.analysis_note = QLabel()
        self.analysis_note.setWordWrap(True)
        analysis_layout.addWidget(self.analysis_note)
        self.tabs.addTab(analysis_page, "Спрос и модель")
        self.sku_choice.currentTextChanged.connect(self.draw_analysis)
        self.sku_choice.currentTextChanged.connect(self.load_forecasts)
        self.analysis_kind.currentIndexChanged.connect(self.draw_analysis)
        self.period.dateChanged.connect(self.draw_analysis)

    def draw_analysis(self, *_):
        if self.warehouse is None or not self.sku_choice.currentText():
            return
        from datetime import date
        try:
            note = draw_analysis(self.analysis_chart.figure,self.analysis_kind.currentIndex(),
                self.warehouse,read_json(self.data_dir/"products.json"),
                read_json(self.data_dir/"orders.json"),self.run_dir,self.sku_choice.currentText(),
                date.fromisoformat(self.period.date().toString("yyyy-MM-dd")))
            self.analysis_note.setText(note)
            self.analysis_chart.draw()
        except (OSError,ValueError,KeyError,TypeError) as exc:
            self.analysis_note.setText(f"Нет данных для графика: {exc}")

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
            self.route_choice.blockSignals(True)
            self.route_choice.clear()
            self.route_choice.blockSignals(False)
            self.cell_choice.blockSignals(True)
            self.cell_choice.clear()
            self.cell_choice.addItems([c["id"] for c in self.warehouse["cells"]])
            self.cell_choice.blockSignals(False)
            self.view.setCurrentIndex(0)
            self.view.setEnabled("building" in self.warehouse)
            self.result = {}
            self.metrics.clear()
            self.results_table.setRowCount(0)
            self.comparison_chart.figure.clear()
            self.comparison_chart.draw()
            products = read_json(self.data_dir / "products.json")
            orders = read_json(self.data_dir / "orders.json")
            self.sku_choice.blockSignals(True)
            self.sku_choice.clear()
            self.sku_choice.addItems([p["sku"] for p in products["products"]])
            self.sku_choice.blockSignals(False)
            self.draw_analysis()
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
        stock = (getattr(self, "result", None) or {}).get("stock", {}).get(selected, {})
        self.stock_table.setVisible(bool(stock))
        fill(self.stock_table, [[sku, s["opening"], s["received"], s["issued"],
                                 s["closing"], f"{s['closing_m3']:.3f}"] for sku,s in stock.items()])
        if any(row[0] == selected for row in rows):
            values = {(r[1], r[2]): r[4] for r in rows if r[0] == selected}
            skus = sorted({sku for _, sku in values})
            # Не соединяем разные типы SKU кривой по произвольному порядку.
            # Показываем B и C выбранного товара по расчётным неделям.
            chosen = self.sku_choice.currentText()
            periods = sorted({r[0] for r in rows if r[2]==chosen})
            for mode in ("B","C"):
                ax.plot(periods,[next(r[4] for r in rows if r[0]==week and r[1]==mode and r[2]==chosen)
                                 for week in periods],marker="o",ms=4,label=mode)
            ax.tick_params(axis="x",labelrotation=20)
            ax.set_xlabel(f"Начало недели · {chosen}")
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
        if self.view.currentIndex():
            self.draw_space(fig)
            return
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
            ax.set_title(f"{chosen['order_id']} · выход {chosen.get('port_id', chosen['visit_order'][0])}: {chosen['length_m']:g} м, ход {chosen['time_s']:.1f} с, всего {chosen['total_s']:.1f} с")
        selected = self.cell_choice.currentText()
        level = next((c.get("level") for c in self.warehouse["cells"] if c["id"] == selected), None)
        cells = {}
        for cell in self.warehouse["cells"]:
            if cell.get("level") == level:
                cells.setdefault(cell["node_id"], []).append(cell["id"])
        if level:
            ax.set_title(f"Ярус {level}    " + ax.get_title())
        for node, (x, y) in nodes.items():
            ax.scatter(x, y, s=160, color="#bd4c14" if selected in cells.get(node,[]) else "#2064d6", edgecolor="white", linewidth=2, zorder=3)
            label = node + ("\n" + (selected if selected in cells[node] else cells[node][0]) if node in cells else "")
            if level and node in cells:
                label = cells[node][0]
            ax.annotate(label, (x, y), xytext=(0, 8), textcoords="offset points",
                        ha="center", va="bottom", fontsize=8, linespacing=.9)
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(alpha=.15)
        ax.set_xlabel("x, м")
        ax.set_ylabel("y, м")
        fig.tight_layout()
        self.warehouse_chart.draw()

    def draw_space(self, fig):
        ax = fig.add_subplot(111, projection="3d", proj_type="ortho")
        w = self.warehouse
        b = w["building"]
        nodes = {n["id"]: (n["x"],n["y"]) for n in w["nodes"]}
        for edge in w["edges"]:
            ax.plot(*zip(nodes[edge["u"]],nodes[edge["v"]]),zs=0,color="#b3c5d6",lw=1)
        for name in ports(w,True)+ports(w):
            ax.text(*nodes[name],.25,name,color="#12365c",weight="bold")
        chosen = self.route_choice.currentData()
        if chosen:
            ax.plot(*zip(*(nodes[n] for n in chosen["path_nodes"])),zs=0,color="#f07a34",lw=3)
        for c in w["cells"]:
            active = c["id"] == self.cell_choice.currentText()
            color = "#c52b36" if active else "#e68526" if chosen and c["id"] in chosen["cells"] else "#2776aa"
            ax.plot([c["x"]]*2,[c["y"]]*2,[0,c["z"]],lw=.5,color="#9daec0")
            ax.scatter(c["x"],c["y"],c["z"],s=65 if active else 14,color=color,marker="s")
            if active:
                ax.text(c["x"],c["y"],c["z"]+.22,c["id"],color=color,weight="bold")
                ax.set_title(f"{c['id']}  /  {c['node_id']}    Ярус {c['level']}    ({c['x']}, {c['y']}, {c['z']}) м"
                             + f"\n{b['length_m']} × {b['width_m']} × {b['height_m']} м    Проходов {b['aisles']}")
        ax.set(xlabel="x, м",ylabel="y, м",zlabel="z, м",zticks=sorted({c["z"] for c in w["cells"]}))
        ax.set_box_aspect((1,1.15,.42))
        ax.view_init(22,-54)
        ax.set_position([.03,.06,.94,.85])
        ax.set_box_aspect((1,1.15,.42),zoom=1.25)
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
        info = result.get("access")
        self.metrics.setText((f"Отбор 1 коробки {info['sku']} от ближайшего выхода с возвратом   "
                              f"Tmin {info['min_s']:.1f} с    Tmax {info['max_s']:.1f} с"
                              "     Seq — по порядку, Random — случайно, Near — по близости") if info else "")
        fill(self.results_table, [
            [r["period"], r["strategy"], f"{r['receiving_s']:.2f}", f"{r['picking_s']:.2f}",
             f"{r['total_s']:.2f}", f"{r['travel_m']:.2f}",
             None if r["MAE"] is None else f"{r['MAE']:.3f}",
             None if r["improvement_percent"] is None else f"{r['improvement_percent']:.2f}",
             f"{r['runtime_ms']:.3f}", *[f"{r[k]:.1f}" for k in ("horizontal_s","up_s","down_s","handling_s")],r["trips"]] for r in rows
        ])
        fig = self.comparison_chart.figure
        fig.clear()
        ax = fig.add_subplot(111)
        weeks = list(dict.fromkeys(r["period"] for r in rows))
        modes = list(dict.fromkeys(r["strategy"] for r in rows))
        for mode in modes:
            ax.plot(range(len(weeks)),[r["total_s"] for r in rows if r["strategy"]==mode],
                    marker="o",ms=4,label=mode)
        ax.set_xticks(range(len(weeks)),weeks)
        ax.legend(ncol=len(modes),fontsize=8)
        ax.margins(y=.22)
        ax.set_ylabel("Общее время, с")
        ax.tick_params(axis="x", labelrotation=25)
        fig.tight_layout()
        self.comparison_chart.draw()
        self.route_choice.clear()
        for r in result["routes"]:
            self.route_choice.addItem(f"{r['period']} / {r['strategy']} / {r['order_id']} / {r.get('port_id', r['visit_order'][0])}  {r['trip']}/{r['trip_count']}", r)
        self.load_forecasts()
        self.draw_analysis()
        self.status.setText(f"Готово: {len(result["route_comparison"])} нед. Файлы: {self.run_dir / 'results.json'} и summary.csv")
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
            self.status.setText("Прогноз и размещение готовы. Нажмите «Сравнить стратегии».")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.status.setText("Дождитесь завершения расчёта перед закрытием окна")
            event.ignore()
            return
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(2000)
        event.accept()
