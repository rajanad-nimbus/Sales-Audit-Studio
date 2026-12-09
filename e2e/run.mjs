// Runs the business scenarios against the running application and writes a report.
//   node run.mjs [E2E-01 E2E-05 ...]      (no arguments: every scenario)
import { chromium } from 'playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
import { buildRtlog } from './lib/rtlog.mjs';
import { api, freshStoreDay, saveFile, uploadRtlog, WEB } from './lib/app.mjs';
import { supportingFeeds, deliver } from './lib/feeds.mjs';
import { settle } from './lib/checks.mjs';
import { scenarios } from './scenarios/index.mjs';

// What the POS declares it generated: the sales and returns that count (post-voided ones do not).
function controlFor(transactions) {
  const voided = new Set(transactions.filter((t) => t.type === 'PVOID').map((t) => t.original));
  const counted = transactions.filter((t) => ['SALE', 'RETURN'].includes(t.type) && !voided.has(t.no));
  const value = (t) => t.tenders.reduce((sum, x) => sum + x.amount, 0) * (t.type === 'RETURN' ? -1 : 1);
  return { count: counted.length, total: counted.reduce((sum, t) => sum + value(t), 0) };
}

const wanted = process.argv.slice(2);
const chosen = scenarios.filter((s) => !wanted.length || wanted.includes(s.id));
mkdirSync('results', { recursive: true });
const browser = await chromium.launch({ channel: 'chrome' });
const results = [];

