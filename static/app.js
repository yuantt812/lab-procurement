import { $, api, cases, node, option, readStore } from "./shared.js";
import { hydrateIcons } from "./icons.js";
import { setupLedger } from "./ledger-view.js";
import { drawOverview } from "./overview.js";
import { setupVerify } from "./verify-view.js";

import { setupIntake, businessDate } from "./intake.js";
import {
  setupWorkspaces,
  lastWorkspace,
  lastProject,
  rememberWorkspace,
} from "./workspaces.js";
hydrateIcons();
const pages = {
  overview: "到货跟单",
  exceptions: "到货异常",
  plan: "项目计划",
  ledger: "现场台账",
  verify: "核验中心",
};
const state = {
  thread: null,
  available: [],
  calendars: {},
  calendar: null,
  snapshot: null,
};
const context = () => ({
  thread: state.thread,
  caseId: state.snapshot?.case_id,
  snapshot: state.snapshot,
  calendar: state.calendar,
});
let activeException = {};
const drawIntake = setupIntake(() => state, navigate);
let request = 0,
  loading = true;
const drawLedger = setupLedger(() => state, replaceSnapshot);
const verify = setupVerify(
  () => state,
  selectCase,
  (locked) => {
    $("caseSelect").disabled = locked || loading;
  },
);

