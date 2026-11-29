/* Exercise the joint-exam case as a procurement officer in a real browser. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const crypto = require("node:crypto");

const origin = process.env.APP_URL || "http://127.0.0.1:18765";
const output = path.resolve(process.env.EVIDENCE_DIR || "var/retest/workflow");
const caseId = "LAB-005";
const receiptOnly = process.argv.includes("--receipt");
const summary = [];
const notices = [];
const images = [];
const hash = (bytes) => crypto.createHash("sha256").update(bytes).digest("hex");

async function shot(page, name, selector) {
  const file = path.join(output, name + ".png");
  if (selector) await page.locator(selector).screenshot({ path: file });
  else await page.screenshot({ path: file });
  images.push(name + ".png");
}

async function clickNav(page, view) {
  await page.locator('[data-nav="' + view + '"]').click();
}

async function verify(page, revision, expected) {
  await clickNav(page, "verify");
  await page.locator('[data-preset="mixed"]').click();
  const submitted = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" && /\/runs$/.test(response.url()),
  );
  await page.getByRole("button", { name: "开始核验" }).click();
  const run = await (await submitted).json();
  assert.equal(run.case_revision, revision);
  await page.waitForFunction(
    () => document.querySelector("#status").textContent === "已完成",
    {},
    { timeout: 150000 },
  );
  const prefix = "/api/sessions/" + run.thread_id;
  const history = await (
    await page.request.get(origin + prefix + "/cases/" + caseId + "/analyses")
  ).json();
  const current = history.find((row) => row.run_id === run.run_id);
  assert.ok(current, "完整财务结果应能从本会话回读");
  for (const key of ["total", "budget", "served", "demand"])
    assert.equal(current[key], expected[key], key);
  assert.equal(current.revision, revision);
  const financeURL = prefix + "/runs/" + run.run_id + "/finance.csv";
  const link = page.locator('a[href$="/finance.csv"]').first();
  await link.waitFor();
  const downloaded = page.waitForEvent("download");
  await link.click();
  const csv = await downloaded;
  const dest = path.join(output, "R" + revision + "-分单.csv");
  await csv.saveAs(dest);
  const data = await fs.readFile(dest);
  assert.ok(data.toString("utf8").startsWith("\uFEFF申请编号,台账版本"));
  const sum = data
    .toString("utf8")
    .trim()
    .split(/\r?\n/)
    .slice(1)
    .reduce((v, row) => v + Math.round(100 * Number(row.split(",").at(-1))), 0);
  assert.equal(sum, expected.total);
  const parallel = await (await page.request.get(origin + financeURL)).body();
  assert.equal(hash(data), hash(parallel));
  const record = {
    ...current,
    thread_id: run.thread_id,
    finance_sha256: hash(data),
    rooms: {},
  };
  if (summary.length) {
    const older = summary[summary.length - 1].run_id;
    const diff = await (
      await page.request.get(
        origin +
          prefix +
          "/runs/" +
          run.run_id +
          "/comparison?against=" +
          older,
      )
    ).json();
    assert.equal(diff.delta.total, expected.total - summary.at(-1).total);
    assert.equal(diff.delta.served, expected.served - summary.at(-1).served);
    assert.equal(
      diff.rooms.reduce((value, room) => value + room.delta, 0),
      diff.delta.served,
    );
    assert.equal(
      diff.vendors.reduce((value, vendor) => value + vendor.delta, 0),
      diff.delta.total,
    );
    for (const room of diff.rooms) record.rooms[room.room] = room.after;
    assert.deepEqual(record.rooms, expected.rooms);
    record.comparison = diff;
    await page.locator("#comparisonPanel").waitFor();
  }
  if (expected.funded) {
    assert.equal(current.funded_plan.total, expected.funded.total);
    assert.equal(current.funded_plan.served, expected.funded.served);
    const fundedDownload = page.waitForEvent("download");
    await page.locator('a[href$="plan=funded"]').click();
    const fundedFile = path.join(output, "R" + revision + "-预算内备选.csv");
    await (await fundedDownload).saveAs(fundedFile);
    const alt = await page.request.get(origin + financeURL + "?plan=funded");
    assert.equal(alt.status(), 200);
    const alternative = await alt.body();
    const altSum = alternative
      .toString("utf8")
      .trim()
      .split(/\r?\n/)
      .slice(1)
      .reduce(
        (value, row) => value + Math.round(100 * Number(row.split(",").at(-1))),
        0,
      );
    assert.equal(altSum, expected.funded.total);
    assert.equal(hash(await fs.readFile(fundedFile)), hash(alternative));
  }
  summary.push(record);
  console.log(
    "R" + revision,
    run.run_id,
    current.served + "/" + current.demand,
    (current.total / 100).toFixed(2),
  );
}

async function change(page, kind, doc, values, why, expectedRevision) {
  if (kind === "receipt") {
    await clickNav(page, "overview");
    await page.locator('#arrivalRows [data-receive="' + doc + '"]').click();
    assert.equal(await page.locator("#changeKind").inputValue(), kind);
    assert.equal(await page.locator("#changeDoc").inputValue(), doc);
  } else {
    await clickNav(page, "ledger");
    await page.locator("#changeKind").selectOption(kind);
    await page.locator("#changeDoc").selectOption(doc);
  }
  if (kind === "receipt") {
    const [received, rejected, offset] = values;
    const date = new Date(Date.UTC(2026, 10, 21 + offset));
    await page.locator("#change-received").fill(String(received));
    await page.locator("#change-rejected").fill(String(rejected));
    await page.locator("#change-day").fill(date.toISOString().slice(0, 10));
    await page.locator("#changeActor").fill("联考验收员");
  } else {
    await page.locator("#change-value").fill(String(values[0]));
  }
  await page.locator("#changeNote").fill(why);
  const applied = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/changes"),
  );
  await page.locator("#saveChange").click();
  const response = await applied;
  assert.ok(response.ok(), await response.text());
  const state = await response.json();
  assert.equal(state.revision, expectedRevision);
  assert.equal(state.history.at(-1).note, why);
  notices.push(state.history.at(-1));
}

(async () => {
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({
    headless: true,
    ...(process.env.CHROME_BIN
      ? { executablePath: process.env.CHROME_BIN }
      : {}),
  });
  try {
    const context = await browser.newContext({
      viewport: { width: 1440, height: 970 },
      acceptDownloads: true,
      locale: "zh-CN",
    });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(origin);
    await page.locator('#arrivalRows tr[data-arrival="TX-E"]').waitFor();
    assert.equal(await page.locator("#caseSelect").inputValue(), "LAB-005");
    await shot(page, "桌面到货跟单");
    await clickNav(page, "plan");
    assert.match(await page.locator("#seatNum").innerText(), /32/);
    const providers = await (
      await page.request.get(origin + "/api/config")
    ).json();
    const base = { total: 1397500, budget: 1420000, served: 32, demand: 32 };
    await verify(page, 0, base);
    if (receiptOnly) {
      await change(
        page,
        "receipt",
        "TX-E",
        [4, 2, 8],
        "八日到校四台，通电验收发现两台失效，退回后由其他报价替补。",
        1,
      );
      await shot(page, "收货台账");
      await verify(page, 1, {
        ...base,
        total: 1506500,
        rooms: { 东楼考场: 14, 西楼制图: 10, 实训工坊: 8 },
        funded: { total: 1410200, served: 31 },
      });
    } else {
      await change(
        page,
        "quote_day",
        "QH-P",
        [4],
        "启衡来函确认车辆延至第四天到校，错过东楼第三天班次。",
        1,
      );
      await verify(page, 1, {
        ...base,
        total: 812400,
        served: 25,
        rooms: { 东楼考场: 7, 西楼制图: 10, 实训工坊: 8 },
      });
      await change(
        page,
        "receipt",
        "TX-P",
        [4, 1, 3],
        "在途显示器提前到校，四台实收，其中一台因面板损坏拒收。",
        2,
      );
      await shot(page, "收货台账");
      await verify(page, 2, {
        ...base,
        total: 1075600,
        served: 28,
        rooms: { 东楼考场: 10, 西楼制图: 10, 实训工坊: 8 },
      });
      await change(
        page,
        "budget",
        "REQ-EXAM",
        [7000],
        "本轮财务只批付七千元，请核对可保留的工位。",
        3,
      );
      await verify(page, 3, {
        ...base,
        total: 1075600,
        budget: 700000,
        served: 28,
        rooms: { 东楼考场: 10, 西楼制图: 10, 实训工坊: 8 },
        funded: { total: 668600, served: 23 },
      });
    }
    await shot(page, "核验对照");
    await page.reload();
    await clickNav(page, "verify");
    await page.locator('a[href$="/finance.csv"]').first().waitFor();
    assert.match(
      await page.locator("#answer").textContent(),
      receiptOnly ? /32\/32/ : /28\/32/,
    );
    await context.close();
    const mobile = await browser.newContext({
      viewport: { width: 390, height: 844 },
      deviceScaleFactor: 1,
      isMobile: true,
      hasTouch: true,
      locale: "zh-CN",
    });
    const phone = await mobile.newPage();
    await phone.goto(origin);
    await phone.locator('#arrivalRows tr[data-arrival="TX-E"]').waitFor();
    assert.ok(
      await phone.evaluate(
        () =>
          document.documentElement.scrollWidth <= 391 &&
          document.documentElement.clientWidth === 390,
      ),
    );
    await shot(phone, "手机到货跟单");
    await clickNav(phone, "ledger");
    await phone.locator("#changeKind").selectOption("demand");
    assert.ok((await phone.locator("#changeDoc option").count()) >= 3);
    assert.ok(
      await phone.evaluate(
        () =>
          document.documentElement.scrollWidth <= 391 &&
          document.documentElement.clientWidth === 390,
      ),
    );
    await mobile.close();
    assert.deepEqual(errors, []);
    await fs.writeFile(
      path.join(output, "workflow.json"),
      JSON.stringify(
        {
          case: caseId,
          providers,
          runs: summary,
          changes: notices,
          screenshots: images,
          browser_errors: errors,
          mobile_viewport: [390, 844],
        },
        null,
        2,
      ) + "\n",
    );
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
