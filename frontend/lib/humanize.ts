/** Turn machine keys and JSON values into plain words for people. */

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);

const ACRONYMS: Record<string, string> = {
  id: 'ID',
  ids: 'IDs',
  usd: 'USD',
  url: 'URL',
  api: 'API',
  sku: 'SKU',
  ach: 'ACH',
  pos: 'POS',
  llm: 'LLM',
  ui: 'UI',
  sla: 'SLA',
  csv: 'CSV',
  json: 'JSON',
  gl: 'GL',
  upc: 'UPC',
  eod: 'EOD',
};

const DOMAIN_LABELS: Record<string, string> = {
  item_code: 'Product code',
  line_no: 'Item line',
  unit_price: 'Selling price',
  gross_amount: 'Line amount',
  discount_total: 'Total discounts',
  item_status: 'Product status',
  item_status_effect: 'Product status effect',
  item_master: 'Product table',
};

export function humanizeKey(key: string | null | undefined): string {
  // Missing values must not take a whole page down.
  if (key == null) return '';
  const domainLabel = DOMAIN_LABELS[String(key).toLowerCase()];
  if (domainLabel) return domainLabel;
  const words = String(key)
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_\-.]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => ACRONYMS[w.toLowerCase()] ?? w.toLowerCase());
  if (!words.length) return key;
  const first = words[0];
  words[0] = first === first.toUpperCase() ? first : first[0].toUpperCase() + first.slice(1);
  return words.join(' ');
}

/** One-line, human-readable summary of a value, for table cells and CSV. */
export function summarizeValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return 'Not set';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (Array.isArray(value)) return value.map(summarizeValue).join(', ');
  if (isObj(value)) {
    return Object.entries(value)
      .map(
        ([k, v]) => `${humanizeKey(k)}: ${isObj(v) ? `(${summarizeValue(v)})` : summarizeValue(v)}`
      )
      .join('; ');
  }
  return String(value);
}

/**
 * FastAPI answers bad input with a list of {loc, msg} items. Turn that list
 * into one sentence people can act on, e.g. "Column mapping: Field required".
 */
export function describeValidationErrors(detail: unknown[]): string {
  return detail
    .map((item) => {
      if (!isObj(item)) return summarizeValue(item);
      if (typeof item.message === 'string') {
        return item.row != null ? `Row ${String(item.row)}: ${item.message}` : item.message;
      }
      const msg = typeof item.msg === 'string' ? item.msg.replace(/^Value error, /, '') : null;
      const loc = Array.isArray(item.loc)
        ? item.loc.filter(
            (p) => p !== 'body' && p !== 'query' && p !== 'path' && typeof p === 'string'
          )
        : [];
      const where = loc.length ? humanizeKey(String(loc[loc.length - 1])) : '';
      if (msg) return where ? `${where}: ${msg}` : msg;
      return summarizeValue(item);
    })
    .join('; ');
}

/** Indented "Label: value" text of a payload, for copying into notes or email. */
export function toPlainText(value: unknown, indent = ''): string {
  if (Array.isArray(value)) {
    return value
      .map((v) =>
        isObj(v)
          ? `${indent}-\n${toPlainText(v, indent + '  ')}`
          : `${indent}- ${summarizeValue(v)}`
      )
      .join('\n');
  }
  if (isObj(value)) {
    return Object.entries(value)
      .map(([k, v]) =>
        isObj(v) || (Array.isArray(v) && v.length)
          ? `${indent}${humanizeKey(k)}:\n${toPlainText(v, indent + '  ')}`
          : `${indent}${humanizeKey(k)}: ${summarizeValue(v)}`
      )
      .join('\n');
  }
  return `${indent}${summarizeValue(value)}`;
}

