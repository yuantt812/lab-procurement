/*
 * From the project directory: node tests/accessibility.cjs
 * Requires the project .venv, Node 20+, and Playwright (same as tests/browser.cjs).
 * CHROME_BIN, PYTHON_BIN, APP_CODE_ROOT and EVIDENCE_DIR are optional. Starts its own loopback
 * server with a fresh portable ledger, rule router and archived specifications.
 * WCAG 2.2 references: https://www.w3.org/TR/WCAG22/#contrast-minimum
 * https://www.w3.org/TR/WCAG22/#target-size-minimum
 */
const { chromium } = require("playwright");
const fs = require("node:fs/promises");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const os = require("node:os");
const path = require("node:path");
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const root = path.resolve(__dirname, "..");
const codeRoot = path.resolve(process.env.APP_CODE_ROOT || root);
const output = path.resolve(process.env.EVIDENCE_DIR || path.join(root, "var/retest/accessibility"));
const viewports = { desktop: [1440, 900], tablet: [768, 1024], mobile: [390, 844], compact: [320, 740] };
const report = { viewports, checks: [], contrast: [], errors: [] };

function check(name, passed, details) {
  report.checks.push({ name, passed: Boolean(passed), details });
}

async function startApp(directory) {
  const python = process.env.PYTHON_BIN || path.join(root, ".venv/bin/python");
  const child = spawn(python, ["-m", "uvicorn", "lab.server:app", "--port", "0", "--host", "127.0.0.1"], {
    cwd: codeRoot, stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, DATA_DIR: directory, DB_PROVIDER: "portable", WEB_PROVIDER: "snapshot",
      ROUTER_PROVIDER: "rules", RULE_PROVIDER: "local" },
  });
  try {
    const url = await new Promise((resolve, reject) => {
      let log = "";
      const timer = setTimeout(() => reject(new Error("独立服务启动超时")), 30000);
      timer.unref();
      const read = (chunk) => {
        log = (log + chunk).slice(-4096);
        const address = log.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
        if (address) { clearTimeout(timer); resolve(address[1]); }
      };
      child.stderr.on("data", read);
      child.stdout.on("data", read);
      child.once("error", reject);
      child.once("exit", (code) => { clearTimeout(timer); reject(new Error("服务退出 " + code + " " + log)); });
    });
    return { child, url };
  } catch (error) {
    child.kill();
    throw error;
  }
}