for (const scenario of chosen) {
  const started = Date.now();
  const outcome = { id: scenario.id, title: scenario.title, story: scenario.story, checks: [] };
  try {
    const { store, date } = await freshStoreDay();
    Object.assign(outcome, { store, date });
    const truth = scenario.transactions();
    const feeds = supportingFeeds(store, date, { control: scenario.control ?? controlFor(truth), captures: scenario.captures ?? [] });
    // The POS control total and other supporting feeds arrive before the store's POS file.
    for (const system of Object.keys(feeds)) {
      await deliver(system, `e2e-${scenario.id}-${store}-${date}-${system}`, feeds[system]);
    }
    const file = saveFile('generated', store, date, buildRtlog({ store, date, transactions: scenario.sent ? scenario.sent(truth) : truth }));
    outcome.file = file;
    const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
    const page = await context.newPage();
    for (let n = 0; n < (scenario.uploads ?? 1); n += 1) await uploadRtlog(page, file);
    let day = scenario.stayOpen
      ? (await new Promise((r) => setTimeout(r, 12000)), (await api('GET', `/api/store-days/${store}/${date}`)).data)
      : await settle(store, date);
    const first = day;
    if (scenario.later) {
      const lateFile = saveFile('generated', `${store}-late`, date, buildRtlog({ store, date, transactions: scenario.later() }));
      await uploadRtlog(page, lateFile);
      if (scenario.settleAfterLate) day = await settle(store, date);
      else for (let n = 0; n < 30; n += 1) {
        day = (await api('GET', `/api/store-days/${store}/${date}`)).data;
        if (day.store_day.totals_stale) break;
        await new Promise((r) => setTimeout(r, 1000));
      }
    }
    await page.goto(`${WEB}/store-days/${store}/${date}`);
    await page.getByText(`${store} ·`).first().waitFor({ timeout: 30000 });
    await page.waitForTimeout(1500);
    const shot = `results/${scenario.id}.png`;
    await page.screenshot({ path: shot, fullPage: true });
    outcome.screenshot = shot;
    outcome.checks = scenario.verify(day, first);
    // What the auditor sees on the screen must agree with the data behind it.
    const pageText = await page.locator('main').innerText();
    const open = (day.cases ?? []).filter((c) => c.status !== 'Closed').length;
    outcome.checks.push({
      name: 'Screen shows the open case count', expected: open ? `${open} open` : 'no open cases',
      actual: open ? (new RegExp(`${open} open case`).test(pageText) ? `${open} open` : 'not shown') : (/\d+ open case/.test(pageText) ? 'open cases shown' : 'no open cases'),
      ok: open ? new RegExp(`${open} open case`).test(pageText) : !/[1-9]\d* open case/.test(pageText),
    });
    outcome.observed = { status: day.store_day.status, openCases: (day.cases ?? []).filter((c) => c.status !== 'Closed').map((c) => c.case_type) };
    await context.close();
  } catch (error) {
    outcome.checks.push({ name: 'Scenario ran', expected: 'no error', actual: String(error.message).slice(0, 300), ok: false });
  }
  outcome.passed = outcome.checks.length > 0 && outcome.checks.every((c) => c.ok);
  outcome.seconds = Math.round((Date.now() - started) / 1000);
  results.push(outcome);
  console.log(`${outcome.passed ? 'PASS' : 'FAIL'}  ${outcome.id}  ${outcome.title}  (${outcome.store} ${outcome.date}, ${outcome.seconds}s)`);
  for (const c of outcome.checks.filter((c) => !c.ok)) console.log(`      ${c.name}: expected ${JSON.stringify(c.expected)}, got ${JSON.stringify(c.actual)}`);
  if (!outcome.passed && outcome.observed) console.log(`      observed ${JSON.stringify(outcome.observed)}`);
}
await browser.close();
const row = (r) => `| ${r.id} | ${r.title} | ${r.store} / ${r.date} | ${r.checks.map((c) => `${c.name}: ${c.ok ? '' : 'FAILED, '}${c.ok ? JSON.stringify(c.actual) : `expected ${JSON.stringify(c.expected)}, got ${JSON.stringify(c.actual)}`}`).join('<br>')} | ${r.passed ? 'Passed' : '**Failed**'} |`;
if (!wanted.length) {
  writeFileSync('../documents/E2E_BUSINESS_TESTS.md', [
    '# End-to-end business tests', '',
    'Business scenarios from Oracle ReSA, run against the **running application**: each one builds an RTLOG file,',
    'uploads it in the browser (Imports > Manual upload > POS event log), lets the application audit the day, and',
    'then checks the Store Day screen and the data behind it. Nothing here calls the audit code directly.', '',
    'See `e2e/README.md` for how to run them. Technical tests are in [TECHNICAL_TESTS.md](TECHNICAL_TESTS.md) and the',
    'in-process functional scenarios are in [FUNCTIONAL_TESTS.md](FUNCTIONAL_TESTS.md).', '',
    `Last run: ${new Date().toISOString().slice(0, 16).replace('T', ' ')} UTC, ${results.filter((r) => r.passed).length} of ${results.length} passed.`, '',
    '| ID | Scenario | Store / day | What the application showed | Result |', '| --- | --- | --- | --- | --- |',
    ...results.map(row), '',
    '## Not covered here', '',
    '- **Exports:** exports are not scoped to one store day, so they cannot be tested safely in a shared database; see FT-036 to FT-040 in [FUNCTIONAL_TESTS.md](FUNCTIONAL_TESTS.md).',
    '- **Excessive no-sale, void and refund counts:** these depend on rules approved in Ontology Studio. The running instance has none for them, so ten no-sales raised nothing.',
    '- **Wholesale and account sales:** out of scope for ReSA store audit.',
    '- **Balance-level over/short (OVRSHT_B):** waiting on the client decision.', '',
    '## What each scenario does', '',
    ...results.flatMap((r) => [`**${r.id} ${r.title}.** ${r.story} RTLOG file: \`e2e/generated/${r.file?.split('/').pop()}\`. Screenshot: \`e2e/${r.screenshot}\`.`, '']),
  ].join('\n'));
}
writeFileSync('results/last-run.json', JSON.stringify({ ranAt: new Date().toISOString(), results }, null, 2));
const failed = results.filter((r) => !r.passed).length;
console.log(`\n${results.length - failed} of ${results.length} scenarios passed`);
process.exit(failed ? 1 : 0);