/** Audit error codes such as TENDER_NOT_FOUND, read as "Tender not found". */
const CODE_WORDS: Record<string, string> = {
  ORIG: 'original',
  NOSALE: 'no sale',
  QTY: 'quantity',
  AMT: 'amount',
  TXN: 'transaction',
  TRAN: 'transaction',
  REG: 'register',
  DEPT: 'department',
  DUP: 'duplicate',
  PAIDOUT: 'paid-out',
  PAIDIN: 'paid-in',
  REQ: 'required',
  EXCESS: 'excess',
  BAL: 'balance',
};
export const codeLabel = (code: string | null | undefined) =>
  code?.toUpperCase() === 'DISCOUNT_EXCEEDS_TRANSACTION'
    ? 'Discount exceeds transaction amount'
    : code?.toUpperCase() === 'NEGATIVE_SELLING_PRICE'
      ? 'Negative selling price'
      : code?.toUpperCase() === 'TRAN_OUT_BAL'
        ? 'Transaction out of balance'
        : code?.toUpperCase() === 'VOID_NO_ORIG'
          ? 'Void without original'
          : code?.toUpperCase() === 'TENDER_MISSING'
            ? 'Missing tender detail'
            : code?.toUpperCase() === 'ITEM_DETAIL_MISSING'
              ? 'Item detail missing'
              : code?.toUpperCase() === 'SKU_NOT_FOUND'
                ? 'Product not found'
                : code?.toUpperCase() === 'STORE_NOT_FOUND'
                  ? 'Store not found'
                  : code?.toUpperCase() === 'FUTURE_DATED_TRANSACTION'
                    ? 'Future-dated transaction'
                    : code?.toUpperCase() === 'RETURN_REF_REQ'
                      ? 'Return reference required'
                      : code
                        ? humanizeKey(
                            code
                              .split('_')
                              .map((w) => CODE_WORDS[w.toUpperCase()] ?? w)
                              .join('_')
                          )
                        : '';

const DATASET_LABELS: Record<string, string> = {
  audited_transactions: 'Audited transactions',
  audited_totals: 'Audited totals',
  reim_dsd_invoices: 'Direct delivery invoices',
  reim_escheatment_invoices: 'Escheated voucher liabilities',
  uar_totals: 'Account reconciliation totals',
  sagetref_promotions: 'Reference data: promotions',
  sagetref_variable_upcs: 'Reference data: variable product codes',
  sagetref_store_banners: 'Reference data: store banners',
  sagetref_store_pos: 'Reference data: store/register mappings',
  sagetref_store_days: 'Reference data: valid store days',
  sagetref_tenders: 'Reference data: tenders',
  sagetref_codes: 'Reference data: system codes',
  sagetref_currencies: 'Reference data: currencies',
  sagetref_errors: 'Reference data: audit errors',
  sagetref_partners: 'Reference data: partners',
  sagetref_suppliers: 'Reference data: suppliers',
  sagetref_warehouses: 'Reference data: warehouses',
  sagetref_inventory_statuses: 'Reference data: inventory statuses',
  inventory_reservations: 'Inventory reservations',
  rms_posu: 'Merchandising sales and returns',
  oracle_poslog: 'POS transaction file',
  sim_revisions: 'Inventory quantity revisions',
  gl_total_journals: 'Legacy Finance posting records',
  source_records: 'Source records',
  audit_events: 'Audit trail events',
};
export const datasetLabel = (dataset: string | null | undefined) =>
  dataset ? (DATASET_LABELS[dataset] ?? humanizeKey(dataset)) : '';

const SOURCE_LABELS: Record<string, string> = {
  ManualAdjustment: 'Manual correction',
  POSControl: 'POS control',
  OMSControl: 'OMS control',
  POS: 'POS',
  OMS: 'OMS',
  ERP: 'ERP',
};
export const sourceLabel = (source: string | null | undefined) =>
  source ? (SOURCE_LABELS[source] ?? source) : '';

const FRESHNESS_LABELS: Record<string, string> = {
  fresh: 'Fresh',
  overdue: 'Overdue',
  never: 'Never received',
  unknown: 'Unknown',
  disabled: 'Disabled',
};
export const freshnessLabel = (state: string) => FRESHNESS_LABELS[state] ?? humanizeKey(state);

const TRIGGER_LABELS: Record<string, string> = { api: 'Manual', schedule: 'Scheduled' };
export const triggerLabel = (trigger: string | null | undefined) =>
  trigger ? (TRIGGER_LABELS[trigger] ?? humanizeKey(trigger)) : '';

/** "1 case" / "2 cases". */
export const plural = (n: number, one: string, many = `${one}s`) =>
  `${n.toLocaleString()} ${n === 1 ? one : many}`;

/**
 * Backend notes still say "2 open case(s)" or "1 marker(s)". Resolve each "(s)" from the
 * number before it so the sentence reads naturally.
 */
export const tidyPlurals = (text: string) =>
  text.replace(/\b(\d[\d,]*)((?:\s+[\w-]+){1,4}?)\(s\)/g, (_m, n: string, words: string) =>
    Number(n.replace(/,/g, '')) === 1 ? `${n}${words}` : `${n}${words}s`
  );

