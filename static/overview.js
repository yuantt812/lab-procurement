import { $, cases, day, money, node, roomName } from "./shared.js";
import { renderIcon } from "./icons.js";

function action(text, options = {}, classname = "inline-link") {
  const button = node("button", classname, text);
  button.type = "button";
  Object.assign(button.dataset, options);
  return button;
}
function metric(id, amount, unit = "", prefix = "") {
  const output = $(id);
  output.replaceChildren();
  if (prefix) output.append(node("i", "", prefix));
  output.append(document.createTextNode(String(amount)));
  if (unit) output.append(node("em", "", unit));
}
function drawSchedule(jobs, rooms, transit) {
  const chart = $("schedule");
  chart.replaceChildren();
  const horizon = Math.max(
    1,
    ...rooms.map((r) => r.end_day),
    ...jobs.map((j) => j.day_no),
  );
  const ticks = horizon + 1;
  const position = (n) => ((n + 0.5) * 100) / ticks + "%";
  chart.style.setProperty("--days", ticks);
  chart.setAttribute(
    "aria-label",
    "从 D+0 到 " + day(horizon) + " 的备料、施工与到货计划",
  );
  const header = node("div", "time-row axis"),
    axis = node("div", "ticks");
  const axisLabel = node("span", "axis-name");
  axisLabel.append(
    node("span", "wide-only", "机房 / 工位"),
    node("span", "mobile-only", "机房"),
  );
  header.append(axisLabel, axis);
  for (let i = 0; i <= horizon; i++) {
    const tick = node("div", "tick" + (i % 2 ? " odd" : ""));
    tick.append(
      node("span", "prefix", "D+"),
      document.createTextNode(String(i)),
    );
    axis.append(tick);
  }
  chart.append(header);
  for (const job of jobs) {
    const room = rooms.find((r) => r.room === job.room);
    if (!room) continue;
    const row = node("div", "time-row venue"),
      name = action(
        roomName(job.room),
        { filter: "room", query: room.doc_id },
        "venue-name",
      );
    name.title = "查看 " + room.doc_id + " 机房需求";
    name.append(node("small", "", room.qty + " 位 · " + room.port_name));
    const track = node("div", "track");
    const windowEnd = Math.min(job.day_no, room.end_day);
    const band = node("div", "window-range");
    band.style.left = position(0);
    band.style.width = (100 * windowEnd) / ticks + "%";
    band.title = "备料窗口 D+0 至 " + day(windowEnd);
    const due = node("span", "deadline-pin");
    due.style.left = position(room.end_day);
    due.title = "交付截止 " + day(room.end_day);
    const jobPin = node("span", "job-pin");
    jobPin.style.left = position(job.day_no);
    jobPin.title = "预约施工 " + day(job.day_no) + "，容量 " + job.qty + " 位";
    const accessible = node(
      "span",
      "sr",
      "备料到 " +
        day(windowEnd) +
        "，预约施工 " +
        day(job.day_no) +
        "，最多安装 " +
        job.qty +
        " 位，截止 " +
        day(room.end_day) +
        "。",
    );
    track.append(band, due, jobPin, accessible);
    row.append(name, track);
    chart.append(row);
  }
  const row = node("div", "time-row transit-row"),
    label = node("div", "venue-name", "在途批次");
  label.append(node("small", "", "按预计日汇总"));
  const track = node("div", "track"),
    byDay = new Map();
  for (const lot of transit.filter((r) => r.qty > r.locked_qty)) {
    if (!byDay.has(lot.day_no)) byDay.set(lot.day_no, []);
    byDay.get(lot.day_no).push(lot);
  }
  const outside = [];
  for (const [n, lots] of byDay) {
    if (n > horizon) {
      outside.push(day(n));
      continue;
    }
    const button = action(
      "",
      { filter: "transit", query: "", day: String(n) },
      "arrival-point",
    );
    button.setAttribute(
      "aria-label",
      day(n) + " 预计到货 " + lots.length + " 笔，在台账查看",
    );
    button.title = day(n) + " · " + lots.map((r) => r.doc_id).join("、");
    button.style.left = position(n);
    button.append(node("i"), node("small", "", String(lots.length)));
    track.append(button);
  }
  row.append(label, track);
  chart.append(row);
  if (outside.length)
    chart.append(
      node("p", "horizon-note", "排期外另有预计到货日 " + outside.join("、")),
    );
}
function constraint(icon, title, detail, label, opts) {
  const row = node("div", "constraint-row"),
    copy = node("div", "constraint-copy");
  copy.append(node("h3", "", title), node("p", "", detail));
  const btn = action(label, opts);
  btn.append(renderIcon("right"));
  row.append(renderIcon(icon), copy, btn);
  return row;
}
function drawVendors(offers, freight) {
  const grouped = Map.groupBy
    ? Map.groupBy(offers, (r) => r.vendor)
    : offers.reduce(
        (map, r) => map.set(r.vendor, [...(map.get(r.vendor) || []), r]),
        new Map(),
      );
  $("vendorSummary").textContent =
    grouped.size + " 家供应商，" + offers.length + " 份报价";
  $("vendorRows").replaceChildren(
    ...Array.from(grouped.entries())
      .sort(([a], [b]) => a.localeCompare(b, "zh-CN"))
      .map(([name, items]) => {
        const tr = node("tr"),
          dates = items.map((r) => r.day_no),
          early = Math.min(...dates),
          late = Math.max(...dates);
        const models = Array.from(new Set(items.map((r) => r.sku)));
        const cell = node("td"),
          title = node("strong", "", name);
        cell.append(title);
        tr.append(
          cell,
          node("td", "mono", String(items.length)),
          node("td", "sku-list", models.join(" / ")),
          node(
            "td",
            "mono",
            early === late ? day(early) : day(early) + " – " + day(late),
          ),
        );
        const fee = freight.find((r) => r.vendor === name);
        tr.append(
          node("td", "number mono", fee ? "¥" + money(fee.price_cents) : "—"),
        );
        const end = node("td", "row-action"),
          btn = action("查报价", { filter: "offer", query: name });
        btn.setAttribute("aria-label", "查看" + name + "的报价");
        btn.append(renderIcon("right"));
        end.append(btn);
        tr.append(end);
        for (const [index, label] of [
          [1, "报价单"],
          [2, "型号"],
          [3, "到货"],
          [4, "运费"],
        ])
          tr.children[index].dataset.label = label;
        return tr;
      }),
  );
}
export function drawOverview(s) {
  const rows = s.rows,
    by = (k) => rows.filter((r) => r.kind === k);
  const rooms = by("room"),
    jobs = by("crew").sort((a, b) => a.day_no - b.day_no),
    offers = by("offer"),
    transit = by("transit").filter((r) => r.qty > 0),
    quota = by("quota"),
    request = by("request")[0],
    freight = by("freight");
  const providers = new Set(offers.map((r) => r.vendor));
  $("caseCode").textContent = s.case_id;
  $("caseTitle").textContent = cases[s.case_id]?.[0] || s.case_id;

  document
    .querySelectorAll(".case-tag")
    .forEach(
      (el) => (el.textContent = s.case_id + " / " + $("caseTitle").textContent),
    );
  document
    .querySelectorAll(".revision-tag")
    .forEach((el) => (el.textContent = "台账 R" + s.revision));
  metric("budgetNum", money(request.price_cents), "", "¥");
  metric(
    "seatNum",
    rooms.reduce((v, r) => v + r.qty, 0),
    "位",
  );
  metric("vendorNum", providers.size, "家");
  metric("deadlineNum", day(Math.max(0, ...jobs.map((r) => r.day_no))));
  $("budgetMeta").textContent = "申请单 " + request.doc_id;
  $("seatMeta").textContent = rooms.length + " 间机房分批改造";
  $("vendorMeta").textContent = offers.length + " 份有效报价";
  $("deadlineMeta").textContent =
    "最晚交付 " + day(Math.max(0, ...rooms.map((r) => r.end_day)));
  $("phaseCount").textContent =
    jobs.length + " 个预约班次 · " + transit.length + " 笔在途调拨";
  drawSchedule(jobs, rooms, transit);
  const supply = [];
  if (quota.length) {
    const q = quota[0];
    supply.push(
      constraint(
        "layers",
        "承运配额",
        q.vendor + "各型号显示器共享 " + q.qty + " 台配送额度。",
        "调整",
        { edit: "quota", doc: q.doc_id },
      ),
    );
  } else {
    supply.push(
      constraint(
        "package",
        "整单运费",
        freight.map((r) => r.vendor + " ¥" + money(r.price_cents)).join(" / "),
        "查阅",
        { filter: "freight" },
      ),
    );
  }
  const held = transit.filter((r) => r.locked_qty > 0),
    early = transit.slice().sort((a, b) => a.day_no - b.day_no)[0];
  const remaining = held.reduce((v, r) => v + r.locked_qty, 0);
  if (early)
    supply.push(
      constraint(
        "truck",
        held.length ? "待确认到货" : "在途验收",
        held.length
          ? held.map((r) => r.doc_id).join("、") +
              " 共 " +
              remaining +
              " 件欠交，交期待确认。"
          : "最早 " + day(early.day_no) + "；到货后按实收与拒收数量登记。",
        "登记",
        { edit: "receipt", doc: (held[0] || early).doc_id },
      ),
    );
  else
    supply.push(
      constraint(
        "truck",
        "调拨单已签收",
        "本项目所有在途批次均已登记。",
        "查阅",
        { filter: "transit" },
      ),
    );
  const reserved = by("stock").filter((r) => r.locked_qty > 0);
  supply.push(
    constraint(
      "lock",
      "库存预留",
      reserved.length
        ? reserved.length + " 笔库存含预留，锁定数量须从可调拨量扣除。"
        : "当前无锁定库存，按实际可调拨量核验。",
      "查阅",
      { filter: "stock" },
    ),
  );
  $("supply").replaceChildren(...supply);
  drawVendors(offers, freight);
}
