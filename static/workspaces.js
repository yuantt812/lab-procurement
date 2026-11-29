import { $, api, node } from "./shared.js";
const listKey = "procurement-workspaces-v1",
  activeKey = "procurement-last-workspace";
function saved() {
  try {
    const list = JSON.parse(localStorage.getItem(listKey));
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
}
export function lastWorkspace() {
  return localStorage.getItem(activeKey);
}
export function lastProject(thread) {
  return saved().find((x) => x.thread === thread)?.lastCase;
}
export function rememberWorkspace(thread, code) {
  const list = saved();
  let ws = list.find((x) => x.thread === thread);
  if (!ws) {
    ws = {
      thread,
      label:
        "工作区 " +
        (list.reduce((m, x) => Math.max(m, Number(x.number) || 0), 0) + 1),
      number: list.reduce((m, x) => Math.max(m, Number(x.number) || 0), 0) + 1,
      created: Date.now(),
    };
    list.push(ws);
  }
  ws.lastCase = code;
  localStorage.setItem(listKey, JSON.stringify(list));
  localStorage.setItem(activeKey, thread);
  sessionStorage.setItem("procurement-session", thread);
  sessionStorage.setItem("procurement-case", code);
  $("workspaceName").textContent = ws.label;
}
export function setupWorkspaces(state, switchTo, isBusy) {
  const menu = $("workspaceDialog");
  let pending = false;
  function list() {
    $("workspaceList").replaceChildren(
      ...saved().map((ws) => {
        const button = node("button", "workspace-choice");
        button.type = "button";
        button.dataset.thread = ws.thread;
        const date = new Date(ws.created).toLocaleDateString("zh-CN");
        button.append(
          node("strong", "", ws.label),
          node("small", "", "创建于 " + date),
          node("span", "", ws.thread === state.thread ? "当前工作区" : "切换"),
        );
        button.disabled = pending || ws.thread === state.thread;
        button.onclick = () => act(ws.thread, ws.lastCase);
        return button;
      }),
    );
    $("newWorkspace").disabled = pending;
  }
  async function act(id, code) {
    if (pending || isBusy()) return;
    pending = true;
    $("workspaceStatus").textContent = "正在打开…";
    list();
    try {
      const thread =
        id || (await api("/api/sessions", { method: "POST" })).thread_id;
      await switchTo(thread, code || state.snapshot?.case_id || "LAB-005");
      menu.close();
      $("workspaceStatus").textContent = "";
    } catch (e) {
      $("workspaceStatus").textContent = e.message;
    } finally {
      pending = false;
      list();
    }
  }
  $("workspaceMenu").onclick = () => {
    list();
    $("workspaceStatus").textContent = isBusy() ? "请先等当前操作完成。" : "";
    menu.showModal();
  };
  $("newWorkspace").onclick = () => act();
  $("closeWorkspace").onclick = () => menu.close();
}