const headingIds = {
  overview: "intakeTitle",
  plan: "caseTitle",
  exceptions: "exceptionsTitle",
  ledger: "ledgerTitle",
  verify: "verifyTitle",
};
function viewFromURL() {
  const key = location.hash.replace(/^#\/?/, "");
  return Object.hasOwn(pages, key) ? key : "overview";
}
function renderPage(id, focus = false) {
  for (const page of document.querySelectorAll(".page"))
    page.hidden = page.id !== id;
  for (const button of document.querySelectorAll("[data-nav]")) {
    if (button.dataset.nav === id) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  if (id === "exceptions")
    window.dispatchEvent(
      new CustomEvent("procurement-exceptions-open", {
        detail: { ...context(), ...activeException },
      }),
    );
  document.title = pages[id] + " · 设备采购工作台";
  if (focus) $(headingIds[id])?.focus({ preventScroll: true });
  if (focus) window.scrollTo({ top: 0, behavior: "instant" });
}
function go(id) {
  if (viewFromURL() !== id) history.pushState({ view: id }, "", "#/" + id);
  renderPage(id, true);
}
function navigate(page, opts = {}) {
  if (!Object.hasOwn(pages, page)) return;
  if (page === "exceptions") activeException = opts;
  go(page);
  if (page !== "ledger" || !state.snapshot) return;
  const { filter, edit, query = "", doc, day } = opts;
  if (filter) {
    $("rowFilter").value = filter;
    $("rowSearch").value = query;
    delete $("rowSearch").dataset.day;
    if (day !== undefined) {
      $("rowSearch").dataset.day = day;
      $("rowSearch").value = "D+" + day;
    }
    $("rowFilter").dispatchEvent(new Event("change"));
    $("rowSearch").focus();
    return;
  }
  if (edit) {
    $("changeKind").value = edit;
    $("changeKind").dispatchEvent(new Event("change"));
    if (doc) {
      $("changeDoc").value = doc;
      $("changeDoc").dispatchEvent(new Event("change"));
    }
    $("changeTitle").focus();
  }
}
document.addEventListener("click", (event) => {
  const b = event.target.closest("button");
  if (!b) return;
  const { nav, open, filter, edit } = b.dataset;
  if (nav || open) navigate(nav || open);
  else if (filter || edit) navigate("ledger", b.dataset);
});
async function refresh() {
  const { thread, snapshot } = state;
  if (!thread || !snapshot) return;
  const id = snapshot.case_id;
  const next = await api("/api/sessions/" + thread + "/cases/" + id);
  if (state.thread === thread && state.snapshot?.case_id === id)
    replaceSnapshot(next);
  return context();
}
window.procurementWorkspace = { context, refresh, open: navigate };
document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  $("workspace").focus();
});
window.addEventListener("popstate", () => renderPage(viewFromURL(), true));
window.addEventListener("hashchange", () => renderPage(viewFromURL(), true));
renderPage(viewFromURL());
let reviewLoad = 0;
async function refreshReview() {
  const { snapshot, thread } = state;
  if (!snapshot || !thread) return;
  const token = ++reviewLoad;
  try {
    const history = await api(
      "/api/sessions/" + thread + "/cases/" + snapshot.case_id + "/analyses",
    );
    if (token !== reviewLoad) return;
    const latest = history[0];
    $("reviewState").textContent = !latest
      ? "待核验"
      : latest.revision === snapshot.revision
        ? "已核验 R" + latest.revision
        : "变更待复核 · 最近核验 R" + latest.revision;
  } catch {
    if (token === reviewLoad) $("reviewState").textContent = "核验状态暂不可用";
  }
}
window.addEventListener("procurement-reviewed", refreshReview);
function replaceSnapshot(s) {
  state.snapshot = s;
  $("online").lastElementChild.textContent = "台账已连接";
  $("online").dataset.state = "ready";
  state.calendar = state.calendars[s.case_id] || {};
  $("businessDate").textContent = state.calendar.business_date
    ? "业务日 " + businessDate(state.calendar, state.calendar.business_day)
    : "业务日期未配置";
  drawOverview(s);
  drawIntake();
  refreshReview();
  drawLedger(s);
  verify.draw();
  window.dispatchEvent(
    new CustomEvent("procurement-context", { detail: context() }),
  );
}
function showError(message) {
  const box = $("errorBanner");
  box.hidden = false;
  $("online").lastElementChild.textContent = "连接异常";
  $("online").dataset.state = "error";
  const retry = node("button", "", "重新连接");
  retry.type = "button";
  retry.onclick = () => location.reload();
  box.replaceChildren(document.createTextNode(message + " "), retry);
}
async function selectCase(code, thread = state.thread) {
  const ticket = ++request;
  loading = true;
  $("caseSelect").disabled = true;
  $("caseSelect").value = code;
  try {
    const snapshot = await api(
      "/api/sessions/" + thread + "/cases/" + encodeURIComponent(code),
    );
    if (ticket !== request) return;
    loading = false;
    $("errorBanner").hidden = true;
    $("changeStatus").textContent = "";
    $("changeNote").value = "";
    $("rowSearch").value = "";
    delete $("rowSearch").dataset.day;
    $("rowFilter").value = "all";
    const changed = state.snapshot?.case_id !== code || state.thread !== thread;
    if (changed) {
      activeException = {};
      $("savedException").replaceChildren();
      $("changeActor").value = "";
    }
    state.thread = thread;
    replaceSnapshot(snapshot);
    verify.restore(code);
    rememberWorkspace(thread, code);
    const url = new URL(location.href);
    if (url.searchParams.has("case") && url.searchParams.get("case") !== code) {
      url.searchParams.set("case", code);
      history.replaceState(history.state, "", url);
    }
  } catch (e) {
    if (ticket !== request) return;
    loading = false;
    if (state.snapshot) $("caseSelect").value = state.snapshot.case_id;
    $("caseSelect").disabled = false;
    showError(e.message);
    throw e;
  }
}
$("caseSelect").onchange = () => {
  $("upload").value = "";
  selectCase($("caseSelect").value).catch(() => {});
};
async function boot() {
  const old = readStore("labRun", null);
  const [available, config] = await Promise.all([
    api("/api/cases"),
    api("/api/config"),
  ]);
  const providerNames = {
    portable: "SQLite",
    mysql: "MySQL",
    local: "本地制度库",
    ragflow: "RAGFlow",
    snapshot: "归档规格",
    exa: "Exa",
    tavily: "Tavily",
    rules: "规则路由",
    model: "模型路由",
    deepseek: "DeepSeek 官方模型",
  };
  $("providers").textContent = [
    config.DB_PROVIDER,
    config.WEB_PROVIDER,
    config.RULE_PROVIDER,
    config.ROUTER_PROVIDER,
  ]
    .map((x) => providerNames[x] || x)
    .join(" · ");
  state.available = available.map((c) => c.case_id);
  state.calendars = Object.fromEntries(available.map((x) => [x.case_id, x]));
  const baseCases = ["LAB-005", "LAB-001"];
  const choices = (name, ids) => {
    const group = document.createElement("optgroup");
    group.label = name;
    group.append(
      ...ids.map((code) =>
        option(code, (cases[code]?.[0] || code) + " · " + code),
      ),
    );
    return group;
  };
  $("caseSelect").replaceChildren(
    choices(
      "采购项目",
      baseCases.filter((code) => state.available.includes(code)),
    ),
    choices(
      "压力测试",
      state.available.filter((code) => !baseCases.includes(code)),
    ),
  );
  const prior =
    sessionStorage.getItem("procurement-session") ||
    lastWorkspace() ||
    old?.thread;
  const preferred =
    sessionStorage.getItem("procurement-case") || lastProject(prior);
  const linked = new URL(location.href).searchParams.get("case");
  const legacy = old?.case_id || old?.question?.match(/LAB-\d+/)?.[0];
  const first = [linked, preferred, legacy, "LAB-005", ...state.available].find(
    (code) => state.available.includes(code),
  );
  if (!first) throw Error("当前没有可读取的项目。");
  state.thread = prior;
  if (state.thread) {
    try {
      await selectCase(first);
      return;
    } catch (e) {
      if (e.status !== 404) throw e;
    }
  }
  state.thread = (await api("/api/sessions", { method: "POST" })).thread_id;
  sessionStorage.setItem("procurement-session", state.thread);
  await selectCase(first);
}
setupWorkspaces(
  state,
  async (thread, code) => {
    await selectCase(code, thread);
    navigate("overview");
  },
  () => verify.active() || $("saveChange").dataset.saving === "true",
);
boot().catch((e) => showError(e.message));
