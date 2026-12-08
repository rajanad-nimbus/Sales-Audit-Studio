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
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data };
}

// Store choices come from ERP-owned Foundation Data; never synthesize store IDs here.
const FIRST_DAY = '2026-11-01';
const LAST_DAY = '2026-12-08'; // today's day cannot close before its cutoff
const DAYS = Math.round((Date.parse(`${LAST_DAY}T00:00:00Z`) - Date.parse(`${FIRST_DAY}T00:00:00Z`)) / 86400000) + 1;
let slot = Math.floor(Math.random() * 1000); // start anywhere, so earlier runs' used days are not all re-checked
let tried = 0;

function addDays(date, days) {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/**
 * A store and business date no data has been loaded for yet, so every run starts from an empty day.
 * Store records are owned by the ERP, so scenarios use the QA stores already synced and move the date instead.
 */
export async function freshStoreDay() {
  const references = await api('GET', '/api/foundation?category=Store&limit=200');
  if (references.status !== 200 || !Array.isArray(references.data?.items)) {
    throw new Error(`Unable to load active QA stores from Foundation Data (${references.status})`);
  }
  const stores = references.data.items
    .filter((row) => row.active && /^(MX|NT|QC|QI|E2)/.test(row.code) && row.attributes?.area === 4500)
    .map((row) => row.code)
    .sort();
  if (!stores.length) throw new Error('No active QA stores are configured in Foundation Data');
  for (;;) {
    const store = stores[slot % stores.length];
    const date = addDays(FIRST_DAY, slot % DAYS);
    slot += 1;
    tried += 1;
    const existing = await api('GET', `/api/store-days/${store}/${date}`);
    if (existing.status === 404) return { store, date };
    if (existing.status !== 200) throw new Error(`Unable to check ${store}/${date} (${existing.status})`);
    if (tried >= stores.length * DAYS) throw new Error('no free QA store day left to test with');
  }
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
  await page.getByRole('tab', { name: 'Manual upload' }).click().catch(async () => {
    await page.getByRole('button', { name: 'Manual upload' }).click();
  });
  await page.getByLabel('File format').selectOption({ label: 'POS event log' });
  await page.locator('input[type=file]').setInputFiles(path);
  await page.getByRole('button', { name: 'Review file' }).click();
  const confirm = page.getByRole('button', { name: /^(Upload|Import|Confirm)/ }).first();
  await confirm.waitFor({ timeout: 30000 });
  await confirm.click();
  await page.getByRole('status').first().waitFor({ timeout: 60000 });
}

export async function storeDay(store, date) {
  return (await api('GET', `/api/store-days/${store}/${date}`)).data;
}
