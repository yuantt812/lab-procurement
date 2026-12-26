import { $, api, money, node, option, readStore, roomName } from "./shared.js";
import { renderIcon } from "./icons.js";

const prompts = {
  mixed: (code) =>
    "核验 " +
    code +
    "，结合校内规则和厂家规格，给出采购分单、分批安装与预算结论，生成采购核验文件供下载。",
  stock: (code) =>
    "仅查 " +
    code +
    " 台账，分别列出 Dell P2425H 和 Dell E2425H 的账面量、锁定量、可调拨量、在途数量和到货日。",
  web: () =>
    "只查厂家公开资料，列出 Dell P2425H 和 Dell E2425H 的原生视频输入，附出处，直接在页面回答。",
};
const labels = {
  session_created: "开始核验",
  route: "确定检索范围",
  model_choice: "选择模型分支",
  assistant_call: "调度专家",
  tool_start: "调用工具",
  call_end: "调用结束",
  source_result: "读取证据",
  rate_limited: "检索限流",
  file_read: "读取文件",
  file_write: "写入文件",
  evidence_gap: "证据缺口",
  task_result: "生成结论",
};
const names = {
  ledger: "数据库专家",
  rules: "制度专家",
  web: "网络专家",
  query_ledger: "查询采购台账",
  model_ports: "核对厂家规格",
  list_assistants: "定位规则助手",
  find_clauses: "检索规则原文",
  publish_result: "生成采购交付物",
  mixed: "综合核验",
  stock: "库存查询",
  public: "公开规格",
  tavily: "Tavily",
  local: "本地制度索引",
  mysql: "MySQL",
  ragflow: "RAGFlow",
  portable: "SQLite",
};
const endpoint = (s) => "/api/sessions/" + s.thread + "/runs/" + s.run;
// Keep the observed sources with this run. The settings dialog only describes configuration.
function recordSource(state, event) {
  const used = state.used || (state.used = {});
  if (event.event === "model_choice" && event.model === "deepseek-flash")
    used.router = "DeepSeek Flash";
  if (event.event === "rate_limited") used.web = "Tavily 限流";
  if (event.event !== "source_result") return;
  const provider = names[event.source] || event.source;
  if (event.rows) used.ledger = provider + " " + event.rows + " 行";
  if (event.operation === "retrieval") {
    const status = event.missing.length
      ? "缺 " + event.missing.length + " 条"
      : event.conflicts.length
        ? "条款有冲突"
        : event.clauses.length + " 条已核对";
    used.rules = provider + " " + event.edition + " " + status;
  }
  if (event.source === "tavily")
    used.web = event.operation === "cache_hit" ? "Tavily 缓存" : "Tavily 联网";
  if (event.operation === "product")
    used.web = event.source === "snapshot" ? "厂家规格快照" : "Exa 联网";
}

function link(label, url, name) {
  const a = node("a", "file-link");
  a.href = url;
  if (name) a.download = name;
  a.append(renderIcon("download"), document.createTextNode(label));
  return a;
}
function answerContent(text) {
  const fragment = document.createDocumentFragment();
  let offset = 0;
  for (const match of text.matchAll(/https?:\/\/[^\s<>。，；（）]+/g)) {
    fragment.append(document.createTextNode(text.slice(offset, match.index)));
    const a = node("a", "source-url", match[0]);
    a.href = match[0];
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    fragment.append(a);
    offset = match.index + match[0].length;
  }
  fragment.append(document.createTextNode(text.slice(offset)));
  return fragment;
}
function labelOf(e) {
  if (e.event === "cache_write_error") return "厂家资料缓存未写入，本次仍使用在线结果";
  if (e.event === "source_result" && e.operation === "cache_hit") {
    return "Tavily · 复用厂家规格（" + new Date(e.captured_at * 1000).toLocaleString("zh-CN") + "）";
  }
  if (e.event === "rate_limited") return "Tavily 限流，" + e.retry_after + " 秒后可重试";
  if (e.event === "source_result" && e.operation === "retrieval") {
    const check = e.conflicts?.length ? "制度需复核" : e.missing?.length ? "制度不全" : "制度已核对";
    return check + " · " + (names[e.source] || e.source) + " " + e.edition;
  }
  if (e.event === "source_result" && e.source === "tavily") {
    return "Tavily · " + (e.operation === "extract" ? "提取厂家原文" : "检索厂家页面");
  }
  const key = e.name || e.intent || e.value || e.source || "";
  return (
    (labels[e.event] || e.event) + (key ? " · " + (names[key] || key) : "")
  );
}
function signed(val, formatter = String) {
  return (val > 0 ? "+" : "") + formatter(val);
}
function compareCell(title, current, delta) {
  const el = node("div");
  el.append(
    node("span", "row-sub", title),
    node("strong", "", current),
    node("small", "row-sub", delta),
  );
  return el;
}