// Sample the background behind actual browser text, including gradients/images,
// with glyph fill hidden for this screenshot only. One record per visible text run.
async function contrast(page, label) {
  await page.mouse.move(0, 0);
  const background = await page.screenshot({
    animations: "disabled", style: "*{-webkit-text-fill-color:transparent!important;text-shadow:none!important}",
  });
  const summary = await page.evaluate(async (b64) => {
    const image = new Image();
    image.src = "data:image/png;base64," + b64;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(image, 0, 0);
    const pixels = ctx.getImageData(0, 0, image.width, image.height).data;
    const swatch = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    const lum = (rgb) => rgb.reduce((total, component, i) => {
      const c = component / 255;
      return total + [0.2126, 0.7152, 0.0722][i] * (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
    }, 0);
    const ratio = (a, b) => (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    const calibration = [0, 118, 119].map(v => Number(ratio(lum([v,v,v]), 1).toFixed(2)));
    const samples = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode, el = node.parentElement, txt = node.textContent.trim();
      if (!txt || /^[\/·|]+$/.test(txt) || !el || el.closest("script,style,option,svg,[hidden],:disabled")) continue;
      const cs = getComputedStyle(el), range = document.createRange();
      range.selectNodeContents(node);
      const weight = Number(cs.fontWeight), size = parseFloat(cs.fontSize);
      const required = size >= 24 || (weight >= 700 && size >= 18.667) ? 3 : 4.5;
      swatch.clearRect(0, 0, 1, 1);
      swatch.fillStyle = cs.webkitTextFillColor === "currentcolor" ? cs.color : cs.webkitTextFillColor;
      swatch.fillRect(0, 0, 1, 1);
      const fg = Array.from(swatch.getImageData(0, 0, 1, 1).data);
      let alpha = fg[3] / 255;
      for (let p = el; p; p = p.parentElement) alpha *= Number(getComputedStyle(p).opacity);
      if (alpha === 0) continue;
      let lowest = Infinity, worst = [];
      for (const rect of range.getClientRects()) {
        if (rect.width < 2 || rect.height < 2) continue;
        for (const fraction of [.12, .5, .88]) {
          const x = Math.floor(rect.left + rect.width * fraction), y = Math.floor(rect.top + rect.height * .55);
          if (x < 0 || y < 0 || x >= image.width || y >= image.height) continue;
          const hit = document.elementFromPoint(x, y);
          if (hit !== el && !el.contains(hit)) continue;
          const k = (y * image.width + x) * 4, bg = Array.from(pixels.subarray(k, k + 3));
          const ink = bg.map((channel, i) => fg[i] * alpha + channel * (1 - alpha));
          const measured = ratio(lum(ink), lum(bg));
          if (measured < lowest) { lowest = measured; worst = bg; }
        }
      }
      if (Number.isFinite(lowest)) samples.push({ text: txt.slice(0, 50), ratio: +lowest.toFixed(3),
        required, passes: lowest >= required, fg: fg.slice(0,3), bg: worst });
    }
    samples.sort((a,b) => a.ratio / a.required - b.ratio / b.required);
    return { calibration, sampled: samples.length, lowest: samples[0], failures: samples.filter(s => !s.passes) };
  }, background.toString("base64"));
  assert.deepEqual(summary.calibration, [21, 4.54, 4.48]);
  check(label + " 可见文本采样", summary.sampled > 3 && !summary.failures.length, summary.failures);
  report.contrast.push({ view: label, ...summary });
}

async function tabTo(page, locator) {
  for (let i = 0; i < 75; i++) {
    if (await locator.evaluate(el => el === document.activeElement)) return true;
    await page.keyboard.press("Tab");
  }
  return false;
}

async function examine(page, device, route) {
  const nav = page.locator('[data-nav="' + route + '"]');
  const name = device + "/" + route;
  if (!await tabTo(page, nav)) throw new Error(name + " 导航不能经 Tab 到达");
  const indicator = await nav.evaluate(el => {
    const s = getComputedStyle(el);
    return { keyboard: el.matches(":focus-visible"), outline: s.outlineStyle, width: s.outlineWidth, shadow: s.boxShadow };
  });
  check(name + " 键盘焦点", indicator.keyboard && (indicator.outline !== "none" || indicator.shadow !== "none"), indicator);
  await page.keyboard.press("Enter");
  await page.locator("#" + route).waitFor({ state: "visible" });
  check(name + " 导航选中态", await nav.getAttribute("aria-current") === "page", await nav.innerText());
  await page.evaluate(() => window.scrollTo(0, 0));
  const layout = await page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    const targets = [];
    for (const el of document.querySelectorAll("nav button, nav a, form button, form select, form textarea, form input:not([type=hidden])")) {
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1 || el.disabled) continue;
      const clipped = r.left < -1 || r.right > width + 1;
      targets.push({ name: el.id || el.textContent.trim(), w: Math.round(r.width), h: Math.round(r.height), clipped });
    }
    const badLabels = [];
    for (const el of document.querySelectorAll("form input,form textarea,form select")) {
      if (!el.getClientRects().length || el.type === "hidden") continue;
      if (![...(el.labels || [])].some(label => {
        const words = label.cloneNode(true);
        words.querySelectorAll("select,input,textarea,[aria-hidden=true]").forEach(n => n.remove());
        return words.textContent.trim() && label.getBoundingClientRect().height >= 8;
      })) badLabels.push(el.id);
    }
    return { width, content: document.documentElement.scrollWidth, badLabels, targets };
  });
  const configured = page.viewportSize().width;
  check(name + " 页面无横向溢出", Math.abs(layout.width - configured) <= 1 &&
    layout.content <= configured + 1 && layout.targets.every(t => !t.clipped),
    { configured, width: layout.width, content: layout.content, clipped: layout.targets.filter(t => t.clipped) });
  check(name + " 导航与表单独立操作区至少 24px", layout.targets.every(t => t.w >= 24 && t.h >= 24),
    layout.targets.filter(t => t.w < 24 || t.h < 24));
  check(name + " 可见表单标签", !layout.badLabels.length, layout.badLabels);
  await contrast(page, name);
}

