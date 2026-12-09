// Builds Oracle ReSA RTLOG files (fixed-width records) from a plain description of a store day.
import { readFileSync } from 'node:fs';

const LAYOUTS = JSON.parse(readFileSync(new URL('./layouts.json', import.meta.url)));
const NUMERIC = new Set([
  'line_id', 'transaction_number', 'original_transaction_number', 'quantity', 'unit_retail',
  'original_unit_retail', 'unit_discount', 'amount', 'rate', 'record_count', 'value', 'department',
  'class', 'subclass',
]);

const units = (money) => String(Math.round(money * 10000)); // 4 implied decimals

function render(kind, values) {
  return LAYOUTS[kind]
    .map(([name, width]) => {
      const raw = name === 'descriptor' ? kind : (values[name] ?? '');
      const text = String(raw);
      return NUMERIC.has(name) && text !== '' ? text.padStart(width, '0') : text.padEnd(width, ' ');
    })
    .join('');
}

/**
 * store: '9801'; date: '2026-12-08'
 * transactions: [{ no, register='001', cashier='QA01', time='101500', type='SALE',
 *   items: [{ code, qty=1, price, tax? }], tenders: [{ group='CASH', typeId='1000', amount }],
 *   original?, originalRegister?, reason?, total?: { subType, value, sign } }]
 * Sale amounts are positive; for RETURN the sign is written as N.
 */
export function buildRtlog({ store, date, transactions }) {
  const day = date.replaceAll('-', '');
  const lines = [];
  const add = (kind, values) => lines.push(render(kind, { ...values, line_id: lines.length + 1 }));
  add('FHEAD', {
    file_type: 'RTLG', created_at: `${day}230000`, business_date: day, location: store,
    reference: 'V.14.0', origin_system: 'POS',
  });
  for (const t of transactions) {
    const type = t.type ?? 'SALE';
    const negative = type === 'RETURN';
    const sign = negative ? 'N' : 'P';
    add('THEAD', {
      register: t.register ?? '001', event_time: `${day}${t.time ?? '101500'}`,
      transaction_number: t.no ?? 0, cashier: t.cashier ?? 'QA01', type,
      sub_type: t.subType ?? type, original_transaction_number: t.original ?? '',
      original_register: t.originalRegister ?? '', reason_code: t.reason ?? '', reference_1: t.reference1 ?? '',
      value_sign: t.total ? (t.total.sign ?? 'P') : '', value: t.total ? units(t.total.value) : '',
    });
    let count = 0;
    for (const item of t.items ?? []) {
      add('TITEM', {
        status: item.status ?? (negative ? 'R' : 'S'), item_type: 'ITEM', item: item.code, quantity_sign: item.sign ?? sign,
        quantity: units(item.qty ?? 1), unit_retail: units(item.price), drop_ship: item.dropShip ? 'Y' : '', reference_1: item.reference1 ?? '',
      });
      count += 1;
      for (const discount of item.discounts ?? []) {
        add('IDISC', {
          promotion: discount.promotion ?? '', discount_type: discount.type ?? '',
          quantity_sign: item.sign ?? sign, quantity: units(item.qty ?? 1), unit_discount: units(discount.amount),
        });
        count += 1;
      }
      if (item.tax) {
        add('IGTAX', {
          item_sequence: (t.items.indexOf(item) + 1), tax_code: 'TAX', rate: units(item.tax.rate),
          amount_sign: item.sign ?? sign, amount: units(item.tax.amount),
        });
        count += 1;
      }
    }
    for (const tender of t.tenders ?? []) {
      add('TTEND', {
        group: tender.group ?? 'CASH', type_id: tender.typeId ?? '1000', sign: tender.sign ?? sign,
        amount: units(tender.amount),
      });
      count += 1;
    }
    add('TTAIL', { record_count: count });
  }
  const body = lines.length;
  lines.push(render('FTAIL', { line_id: body + 1, record_count: body - 1 }));
  return `${lines.join('\n')}\n`;
}

const lineValue = (i) =>
  (i.qty ?? 1) * i.price - (i.discounts ?? []).reduce((sum, d) => sum + d.amount * (i.qty ?? 1), 0) + (i.tax?.amount ?? 0);

export const sale = (no, items, extra = {}) => {
  const total = items.reduce((sum, i) => sum + lineValue(i), 0);
  return { no, type: 'SALE', items, tenders: [{ amount: total }], ...extra };
};

export const ret = (no, items, extra = {}) => {
  const total = items.reduce((sum, i) => sum + lineValue(i), 0);
  return { no, type: 'RETURN', items, tenders: [{ amount: total }], ...extra };
};

// What the till declares at the end of the day, and the POS Day Close marker.
export const tillDeclared = (value, kind = 'CASHP', register = '001') => ({ register, no: 0, type: 'TOTAL', subType: 'CTILLT', reference1: kind, total: { value: Math.abs(value), sign: value < 0 ? 'N' : 'P' }, tenders: [], items: [] });
export const dayClose = () => ({ no: 0, type: 'DCLOSE', subType: 'DCLOSE', items: [], tenders: [] });

// Till movements and post voids.
export const paidOut = (no, amount, reason = 'MISC') => ({ no, type: 'PAIDOU', subType: 'PAIDOU', reason, items: [], tenders: [{ amount, sign: 'N' }] });
export const paidIn = (no, amount, reason = 'MISC') => ({ no, type: 'PAIDIN', subType: 'PAIDIN', reason, items: [], tenders: [{ amount, sign: 'P' }] });
export const postVoid = (no, original) => ({ no, type: 'PVOID', subType: 'PVOID', original, items: [], tenders: [] });

// An even exchange: one item taken back and one given, no money changes hands.
export const exchange = (no, taken, given) => ({
  no, type: 'EEXCH', subType: 'EEXCH', tenders: [],
  items: [{ ...taken, sign: 'N', status: 'R' }, { ...given, sign: 'P', status: 'S' }],
});
export const noSale = (no) => ({ no, type: 'NOSALE', subType: 'NOSALE', items: [], tenders: [] });
export const loan = (no, amount) => ({ no, type: 'LOAN', subType: 'LOAN', items: [], tenders: [{ amount, sign: 'P' }] });
export const pull = (no, amount) => ({ no, type: 'PULL', subType: 'PULL', items: [], tenders: [{ amount, sign: 'P' }] });
export const tillOpen = (no) => ({ no, type: 'OPEN', subType: 'OPEN', items: [], tenders: [] });
export const tillClose = (no) => ({ no, type: 'CLOSE', subType: 'CLOSE', items: [], tenders: [] });
// An aborted transaction: rung up and then cancelled at the register, so it never counts.
export const aborted = (no, items) => ({ ...sale(no, items), type: 'VOID', subType: 'VOID' });
