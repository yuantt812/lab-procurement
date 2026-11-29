import { $, day, node } from "./shared.js";
import { renderIcon } from "./icons.js";

const descriptions = {
  P2425H: "显示器",
  E2425H: "显示器",
  "HDMI-3M": "HDMI 线缆",
  "DP-3M": "DP 线缆",
  "VGA-3M": "VGA 线缆",
};
const unitFor = (sku) =>
  ["P2425H", "E2425H"].includes(sku) ? "台" : sku.endsWith("-3M") ? "根" : "件";
export function businessDate(calendar, offset) {
  if (!calendar?.project_start) return day(offset);
  const date = new Date(calendar.project_start + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + offset);
  return date.getUTCMonth() + 1 + "月" + date.getUTCDate() + "日";
}
function itemLabel(sku, notice) {
  const full = notice?.item_name || descriptions[sku] || "物资";
  return full.startsWith(sku + " ") ? full.slice(sku.length).trim() : full;
}
function control(label, dataset, style = "text-action") {
  const el = node("button", style, label);
  el.type = "button";
  Object.assign(el.dataset, dataset);
  return el;
}
export function exceptionLink(entry) {
  return control(
    "查看拒收异常",
    {
      openException: "true",
      sourceRevision: String(entry.revision),
      docId: entry.doc_id,
      requestId: entry.request_id || "",
    },
    "exception-action",
  );
}
export function receiptVoucher(entry, thread, caseId) {
  const a = node("a", "voucher-link", "收货回单");
  a.target = "_blank";
  a.rel = "noopener";
  a.href =
    "/api/sessions/" +
    encodeURIComponent(thread) +
    "/cases/" +
    encodeURIComponent(caseId) +
    "/receipts/" +
    entry.revision +
    "/print";
  a.setAttribute(
    "aria-label",
    "收货回单 R" + entry.revision + "，在新窗口打开",
  );
  return a;
}
function summarize(s, calendar) {
  return s.rows
    .filter((r) => r.kind === "transit")
    .map((row) => {
      const receipts = s.history.filter(
        (x) => x.kind === "receipt" && x.doc_id === row.doc_id,
      );
      const received = receipts.reduce((sum, r) => sum + r.received, 0),
        rejected = receipts.reduce((sum, r) => sum + r.rejected, 0);
      const missingRecord =
        Number.isInteger(calendar?.business_day) &&
        row.day_no < calendar.business_day &&
        row.qty > 0 &&
        !received;
      let status = "待收货";
      if (!row.qty) status = rejected ? "已登记，有拒收" : "已收齐";
      else if (received) status = row.locked_qty ? "余量待确认" : "部分签收";
      else if (missingRecord) status = "到期未登记";
      else if (row.day_no === calendar?.business_day) status = "今日应到";
      return {
        row,
        receipts,
        received,
        rejected,
        original: received + row.qty,
        missingRecord,
        status,
      };
    })
    .sort(
      (a, b) =>
        a.row.day_no - b.row.day_no || a.row.doc_id.localeCompare(b.row.doc_id),
    );
}
function statusLabel(record, calendar) {
  const label = node("span", "receipt-state", record.status);
  if (record.missingRecord || record.rejected || record.row.locked_qty) {
    label.classList.add("has-attention");
  } else if (!record.row.qty || record.row.day_no === calendar?.business_day) {
    label.classList.add("is-current");
  }
  return label;
}

function materialCell(row, notice) {
  const cell = node("td", "item-cell");
  const wrap = node("div", "material-entry");
  const symbol = renderIcon(
    ["P2425H", "E2425H"].includes(row.sku) ? "monitor" : "package",
  );
  const text = node("div", "material-text");
  text.append(
    node("strong", "", itemLabel(row.sku, notice)),
    node("small", "", row.sku),
  );
  wrap.append(symbol, text);
  cell.append(wrap);
  return cell;
}

