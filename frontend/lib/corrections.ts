import { summarizeValue } from '@/lib/humanize';
import { money } from '@/lib/api';
import type { BadgeVariant } from '@/components/ui';

export type Adjustment = {
  id: string;
  transaction_id: string | null;
  adjustment_type: string;
  proposed_values: Record<string, unknown>;
  rationale: string;
  status: string;
  proposed_by: string;
  reviewed_by: string | null;
  review_reason?: string | null;
  created_at: string;
};
export type Kind =
  | 'Amount'
  | 'Tender'
  | 'TenderAmount'
  | 'TenderAddition'
  | 'Tax'
  | 'TaxDetail'
  | 'TaxLine'
  | 'Discount'
  | 'Reference'
  | 'Item'
  | 'ItemDetails'
  | 'ItemQuantity'
  | 'ItemAddition'
  | 'Customer'
  | 'Employee'
  | 'CustomerAttribute'
  | 'UserReference'
  | 'DetailReference'
  | 'PaidOutDetail'
  | 'DeleteTransaction'
  | 'MissingTransaction';
export const KINDS: { key: Kind; title: string; help: string }[] = [
  {
    key: 'Amount',
    title: 'Amount',
    help: 'Adjust the signed transaction amount.',
  },
  {
    key: 'Tender',
    title: 'Tender',
    help: 'Change tender classification; the source stays unchanged.',
  },
  {
    key: 'TenderAmount',
    title: 'Tender amount',
    help: 'Correct one recorded tender amount using receipt or settlement evidence; Finance must approve.',
  },
  {
    key: 'TenderAddition',
    title: 'Add tender',
    help: 'Add missing tender details from a receipt; Finance must approve.',
  },
  { key: 'Tax', title: 'Tax', help: 'Correct the tax amount or record a tax adjustment.' },
  {
    key: 'TaxDetail',
    title: 'Tax detail',
    help: 'Correct a tax code, rate, taxable base, or amount.',
  },
  {
    key: 'TaxLine',
    title: 'Line tax',
    help: 'Correct the tax code, rate, or amount on one item line.',
  },
  {
    key: 'Discount',
    title: 'Discount',
    help: 'Add, correct, or remove a discount; Finance must approve.',
  },
  {
    key: 'Reference',
    title: 'Reference',
    help: 'Correct a payment, settlement, or external reference.',
  },
  {
    key: 'Item',
    title: 'Product code',
    help: 'Replace a Product code using receipt or source evidence.',
  },
  {
    key: 'ItemDetails',
    title: 'Item details',
    help: 'Correct a line price override, return reason, or order detail.',
  },
  {
    key: 'ItemQuantity',
    title: 'Item quantity',
    help: 'Correct line quantity; price and tax use the saved unit price and rate.',
  },
  {
    key: 'ItemAddition',
    title: 'Add item',
    help: 'Add a missing receipt item; Finance must approve.',
  },
  {
    key: 'Customer',
    title: 'Customer',
    help: 'Correct customer details using transaction evidence.',
  },
  {
    key: 'Employee',
    title: 'Employee details',
    help: 'Correct the recorded cashier or salesperson; Finance must approve.',
  },
  {
    key: 'CustomerAttribute',
    title: 'Customer attribute',
    help: 'Add, correct, or clear one customer attribute; approval required.',
  },
  {
    key: 'UserReference',
    title: 'Retailer reference',
    help: 'Correct one retailer-defined transaction reference.',
  },
  {
    key: 'DetailReference',
    title: 'Item or tender reference',
    help: 'Correct a configured item or tender reference; Finance must approve.',
  },
  {
    key: 'PaidOutDetail',
    title: 'Paid-out details',
    help: 'Correct vendor, invoice, delivery, or payment details; Finance must approve.',
  },
  {
    key: 'DeleteTransaction',
    title: 'Delete transaction',
    help: 'Remove an invalid transaction after independent Finance approval.',
  },
  {
    key: 'MissingTransaction',
    title: 'Missing transaction',
    help: 'Create a governed record when the source transaction is missing.',
  },
];

export const statusVariant = (s: string): BadgeVariant =>
  s === 'Approved'
    ? 'success'
    : s === 'Rejected'
      ? 'error'
      : s === 'Proposed'
        ? 'warning'
        : 'secondary';
