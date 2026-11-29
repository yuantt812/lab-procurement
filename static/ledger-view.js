import { businessDate, exceptionLink, receiptVoucher } from "./intake.js";
import { $, api, day, kinds, money, node, option, roomName } from "./shared.js";

const typeNames = {
  quota: "承运配额调整",
  budget: "预算调整",
  demand: "工位需求调整",
  quote_day: "供应商改期",
  receipt: "收货与拒收",
};
const targetKinds = {
  quota: "quota",
  budget: "request",
  demand: "room",
  quote_day: "offer",
  receipt: "transit",
};
function rowDescription(r) {
  if (r.kind === "request") return "采购申请 · " + r.edition;
  if (r.kind === "quota") return "跨型号显示器配额";
  if (r.kind === "freight") return "整单运费";
  if (r.room)
    return roomName(r.room) + (r.port_name ? " · " + r.port_name : "");
  return r.sku || "—";
}
function showTable(s) {
  const filter = $("rowFilter").value;
  const query = $("rowSearch").value.trim().toLocaleLowerCase("zh-CN");
  const selectedDay = $("rowSearch").dataset.day;
  const rows = s.rows.filter(
    (r) =>
      (filter === "all" || r.kind === filter) &&
      (selectedDay === undefined || r.day_no === Number(selectedDay)) &&
      (!query ||
        [
          r.doc_id,
          r.vendor,
          r.sku,
          r.room,
          rowDescription(r),
          kinds[r.kind],
          day(r.day_no),
        ]
          .join(" ")
          .toLocaleLowerCase("zh-CN")
          .includes(query)),
  );
  $("ledgerCount").textContent =
    "显示 " + rows.length + " / " + s.rows.length + " 份单据";
  if (!rows.length) {
    const tr = node("tr"),
      td = node("td", "empty", "没有匹配的单据。");
    td.colSpan = 7;
    tr.append(td);
    $("ledgerRows").replaceChildren(tr);
    return;
  }
  $("ledgerRows").replaceChildren(
    ...rows.map((r) => {
      const tr = node("tr");
      const time =
        r.kind === "room"
          ? day(r.end_day)
          : ["crew", "offer", "transit", "stock"].includes(r.kind)
            ? day(r.day_no)
            : "—";
      const quantity =
        r.kind === "freight"
          ? "—"
          : String(r.qty) +
            (r.locked_qty ? "（锁定 " + r.locked_qty + "）" : "");
      for (const value of [
        r.doc_id,
        kinds[r.kind] || r.kind,
        rowDescription(r),
        quantity,
        time,
        r.price_cents ? "¥" + money(r.price_cents) : "—",
        r.vendor || "—",
      ])
        tr.append(node("td", "", value));
      return tr;
    }),
  );
}

