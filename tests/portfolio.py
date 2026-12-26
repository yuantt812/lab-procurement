"""Independent procurement checks. The oracle uses flow paths and supplier subsets, not MILP."""

from collections import defaultdict, deque
from dataclasses import dataclass
from itertools import combinations, product
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab import ledger
from lab.solver import solve


@dataclass
class Edge:
    end: tuple
    capacity: int
    price: int
    reverse: int


def add_edge(graph, start, end, quantity, price=0):
    forward = Edge(end, quantity, price, len(graph[end]))
    backward = Edge(start, 0, -price, len(graph[start]))
    graph[start].append(forward)
    graph[end].append(backward)


def flow_cost(graph, units):
    """Successive shortest residual paths let a later choice displace an earlier lot."""
    source, sink = ("source",), ("sink",)
    cost = 0
    while units:
        queue = deque([source])
        distances = {source: 0}
        parent = {}
        while queue:
            point = queue.popleft()
            for edge in graph[point]:
                distance = distances[point] + edge.price
                if edge.capacity and distance < distances.get(edge.end, math.inf):
                    distances[edge.end] = distance
                    parent[edge.end] = point, edge
                    queue.append(edge.end)
        if sink not in parent:
            return math.inf
        path = []
        point = sink
        while point != source:
            point, edge = parent[point]
            path.append(edge)
        count = min(units, *(edge.capacity for edge in path))
        for edge in path:
            edge.capacity -= count
            graph[edge.end][edge.reverse].capacity += count
        units -= count
        cost += count * distances[sink]
    return cost