export function setupVerify(getState, selectCase, lockSelect) {
  let current = {},
    socket = null,
    retry = null,
    launching = false,
    choices = [];
  const sessionKey = (code) => "procurement-run-" + code;
  const active = () => launching || Boolean(current.run && !current.done);
  function save() {
    sessionStorage.setItem("labRun", JSON.stringify(current));
    if (current.thread && current.case_id)
      localStorage.setItem(
        "procurement-run/" + current.thread + "/" + current.case_id,
        JSON.stringify(current),
      );
    sessionStorage.setItem(
      sessionKey(current.case_id),
      JSON.stringify(current),
    );
  }
  function drawScope() {
    const snapshot = getState().snapshot,
      scope = $("inputScope");
    scope.hidden = Boolean(current.run) || !snapshot;
    if (scope.hidden) return;
    const rows = snapshot.rows,
      request = rows.find((r) => r.kind === "request");
    const rooms = rows.filter((r) => r.kind === "room");
    const task = $("question").value;
    const template = Object.keys(prompts).find(
      (key) => prompts[key](snapshot.case_id) === task,
    );
    const sources = {
      mixed: "采购台账、校内制度、厂家规格",
      stock: "库存与在途调拨台账",
      web: "厂家公开规格",
    };
    const targets =
      template === "web"
        ? "Dell P2425H / E2425H"
        : template === "stock"
          ? rows.filter(
              (r) =>
                ["stock", "transit"].includes(r.kind) &&
                ["P2425H", "E2425H"].includes(r.sku),
            ).length + " 笔显示器库存与在途记录"
          : rooms.map((r) => roomName(r.room) + " " + r.qty + " 位").join("、");
    const details = [
      [
        "申请依据",
        snapshot.case_id +
          " / " +
          request.doc_id +
          " · 台账 R" +
          snapshot.revision,
      ],
      ["项目单据", rows.length + " 份 · 申请制度版本 " + request.edition],
      ["核对对象", targets],
      ["检索范围", sources[template] || "按任务说明调度，提交后可查看实际记录"],
    ];
    scope.replaceChildren(
      ...details.map(([key, value]) => {
        const line = node("div");
        line.append(node("dt", "", key), node("dd", "", value));
        return line;
      }),
    );
  }
  function draw() {
    drawScope();
    $("assist").textContent = current.assist || 0;
    $("tools").textContent = current.tools || 0;
    $("status").textContent = launching
      ? "正在提交"
      : current.done
        ? { done: "已完成", failed: "执行失败", interrupted: "服务中断" }[
            current.outcome
          ] || "已结束"
        : current.run
          ? "执行中"
          : "待提交";
    $("submit").disabled = active() || !getState().snapshot;
    $("runVersion").textContent = Number.isInteger(current.revision)
      ? "核验台账 R" + current.revision
      : "";
    const review = current.done &&
      (current.outcome !== "done" || (current.answer || "").includes("待核验"));
    const icon = $("resultIcon");
    icon.closest(".result-panel").classList.toggle("needs-review", Boolean(review));
    const iconName = review ? "clock" : "verify";
    if (icon.dataset.icon !== iconName) {
      icon.dataset.icon = iconName;
      icon.replaceChildren(renderIcon(iconName).firstElementChild);
    }
    const used = current.used || {};
    const evidence = [used.ledger, used.rules, used.web, used.router].filter(Boolean);
    $("sourcesUsed").hidden = !current.done || !evidence.length;
    $("sourcesUsed").textContent = evidence.join("　·　");
    $("answer").classList.toggle("empty-answer", !current.answer);
    $("answer").replaceChildren(
      answerContent(
        current.answer ||
          (current.run
            ? "正在读取证据与生成结论…"
            : "完成一次核验后，这里会显示结论及可下载的交付文件。"),
      ),
    );
    lockSelect(active());
    const lines = (current.lines || [])
      .slice(-60)
      .reverse()
      .map((entry) => {
        const li = node("li");
        if (typeof entry === "string") {
          li.textContent = entry;
          return li;
        }
        li.append(
          node("small", "", String(entry.seq).padStart(2, "0")),
          node("span", "", entry.text),
        );
        return li;
      });
    $("log").replaceChildren(
      ...(lines.length ? lines : [node("li", "empty", "等待提交核验任务。")]),
    );
  }
  function stop() {
    clearTimeout(retry);
    retry = null;
    if (socket) {
      socket.onclose = null;
      socket.onmessage = null;
      socket.close();
      socket = null;
    }
  }
  async function showComparison() {
    const from = $("compareSelect").value,
      rid = current.run,
      wrap = $("compareResult");
    if (!from || !rid) return;
    wrap.textContent = "正在读取核验差异…";
    try {
      const c = await api(
        endpoint(current) + "/comparison?against=" + encodeURIComponent(from),
      );
      if (rid !== current.run || from !== $("compareSelect").value) return;
      const metrics = node("div", "compare-metrics");
      metrics.append(
        compareCell(
          "本次预计支出",
          "¥" + money(c.after.total),
          "较基准 " + signed(c.delta.total, money) + " 元",
        ),
        compareCell(
          "可交付工位",
          c.after.served + "/" + c.after.demand + " 位",
          "较基准 " + signed(c.delta.served) + " 位",
        ),
        compareCell(
          "预算余额",
          "¥" + money(c.after.balance),
          "较基准 " + signed(c.delta.balance, money) + " 元",
        ),
      );
      const table = node("table"),
        head = node("thead"),
        tr = node("tr"),
        body = node("tbody");
      ["差异项目", "基准", "本次", "变化"].forEach((t) =>
        tr.append(node("th", "", t)),
      );
      head.append(tr);
      table.append(head, body);
      function row(label, entry, amount) {
        const t = node("tr"),
          f = (x) => (amount ? money(x) + " 元" : x + " 位");
        [
          label,
          f(entry.before),
          f(entry.after),
          signed(entry.delta, f),
        ].forEach((text) => t.append(node("td", "", text)));
        body.append(t);
      }
      c.rooms.forEach((r) => row(roomName(r.room), r, false));
      c.vendors.forEach((v) => row(v.vendor, v, true));
      const scroll = node("div", "table-scroll compare-table");
      scroll.append(table);
      wrap.replaceChildren(metrics, scroll);
    } catch (e) {
      if (rid === current.run) wrap.textContent = e.message;
    }
  }
  $("compareSelect").onchange = showComparison;
  async function showFiles() {
    const { thread, run: rid, case_id: code } = current;
    if (!rid || !current.done || current.outcome !== "done") return;
    const runBase = endpoint(current);
    const [files, analyses] = await Promise.allSettled([
      api(runBase + "/files"),
      api("/api/sessions/" + thread + "/cases/" + code + "/analyses"),
    ]);
    if (current.run !== rid) return;
    const fileBox = $("files"),
      finance = $("finance");
    if (files.status === "fulfilled") {
      fileBox.replaceChildren(
        ...files.value.map((f) =>
          link(
            "下载 " + f.name,
            runBase + "/files/" + encodeURIComponent(f.name),
            f.name,
          ),
        ),
      );
    } else fileBox.textContent = files.reason.message;
    if (analyses.status !== "fulfilled") {
      finance.textContent = "财务记录暂时无法读取。";
      return;
    }
    choices = analyses.value;
    const plan = choices.find((item) => item.run_id === rid);
    if (!plan) return;
    window.dispatchEvent(new Event("procurement-reviewed"));
    const metrics = $("resultMetrics");
    metrics.replaceChildren(
      ...[
        ["可交付工位", plan.served + "/" + plan.demand + " 位"],
        ["预计支出", "¥" + money(plan.total)],
        ["预算余额", "¥" + money(plan.balance)],
      ].map(([title, value]) => {
        const box = node("div");
        box.append(node("span", "row-sub", title), node("strong", "", value));
        return box;
      }),
    );
    metrics.hidden = false;
    finance.replaceChildren(
      link("导出财务分单（CSV）", runBase + "/finance.csv"),
    );
    if (plan.funded_plan) {
      const alt = plan.funded_plan;
      const box = node("div", "funded-box");
      box.append(
        node("strong", "", "预算内备选测算"),
        node(
          "p",
          "",
          "按预算可保 " +
            alt.served +
            "/" +
            alt.demand +
            " 个工位，支出 ¥" +
            money(alt.total) +
            "，结余 ¥" +
            money(alt.balance) +
            "。",
        ),
        link("导出预算内备选分单（CSV）", runBase + "/finance.csv?plan=funded"),
      );
      finance.append(box);
    }
    if (choices.length === 1)
      finance.append(
        node(
          "p",
          "row-sub",
          "当前为首份完整分单，取得第二次核验结果后可对照差异。",
        ),
      );
    const older = choices.slice(choices.findIndex((x) => x.run_id === rid) + 1);
    if (older.length) {
      $("compareSelect").replaceChildren(
        ...older.map((item) =>
          option(
            item.run_id,
            "R" + item.revision + " · " + item.run_id.slice(0, 8),
          ),
        ),
      );
      $("comparisonPanel").hidden = false;
      await showComparison();
    }
  }
  function connect() {
    if (!current.run || current.done) return;
    const { thread, run: rid } = current;
    const sock = new WebSocket(
      (location.protocol === "https:" ? "wss" : "ws") +
        "://" +
        location.host +
        "/ws/" +
        thread +
        "/" +
        rid +
        "?after=" +
        (current.seq || 0),
    );
    socket = sock;
    sock.onmessage = ({ data }) => {
      const e = JSON.parse(data);
      if (current.run !== rid || e.seq <= current.seq) return;
      if (e.seq !== current.seq + 1) {
        sock.close();
        return;
      }
      if (e.event === "assistant_call") current.assist++;
      if (e.event === "tool_start") current.tools++;
      recordSource(current, e);
      if (e.event === "task_result") {
        current.done = true;
        current.answer = e.answer;
        current.outcome = e.state;
      }
      current.lines.push({ seq: e.seq, text: labelOf(e) });
      current.lines = current.lines.slice(-60);
      current.seq = e.seq;
      save();
      draw();
      if (current.done)
        showFiles().catch((err) => {
          $("files").textContent = err.message;
        });
    };
    sock.onclose = async () => {
      if (current.run !== rid || current.done) return;
      $("status").textContent = "正在重连";
      // A terminal run can close without replaying anything when the last
      // event was received immediately before the page was suspended.
      const row = await api(endpoint(current)).catch(() => null);
      if (current.run !== rid || current.done) return;
      if (row?.state === "interrupted") {
        current.done = true;
        current.outcome = row.state;
        current.answer = row.answer || "服务中断，请重新发起核验。";
        save();
        draw();
        return;
      }
      retry = setTimeout(connect, 650);
    };
  }
  function preset(key) {
    $("question").value = prompts[key](current.case_id);
    current.draft = $("question").value;
    drawScope();
    save();
    document
      .querySelectorAll("[data-preset]")
      .forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.preset === key)),
      );
  }
  document
    .querySelectorAll("[data-preset]")
    .forEach((b) => (b.onclick = () => preset(b.dataset.preset)));
  $("question").addEventListener("input", () => {
    current.draft = $("question").value;
    drawScope();
    save();
    document
      .querySelectorAll("[data-preset]")
      .forEach((b) => b.setAttribute("aria-pressed", "false"));
  });
  function restore(code) {
    stop();
    const { thread } = getState(),
      legacy = readStore("labRun", null);
    const previousCode =
      legacy?.case_id || legacy?.question?.match(/LAB-\d+/)?.[0] || "LAB-001";
    let durable = null;
    try {
      durable = JSON.parse(
        localStorage.getItem("procurement-run/" + thread + "/" + code),
      );
    } catch {}
    const candidate = [
      durable,
      readStore(sessionKey(code), null),
      legacy && previousCode === code ? { ...legacy, case_id: code } : null,
    ].find((record) => record?.thread === thread);
    current =
      candidate?.thread === thread
        ? candidate
        : { case_id: code, thread, seq: 0, assist: 0, tools: 0, lines: [] };
    $("resultMetrics").hidden = true;
    $("files").replaceChildren();
    $("finance").replaceChildren();
    $("comparisonPanel").hidden = true;
    $("question").value =
      current.draft || current.question || prompts.mixed(code);
    document
      .querySelectorAll("[data-preset]")
      .forEach((b) =>
        b.setAttribute(
          "aria-pressed",
          String(prompts[b.dataset.preset](code) === $("question").value),
        ),
      );
    draw();
    save();
    if (current.done)
      showFiles().catch((e) => {
        $("files").textContent = e.message;
      });
    else connect();
  }
  $("verifyForm").onsubmit = async (e) => {
    e.preventDefault();
    if (active()) return;
    const question = $("question").value.trim(),
      explicit = question.match(/\bLAB-\d+\b/i)?.[0].toUpperCase();
    if (question.length < 2) {
      $("status").textContent = "请输入至少两个字符。";
      return;
    }
    // Keep the selected project, submitted prompt and frozen run in agreement.
    if (explicit && explicit !== current.case_id) {
      if (!getState().available.includes(explicit)) {
        $("status").textContent = "任务中的项目编号不存在。";
        return;
      }
      try {
        await selectCase(explicit);
      } catch (e) {
        $("status").textContent = e.message;
        return;
      }
      if (active()) {
        $("status").textContent = "该项目已有核验任务正在执行。";
        return;
      }
      $("question").value = question;
    }
    const { thread, snapshot } = getState();
    if (!snapshot) return;
    launching = true;
    draw();
    try {
      const file = $("upload").files[0];
      if (file) {
        const body = new FormData();
        body.append("file", file);
        await api(
          "/api/sessions/" +
            thread +
            "/uploads?case_id=" +
            encodeURIComponent(snapshot.case_id),
          { method: "POST", body },
        );
      }
      const run = await api("/api/sessions/" + thread + "/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ case_id: snapshot.case_id, question }),
      });
      stop();
      current = {
        thread,
        case_id: snapshot.case_id,
        run: run.run_id,
        revision: run.case_revision,
        seq: 0,
        assist: 0,
        tools: 0,
        lines: [],
        done: false,
        question,
        draft: question,
      };
      save();
      $("resultMetrics").hidden = true;
      $("files").replaceChildren();
      $("finance").replaceChildren();
      $("comparisonPanel").hidden = true;
      $("upload").value = "";
      launching = false;
      draw();
      connect();
    } catch (err) {
      launching = false;
      draw();
      $("status").textContent = err.message;
    }
  };
  return { restore, draw, active };
}
