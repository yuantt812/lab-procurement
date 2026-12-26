/* Browser checks for scope, attachment downloads and an interrupted WebSocket.
   Run against the portable service. No model or search credentials are required. */
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

const origin = process.env.APP_URL || "http://127.0.0.1:18765";
const out = path.resolve(process.env.EVIDENCE_DIR || "var/retest/boundaries");
const cases = [
  ["仅查 LAB-001 的库存和在途数量，不需要预算。", ["ledger"]],
  ["只查 LAB-001 的库存，不用生成采购单。", ["ledger"]],
  ["仅查厂家公开资料中两款显示器的接口，不用查库存。", ["web"]],
  ["仅查库存，同时生成采购分单。", []],
  ...["txt", "TXT", "Txt"].map(ext =>
    ["核验 LAB-001 并生成采购分单", ["ledger", "rules", "web"], ext]),
];

async function check(browser, question, expected, ext) {
  const page = await browser.newPage({ acceptDownloads: true });
  const errors = [], uploads = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => {
    if (r.url().includes("/uploads")) uploads.push(r.status());
  });
  try {
    await page.addInitScript(cut => {
      window.connections = [];
      window.received = [];
      window.WebSocket = class extends WebSocket {
        constructor(...args) {
          super(...args);
          window.connections.push(Number(new URL(args[0]).searchParams.get("after")));
          let closed = false;
          this.addEventListener("message", e => {
            // Drop in-flight frames from this socket only. The application must
            // create the next socket and request the missing events itself.
            if (closed) return e.stopImmediatePropagation();
            const { seq, event, name } = JSON.parse(e.data);
            window.received.push({ seq, event, name });
            if (cut && seq === 8 && window.connections.length === 1) {
              closed = true;
              this.close(1000, "test reconnect");
            }
          });
        }
      };
    }, Boolean(ext));
    await page.goto(origin);
    await page.locator("#arrivalRows tr[data-arrival]").first().waitFor();
    await page.locator("#caseSelect").selectOption("LAB-001");
    await page.waitForFunction(() => !document.querySelector("#caseSelect").disabled);
    await page.locator('[data-nav="verify"]').click();
    await page.locator("#customTask summary").click();
    await page.locator("#question").fill(question);
    const marker = "本次施工备注-" + ext;
    if (ext) await page.locator("#upload").setInputFiles({
      name: "施工备注." + ext, mimeType: "text/plain", buffer: Buffer.from(marker),
    });
    await page.getByRole("button", { name: "开始核验" }).click();
    await page.waitForFunction(() => document.querySelector("#status").textContent === "已完成");
    const [state, frames, cursors] = await page.evaluate(() =>
      [JSON.parse(sessionStorage.getItem("labRun")), window.received, window.connections]);
    assert.equal(state.outcome, "done");
    assert.deepEqual(cursors, ext ? [0, 8] : [0]);
    assert.deepEqual(frames.map(f => f.seq), frames.map((_, i) => i + 1));
    const roles = frames.filter(f => f.event === "assistant_call").map(f => f.name);
    const tools = frames.filter(f => f.event === "tool_start").length;
    assert.deepEqual(roles, expected);
    assert.equal(Number(await page.locator("#assist").textContent()), roles.length);
    assert.equal(Number(await page.locator("#tools").textContent()), tools);
    const run = origin + "/api/sessions/" + state.thread + "/runs/" + state.run;
    const files = await (await page.request.get(run + "/files")).json();
    const finance = await page.request.get(run + "/finance.csv");
    assert.equal(finance.status(), ext ? 200 : 409);
    assert.equal(files.length, ext ? 1 : 0);
    if (ext) {
      assert.deepEqual(uploads, [201]);
      const [dl] = await Promise.all([
        page.waitForEvent("download"),
        page.getByRole("link", { name: "下载 " + files[0].name }).click(),
      ]);
      const bytes = await fs.readFile(await dl.path());
      assert.equal(createHash("sha256").update(bytes).digest("hex"), files[0].sha256);
      assert.equal(bytes.toString().split(marker).length, 2);
      assert.match(bytes.toString(), /12,082/);
    } else {
      assert.match(state.answer, roles.length ? /P2425H/ : /请明确/);
    }
    assert.deepEqual(errors, []);
    return { question, extension: ext || null, roles, tools, events: frames.length,
      cursors, files: files.length, finance_http: finance.status(), passed: true };
  } finally {
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || undefined });
  try {
    const probe = await browser.newPage();
    const cfg = await (await probe.request.get(origin + "/api/config")).json();
    assert.deepEqual([cfg.ROUTER_PROVIDER, cfg.DB_PROVIDER, cfg.WEB_PROVIDER, cfg.RULE_PROVIDER],
      ["rules", "portable", "snapshot", "local"], "请使用便携配置");
    await probe.close();
    const results = [];
    for (const args of cases) results.push(await check(browser, ...args));
    await fs.mkdir(out, { recursive: true });
    await fs.writeFile(path.join(out, "boundaries.json"), JSON.stringify(results, null, 2) + "\n");
    console.log("通过", results.length, "组浏览器检查");
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
