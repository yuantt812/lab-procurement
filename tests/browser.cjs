/* Run against an already started application; records what a real browser receives. */
const { chromium } = require("playwright");
const fs = require("node:fs/promises");
const path = require("node:path");
const crypto = require("node:crypto");
const assert = require("node:assert/strict");
const out = path.resolve(process.env.EVIDENCE_DIR || "var/retest/browser");
const origin = process.env.APP_URL || "http://127.0.0.1:18765";
const digest = (b) => crypto.createHash("sha256").update(b).digest("hex");
const inputs = {
  T1: "只查厂家公开资料，列出 Dell P2425H 和 Dell E2425H 的原生视频输入，附出处，直接在页面回答。",
  T2: "仅查 LAB-001 台账，分别列出 Dell P2425H 和 Dell E2425H 的账面量、锁定量、可调拨量、在途数量和到货日。",
  T3: "核验 LAB-001，结合校内规则和厂家规格，给出采购分单、分批安装与预算结论，生成采购核验文件供下载。",
};
async function run(browser, id, question, marker) {
  const context = await browser.newContext({
    viewport: { width: 1300, height: 950 },
    acceptDownloads: true,
  });
  const page = await context.newPage();
  const events = [];
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("websocket", (ws) =>
    ws.on("framereceived", (f) =>
      events.push(JSON.parse(f.payload.toString())),
    ),
  );
  try {
    await page.goto(origin);
    await page.locator("#arrivalRows tr[data-arrival]").first().waitFor();
    const code = question.match(/LAB-\d+/)?.[0];
    if (code) {
      await page.locator("#caseSelect").selectOption(code);
      await page.waitForFunction((id) =>
        document.querySelector("#caseSelect").value === id &&
        !document.querySelector("#caseSelect").disabled, code);
    }
    await page.locator('[data-nav="verify"]').click();
    await page.locator("#customTask summary").click();
    await page.locator("#question").fill(question);
    if (marker)
      await page.locator("#upload").setInputFiles({
        name: "施工备注.txt",
        mimeType: "text/plain",
        buffer: Buffer.from(marker),
      });
    const start = performance.now();
    await page.getByRole("button", { name: "开始核验" }).click();
    await page.waitForFunction(
      () =>
        ["已完成", "执行失败", "服务中断"].includes(
          document.querySelector("#status").textContent,
        ),
      {},
      { timeout: 150000 },
    );
    const elapsed = Number(((performance.now() - start) / 1000).toFixed(3));
    const state = await page.evaluate(() =>
      JSON.parse(sessionStorage.getItem("labRun")),
    );
    const dir = path.join(out, id);
    await fs.mkdir(dir, { recursive: true });
    const result = {
      id,
      question,
      thread_id: state.thread,
      run_id: state.run,
      seconds: elapsed,
      providers: await (await page.request.get(origin + "/api/config")).json(),
      state: state.outcome,
      answer: state.answer,
      assistants: Number(await page.locator("#assist").textContent()),
      tools: Number(await page.locator("#tools").textContent()),
      events: events.length,
    };
    await fs.writeFile(
      path.join(dir, "events.jsonl"),
      events.map((e) => JSON.stringify(e)).join("\n") + "\n",
    );
    assert.equal(state.outcome, "done", state.answer);
    assert.equal(
      result.assistants,
      events.filter((x) => x.event === "assistant_call").length,
    );
    assert.equal(
      result.tools,
      events.filter((x) => x.event === "tool_start").length,
    );
    assert.deepEqual(
      events.map((x) => x.seq),
      events.map((_, i) => i + 1),
    );
    const f = await page.request.get(
      `${origin}/api/sessions/${state.thread}/runs/${state.run}/files`,
    );
    result.files = await f.json();
    assert.equal(result.files.length, ["T1", "T2"].includes(id) ? 0 : 1);
    let contents = "";
    for (const f of result.files) {
      const link = page.getByRole("link", { name: "下载 " + f.name });
      const [dl] = await Promise.all([
        page.waitForEvent("download"),
        link.click(),
      ]);
      const local = path.join(dir, dl.suggestedFilename());
      await dl.saveAs(local);
      const bytes = await fs.readFile(local);
      contents = bytes.toString();
      assert.equal(digest(bytes), f.sha256);
      assert.ok(
        events.some(
          (e) =>
            e.event === "file_write" &&
            e.area === "output" &&
            e.sha256 === f.sha256,
        ),
      );
    }
    const roles = events
      .filter((e) => e.event === "assistant_call")
      .map((e) => e.name);
    if (id === "T1") {
      assert.deepEqual([...new Set(roles)], ["web"]);
      assert.ok(roles.length <= 2);
      assert.match(result.answer, /P2425H.*HDMI、DP、VGA/);
      assert.match(result.answer, /E2425H.*DP、VGA/);
    }
    if (id === "T2") {
      assert.deepEqual([...new Set(roles)], ["ledger"]);
      assert.ok(roles.length <= 2);
      assert.match(result.answer, /P2425H.*可调拨 3 台/);
      assert.match(result.answer, /E2425H.*可调拨 2 台.*在途 2 台.*D\+8/);
    }
    if (id === "T3" || marker) {
      assert.deepEqual([...new Set(roles)], ["ledger", "rules", "web"]);
      for (const role of new Set(roles))
        assert.ok(roles.filter((v) => v === role).length <= 2);
      for (const token of [
        "12,082.00",
        "218.00",
        "5,020.00",
        "7,062.00",
        "D+5",
        "D+11",
        "LAB-RULE-V1/R01",
        "210-bmgh",
        "210-bnhs",
      ])
        assert.ok(contents.includes(token), token);
    }
    if (id === "T4") {
      assert.match(contents, /A 机房　9\/12 位/);
      assert.match(contents, /B-P（D\+6）/);
    }
    if (id === "T5") assert.match(result.answer, /超支 82.00/);
    if (id === "T6") {
      assert.match(result.answer, /待核验/);
      assert.match(contents, /R01 制度原文/);
      assert.doesNotMatch(contents, /可按期交付/);
    }
    if (marker) {
      assert.ok(contents.includes(marker));
      assert.equal(
        contents.includes(marker === "A区-17" ? "B区-42" : "A区-17"),
        false,
      );
    }
    if (id === "T3") {
      await page.screenshot({
        path: path.join(dir, "browser.png"),
        fullPage: true,
      });
      await page
        .locator(".result-panel")
        .screenshot({ path: path.join(dir, "result-panel.png") });
      await page.reload();
      await page.locator('[data-nav="verify"]').click();
      await page.getByRole("link", { name: /下载/ }).waitFor();
      assert.equal(
        await page.locator("#assist").textContent(),
        String(result.assistants),
      );
    }
    assert.deepEqual(errors, []);
    result.passed = true;
    await fs.writeFile(
      path.join(dir, "result.json"),
      JSON.stringify(result, null, 2) + "\n",
    );
    console.log(
      id,
      elapsed + "s",
      result.assistants,
      result.tools,
      result.answer.slice(0, 65),
    );
    return result;
  } finally {
    await context.close();
  }
}
(async () => {
  await fs.mkdir(out, { recursive: true });
  const browser = await chromium.launch({
    ...(process.env.CHROME_BIN
      ? { executablePath: process.env.CHROME_BIN }
      : {}),
    headless: true,
  });
  try {
    const selected = process.argv.slice(2);
    const go = (id) => !selected.length || selected.includes(id);
    const results = [];
    for (const [id, q] of Object.entries(inputs))
      if (go(id)) results.push(await run(browser, id, q));
    for (const [id, code] of [
      ["T4", "LAB-002"],
      ["T5", "LAB-003"],
      ["T6", "LAB-004"],
    ])
      if (go(id))
        results.push(
          await run(browser, id, inputs.T3.replace("LAB-001", code)),
        );
    if (go("T7b")) {
      const pair = await Promise.all(
        ["A区-17", "B区-42"].map((tag, i) =>
          run(browser, "T7b-" + (i + 1), inputs.T3, tag),
        ),
      );
      assert.notEqual(pair[0].thread_id, pair[1].thread_id);
      assert.notEqual(pair[0].files[0].sha256, pair[1].files[0].sha256);
      results.push(...pair);
    }
    if (!selected.length)
      await fs.writeFile(
        path.join(out, "browser-results.json"),
        JSON.stringify(results, null, 2) + "\n",
      );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
