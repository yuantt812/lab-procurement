import { api, node } from "./shared.js";

const page = document.getElementById("exceptions");
const statusNames = { open: "待接手", working: "跟进中", closed: "已办结" };
const actionNames = { claim: "接手处理", progress: "记录进展", close: "办结" };

function button(label, className = "") {
  const control = node("button", className, label);
  control.type = "button";
  return control;
}
function setNotice(message, error = false) {
  const el = page.querySelector("#issueNotice");
  el.textContent = message;
  el.classList.toggle("is-error", error);
}
function dateAt(start, offset) {
  if (!start || !Number.isInteger(offset)) return "D+" + offset;
  const date = new Date(start.slice(0, 10) + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + offset);
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "UTC",
    month: "long",
    day: "numeric",
  }).format(date);
}
function timestamp(seconds) {
  if (!Number.isFinite(seconds)) return "";
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(seconds * 1000);
}

if (page) {
  page.innerHTML = `
    <header class="issue-head"><h1 id="exceptionsTitle" tabindex="-1">到货异常</h1>
    <span id="issueProject"></span></header>
    <div class="issue-toolbar" role="group" aria-label="按办理状态筛选">
      <button type="button" data-issue-filter="active">未办结</button>
      <button type="button" data-issue-filter="closed">已办结</button>
      <button type="button" data-issue-filter="all">全部</button>
    </div>
    <p id="issueNotice" role="status" aria-live="polite"></p>
    <div class="issue-columns">
      <section class="issue-list-panel" aria-label="异常单列表">
        <div class="issue-list-heading"><span>异常单 / 来源批次</span><span>办理状态</span></div>
        <div id="issueList"></div>
      </section>
      <article id="issueDetail" aria-label="异常单详情" hidden></article>
    </div>`;
  let context,
    selection,
    target,
    ticket = 0,
    filter = "active",
    issues = [],
    mutation = null;
  const drafts = new Map();
  const key = (c) =>
    c?.thread && (c.caseId || c.snapshot?.case_id)
      ? c.thread + "/" + (c.caseId || c.snapshot.case_id)
      : null;
  const url = (c) =>
    "/api/sessions/" +
    encodeURIComponent(c.thread) +
    "/cases/" +
    encodeURIComponent(c.caseId || c.snapshot.case_id) +
    "/exceptions";
  const band = (issue) => (issue.status === "closed" ? "closed" : "active");
  const scoped = (c, item) => key(c) + "/" + item.id;
  const status = (item) => statusNames[item.status] || item.status;
  const actorKey = () => "procurement-issue-signature-" + context.thread;
  function detailFact(name, value) {
    const pair = node("div");
    pair.append(node("dt", "", name), node("dd", "", value));
    return pair;
  }
  function readDraft(item) {
    const current = drafts.get(scoped(context, item));
    if (current) return current;
    let actor = "";
    try {
      actor = sessionStorage.getItem(actorKey()) || "";
    } catch {
      /* Storage can be unavailable. */
    }
    return { actor, note: "", request: null };
  }
  function matchesTarget(item, ref) {
    if (!ref) return false;
    if (
      ref.id === item.id ||
      ref.requestId === item.id ||
      (ref.requestId && ref.requestId === item.source_request_id)
    )
      return true;
    return (
      ref.docId === item.doc_id &&
      (ref.sourceRevision == null ||
        ref.sourceRevision === item.source_revision)
    );
  }
  function addLog(list, title, who, ts, note) {
    const row = node("li");
    row.append(
      node("strong", "", title),
      node(
        "span",
        "issue-log-meta",
        [who, timestamp(ts)].filter(Boolean).join(" · "),
      ),
    );
    if (note) row.append(node("p", "", note));
    list.append(row);
  }
  function renderDetail() {
    const detail = page.querySelector("#issueDetail");
    detail.replaceChildren();
    const item = issues.find((i) => i.id === selection);
    detail.hidden = !item;
    if (!item) return;
    const head = node("header", "issue-detail-head");
    const title = node("h2", "", item.id);
    title.tabIndex = -1;
    const state = node("span", "issue-state " + item.status, status(item));
    state.id = "issueState";
    head.append(title, state);
    const noteBox = node("div", "issue-reason");
    noteBox.append(node("strong", "", "拒收原因"), node("p", "", item.reason));
    const facts = node("dl", "issue-facts");
    const receipt = node("a", "issue-source", "收货回单");
    receipt.href =
      "/api/sessions/" +
      encodeURIComponent(context.thread) +
      "/cases/" +
      encodeURIComponent(item.case_id) +
      "/receipts/" +
      item.source_revision +
      "/print";
    receipt.target = "_blank";
    receipt.rel = "noopener";
    const receiptFact = detailFact("验收凭证", "");
    receiptFact.lastChild.append(receipt);
    const unit = item.arrival_notice?.unit || "件";
    const source = button(item.doc_id, "issue-source");
    source.dataset.filter = "transit";
    source.dataset.query = item.doc_id;
    const input = detailFact("原到货单", "");
    input.lastChild.append(source);
    facts.append(
      input,
      detailFact("物料型号", item.sku || "未登记"),
      detailFact("签收日期", dateAt(item.project_start, item.day)),
      detailFact("收货登记人", item.reported_by || "原单未登记"),
      detailFact(
        "实收 / 合格 / 拒收",
        [item.received, item.accepted, item.rejected].join(" / ") + " " + unit,
      ),
      detailFact("跟进人", item.assignee || "待接手"),
      receiptFact,
    );
    detail.append(head, noteBox, facts);
    if (item.status === "closed") {
      const outcome = node("div", "issue-outcome");
      outcome.append(node("h3", "", "处理结果"), node("p", "", item.outcome));
      detail.append(outcome);
    } else {
      const form = node("form", "issue-action-form");
      const draft = readDraft(item);
      const actor = node("input");
      actor.id = "issueActor";
      actor.name = "actor";
      actor.maxLength = 40;
      actor.required = true;
      actor.autocomplete = "off";
      actor.value = draft.actor;
      const label = node("label", "", "经办人");
      label.htmlFor = actor.id;
      const note = node("textarea");
      note.id = "issueNote";
      note.name = "note";
      note.maxLength = 500;
      note.rows = 2;
      note.value = draft.note;
      note.required = item.status === "working";
      const description = node(
        "label",
        "",
        item.status === "open" ? "接手备注（选填）" : "跟进记录或办结结果",
      );
      description.htmlFor = note.id;
      const keep = () => {
        actor.setCustomValidity("");
        note.setCustomValidity("");
        drafts.set(scoped(context, item), {
          actor: actor.value,
          note: note.value,
          request: null,
        });
      };
      actor.addEventListener("input", keep);
      note.addEventListener("input", keep);
      form.append(label, actor, description, note);
      const controls = node("div", "issue-action-buttons");
      const actions =
        item.status === "open" ? ["claim"] : ["progress", "close"];
      for (const name of actions) {
        const btn = button(
          actionNames[name],
          name === "close" ? "issue-secondary" : "issue-primary",
        );
        btn.type = "submit";
        btn.dataset.issueAction = name;
        btn.disabled = Boolean(mutation);
        controls.append(btn);
      }
      form.append(controls);
      detail.append(form);
      form.onsubmit = async (event) => {
        event.preventDefault();
        if (mutation) return;
        const action = event.submitter?.dataset.issueAction || actions[0];
        const signer = actor.value.trim(),
          reason = note.value.trim();
        if (!signer || (action !== "claim" && !reason)) {
          const field = !signer ? actor : note;
          field.setCustomValidity(
            !signer ? "请填写经办人。" : "请填写跟进记录或办结结果。",
          );
          field.reportValidity();
          return;
        }
        const captured = context,
          id = scoped(captured, item);
        const payload = {
          expected_version: item.version,
          action,
          actor: signer,
          note: reason,
        };
        const fingerprint = JSON.stringify(payload);
        const prior = drafts.get(id)?.request;
        const request =
          prior?.fingerprint === fingerprint
            ? prior
            : { fingerprint, id: crypto.randomUUID() };
        drafts.set(id, { actor: signer, note: reason, request });
        mutation = id;
        for (const control of controls.querySelectorAll("button"))
          control.disabled = true;
        setNotice("正在保存…");
        try {
          const updated = await api(
            url(captured) + "/" + encodeURIComponent(item.id) + "/actions",
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ ...payload, request_id: request.id }),
            },
          );
          if (key(captured) !== key(context)) return;
          drafts.delete(id);
          try {
            sessionStorage.setItem(actorKey(), signer);
          } catch {
            /* Optional convenience. */
          }
          mutation = null;
          const result = updated.item || updated;
          filter =
            result.status === "closed" || action === "close"
              ? "closed"
              : "active";
          selection = item.id;
          const refreshed = await load();
          if (refreshed) setNotice(
            action === "close"
              ? item.id + " 已办结，库存数量以收货记录为准。"
              : item.id + " 已保存。",
          );
          window.dispatchEvent(
            new CustomEvent("procurement-exception-updated", {
              detail: { thread: captured.thread, caseId: captured.caseId },
            }),
          );
        } catch (error) {
          if (key(captured) !== key(context)) return;
          mutation = null;
          if (error.status === 409) await load();
          setNotice(error.message, true);
        } finally {
          if (mutation === id) mutation = null;
          if (key(captured) === key(context))
            for (const control of controls.querySelectorAll("button"))
              control.disabled = false;
        }
      };
    }
    const logTitle = node("h3", "issue-log-title", "办理记录");
    const log = node("ol", "issue-log");
    for (const entry of [...(item.history || [])].reverse()) {
      addLog(
        log,
        actionNames[entry.action] || entry.action,
        entry.actor,
        entry.ts,
        entry.note,
      );
    }
    addLog(
      log,
      "收货时登记拒收",
      item.reported_by,
      item.created_at,
      item.reason,
    );
    detail.append(logTitle, log);
  }
  function draw() {
    let available = issues.filter(
      (i) => filter === "all" || band(i) === filter,
    );
    if (!available.some((i) => i.id === selection))
      selection = available[0]?.id;
    const options = { active: "未办结", closed: "已办结", all: "全部" };
    for (const btn of page.querySelectorAll("[data-issue-filter]")) {
      const value = btn.dataset.issueFilter;
      btn.setAttribute("aria-pressed", String(value === filter));
      btn.textContent =
        options[value] +
        " (" +
        issues.filter((i) => value === "all" || band(i) === value).length +
        ")";
    }
    const list = page.querySelector("#issueList");
    list.replaceChildren();
    if (!available.length) {
      const block = node("div", "issue-empty");
      block.append(
        node(
          "h2",
          "",
          issues.length
            ? "没有" + options[filter] + "的异常单"
            : "尚无到货异常",
        ),
        node(
          "p",
          "",
          issues.length
            ? "可切换状态查看其他记录。"
            : "收货时登记的拒收数量和原因会出现在这里。",
        ),
      );
      if (!issues.length) {
        const back = button("查看到货批次", "issue-source");
        back.dataset.open = "overview";
        block.append(back);
      }
      list.append(block);
    }
    for (const item of available) {
      const btn = button("", "issue-list-row");
      btn.dataset.exceptionId = item.id;
      btn.setAttribute("aria-pressed", String(item.id === selection));
      const cell = node("span", "issue-list-copy");
      cell.append(
        node("strong", "", item.id),
        node(
          "small",
          "",
          item.doc_id + " · " + item.sku + " · 拒收 " + item.rejected + " " + (item.arrival_notice?.unit || "件"),
        ),
      );
      const label = node("span", "issue-state " + item.status, status(item));
      btn.append(cell, label);
      btn.onclick = () => {
        selection = item.id;
        draw();
        const active = Array.from(list.querySelectorAll("button")).find(
          (b) => b.dataset.exceptionId === selection,
        );
        active?.focus({ preventScroll: true });
        if (matchMedia("(max-width: 690px)").matches)
          page.querySelector("#issueDetail h2")?.focus();
      };
      list.append(btn);
    }
    renderDetail();
  }
  async function load() {
    if (!key(context) || page.hidden) return;
    const captured = context,
      current = ++ticket;
    try {
      const response = await api(url(captured));
      if (current !== ticket || key(captured) !== key(context)) return;
      issues = response.items;
      if (target) {
        const item = issues.find((i) => matchesTarget(i, target));
        if (item) {
          selection = item.id;
          filter = band(item);
        }
        target = null;
      }
      setNotice("");
      draw();
      return true;
    } catch (error) {
      if (current !== ticket || key(captured) !== key(context)) return;
      setNotice(error.message, true);
      const retry = button("重新读取", "issue-source");
      retry.onclick = load;
      page.querySelector("#issueNotice").append(" ", retry);
    }
  }
  function enter(detail, opened) {
    if (!key(detail)) return;
    if (key(context) !== key(detail)) {
      ticket++;
      issues = [];
      selection = null;
      target = null;
      filter = "active";
      mutation = null;
      page.querySelector("#issueDetail").hidden = true;
      page.querySelector("#issueList").replaceChildren();
    }
    context = detail;
    page.querySelector("#issueProject").textContent =
      context.snapshot?.rows.find((r) => r.kind === "request")?.doc_id ||
      context.caseId;
    if (opened) target = detail;
    if (!page.hidden) load();
  }
  for (const btn of page.querySelectorAll("[data-issue-filter]"))
    btn.onclick = () => {
      filter = btn.dataset.issueFilter;
      selection = null;
      setNotice("");
      draw();
    };
  window.addEventListener("procurement-context", (e) => enter(e.detail, false));
  window.addEventListener("procurement-exceptions-open", (e) =>
    enter(e.detail, true),
  );
  enter(window.procurementWorkspace?.context?.(), true);
}