async function form(page, device) {
  const note = page.locator("#changeNote"), submit = page.locator("#saveChange");
  await page.locator("#changeKind").selectOption("budget");
  await page.locator("#change-value").fill("13500");
  await note.fill("");
  const requests = [];
  page.on("request", r => { if (new URL(r.url()).pathname.endsWith("/changes") && r.method() === "POST") requests.push(r); });
  if (device === "desktop") await submit.click(); else await submit.tap();
  await page.waitForFunction(() => !document.querySelector("#changeNote").validity.valid ||
    !!document.querySelector("#changeStatus").textContent.trim() && !document.querySelector("#saveChange").disabled);
  const error = await note.evaluate(el => ({
    invalid: !el.validity.valid, focused: el === document.activeElement, message: el.validationMessage,
    live: document.querySelector("#changeStatus").textContent.trim(),
  }));
  check(device + " 空说明可定位并得到提示", (error.invalid && error.focused && error.message) ||
    (error.focused && /说明|原因/.test(error.live)), error);
  await note.fill("   ");
  await submit.click();
  await page.waitForFunction(() => !document.querySelector("#changeNote").validity.valid ||
    !!document.querySelector("#changeStatus").textContent.trim() && !document.querySelector("#saveChange").disabled);
  const trimmed = await note.evaluate(el => ({ focused: el === document.activeElement, invalid: !el.validity.valid,
    live: document.querySelector("#changeStatus").textContent.trim(), message: el.validationMessage }));
  check(device + " 全空格说明不能入账并定位字段", trimmed.focused && (trimmed.invalid || /说明|原因/.test(trimmed.live)), trimmed);
  await note.fill("无障碍验收：现场调整本期采购预算");
  const response = page.waitForResponse(r => r.request().method() === "POST" && new URL(r.url()).pathname.endsWith("/changes"));
  await tabTo(page, submit);
  await page.keyboard.press("Enter");
  const res = await response, confirmed = await res.json();
  await page.waitForFunction(() => /R1/.test(document.querySelector("#changeStatus").textContent));
  check(device + " 键盘登记后服务端保存且页面播报", res.ok() && confirmed.revision === 1 &&
    confirmed.rows.some(row => row.kind === "request" && row.price_cents === 1350000) &&
    await page.locator("#changeStatus").evaluate(el => !!el.closest('[role=status],[aria-live]')),
    { revision: confirmed.revision, status: await page.locator("#changeStatus").innerText(), requests: requests.length });
}

async function verify(page, device) {
  await page.locator("[data-preset=mixed]").click();
  await tabTo(page, page.locator("#submit"));
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => document.querySelector("#status").textContent === "已完成", undefined, { timeout: 25000 });
  const link = page.locator("#files a").first();
  await link.waitFor();
  const answer = await page.locator("#answer").innerText();
  check(device + " 核验结果可朗读且报告链接有名称", /13,500\.00/.test(answer) &&
    !!await page.locator("#answer").getAttribute("aria-live") && /下载/.test(await link.innerText()), answer);
  await page.locator("#answer").scrollIntoViewIfNeeded();
  await contrast(page, device + "/verified");
}