export function setupIntake(getState, open) {
  let tab = "pending",
    selected = "",
    caseKey = "",
    all = [];
  const choose = (code, focus = false) => {
    selected = code;
    render();
    if (focus) $("batchHeading")?.focus();
  };
  function setTab(key) {
    tab = key;
    render();
  }
  function selectRows() {
    const search = $("arrivalSearch").value.trim().toLowerCase();
    return all.filter(
      ({ row }) =>
        (tab === "all" || (tab === "pending" ? row.qty > 0 : row.qty === 0)) &&
        (!search ||
          [
            row.doc_id,
            row.sku,
            itemLabel(
              row.sku,
              getState().calendar?.arrival_notices?.[row.doc_id],
            ),
            getState().calendar?.arrival_notices?.[row.doc_id]?.notice_no,
          ]
            .join(" ")
            .toLowerCase()
            .includes(search)),
    );
  }
  function render() {
    const { snapshot, calendar } = getState();
    if (!snapshot) return;
    const fresh = snapshot.case_id + " / " + getState().thread;
    if (caseKey !== fresh) {
      caseKey = fresh;
      selected = "";
      tab = "pending";
      $("arrivalSearch").value = "";
    }
    all = summarize(snapshot, calendar);
    const pending = all.filter((x) => x.row.qty > 0),
      due = pending.filter((x) => x.row.day_no === calendar?.business_day),
      unrecorded = all.filter((x) => x.missingRecord);
    const request = snapshot.rows.find((r) => r.kind === "request");
    const stats = [["待签收", pending.length]];
    if (Number.isInteger(calendar?.business_day)) {
      stats.push(["今日应到", due.length], ["到期未登记", unrecorded.length]);
    }
    $("arrivalBrief").replaceChildren(...stats.map(([label, count]) => {
      const stat = node("div");
      if (label === "到期未登记" && count) stat.className = "requires-check";
      stat.append(node("dt", "", label), node("dd", "", count));
      return stat;
    }));
    for (const b of document.querySelectorAll("[data-receipt-filter]")) {
      const k = b.dataset.receiptFilter;
      b.setAttribute("aria-pressed", String(k === tab));
      b.querySelector("b").textContent =
        k === "pending"
          ? pending.length
          : k === "received"
            ? all.length - pending.length
            : all.length;
    }
    const visible = selectRows();
    if (!visible.some((x) => x.row.doc_id === selected))
      selected = visible[0]?.row.doc_id || "";
    const tbody = $("arrivalRows");
    tbody.replaceChildren();
    for (const rec of visible) {
      const { row } = rec,
        tr = node("tr"),
        notice = calendar?.arrival_notices?.[row.doc_id];
      tr.dataset.arrival = row.doc_id;
      tr.classList.toggle("selected", selected === row.doc_id);
      tr.addEventListener("click", (e) => {
        if (!e.target.closest("button")) choose(row.doc_id);
      });
      const doc = node("td", "doc-cell");
      const inspect = control(row.doc_id, { inspect: row.doc_id }, "doc-link");
      inspect.setAttribute("aria-expanded", String(selected === row.doc_id));
      inspect.setAttribute("aria-controls", "arrivalDetails");
      doc.append(inspect);
      const item = materialCell(row, notice);
      const date = node(
          "td",
          "arrival-date",
          businessDate(calendar, row.day_no),
        ),
        qty = node(
          "td",
          "quantity",
          row.qty + " " + (notice?.unit || unitFor(row.sku)),
        );
      date.dataset.label = "应到";
      qty.dataset.label = "待收";
      const status = node("td", "state-cell");
      status.append(statusLabel(rec, calendar));
      const op = node("td", "receipt-action");
      if (row.qty) op.append(control("登记收货", { receive: row.doc_id }));
      else if (rec.rejected)
        op.append(exceptionLink(rec.receipts.filter((e) => e.rejected).at(-1)));
      else op.append(control("查看记录", { inspect: row.doc_id }));
      tr.append(doc, item, date, qty, status, op);
      tbody.append(tr);
    }
    if (!visible.length) {
      const tr = node("tr"),
        td = node(
          "td",
          "no-batches",
          $("arrivalSearch").value
            ? "没有找到匹配的单号或型号。"
            : tab === "received"
              ? "没有已收齐的批次。"
              : "没有符合条件的到货批次。",
        );
      td.colSpan = 6;
      tr.append(td);
      tbody.append(tr);
    }
    $("arrivalFoot").textContent =
      "共 " + visible.length + " 笔　/　申请单 " + request.doc_id;
    drawDetails(
      all.find((x) => x.row.doc_id === selected),
      snapshot,
      calendar,
    );
  }
  function drawDetails(rec, snapshot, calendar) {
    const panel = $("arrivalDetails");
    panel.replaceChildren();
    if (!rec) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    const { row, original, received, rejected, receipts } = rec,
      notice = calendar?.arrival_notices?.[row.doc_id],
      unit = notice?.unit || unitFor(row.sku);
    const head = node("div", "detail-title");
    const caption = node("div", "detail-caption");
    caption.append(node("span", "", "调拨单详情"), statusLabel(rec, calendar));
    const heading = node("h2", "", row.doc_id);
    heading.id = "batchHeading";
    heading.tabIndex = -1;
    head.append(
      caption,
      heading,
      node("p", "", itemLabel(row.sku, notice) + " · " + row.sku),
    );
    if (notice?.notice_no) {
      const reference = node("div", "notice-reference");
      reference.append(
        node("span", "", "通知单号"),
        node("b", "", notice.notice_no),
      );
      head.append(reference);
    }
    panel.append(head);
    const list = node("dl", "bill-details");
    const attrs = [
      ["约定到货", businessDate(calendar, row.day_no)],
      ["发货单位", notice?.source_unit],
      ["收货点", notice?.destination],
    ].filter(([, value]) => value);
    for (const [key, value] of attrs) {
      const line = node("div");
      line.append(node("dt", "", key), node("dd", "", value));
      list.append(line);
    }
    panel.append(list);
    const quantities = node("dl", "batch-quantities");
    for (const [title, count] of [
      ["调拨数量", original],
      ["待收数量", row.qty],
    ]) {
      const line = node("div"),
        value = node("dd", "", String(count));
      value.append(node("small", "", unit));
      line.append(node("dt", "", title), value);
      quantities.append(line);
    }
    panel.append(quantities);
    const log = node("section", "batch-history");
    log.append(node("h3", "", "收货记录"));
    if (!receipts.length)
      log.append(
        node(
          "p",
          "empty-record",
          rec.missingRecord
            ? "约定日期已过，尚无签收记录，需核实到货情况。"
            : "尚无签收记录。",
        ),
      );
    else {
      log.append(
        node(
          "p",
          "accepted-total",
          "累计实收 " +
            received +
            " " +
            unit +
            "，其中拒收 " +
            rejected +
            " " +
            unit +
            "。",
        ),
      );
      for (const e of [...receipts].reverse()) {
        const line = node("div", "receipt-entry"),
          amount =
            "实收 " +
            e.received +
            " " +
            unit +
            "，拒收 " +
            e.rejected +
            " " +
            unit;
        line.append(
          node("strong", "", businessDate(calendar, e.day) + " · " + amount),
        );
        if (e.actor || e.note)
          line.append(
            node("p", "", [e.actor, e.note].filter(Boolean).join(" · ")),
          );
        line.append(receiptVoucher(e, getState().thread, snapshot.case_id));
        if (e.rejected) line.append(exceptionLink(e));
        log.append(line);
      }
    }
    panel.append(log);
    const stock = snapshot.rows.filter(
      (r) => r.kind === "stock" && r.sku === row.sku,
    );
    if (stock.length) {
      const ref = node("section", "stock-reference");
      ref.append(node("h3", "", "同型号库存"));
      for (const lot of stock) {
        const item = node("div");
        item.append(
          control(
            lot.doc_id,
            { filter: "stock", query: lot.doc_id },
            "stock-link",
          ),
          node(
            "span",
            "",
            "可调拨 " +
              (lot.qty - lot.locked_qty) +
              " " +
              unit +
              " / 锁定 " +
              lot.locked_qty +
              " " +
              unit,
          ),
        );
        ref.append(item);
      }
      panel.append(ref);
    }
    const actions = node("div", "detail-actions");
    if (row.qty) {
      const receive = control(
        "登记这笔收货",
        { receive: row.doc_id },
        "primary detail-receive",
      );
      receive.prepend(renderIcon("edit"));
      actions.append(receive);
    }
    actions.append(
      control("返回批次列表", { backList: "true" }, "back-to-list"),
    );
    panel.append(actions);
  }
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    if (btn.dataset.receiptFilter) setTab(btn.dataset.receiptFilter);
    else if (btn.dataset.receive)
      open("ledger", { edit: "receipt", doc: btn.dataset.receive });
    else if (btn.dataset.inspect) choose(btn.dataset.inspect, true);
    else if (btn.dataset.returnBatch) {
      const code = btn.dataset.returnBatch;
      open("overview");
      const lot = getState().snapshot?.rows.find(
        (r) => r.doc_id === code && r.kind === "transit",
      );
      if (lot) {
        tab = lot.qty > 0 ? "pending" : "received";
        $("arrivalSearch").value = "";
        choose(code, true);
      }
    } else if (btn.dataset.backList) {
      const row = Array.from(
        $("arrivalRows").querySelectorAll("[data-inspect]"),
      ).find((b) => b.dataset.inspect === selected);
      (row || $("arrivalSearch")).focus();
    } else if (btn.hasAttribute("data-open-exception"))
      open("exceptions", {
        requestId: btn.dataset.requestId,
        docId: btn.dataset.docId,
        sourceRevision: Number(btn.dataset.sourceRevision),
      });
  });
  $("arrivalSearch").oninput = render;
  return render;
}
