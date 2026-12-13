// Drives the running application: reference-data setup through the API, business actions through the browser.
import { writeFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';

export const WEB = process.env.E2E_WEB ?? 'http://localhost:3001';
export const API = process.env.E2E_API ?? 'http://localhost:8001';

export async function api(method, path, body) {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    data = text;
  }
  return {
    status: response.status,
    data,
    hasMore: response.headers.get('X-Has-More') === 'true',
  };
}

export function hasEarlierOpenStoreDay(businessDate, storeDays) {
  return storeDays.some((day) => day.business_date < businessDate && day.status !== 'Closed');
}

export function hasSalesAuditData(transactions, registerEvents) {
  return (
    (transactions?.total ?? transactions?.items?.length ?? 0) > 0 ||
    (registerEvents?.total ?? registerEvents?.items?.length ?? 0) > 0
  );
}

export function freshStoreDayCandidates(stores, firstDay, dayCount, startSlot = 0) {
  if (!stores.length || dayCount < 1) return [];
  const total = stores.length * dayCount;
  const start = ((startSlot % total) + total) % total;
  return Array.from({ length: total }, (_, offset) => {
    const index = (start + offset) % total;
    return {
      store: stores[index % stores.length],
      date: addDays(firstDay, Math.floor(index / stores.length)),
      index,
    };
  });
}

export function recentCompletedBusinessDateWindow(now = new Date(), dayCount = 45) {
  const last = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  // Keep test days safely behind the current date across store time zones.
  last.setUTCDate(last.getUTCDate() - 2);
  const first = new Date(last);
  first.setUTCDate(first.getUTCDate() - Math.max(0, dayCount - 1));
  return {
    first_day: first.toISOString().slice(0, 10),
    last_day: last.toISOString().slice(0, 10),
    day_count: Math.max(1, dayCount),
  };
}

export function auditReadinessBlockers(health, jobPanel) {
  const checks = new Map((health?.checks ?? []).map((check) => [check.name, check]));
  const blockers = [];
  for (const name of ['Approved audit rules', 'Audit job queue']) {
    const check = checks.get(name);
    if (!check || check.status !== 'ok') {
      blockers.push(check?.detail ?? `${name} readiness is unavailable.`);
    }
  }
  if (jobPanel?.degraded_reasons?.includes('audit_queue_stalled')) {
    blockers.push('The audit job queue is stalled.');
  }
  if (jobPanel?.failed > 0) {
    blockers.push(`${jobPanel.failed} failed audit job(s) need review.`);
  }
  if (
    jobPanel?.workers_alive === 0 &&
    Object.values(jobPanel?.queue_by_kind ?? {}).some((count) => count > 0)
  ) {
    blockers.push('Audit jobs are waiting, but no audit worker is active.');
  }
  return [...new Set(blockers)];
}

export async function assertAuditSystemReady(apiCall = api) {
  const [health, jobs] = await Promise.all([
    apiCall('GET', '/api/diagnostics/health'),
    apiCall('GET', '/api/diagnostics/audit-jobs'),
  ]);
  if (health.status !== 200 || jobs.status !== 200) {
    throw new Error(
      `Cannot verify audit readiness (health HTTP ${health.status}, jobs HTTP ${jobs.status}).`
    );
  }
  const blockers = auditReadinessBlockers(health.data, jobs.data);
  if (blockers.length) throw new Error(`Audit readiness preflight failed: ${blockers.join(' ')}`);
}

export async function hasEarlierOpenDay(store, businessDate, apiCall = api) {
  for (let page = 1; ; page += 1) {
    const existing = await apiCall(
      'GET',
      `/api/store-days?store_id=${encodeURIComponent(store)}&date_to=${businessDate}&limit=500&page=${page}`
    );
    if (existing.status !== 200 || !Array.isArray(existing.data)) {
      throw new Error(
        `Unable to check earlier Store Days for ${store}/${businessDate} (${existing.status})`
      );
    }
    if (hasEarlierOpenStoreDay(businessDate, existing.data)) return true;
    if (!existing.hasMore) return false;
  }
}

// Store choices come from ERP-owned Foundation Data; never synthesize store IDs here.
const BUSINESS_DATE_WINDOW_DAYS = 45;
let slot = Math.floor(Math.random() * 1000); // start anywhere, so earlier runs' used days are not all re-checked