(async () => {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), "procurement-a11y-"));
  let app, browser;
  try {
    await fs.mkdir(output, { recursive: true });
    report.started_at = new Date().toISOString();
    report.assets = {};
    for (const filename of (await fs.readdir(path.join(codeRoot, "static"))).filter(s => /\.(html|css|js)$/.test(s)).sort()) {
      report.assets[filename] = createHash("sha256").update(await fs.readFile(path.join(codeRoot, "static", filename))).digest("hex");
    }
    app = await startApp(tmp);
    browser = await chromium.launch({ headless: true, ...(process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : {}) });
    report.browser = browser.version();
    for (const [device, [width, height]] of Object.entries(viewports)) {
      const touch = device !== "desktop";
      const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1,
        hasTouch: touch, isMobile: touch, locale: "zh-CN" });
      const page = await context.newPage();
      page.setDefaultTimeout(8000);
      page.on("pageerror", e => report.errors.push(device + ": " + e.message));
      try {
        await page.goto(app.url);
        await page.waitForFunction(() => !document.querySelector("#caseSelect").disabled);
        await page.keyboard.press("Tab");
        const first = await page.evaluate(() => {
          const el = document.activeElement;
          return { tag: el.tagName, text: el.textContent.trim().slice(0, 35), width: el.getBoundingClientRect().width };
        });
        const skip = first.tag === "A" && /跳/.test(first.text) && first.width > 8;
        if (skip) await page.keyboard.press("Enter");
        const after = await page.evaluate(() => ({ active: document.activeElement.id || document.activeElement.tagName,
          inMain: !!document.activeElement.closest("main") }));
        check(device + " 跳至主要内容", skip && after.inMain, { first, after });
        for (const route of ["overview", "plan", "exceptions", "ledger", "verify"]) {
          await examine(page, device, route);
          if (route === "ledger") {
            await form(page, device);
            await page.locator("#changeStatus").scrollIntoViewIfNeeded();
            await contrast(page, device + "/ledger-saved");
            if (device === "desktop") await page.screenshot({ path: path.join(output, "desktop-form.png") });
          }
          if (route === "overview") {
            if (["mobile", "tablet"].includes(device)) await page.screenshot({ path: path.join(output, device + "-arrivals.png") });
            const search = page.locator("#arrivalSearch");
            assert.ok(await tabTo(page, search), "搜索应可用 Tab 键到达");
            await page.keyboard.type("TX-E");
            await page.locator('#arrivalRows tr[data-arrival="TX-E"]').waitFor();
            check(device + " 跟单搜索锁定唯一批次",
              (await page.locator('#arrivalRows tr[data-arrival]:visible').count()) === 1,
              { query: await search.inputValue() });
            const inspect = page.locator('[data-inspect="TX-E"]');
            assert.ok(await tabTo(page, inspect), "明细入口应可用 Tab 键到达");
            await page.keyboard.press("Enter");
            check(device + " 打开单据后焦点进入明细",
              await page.locator("#arrivalDetails").evaluate(el => el.contains(document.activeElement)),
              { lot: "TX-E" });
            await search.fill("");
          }
          if (route === "verify") await verify(page, device);
        }
        await page.goBack({ waitUntil: "domcontentloaded" });
        const back = await page.locator("#ledger").isVisible();
        if (back) await page.goForward({ waitUntil: "domcontentloaded" });
        check(device + " 浏览器前进后退可恢复对应业务页", back && await page.locator("#verify").isVisible(),
          { returnedToLedger: back, afterForward: new URL(page.url()).hash });
      } catch (err) { report.errors.push(device + ": " + err.message); }
      finally { await context.close(); }
    }
  } catch (err) { report.errors.push(err.message); }
  finally {
    if (browser) await browser.close();
    if (app && app.child.exitCode === null) { const closed = once(app.child, "exit"); app.child.kill(); await closed; }
    await fs.rm(tmp, { recursive: true, force: true });
  }
  const failures = report.checks.filter(c => !c.passed);
  report.passed = !failures.length && !report.errors.length;
  console.log(report.checks.length + " 项判定，" + failures.length + " 项失败，" + report.errors.length + " 项运行异常");
  for (const item of failures) console.log(item.name, JSON.stringify(item.details));
  for (const error of report.errors) console.error(error);
  await fs.writeFile(path.join(output, "audit.json"), JSON.stringify(report, null, 2) + "\n");
  if (!report.passed) process.exitCode = 1;
})().catch(err => { console.error(err); process.exitCode = 1; });
