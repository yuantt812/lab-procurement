/* Exercise the normal arrival → inspection → exception → resolution path in Chrome.
 * Run with APP_URL and EVIDENCE_DIR, with the same Playwright setup as browser.cjs.
 * Every write is submitted from a visible form. The API supplies an independent readback.
 */
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

const origin = process.env.APP_URL || "http://127.0.0.1:18765";
const output = path.resolve(process.env.EVIDENCE_DIR || "var/retest/followup");
const lot = "TX-E", project = "LAB-005";
const inspector = "实验室验收岗", handler = "设备科采购岗";
const reason = "开箱通电时发现两台显示器无法正常点亮，现场拒收并留存检测记录。";
const progress = "已将故障清单交调出库，登记退回单 TH-1129-02。";
const outcome = "调出库已签认两台退回清单。采购岗归档退回单 TH-1129-02，后续补调另立单据。";
const errors = [], actions = [], screenshots = [];

async function getJSON(page, url) {
  const response = await page.request.get(origin + url);
  assert.ok(response.ok(), response.status() + " " + url);
  return response.json();
}

async function capture(page, stem) {
  const file = stem + ".png";
  await page.screenshot({ path: path.join(output, file), animations: "disabled" });
  screenshots.push(file);
}

function observe(page) {
  page.on("pageerror", error => errors.push(error.message));
}

async function postFrom(page, suffix, button) {
  const event = page.waitForResponse(response =>
    response.request().method() === "POST" && new URL(response.url()).pathname.endsWith(suffix));
  await button.click();
  const response = await event;
  assert.ok(response.ok(), response.status() + " " + await response.text());
  return response.json();
}

async function changeStatus(page, action, note, version, status) {
  const actor = page.locator("#issueActor");
  if (await actor.isEditable()) await actor.fill(handler);
  if (note) await page.locator("#issueNote").fill(note);
  const updated = await postFrom(page, "/actions", page.locator('[data-issue-action="' + action + '"]'));
  assert.equal(updated.status, status);
  assert.equal(updated.version, version);
  assert.equal(updated.assignee, handler);
  const entry = updated.history.at(-1);
  assert.equal(entry.action, action);
  assert.equal(entry.actor, handler);
  if (note) assert.equal(entry.note, note);
  actions.push(entry);
  const label = status === "closed" ? "已办结" : "跟进中";
  await page.waitForFunction(({ label, note }) => {
    const detail = document.querySelector("#issueDetail");
    return detail?.querySelector("#issueState")?.textContent === label &&
      (!note || detail.innerText.includes(note));
  }, { label, note });
  return updated;
}

