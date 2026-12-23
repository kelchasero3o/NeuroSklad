"""Кратчайшие пути по проходам склада."""

import math


class RouteError(ValueError):
    """Некорректный граф или недостижимый маршрут."""


class WarehouseGraph:
    def __init__(self, warehouse: dict):
        self.warehouse = warehouse
        nodes = warehouse["nodes"]
        self.node_ids = [node["id"] for node in nodes]
        if not self.node_ids or len(set(self.node_ids)) != len(self.node_ids):
            raise RouteError("Узлы склада отсутствуют или их id повторяются")
        self.index = {node: i for i, node in enumerate(self.node_ids)}
        self.speed = warehouse["speed_m_s"]
        if not isinstance(self.speed, (int, float)) or not math.isfinite(self.speed) or self.speed <= 0:
            raise RouteError("speed_m_s должна быть положительным числом")

        count = len(self.node_ids)
        self.distance = [[math.inf] * count for _ in range(count)]
        self.next_node = [[None] * count for _ in range(count)]
        for i in range(count):
            self.distance[i][i] = 0.0
            self.next_node[i][i] = i

        for edge in warehouse["edges"]:
            try:
                u, v = self.index[edge["u"]], self.index[edge["v"]]
                length = edge["length_m"]
            except KeyError as exc:
                raise RouteError(f"Ребро ссылается на неизвестный узел или поле: {exc}") from exc
            if u == v or not isinstance(length, (int, float)) or not math.isfinite(length) or length <= 0:
                raise RouteError("Ребро должно соединять разные узлы и иметь положительную длину")
            if length < self.distance[u][v]:
                self.distance[u][v] = self.distance[v][u] = float(length)
                self.next_node[u][v], self.next_node[v][u] = v, u

        # Флойд — Уоршелл. Строгое сравнение сохраняет порядок при равных путях.
        for k in range(count):
            for i in range(count):
                if math.isinf(self.distance[i][k]):
                    continue
                for j in range(count):
                    candidate = self.distance[i][k] + self.distance[k][j]
                    if candidate < self.distance[i][j]:
                        self.distance[i][j] = candidate
                        self.next_node[i][j] = self.next_node[i][k]

    def length(self, start: str, end: str) -> float:
        try:
            result = self.distance[self.index[start]][self.index[end]]
        except KeyError as exc:
            raise RouteError(f"Неизвестный узел: {exc.args[0]}") from exc
        if math.isinf(result):
            raise RouteError(f"Нет прохода между узлами {start} и {end}")
        return result

    def path(self, start: str, end: str) -> list[str]:
        self.length(start, end)
        i, j = self.index[start], self.index[end]
        path = [start]
        while i != j:
            i = self.next_node[i][j]
            path.append(self.node_ids[i])
        return path

    def matrix(self) -> dict:
        return {
            "node_ids": self.node_ids,
            **({"vertical_s": {c["id"]: vertical(self.warehouse,c)
                               for c in self.warehouse["cells"]}} if "equipment" in self.warehouse else {}),
            "distance_m": [[None if math.isinf(d) else d for d in row] for row in self.distance],
            "travel_s": [[None if math.isinf(d) else d / self.speed for d in row] for row in self.distance],
        }


def ports(w, receiving=False):
    """Порты операции. Старые схемы с одним портом остаются допустимыми."""
    key = "receiving" if receiving else "dispatch"
    return w.get(key + "_nodes", [w[key + "_node"]])


def nearest_seconds(graph, nodes, target):
    values = []
    for port in nodes:
        try:
            values.append(graph.length(port, target) / graph.speed)
        except RouteError:
            pass
    if not values:
        raise RouteError(f"Нет прохода к доступному порту для {target}")
    return min(values)


def vertical(w, cell):
    e = w.get("equipment", {})
    return cell.get("z", 0) * (1/e.get("up_m_s", 1) + 1/e.get("down_m_s", 1))


def capacity(w, product):
    e = w.get("equipment")
    if not e:
        return 10**12
    limit = min(e["capacity_kg"]/product["unit_mass_kg"],
                e["capacity_m3"]/math.prod(product["unit_size_m"]))
    return int(limit + 1e-10)


def single_trip(w, p, c, seconds, qty, action):
    limit = capacity(w, p)
    if not limit:
        return math.inf
    trips = math.ceil(qty/limit)
    return (trips*(2*seconds + vertical(w,c) + w.get("equipment",{}).get("grab_s",0))
            + qty*p[action]*c["access_factor"])