def procurement_cost(rows, specs, seats, purchase_limit):
    """Find the lowest cash expense for fixed room targets and a ceiling on new pieces."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["kind"]].append(row)
    jobs = {r["room"]: r for r in groups["crew"]}
    rooms = groups["room"]
    for room in rooms:
        name = room["room"]
        job = jobs[name]
        if seats[name] > min(room["qty"], job["qty"]) or (seats[name] and job["day_no"] > room["end_day"]):
            return math.inf
    labour = sum(seats[r] * jobs[r]["price_cents"] for r in seats)
    fees = {r["vendor"]: r["price_cents"] for r in groups["freight"]}
    limits = {r["vendor"]: r["qty"] for r in groups["quota"]}
    units = 2 * sum(seats.values())
    low = math.inf
    for n in range(len(fees) + 1):
        for vendors in combinations(fees, n):
            fixed = labour + sum(fees[v] for v in vendors)
            graph = defaultdict(list)
            add_edge(graph, ("source",), ("new",), purchase_limit)
            for vendor in vendors:
                add_edge(graph, ("new",), ("carrier", vendor), limits.get(vendor, units))
            for room in rooms:
                name = room["room"]
                for part in ("monitor", "cable"):
                    add_edge(graph, (name, part), ("sink",), seats[name])
            for lot in groups["stock"] + groups["transit"] + groups["offer"]:
                point = ("lot", lot["doc_id"])
                sku = lot["sku"]
                is_monitor = sku in specs
                origin = ("source",)
                if lot["kind"] == "offer":
                    vendor = lot["vendor"]
                    if vendor not in vendors:
                        continue
                    origin = ("carrier", vendor) if is_monitor else ("new",)
                quantity = lot["qty"] - lot["locked_qty"]
                add_edge(graph, origin, point, quantity, lot["price_cents"])
                for room in rooms:
                    name, port = room["room"], room["port_name"]
                    matches = port in specs[sku]["ports"] if is_monitor else sku == port + "-3M"
                    if matches and lot["day_no"] <= jobs[name]["day_no"]:
                        part = "monitor" if is_monitor else "cable"
                        add_edge(graph, point, (name, part), quantity)
            low = min(low, fixed + flow_cost(graph, units))
    return low


def independent_price(rows, specs, seats, ceiling=math.inf):
    """First minimize purchased pieces subject to the cash ceiling, then cash itself."""
    high = 2 * sum(seats.values())
    price = procurement_cost(rows, specs, seats, high)
    if price == math.inf or price > ceiling:
        return None
    low = -1
    while high > low + 1:
        middle = (low + high) // 2
        attempt = procurement_cost(rows, specs, seats, middle)
        if attempt != math.inf and attempt <= ceiling:
            high, price = middle, attempt
        else:
            low = middle
    return high, price


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.enterContext(patch.dict(os.environ, {"DB_PROVIDER": "portable"}))
        ledger.init_db(self.data)
        self.specs = json.loads((ledger.ROOT / "data/spec-snapshot.json").read_text(encoding="utf8"))

    def fetch(self, case):
        return ledger.fetch(self.data, case, False)

    def baseline_rooms(self, rows):
        return {row["room"]: row["qty"] for row in rows if row["kind"] == "room"}

    def compare_objectives(self, rows, budget):
        """Enumerate seat splits from most to fewest. Compare all three optima."""
        rooms = self.baseline_rooms(rows)
        splits = product(*(range(n + 1) for n in rooms.values()))
        best = None
        for counts in sorted(splits, key=sum, reverse=True):
            if best and sum(counts) < best[0]:
                break
            price = independent_price(
                rows, self.specs, dict(zip(rooms, counts)), math.inf if budget is None else budget
            )
            if price is not None:
                candidate = (sum(counts), *price)
                best = candidate if best is None else min(best, candidate)
        plan = solve(rows, self.specs, budget_limit=budget)
        bought = sum(
            lot["qty"] for batch in plan["batches"] for lot in batch["picked"] if lot["kind"] == "offer"
        )
        self.assertEqual((plan["served"], bought, plan["total"]), best)

    def test_ninety_delivery_stock_receipt_and_budget_combinations(self):
        from lab.operations import project

        for day, locked, budget in product((3, 4, 5, 6, 8, 12), (0, 1, 3), (None, 1200000, 1119900, 1119899)):
            with self.subTest(day=day, locked=locked, budget=budget):
                rows = self.fetch("LAB-001")
                docs = {r["doc_id"]: r for r in rows}
                docs["B-P"]["day_no"], docs["ST-P"]["locked_qty"] = day, locked
                self.compare_objectives(rows, budget)
        for quota, rejected, budget in product((10, 11, 13), (0, 2, 4), (None, 1420000)):
            with self.subTest(quota=quota, rejected=rejected, budget=budget):
                rows = self.fetch("LAB-005")
                next(r for r in rows if r["doc_id"] == "QH-CAP")["qty"] = quota
                project(rows, {"kind": "receipt", "doc_id": "TX-E", "revision": 1,
                               "day": 8, "received": 4, "rejected": rejected})
                self.compare_objectives(rows, budget)

    def test_joint_exam_matches_independent_transport_oracle(self):
        rows = self.fetch("LAB-005")
        result = solve(rows, self.specs)
        seats = self.baseline_rooms(rows)
        self.assertEqual(seats, {"东楼考场": 14, "西楼制图": 10, "实训工坊": 8})
        self.assertEqual(independent_price(rows, self.specs, seats), (26, 1397500))
        self.assertEqual((result["served"], result["total"], result["balance"]), (32, 1397500, 22500))
        self.assertEqual(result["subtotals"], {"启衡": 898800, "星联": 155800, "远桥": 232900, "运维组": 110000})
        self.assertEqual(result["quotas"], [{"doc": "QH-CAP", "vendor": "启衡", "limit": 11, "used": 11}])
        self.assertEqual(sum(r["qty"] for lot in result["payments"].values() for r in lot if r["item"] == "整单运费"), 3)

    def test_delivery_delay_creates_a_provable_seven_seat_gap(self):
        rows = self.fetch("LAB-005")
        next(r for r in rows if r["doc_id"] == "QH-P")["day_no"] = 4
        # Only four unlocked P units and three from XL-P are HDMI-ready before D+3.
        early = [r for r in rows if r["kind"] in ("stock", "transit", "offer")
                 and "HDMI" in self.specs.get(r["sku"], {}).get("ports", []) and r["day_no"] <= 3]
        self.assertEqual(sum(r["qty"] - r["locked_qty"] for r in early), 7)
        seats = self.baseline_rooms(rows)
        seats["东楼考场"] = 7
        result = solve(rows, self.specs)
        self.assertEqual(independent_price(rows, self.specs, seats), (17, 812400))
        self.assertEqual({b["room"]: b["seats"] for b in result["batches"]}, seats)
        self.assertEqual((result["decision"], result["served"], result["total"]), ("工期缺口", 25, 812400))

    def test_combined_carrier_quota_affects_supplier_choice(self):
        rows = self.fetch("LAB-005")
        next(r for r in rows if r["kind"] == "quota")["qty"] = 15
        result = solve(rows, self.specs)
        self.assertEqual(independent_price(rows, self.specs, self.baseline_rooms(rows)), (26, 1374100))
        self.assertEqual(result["total"], 1374100)
        self.assertEqual(result["quotas"][0]["used"], 13)
        self.assertNotIn("星联", result["payments"])

    def test_rejected_receipt_changes_nominal_and_funded_plans(self):
        from lab.operations import project

        rows = self.fetch("LAB-005")
        project(rows, {"kind": "receipt", "doc_id": "TX-E", "revision": 1,
                       "day": 8, "received": 4, "rejected": 2})
        all_seats = self.baseline_rooms(rows)
        self.assertEqual(independent_price(rows, self.specs, all_seats), (28, 1506500))
        full = solve(rows, self.specs)
        self.assertEqual((full["decision"], full["balance"]), ("超预算", -86500))
        limit = 1420000
        self.assertGreater(procurement_cost(rows, self.specs, all_seats, 64), limit)
        # There are only three distinct ways to leave one room a seat short.
        alternatives = {}
        unfunded = {}
        for room in all_seats:
            targets = dict(all_seats)
            targets[room] -= 1
            unfunded[room] = independent_price(rows, self.specs, targets)[1]
            value = independent_price(rows, self.specs, targets, limit)
            if value is not None:
                alternatives[room] = value
        self.assertEqual(unfunded, {"东楼考场": 1410200, "西楼制图": 1432600, "实训工坊": 1446400})
        self.assertEqual(alternatives, {"东楼考场": (26, 1410200)})
        limited = solve(rows, self.specs, budget_limit=limit)
        self.assertEqual((limited["served"], limited["total"], limited["balance"]), (31, 1410200, 9800))
        self.assertEqual([b["seats"] for b in limited["batches"]], [13, 10, 8])

    def test_hard_budget_compares_all_21_seat_alternatives(self):
        rows = self.fetch("LAB-003")
        limit = 1200000
        # Even with unlimited newly purchased items the full 22 require more cash.
        self.assertEqual(procurement_cost(rows, self.specs, {"A": 12, "B": 10}, 44), 1208200)
        alternatives = [independent_price(rows, self.specs, seats, limit)
                        for seats in ({"A": 11, "B": 10}, {"A": 12, "B": 9})]
        feasible = min(result for result in alternatives if result is not None)
        result = solve(rows, self.specs, budget_limit=limit)
        self.assertEqual(feasible[1], 1119900)
        self.assertEqual(result["decision"], "预算内部分交付")
        self.assertEqual((result["served"], result["total"], result["balance"]), (21, 1119900, 80100))
        self.assertEqual([b["seats"] for b in result["batches"]], [11, 10])

    def test_budget_boundaries_and_idempotent_seed(self):
        ledger.init_db(self.data)
        self.assertEqual(len(self.fetch("LAB-005")), 31)
        rows = self.fetch("LAB-005")
        for cap, count, cost in [(0, 0, 0), (1397499, 31, 1301200), (1397500, 32, 1397500)]:
            result = solve(rows, self.specs, budget_limit=cap)
            self.assertEqual((result["served"], result["total"]), (count, cost))


if __name__ == "__main__":
    unittest.main()