(async () => {
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({
    headless: true, ...(process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : {}),
  });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 970 }, locale: "zh-CN" });
    let page = await context.newPage();
    page.setDefaultTimeout(10000);
    observe(page);
    const firstCase = page.waitForResponse(response =>
      response.request().method() === "GET" &&
      /^\/api\/sessions\/[\da-f-]+\/cases\/LAB-005$/.test(new URL(response.url()).pathname));
    await page.goto(origin);
    const initial = await firstCase;
    const casePath = new URL(initial.url()).pathname;
    const initialState = await initial.json();
    assert.equal(initialState.revision, 0);
    const original = initialState.rows.find(row => row.doc_id === lot);
    assert.equal(original.qty, 4);
    assert.equal(original.day_no, 8);
    const homeRow = page.locator('#arrivalRows tr[data-arrival="TX-E"]');
    await homeRow.waitFor();
    assert.match(await homeRow.innerText(), /E2425H/);
    assert.deepEqual((await getJSON(page, casePath + "/exceptions")).items, []);
    await capture(page, "01-到货跟单");

    await homeRow.locator('[data-receive="TX-E"]').click();
    assert.equal(await page.locator("#changeKind").inputValue(), "receipt");
    assert.equal(await page.locator("#changeDoc").inputValue(), lot);
    for (const [field, value] of Object.entries({ received: 4, rejected: 2, day: "2026-11-29" }))
      await page.locator("#change-" + field).fill(String(value));
    await page.locator("#changeActor").fill(inspector);
    await page.locator("#changeNote").fill(reason);
    const accepted = await postFrom(page, "/changes", page.locator("#saveChange"));
    assert.equal(accepted.revision, 1);
    const receipt = accepted.history.at(-1);
    assert.equal(receipt.doc_id, lot);
    assert.equal(receipt.received, 4);
    assert.equal(receipt.rejected, 2);
    assert.equal(receipt.note, reason);
    assert.equal(receipt.arrival_notice.notice_no, "DH-1121-052");
    const afterReceipt = await getJSON(page, casePath);
    const newStock = afterReceipt.rows.filter(row => !initialState.rows.some(ref => ref.doc_id === row.doc_id));
    assert.equal(afterReceipt.rows.find(row => row.doc_id === lot).qty, 0);
    assert.deepEqual(newStock.map(row => [row.kind, row.sku, row.qty, row.day_no]),
      [["stock", "E2425H", 2, 8]]);

    await page.locator('[data-nav="overview"]').click();
    await page.locator('[data-receipt-filter="received"]').click();
    await page.locator('[data-inspect="TX-E"]').click();
    const details = page.locator("#arrivalDetails");
    await details.locator('[data-open-exception][data-source-revision="1"]').waitFor();
    assert.match(await details.innerText(), /拒收/);
    await capture(page, "02-验收与来源单");
    const newTab = page.context().waitForEvent("page");
    await details.getByRole("link", {name: /收货回单/}).click();
    const voucher = await newTab;
    await voucher.waitForLoadState("load");
    const voucherText = await voucher.locator("body").innerText();
    for (const evidence of [receipt.arrival_notice.notice_no, "SH-005-0001", lot,
      receipt.arrival_notice.source_unit, receipt.arrival_notice.destination, inspector, reason,
      "2026-11-29", "拒收"]) assert.ok(voucherText.includes(evidence), evidence);
    await voucher.emulateMedia({media:"print"});
    await voucher.pdf({path:path.join(output, "收货回单.pdf"), format:"A4", printBackground:true});
    await voucher.close();
    await details.locator('[data-open-exception][data-source-revision="1"]').click();
    const listing = await getJSON(page, casePath + "/exceptions");
    assert.deepEqual(listing.counts, { open: 1, working: 0, closed: 0 });
    assert.equal(listing.items.length, 1);
    const issue = listing.items[0];
    assert.deepEqual(issue.arrival_notice, receipt.arrival_notice);
    assert.deepEqual([issue.status, issue.source_revision, issue.source_request_id, issue.doc_id,
      issue.sku, issue.received, issue.accepted, issue.rejected, issue.reported_by, issue.reason],
      ["open", 1, receipt.request_id, lot, "E2425H", 4, 2, 2, inspector, reason]);
    await page.locator('#issueDetail').waitFor();
    assert.ok((await page.locator("#issueDetail").innerText()).includes(issue.id));
    await changeStatus(page, "claim", "", issue.version + 1, "working");
    await page.locator("#issueNote").fill("");
    await page.locator('[data-issue-action="close"]').click();
    assert.equal(await page.locator("#issueNote").evaluate(el => el.validity.valid), false);
    assert.equal((await getJSON(page, casePath + "/exceptions")).items[0].version, issue.version + 1);
    await changeStatus(page, "progress", progress, issue.version + 2, "working");
    const closed = await changeStatus(page, "close", outcome, issue.version + 3, "closed");
    assert.equal(closed.outcome, outcome);
    assert.ok((await page.locator("#issueDetail").innerText()).includes(closed.id));
    await page.getByText(outcome, { exact: false }).first().waitFor();
    await capture(page, "03-异常办结");
    const evidencePanel = await page.locator("#issueDetail").boundingBox();
    const resultBox = await page.locator("#issueDetail .issue-outcome").boundingBox();
    assert.ok(evidencePanel && resultBox);
    await page.screenshot({path: path.join(output, "异常处理单.png"), clip: {
      x: evidencePanel.x, y: evidencePanel.y, width: evidencePanel.width,
      height: resultBox.y + resultBox.height - evidencePanel.y + 3,
    }});
    screenshots.push("异常处理单.png");

    // Closing the last app tab clears sessionStorage; a new page restores the saved workspace.
    await page.close();
    page = await context.newPage();
    page.setDefaultTimeout(10000);
    observe(page);
    await page.goto(origin);
    await page.locator('#arrivalRows tr[data-arrival]').first().waitFor();
    await page.locator('[data-nav="exceptions"]').click();
    const row = page.locator('button[data-exception-id="' + issue.id + '"]');
    if (!(await row.isVisible())) await page.locator('[data-issue-filter="closed"]').click();
    await row.click();
    const restored = await page.locator("#issueDetail").innerText();
    for (const required of [issue.id, lot, handler, progress, outcome]) assert.ok(restored.includes(required), required);
    const refreshed = await getJSON(page, casePath + "/exceptions");
    assert.deepEqual(refreshed.counts, { open: 0, working: 0, closed: 1 });
    assert.deepEqual(refreshed.items[0], closed);
    const final = await getJSON(page, casePath);
    assert.equal(final.revision, afterReceipt.revision);
    assert.equal(final.sha256, afterReceipt.sha256);
    assert.deepEqual(final.rows, afterReceipt.rows);
    assert.deepEqual(final.history, afterReceipt.history);
    assert.deepEqual(errors, []);
    const report = {
      passed: true, case: project, thread_id: casePath.split("/")[3], case_revision: final.revision,
      lot, receipt, issue: closed, action_count: actions.length, restored_from_new_tab: true,
      voucher: {number:"SH-005-0001", notice_no:receipt.arrival_notice.notice_no, file:"收货回单.pdf"},
      inventory_before: initialState.sha256, inventory_after_receipt: afterReceipt.sha256,
      inventory_after_closure: final.sha256, new_stock: newStock, screenshots, browser_errors: errors,
    };
    await fs.writeFile(path.join(output, "followup.json"), JSON.stringify(report, null, 2) + "\n");
    console.log(issue.id, lot, "4 台实收，2 台合格，2 台拒收，3 次处置，重开后已办结；库存摘要相同。");
    await context.close();
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