function addDays(date, days) {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/**
 * An empty store/date with no earlier open day, so the close-order gate cannot affect the scenario.
 * Store records are owned by the ERP, so scenarios use the QA stores already synced and move the date instead.
 */
export async function freshStoreDay() {
  const references = await api('GET', '/api/foundation?category=Store&limit=200');
  if (references.status !== 200 || !Array.isArray(references.data?.items)) {
    throw new Error(`Unable to load active QA stores from Foundation Data (${references.status})`);
  }
  const stores = references.data.items
    .filter(
      (row) => row.active && /^(MX|NT|QC|QI|E2)/.test(row.code) && row.attributes?.area === 4500
    )
    .map((row) => row.code)
    .sort();
  if (!stores.length) throw new Error('No active QA stores are configured in Foundation Data');
  const dateWindow = recentCompletedBusinessDateWindow(new Date(), BUSINESS_DATE_WINDOW_DAYS);
  const candidates = freshStoreDayCandidates(
    stores,
    dateWindow.first_day,
    dateWindow.day_count,
    slot
  );
  for (const { store, date, index } of candidates) {
    slot = index + 1;
    const existing = await api('GET', `/api/store-days/${store}/${date}`);
    if (existing.status === 404) {
      const [transactions, registerEvents] = await Promise.all([
        api(
          'GET',
          `/api/transactions?store_id=${encodeURIComponent(store)}&date_from=${date}&date_to=${date}&page_size=1`
        ),
        api(
          'GET',
          `/api/register-events?store_id=${encodeURIComponent(store)}&date_from=${date}&date_to=${date}&page_size=1`
        ),
      ]);
      if (transactions.status !== 200 || registerEvents.status !== 200) {
        throw new Error(
          `Unable to check existing audit data for ${store}/${date} (transactions HTTP ${transactions.status}, register events HTTP ${registerEvents.status}).`
        );
      }
      if (hasSalesAuditData(transactions.data, registerEvents.data)) continue;
      if (!(await hasEarlierOpenDay(store, date))) return { store, date };
      continue;
    }
    if (existing.status !== 200)
      throw new Error(`Unable to check ${store}/${date} (${existing.status})`);
  }
  throw new Error('no free QA store day left to test with');
}

export function saveFile(dir, store, date, content) {
  mkdirSync(dir, { recursive: true });
  const path = join(dir, `RTLOG_${store}_${date.replaceAll('-', '')}.DAT`);
  writeFileSync(path, content);
  return path;
}

/** Upload an RTLOG the way a user does: Imports > Manual upload > POS event log > Review file > Upload. */
export async function uploadRtlog(page, path) {
  await page.goto(`${WEB}/imports`);
  await page
    .getByRole('tab', { name: 'Manual upload' })
    .click()
    .catch(async () => {
      await page.getByRole('button', { name: 'Manual upload' }).click();
    });
  const form = page.locator('form').filter({ has: page.locator('input[type=file]') });
  await page.getByLabel('File format').selectOption({ label: 'POS event log' });
  await page.locator('input[type=file]').setInputFiles(path);
  await form.getByRole('button', { name: 'Review file' }).click();
  await page.getByRole('heading', { name: 'Review before ingesting' }).waitFor({ timeout: 30000 });
  const blocker = page.getByText(/This event log cannot be ingested yet:/);
  if (await blocker.count()) {
    throw new Error(`POS event log preview blocked: ${await blocker.innerText()}`);
  }
  const confirm = form.getByRole('button', {
    name: /^(Confirm and ingest|Ingest valid records)$/,
  });
  await confirm.waitFor({ timeout: 30000 });
  if (await confirm.isDisabled())
    throw new Error('POS event log ingest is disabled after preview.');
  const ingestResponse = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      new URL(response.url()).pathname.endsWith('/api/ingest/pos-log'),
    { timeout: 60000 }
  );
  await confirm.click();
  const response = await ingestResponse;
  if (!response.ok()) {
    throw new Error(`POS event log ingest failed (${response.status()}): ${await response.text()}`);
  }
  await page.getByRole('heading', { name: 'Upload result' }).waitFor({ timeout: 30000 });
}

export async function storeDay(store, date) {
  return (await api('GET', `/api/store-days/${store}/${date}`)).data;
}
