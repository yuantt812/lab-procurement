"""Integer allocation with three successive objectives; money is in cents."""

from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp


def solve(rows, specs, *, budget_limit=None):
    by = defaultdict(list)
    for row in rows:
        by[row["kind"]].append(row)
    crews = {r["room"]: r for r in by["crew"]}
    frees = by["stock"] + by["transit"]
    lots = frees + by["offer"]
    rooms = by["room"]
    costs, caps, cons, names = [], [], [], []

    def var(name, cap, cents):
        names.append(name)
        caps.append(cap)
        costs.append(cents)
        return len(names) - 1

    seats, opened, alloc = {}, {}, {}
    for r in rooms:
        room = r["room"]
        job = crews[room]
        seats[room] = var(
            ("seat", room),
            min(r["qty"], job["qty"]) if job["day_no"] <= r["end_day"] else 0,
            job["price_cents"],
        )
    for fee in by["freight"]:
        opened[fee["vendor"]] = var(("ship", fee["vendor"]), 1, fee["price_cents"])
    for lot in lots:
        key = lot["doc_id"]
        sku = lot["sku"]
        indices = []
        for r in rooms:
            room = r["room"]
            port = r["port_name"]
            compatible = port in specs.get(sku, {}).get("ports", []) or sku == port + "-3M"
            if compatible and lot["day_no"] <= crews[room]["day_no"]:
                i = var((room, key), lot["qty"] - lot["locked_qty"], lot["price_cents"])
                alloc[room, key] = i
                indices.append(i)
        cons.append(({i: 1 for i in indices}, 0, lot["qty"] - lot["locked_qty"]))
        if lot["kind"] == "offer":
            coefficients = {i: 1 for i in indices}
            coefficients[opened[lot["vendor"]]] = -lot["qty"]
            cons.append((coefficients, -np.inf, 0))
    for r in rooms:
        room = r["room"]
        for monitor in (True, False):
            members = {
                alloc[room, l["doc_id"]]: 1
                for l in lots
                if (l["sku"] in specs) == monitor and (room, l["doc_id"]) in alloc
            }
            members[seats[room]] = -1
            cons.append((members, 0, 0))

    # A carrier may confirm fewer monitor slots than the sum of the supplier's
    # individual SKU offers. Cables and labour use no monitor slots.
    quota_constraints = []
    for quota in by["quota"]:
        eligible = {
            lot["doc_id"] for lot in by["offer"]
            if lot["vendor"] == quota["vendor"] and lot["sku"] in specs
        }
        indices = [index for (_, doc), index in alloc.items() if doc in eligible]
        cons.append(({index: 1 for index in indices}, 0, quota["qty"]))
        quota_constraints.append((quota, indices))
    if budget_limit is not None:
        cons.append((dict(enumerate(costs)), 0, budget_limit))

    def optimize(objective):
        matrix = np.zeros((len(cons), len(names)))
        for row, (coeff, _, _) in enumerate(cons):
            for col, value in coeff.items():
                matrix[row, col] = value
        vector = np.array([objective.get(i, 0) for i in range(len(names))], dtype=float)
        bounds = Bounds(np.zeros(len(names)), np.array(caps))
        constraints = LinearConstraint(matrix, [x[1] for x in cons], [x[2] for x in cons])
        res = milp(
            vector,
            integrality=np.ones(len(names)),
            bounds=bounds,
            constraints=constraints,
            options={"mip_rel_gap": 0.0},
        )
        if not res.success:
            raise ValueError("整数规划求解失败")
        return np.rint(res.x).astype(int).tolist()

    # Rather than mixing arbitrary weights, freeze each attained optimum as an equality.
    free_ids = {l["doc_id"] for l in frees}
    for objective in (
        {i: -1 for i in seats.values()},
        {i: -1 for (_, k), i in alloc.items() if k in free_ids},
    ):
        solution = optimize(objective)
        optimum = sum(solution[i] * v for i, v in objective.items())
        cons.append((objective, optimum, optimum))
    sol = optimize(dict(enumerate(costs)))
    payments = defaultdict(list)
    batches = []
    for r in rooms:
        room = r["room"]
        job = crews[room]
        picked = []
        for l in lots:
            i = alloc.get((room, l["doc_id"]))
            q = sol[i] if i is not None else 0
            if not q:
                continue
            picked.append(
                {
                    "doc": l["doc_id"],
                    "sku": l["sku"],
                    "kind": l["kind"],
                    "qty": q,
                    "day": l["day_no"],
                }
            )
            if l["kind"] == "offer":
                payments[l["vendor"]].append(
                    {
                        "doc": l["doc_id"],
                        "item": l["sku"],
                        "qty": q,
                        "unit": l["price_cents"],
                        "room": room,
                    }
                )
        q = sol[seats[room]]
        if q:
            payments[job["vendor"]].append(
                {
                    "doc": job["doc_id"],
                    "item": "安装",
                    "qty": q,
                    "unit": job["price_cents"],
                    "room": room,
                }
            )
        batches.append(
            {
                "room": room,
                "need": r["qty"],
                "seats": q,
                "arrival": max((l["day"] for l in picked), default=None),
                "install": job["day_no"],
                "deadline": r["end_day"],
                "picked": picked,
            }
        )
    for f in by["freight"]:
        if sol[opened[f["vendor"]]]:
            payments[f["vendor"]].append(
                {
                    "doc": f["doc_id"],
                    "item": "整单运费",
                    "qty": 1,
                    "unit": f["price_cents"],
                    "room": "",
                }
            )
    subtotals = {k: sum(x["qty"] * x["unit"] for x in v) for k, v in payments.items()}
    total = sum(subtotals.values())
    budget = by["request"][0]["price_cents"]
    assert total == sum(n * c for n, c in zip(sol, costs))
    served = sum(x["seats"] for x in batches)
    demand = sum(x["need"] for x in batches)
    decision = "工期缺口" if served < demand else ("超预算" if total > budget else "可按期交付")
    if budget_limit is not None and served < demand:
        decision = "预算内部分交付"
    return dict(
        decision=decision,
        total=total,
        budget=budget,
        balance=budget - total,
        served=served,
        demand=demand,
        subtotals=subtotals,
        payments=dict(payments),
        batches=batches,
        quotas=[
            {
                "doc": row["doc_id"],
                "vendor": row["vendor"],
                "limit": row["qty"],
                "used": sum(sol[i] for i in indices),
            }
            for row, indices in quota_constraints
        ],
    )
