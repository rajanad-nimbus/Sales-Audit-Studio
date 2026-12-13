import { describe, expect, it } from 'vitest';
import {
  auditOriginLabel,
  auditStatusLabel,
  auditImpactLabel,
  genericAuditTerms,
  humanizeKey,
  humanizeCodesInText,
  codeLabel,
  datasetLabel,
  investigationStatusLabel,
  statusLabel,
} from './humanize';

describe('generic audit terminology', () => {
  it('describes whether a finding holds audit completion', () => {
    expect(auditImpactLabel('Yes')).toBe('Holds audit completion');
    expect(auditImpactLabel('Blocks close')).toBe('Holds audit completion');
    expect(auditImpactLabel('No')).toBe('No audit hold');
    expect(auditImpactLabel('Not assessed')).toBe('Audit impact not assessed');
    expect(auditImpactLabel('None')).toBe('Audit impact not set');
  });

  it('uses Product table instead of the Oracle-specific Item Master term', () => {
    expect(
      genericAuditTerms('Item master lookup found no match; the item master record is missing.')
    ).toBe('Product table lookup found no match; the product table record is missing.');
    expect(genericAuditTerms('Compare item-master history with the sale')).toBe(
      'Compare product table history with the sale'
    );
    expect(genericAuditTerms('Lookup item catalog')).toBe('Product table lookup');
  });

  it('uses Product terminology for both current and legacy missing-item case labels', () => {
    expect(genericAuditTerms('Item Not Found')).toBe('Product not found');
    expect(genericAuditTerms('ITEM_NOT_FOUND')).toBe('ITEM_NOT_FOUND');
    expect(genericAuditTerms('Item not found in transaction details')).toBe(
      'Product not found in transaction details'
    );
  });

  it('applies generic terminology while humanizing backend error codes', () => {
    expect(
      humanizeCodesInText('Item master check raised SKU_NOT_FOUND for the POS transaction.')
    ).toBe('Product table check raised product not found for the POS transaction.');
  });

  it('turns known transaction-rule conditions into readable text without rewriting identifiers', () => {
    expect(humanizeCodesInText('Rule transaction_amount > 1000 triggered for POS-123.')).toBe(
      'Rule transaction amount is greater than 1000 triggered for POS-123.'
    );
  });

  it('uses generic names for legacy audit-system origins', () => {
    expect(auditOriginLabel('SalesAudit')).toBe('Sales audit');
    expect(auditOriginLabel('Oracle RMS')).toBe('Merchandising');
    expect(auditOriginLabel('Reconciliation')).toBe('Reconciliation');
  });

  it('uses a generic label for the not-yet-audited state', () => {
    expect(auditStatusLabel('Unaudited')).toBe('Not audited');
    expect(auditStatusLabel('Audited')).toBe('Audited');
    expect(auditStatusLabel('Re-Totalling/Auditing Required')).toBe('Re-total required');
    expect(auditStatusLabel('Store Errors Pending')).toBe('Store findings pending');
    expect(auditStatusLabel('HQ Errors Pending')).toBe('Central review pending');
    expect(auditStatusLabel('Audit Failed')).toBe('Audit failed');
  });

  it('humanizes camel-case reconciliation statuses', () => {
    expect(statusLabel('SettledNextCycle')).toBe('Settled next cycle');
  });

  it('preserves EOD as an acronym in case labels', () => {
    expect(humanizeKey('Shopify eod total mismatch')).toBe('Shopify EOD total mismatch');
  });

  it('labels missing source data without implying an evidence request', () => {
    expect(investigationStatusLabel('Awaiting Evidence')).toBe('Awaiting source data');
    expect(investigationStatusLabel('Ready for Decision')).toBe('Ready for decision');
  });

  it('uses generic labels for current and legacy export datasets', () => {
    expect(datasetLabel('sagetref_tenders')).toBe('Reference data: tenders');
    expect(datasetLabel('rms_posu')).toBe('Merchandising sales and returns');
    expect(datasetLabel('sim_revisions')).toBe('Inventory quantity revisions');
    expect(datasetLabel('gl_total_journals')).toBe('Legacy Finance posting records');
  });

  it('makes paid-out audit rule codes readable', () => {
    expect(codeLabel('PAIDOUT_REASON_REQ')).toBe('Paid out reason required');
  });

  it('labels a configured transaction discount finding clearly', () => {
    expect(codeLabel('DISCOUNT_EXCEEDS_TRANSACTION')).toBe('Discount exceeds transaction amount');
  });

  it('uses the generic Product label for the unknown-item rule', () => {
    expect(codeLabel('SKU_NOT_FOUND')).toBe('Product not found');
    expect(codeLabel('STORE_NOT_FOUND')).toBe('Store not found');
    expect(codeLabel('ITEM_DETAIL_MISSING')).toBe('Item detail missing');
    expect(codeLabel('FUTURE_DATED_TRANSACTION')).toBe('Future-dated transaction');
  });

  it('spells out transaction balance rule codes', () => {
    expect(codeLabel('TRAN_OUT_BAL')).toBe('Transaction out of balance');
    expect(codeLabel('OUT_OF_STOCK')).toBe('Out of stock');
  });

  it('describes a void without an original sale in plain language', () => {
    expect(codeLabel('VOID_NO_ORIG')).toBe('Void without original');
  });
});