export const statusLabel = (s: string) => (s === 'Proposed' ? 'Awaiting review' : s);
export const pretty = (v: string) =>
  v === 'Item'
    ? 'Product code'
    : v
        .replaceAll('_', ' ')
        .replace(/([A-Z])/g, ' $1')
        .trim();

const signed = (n: number) => `${n > 0 ? '+' : ''}${money(n)}`;

/** The proposal in words, so a reviewer does not have to read JSON. */
export function describe(type: string, v: Record<string, unknown>): string {
  const str = (x: unknown) => String(x ?? '');
  switch (type) {
    case 'DeleteTransaction':
      return `Delete transaction ${str(v.transaction_id) || 'after Finance approval'}`;
    case 'Amount':
      return `Amount ${signed(Number(v.amount_delta))}`;
    case 'TenderAddition':
      return `Add ${str(v.tender_type)} tender · ${money(Number(v.amount))}`;
    case 'TenderAmount':
      return `Tender amount ${money(Number(v.before_amount))} → ${money(Number(v.amount))}`;
    case 'ItemAddition':
      return `Add item ${str(v.item_code)} · ${str(v.quantity)} × ${money(Number(v.unit_price))}${v.tax_summary_treatment ? ` · tax ${str(v.tax_code)} ${Number(v.tax_rate) * 100}% · ${v.tax_summary_treatment === 'add' ? 'add tax to summary' : 'tax already included in summary'}` : ''}`;
    case 'Tax':
      return `Tax ${signed(Number(v.tax_delta))}`;
    case 'TaxDetail':
      return `Tax row ${str(v.tax_code)} · ${str(v.tax_name)} · ${Number(v.rate) * 100}% · ${money(Number(v.tax_amount))}`;
    case 'TaxLine':
      return `Line ${str(v.line_no)} tax ${str(v.tax_code)} · ${Number(v.rate) * 100}% · ${money(Number(v.tax_amount))}`;
    case 'Discount':
      if (v.operation === 'delete')
        return `Remove discount ${str(v.before_code) || str(v.before_kind)} · ${str(v.before_kind)} · ${money(Number(v.before_amount))}`;
      if (v.operation === 'add')
        return `Add discount ${str(v.code) || str(v.kind)} · ${str(v.kind)} · ${money(Number(v.amount))}`;
      return `Correct discount ${str(v.code) || str(v.kind)} · ${str(v.kind)} · ${money(Number(v.amount))}`;
    case 'Tender':
      return `Tender becomes ${str(v.tender_type)}`;
    case 'Reference':
      return `Reference becomes ${str(v.reference)}`;
    case 'Item':
      return v.line_no
        ? `Product line ${str(v.line_no)} code becomes ${str(v.item)}`
        : `Product code becomes ${str(v.item)}`;
    case 'ItemQuantity':
      return `Item line ${str(v.line_no)} quantity ${str(v.before_quantity)} → ${str(v.quantity)}`;
    case 'ItemDetails':
      return `Item line ${str(v.line_no) || 'details'} updated`;
    case 'Customer':
      return `Customer information corrected${v.customer_identification_type ? ` · ${str(v.customer_identification_type)}` : ''}`;
    case 'Employee':
      return `Employee details corrected${v.cashier_id !== undefined ? ` · cashier ${str(v.cashier_id) || 'cleared'}` : ''}${v.salesperson_id !== undefined ? ` · salesperson ${str(v.salesperson_id) || 'cleared'}` : ''}`;
    case 'CustomerAttribute':
      return `Customer attribute ${str(v.attribute_type)} ${v.value ? `becomes ${str(v.value)}` : 'cleared'}`;
    case 'UserReference':
      return `${str(v.reference_field).replace('_', ' ')} ${v.value ? `becomes ${str(v.value)}` : 'cleared'}`;
    case 'DetailReference':
      return `${str(v.level)} reference ${str(v.reference_field)} ${v.value ? `becomes ${str(v.value)}` : 'cleared'}`;
    case 'MissingTransaction':
      return `Add ${str(v.transaction_type)} ${money(Number(v.amount))} · ${str(v.tender_type)} · ${str(v.store_id)} on ${str(v.business_date)}`;
    default:
      return summarizeValue(v);
  }
}
