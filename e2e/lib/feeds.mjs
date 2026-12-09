// The other feeds a real store day brings: POS control total, ERP posting and the online-order day.
import { readFileSync } from 'node:fs';
import { api } from './app.mjs';

const TEMPLATE = readFileSync(new URL('../../fixtures/rtlog/simple-9753-20261206-supporting-feeds.json', import.meta.url), 'utf8');

/**
 * control: what the POS says it generated ({ count, total }); captures: card payments the processor settled
 * ([{ no, amount }], matched to the RTLOG transaction by its payment reference).
 */
export function supportingFeeds(store, date, { control = { count: 3, total: 80 }, captures = [] } = {}) {
  const compact = date.replaceAll('-', '');
  const feeds = JSON.parse(TEMPLATE.replaceAll('9753', store).replaceAll('20261206', compact).replaceAll('2026-12-06', date));
  feeds.POSControl[0].declared_count = control.count;
  feeds.POSControl[0].declared_total = control.total.toFixed(2);
  feeds.ERP[0].amount = control.total.toFixed(2);
  if (captures.length) {
    feeds.Processor = captures.map(({ no, amount }) => ({
      source_record_id: `e2e-${store}-${compact}-capture-${no}`, record_type: 'Capture',
      event_time: `${date}T10:15:00Z`, store_id: store, business_date: date,
      payment_reference: `RTLOG-${store}-${date}-001-${no}`, amount: amount.toFixed(2), currency: 'USD',
    }));
  }
  return feeds;
}

export async function deliver(system, deliveryId, records) {
  const result = await api('POST', '/api/ingest', { source_system: system, delivery_id: deliveryId, records });
  if (result.status >= 300) throw new Error(`${system} feed was refused: ${JSON.stringify(result.data)}`);
  return result.data;
}