export function setupLedger(getState, replaceSnapshot) {
  let lastDraft = null,
    saving = false;
  const doc = () =>
    getState().snapshot?.rows.find((r) => r.doc_id === $("changeDoc").value);

  function fields() {
    const kind = $("changeKind").value,
      r = doc(),
      box = $("changeFields");
    box.replaceChildren();
    $("actorField").hidden = true;
    $("changeActor").required = false;
    $("saveChange").disabled = !r || saving;
    if (!r) {
      $("changeCurrent").textContent = "当前场景没有可登记的单据。";
      return;
    }
    const current =
      kind === "budget"
        ? "核定预算 ¥" + money(r.price_cents)
        : kind === "demand"
          ? "当前需求 " + r.qty + " 位"
          : kind === "quota"
            ? "当前配送配额 " + r.qty + " 台"
            : kind === "quote_day"
              ? "原到货日 " + day(r.day_no)
              : "计划 " + day(r.day_no) + " 到货，尚有 " + r.qty + " 件待签收";
    $("changeCurrent").textContent = r.doc_id + " · " + current;
    const add = (key, label, initial, min, max, step = "1") => {
      const wrap = node("label", "", label),
        input = node("input");
      input.type = "number";
      input.name = key;
      input.id = "change-" + key;
      input.required = true;
      input.value = initial;
      input.min = min;
      input.max = max;
      input.step = step;
      wrap.append(input);
      box.append(wrap);
      return input;
    };
    if (kind === "receipt") {
      const arrived = add("received", "实收数（含拒收）", "", 1, r.qty);
      const rejected = add("rejected", "其中拒收数", "0", 0, r.qty);
      arrived.addEventListener("input", () => {
        rejected.max = arrived.value || r.qty;
      });
      const { calendar, snapshot, thread } = getState();
      const base = calendar?.project_start;
      if (base) {
        const toDate = (n) =>
          new Date(Date.parse(base + "T00:00:00Z") + n * 86400000)
            .toISOString()
            .slice(0, 10);
        const entries = snapshot.history.filter((x) => x.kind === "receipt");
        const latest = Math.max(
          calendar.business_day,
          ...entries.map((x) => x.day),
        );
        const earliest = Math.max(
          0,
          ...entries.filter((x) => x.doc_id === r.doc_id).map((x) => x.day),
        );
        const field = add("day", "实际签收日", "", 0, 365);
        field.type = "date";
        field.min = toDate(earliest);
        field.max = toDate(latest);
        field.value = toDate(Math.max(earliest, calendar.business_day));
        field.title =
          "教学业务日 " + businessDate(calendar, calendar.business_day);
        $("changeCurrent").textContent =
          r.doc_id +
          " · 应到 " +
          businessDate(calendar, r.day_no) +
          "，待签收 " +
          r.qty +
          " " +
          (calendar.arrival_notices?.[r.doc_id]?.unit || "件");
      } else add("day", "签收日 D+", "" + r.day_no, 0, 365);
      const actor = $("changeActor");
      let currentActorUnset = true;
      actor.oninput = () => {
        currentActorUnset = false;
      };
      function signOff() {
        const needed = Number(rejected.value) > 0;
        $("actorField").hidden = false;
        $("actorRequirement").textContent = needed ? "有拒收，必填" : "选填";
        actor.required = needed;
        if (!actor.value && currentActorUnset)
          actor.value =
            localStorage.getItem("procurement-receiver/" + thread) || "";
      }
      rejected.addEventListener("input", signOff);
      signOff();
    } else if (kind === "budget")
      add("value", "新核定预算（元）", "", 0, 100000000, "0.01");
    else if (kind === "demand") add("value", "新需求总工位", "", 0, 10000);
    else if (kind === "quota")
      add("value", "新跨型号配送上限（台）", "", 0, 10000);
    else add("value", "新承诺到货日 D+", "", 0, 365);
  }
  function targets() {
    const kind = $("changeKind").value,
      prev = $("changeDoc").value;
    const rows = (getState().snapshot?.rows || []).filter(
      (r) => r.kind === targetKinds[kind] && (kind !== "receipt" || r.qty > 0),
    );
    $("changeDoc").replaceChildren(
      ...rows.map((r) =>
        option(
          r.doc_id,
          r.doc_id +
            " · " +
            (r.vendor ? r.vendor + " " : "") +
            rowDescription(r),
        ),
      ),
    );
    if (rows.some((r) => r.doc_id === prev)) $("changeDoc").value = prev;
    fields();
  }
  function draw(s) {
    const filter = $("rowFilter").value;
    const present = new Set(s.rows.map((r) => r.kind));
    $("rowFilter").replaceChildren(
      option("all", "全部单据"),
      ...Object.entries(kinds)
        .filter(([key]) => present.has(key))
        .map(([key, name]) => option(key, name)),
    );
    if (present.has(filter)) $("rowFilter").value = filter;
    const noQuota = !present.has("quota");
    const quotaOption = $("changeKind").querySelector('option[value="quota"]');
    quotaOption.disabled = noQuota;
    quotaOption.hidden = noQuota;
    if (noQuota && $("changeKind").value === "quota")
      $("changeKind").value = "receipt";
    showTable(s);
    targets();
    $("historyCount").textContent = s.history.length + " 笔";
    const history = s.history
      .slice()
      .reverse()
      .map((h) => {
        const block = node("div", "history-item");
        block.append(
          node("strong", "", "R" + h.revision + " · " + typeNames[h.kind]),
          node("p", "", h.doc_id + "　" + h.before + " → " + h.after),
        );
        if (h.note) block.append(node("p", "", h.note));
        if (h.ts)
          block.append(
            node(
              "small",
              "",
              new Date(h.ts * 1000).toLocaleString("zh-CN", { hour12: false }),
            ),
          );
        return block;
      });
    $("history").replaceChildren(
      ...(history.length
        ? history
        : [
            node(
              "p",
              "empty",
              "当前采用原始台账。现场变更登记后可在这里逐笔复核。",
            ),
          ]),
    );
  }
  $("changeNote").addEventListener("input", () => {
    const field = $("changeNote");
    field.setCustomValidity(
      field.value && !field.value.trim() ? "请填写经办说明。" : "",
    );
  });
  $("rowSearch").oninput = () => {
    delete $("rowSearch").dataset.day;
    if (getState().snapshot) showTable(getState().snapshot);
  };
  $("rowFilter").onchange = () => {
    if (getState().snapshot) showTable(getState().snapshot);
  };
  $("changeKind").onchange = targets;
  $("changeDoc").onchange = fields;
  $("changeForm").onsubmit = async (e) => {
    e.preventDefault();
    const { thread, snapshot } = getState();
    if (!snapshot || saving) return;
    const kind = $("changeKind").value;
    if (!$("changeNote").value.trim()) {
      $("changeStatus").textContent = "请填写经办说明。";
      $("changeNote").focus();
      return;
    }
    const payload = {
      expected_revision: snapshot.revision,
      kind,
      doc_id: $("changeDoc").value,
      note: $("changeNote").value.trim(),
    };
    const originalInputs = {};
    for (const field of $("changeFields").querySelectorAll("input")) {
      originalInputs[field.name] = field.value;
      const value =
        field.type === "date"
          ? Math.round(
              (Date.parse(field.value + "T00:00:00Z") -
                Date.parse(getState().calendar.project_start + "T00:00:00Z")) /
                86400000,
            )
          : Number(field.value);
      payload[field.name] = kind === "budget" ? Math.round(value * 100) : value;
    }
    if (kind === "receipt") {
      if (getState().calendar?.calendar_mode)
        payload.calendar_mode = getState().calendar.calendar_mode;
      const signed = $("changeActor").value.trim();
      if (signed) payload.actor = signed;
      if (payload.rejected > 0) {
        if (!signed) {
          $("changeStatus").textContent = "请填写拒收经办人。";
          $("changeActor").focus();
          return;
        }
      }
    }
    const key = JSON.stringify([snapshot.case_id, payload]);
    if (lastDraft?.key !== key) lastDraft = { key, id: crypto.randomUUID() };
    payload.request_id = lastDraft.id;
    const endpoint = "/api/sessions/" + thread + "/cases/" + snapshot.case_id;
    saving = true;
    $("saveChange").dataset.saving = "true";
    $("saveChange").disabled = true;
    $("changeStatus").textContent = "正在写入…";
    try {
      const updated = await api(endpoint + "/changes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (getState().snapshot?.case_id !== snapshot.case_id) return;
      replaceSnapshot(updated);
      $("changeNote").value = "";
      $("savedException").replaceChildren();
      if (payload.actor)
        localStorage.setItem("procurement-receiver/" + thread, payload.actor);
      const saved = updated.history.find(
        (x) => x.request_id === payload.request_id,
      );
      if (saved?.kind === "receipt") {
        const back = node("button", "text-action", "返回这笔跟单");
        back.type = "button";
        back.dataset.returnBatch = saved.doc_id;
        $("savedException").append(
          back,
          receiptVoucher(saved, thread, snapshot.case_id),
        );
      }
      if (saved?.rejected) $("savedException").append(exceptionLink(saved));
      lastDraft = null;
      $("changeStatus").textContent =
        "已登记，当前台账 R" + updated.revision + "。";
    } catch (err) {
      if (getState().snapshot?.case_id !== snapshot.case_id) return;
      if (err.status === 409) {
        const fresh = await api(endpoint).catch(() => null);
        if (fresh && getState().snapshot?.case_id === snapshot.case_id) {
          replaceSnapshot(fresh);
          if (
            $("changeKind").value === kind &&
            $("changeDoc").value === payload.doc_id
          ) {
            for (const field of $("changeFields").querySelectorAll("input")) {
              if (Object.hasOwn(originalInputs, field.name))
                field.value = originalInputs[field.name];
            }
            if (kind === "receipt") {
              $("change-received")?.dispatchEvent(new Event("input"));
              $("change-rejected")?.dispatchEvent(new Event("input"));
            }
          }
        }
      }
      $("changeStatus").textContent =
        err.status === 409
          ? "版本发生变化，请核对最新台账后再次登记。"
          : err.message;
    } finally {
      saving = false;
      delete $("saveChange").dataset.saving;
      $("saveChange").disabled = !doc();
    }
  };
  return draw;
}
