// Reading what the application shows for a store day.
import { api } from './app.mjs';

export async function settle(store, date, { timeoutMs = 45000 } = {}) {
  const until = Date.now() + timeoutMs;
  let last;
  let lastStatus;
  while (Date.now() < until) {
    const response = await api('GET', `/api/store-days/${store}/${date}`);
    lastStatus = response.status;
    if (response.status === 200) {
      last = response.data;
      if (last.store_day.status === 'Closed' && !last.store_day.totals_stale) {
        await new Promise((r) => setTimeout(r, 1500)); // let reconciliation behind the close finish
        return (await api('GET', `/api/store-days/${store}/${date}`)).data;
      }
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  if (last) return last;
  throw new Error(
    `Store Day ${store}/${date} was not available after import (last HTTP ${lastStatus}).`
  );
}

export const total = (day, name, level = 'Store') =>
  day?.totals?.find((t) => t.name === name && t.level === level)?.calculated_amount;

export const openCases = (day) =>
  (day?.cases ?? [])
    .filter((c) => c.status !== 'Closed')
    .map((c) => c.case_type)
    .sort();

export const check = (name, expected, actual) => ({
  name,
  expected,
  actual,
  ok: JSON.stringify(expected) === JSON.stringify(actual),
});

/** A total by its code (e.g. SALES_POS), at store level. */
export const byCode = (day, code, level = 'Store') =>
  day?.totals?.find((t) => t.code === code && t.level === level)?.calculated_amount;

/** Several totals at once: [[code, expected], ...]. A total that was not calculated counts as zero. */
export const totals = (day, expected) =>
  expected.map(([code, value]) =>
    check(`${code}`, value, Math.round((byCode(day, code) ?? 0) * 100) / 100)
  );