const KEEP_CASE = new Set([
  'POS',
  'OMS',
  'ERP',
  'GL',
  'ACH',
  'ID',
  'SKU',
  'Shopify',
  'Oracle',
  'Ontology',
  'Studio',
  'Finance',
  'IT',
]);

/**
 * Status text arrives in mixed styles ("Sales Audit In Progress", "Store Errors Pending").
 * Show every status in sentence case, keeping acronyms and product names.
 */
export function statusLabel(text: string): string {
  const words = text.replace(/([a-z0-9])([A-Z])/g, '$1 $2').split(' ');
  if (words.length < 2) return text;
  return words
    .map((w, i) => {
      if (i === 0 || KEEP_CASE.has(w) || /^[A-Z0-9]{2,}$/.test(w) || /\d/.test(w)) return w;
      return /^[A-Z][a-z]+$/.test(w) ? w.toLowerCase() : w;
    })
    .join(' ');
}

/** Use source-sync language for the legacy investigation state in user-facing views. */
export function investigationStatusLabel(text: string): string {
  if (text === 'Awaiting Evidence') return 'Awaiting source data';
  return statusLabel(text);
}

/** Translate a legacy audit status into generic language while keeping API values unchanged. */
export const auditStatusLabel = (text: string | null | undefined) => {
  if (!text) return '';
  const labels: Record<string, string> = {
    Unaudited: 'Not audited',
    'Re-Totalling/Auditing Required': 'Re-total required',
    'Store Errors Pending': 'Store findings pending',
    'HQ Errors Pending': 'Central review pending',
    'Audit Failed': 'Audit failed',
  };
  if (labels[text]) return labels[text];
  return statusLabel(text);
};

/** Explain how a finding affects audit completion without exposing backend Yes/No flags. */
export const auditImpactLabel = (impact: string | null | undefined) => {
  if (impact === 'Yes' || impact === 'Blocks close') return 'Holds audit completion';
  if (impact === 'No') return 'No audit hold';
  if (impact === 'Not assessed') return 'Audit impact not assessed';
  if (impact === 'None') return 'Audit impact not set';
  return impact ? `Audit impact: ${impact}` : 'Audit impact not provided';
};

/** Free text from the backend sometimes names error codes ("Raised TENDER_TOTAL_MISMATCH"); spell them out. */
export const humanizeCodesInText = (text: string) =>
  genericAuditTerms(
    text
      .replace(
        /\b(transaction_amount|discount_amount|refund_amount|return_amount|tender_amount|tax_amount|transaction_count)\s*(>=|<=|>|<|==|=)\s*(\d+(?:\.\d+)?)/gi,
        (_match, field: string, operator: string, value: string) => {
          const labels: Record<string, string> = {
            transaction_amount: 'transaction amount',
            discount_amount: 'discount amount',
            refund_amount: 'refund amount',
            return_amount: 'return amount',
            tender_amount: 'tender amount',
            tax_amount: 'tax amount',
            transaction_count: 'transaction count',
          };
          const comparisons: Record<string, string> = {
            '>': 'is greater than',
            '>=': 'is at least',
            '<': 'is less than',
            '<=': 'is at most',
            '=': 'equals',
            '==': 'equals',
          };
          return `${labels[field.toLowerCase()]} ${comparisons[operator]} ${value}`;
        }
      )
      .replace(/\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b/g, (code) => codeLabel(code).toLowerCase())
  );

/** Keep audit guidance independent of a retailer's specific product-catalog terminology. */
export const genericAuditTerms = (text: string) =>
  text
    .replace(/\bitem not found\b/gi, (term) =>
      term[0] === term[0].toUpperCase() ? 'Product not found' : 'product not found'
    )
    .replace(/\blookup item catalog\b/gi, (term) =>
      term[0] === term[0].toUpperCase() ? 'Product table lookup' : 'product table lookup'
    )
    .replace(/\bitem[ -]+master\b/gi, (term) =>
      term[0] === term[0].toUpperCase() ? 'Product table' : 'product table'
    )
    .replace(/\bitem[ -]+catalog\b/gi, (term) =>
      term[0] === term[0].toUpperCase() ? 'Product table' : 'product table'
    );

/** Present legacy detector names in generic audit language in core audit screens. */
export const auditOriginLabel = (origin: string | null | undefined) => {
  const normalized = origin?.trim().toLowerCase();
  if (!normalized) return '';
  if (normalized === 'salesaudit' || normalized === 'sales audit') return 'Sales audit';
  if (normalized === 'rms' || normalized === 'oracle rms') return 'Merchandising';
  return origin!.trim();
};
