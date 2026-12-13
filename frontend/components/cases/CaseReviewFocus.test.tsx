import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { CaseReviewFocus, caseReviewFocus } from './CaseReviewFocus';

const posAuditErrors = [
  {
    code: 'TRAN_OUT_BAL',
    title: 'Find what makes the receipt out of balance',
    check: 'Exact tender row and its source or settlement evidence',
  },
  {
    code: 'DISC_REASON_REQ',
    title: 'Verify the manual discount',
    check: 'Promotion or coupon reference',
  },
  {
    code: 'SKU_NOT_FOUND',
    title: 'Identify the missing or unknown product',
    check: 'Product status and setup timing',
  },
  {
    code: 'TAX_MISMATCH',
    title: 'Trace the tax total to source lines',
    check: 'Line taxable base, rate, exemption, and rounded tax amount',
  },
  {
    code: 'RETURN_OVER_SOLD',
    title: 'Check returned quantity against the original sale',
    check: 'Cumulative quantity across all linked returns',
  },
];

const auditErrorGuidance = [
  ['INVLD_SADT', 'Verify the discount type against the receipt'],
  ['TENDER_MISSING', 'Find the missing tender record'],
  ['TENDER_NOT_FOUND', 'Verify the tender is configured for this source'],
  ['TTEND_TTI_STIN', 'Match the tender type to its tender group'],
  ['TENDER_REF_REQ', 'Find the required tender reference'],
  ['TENDER_OVER_LIMIT', 'Check the tender amount against its configured limit'],
  ['NOSALE_EXCESS', 'Review the register drawer openings without a sale'],
  ['VOID_NO_ORIG', 'Find the original transaction for this void'],
  ['PAIDOUT_REASON_REQ', 'Confirm why cash moved in or out of the register'],
  ['MISSING_TRAN_BIG_GAP', 'Confirm the source feed is complete'],
  ['MISSING_TRAN', 'Resolve the register transaction-number gap'],
  ['AMOUNT_MISMATCH', 'Compare the POS tender with its processor capture'],
  ['UNMATCHED_SALE', 'Find the payment for the unmatched sale'],
  ['ORPHAN_PAYMENT', 'Identify the sale for the unmatched payment'],
  ['BANK_VARIANCE', 'Match the bank movement to the declared deposit'],
  ['GL_VARIANCE', 'Provide audited totals to Finance'],
  ['CONFIGURED_RULE_VARIANCE', 'Review the configured audit rule and its source rows'],
  ['TRAN_OUT_BAL', 'Find what makes the receipt out of balance'],
  ['DISCOUNT_EXCEEDS_ITEM_PRICE', 'Check the discount allocation against the item line'],
  ['RETURN_REF_REQ', 'Recover the original-sale reference for this return'],
  ['RETURN_LINK_UNRESOLVED', 'Resolve the original-sale link'],
  ['DISC_REASON_REQ', 'Verify the manual discount'],
  ['SKU_NOT_FOUND', 'Identify the missing or unknown product'],
  ['RETURN_OVER_SOLD', 'Check returned quantity against the original sale'],
  ['DUPLICATE', 'Confirm which sale belongs in the day total'],
  ['SETTLEMENT_TIMING', 'Match the delayed payment or refund'],
  ['REFUND', 'Trace the refund back to its sale'],
  ['CARD_CAPTURE', 'Reconcile tender amounts and captures'],
  ['CASH_OVER_SHORT', 'Reconcile the count to the deposit'],
  ['TAX_MISMATCH', 'Trace the tax total to source lines'],
  ['STORE_DAY_NOT_READY', 'Check the missing close requirement'],
  ['SALES_CLEARING', 'Check the sales clearing components'],
  ['UNMAPPED_CASE_TYPE', 'Trace the variance before deciding'],
] as const;

describe('Case review focus for POS scenario errors', () => {
  it('checks a future business date against the Store-local intake date', () => {
    const focus = caseReviewFocus('Future-dated transaction', ['FUTURE_DATED_TRANSACTION']);

    expect(focus.title).toBe('Check the source business date');
    expect(focus.detail).toMatch(/processing timestamp and ERP-synced Store timezone/);
    expect(focus.checks).toContain('Corrected source record, fresh audit, and Store Day re-total');
  });

  it('keeps an unresolved Return link pending source synchronization without requesting evidence', () => {
    const focus = caseReviewFocus('Return sale link unresolved', ['RETURN_LINK_UNRESOLVED']);

    expect(focus.detail).toMatch(
      /keep the link unverified until corrected or synchronized source data arrives/
    );
    expect(focus.checks).toContain('Fresh link and audit result after source data is synchronized');
    expect(`${focus.title} ${focus.detail} ${focus.checks.join(' ')}`).not.toMatch(
      /request evidence|retrieve missing sale evidence/i
    );
  });

  it('shows Store identity and effective-date checks for an unknown POS store', () => {
    const focus = caseReviewFocus('Store Audit', ['STORE_NOT_FOUND']);
    expect(focus.title).toBe('Verify the POS store identifier');
    expect(focus.checks).toContain('Store reference status and effective dates');
  });

  it('keeps non-exact duplicate candidates counted and in human review', () => {
    const focus = caseReviewFocus('Duplicate Sales', ['DUPLICATE_SALES']);

    expect(focus.title).toBe('Confirm which sale belongs in the day total');
    expect(focus.detail).toMatch(/transaction number identifies a candidate only/);
    expect(focus.detail).toMatch(
      /Any mismatch, missing detail, or ambiguous match keeps both sales counted/
    );
    expect(focus.checks).toContain('Complete header, item, discount, tax, and tender fingerprint');
    expect(focus.checks).toContain('Keep both sales counted when any check differs or is missing');
  });

  it.each(posAuditErrors)('renders review guidance for $code', ({ code, title, check }) => {
    const focus = caseReviewFocus(code.replaceAll('_', ' '), [code]);
    render(<CaseReviewFocus focus={focus} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    expect(within(panel).getByText(title)).toBeInTheDocument();
    expect(within(panel).getByText(check)).toBeInTheDocument();
    expect(within(panel).getByText(/Checks/)).toBeVisible();
    if (code === 'TRAN_OUT_BAL') {
      expect(focus.detail).toContain('never guess a balancing value');
      expect(focus.checks).toContain(
        'Correction target follows the evidence: tender row, header, or missing tender'
      );
      expect(focus.checks).toContain(
        'Re-audit, Store Day re-total, and Finance recheck after approval'
      );
    }
  });

  it('shows review checks directly without the long rationale paragraph', () => {
    render(<CaseReviewFocus focus={caseReviewFocus('Unknown Item', ['SKU_NOT_FOUND'])} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    expect(within(panel).getByText('Checks (2)')).toBeVisible();
    expect(within(panel).getByText('POS product code and receipt line')).toBeInTheDocument();
    expect(within(panel).getByText('Product status and setup timing')).toBeVisible();
    expect(panel.querySelector('.case-review-focus-guidance')).not.toBeInTheDocument();
  });
});

describe('Case review focus across audit error scenarios', () => {
  it('waits for corrected source data to synchronize without asking the auditor to request it', () => {
    const focus = caseReviewFocus('Discount exceeds transaction amount', [
      'DISCOUNT_EXCEEDS_TRANSACTION',
    ]);

    expect(focus.detail).toContain('wait for corrected source data to synchronize');
    expect(`${focus.title} ${focus.detail} ${focus.checks.join(' ')}`).not.toMatch(
      /request evidence|request(?:ing)? corrected source data/i
    );
  });

  it('keeps an over-discount finding tied to its own item line and requires human review', () => {
    const focus = caseReviewFocus('Discount exceeds item price', ['DISCOUNT_EXCEEDS_ITEM_PRICE']);

    expect(focus.title).toBe('Check the discount allocation against the item line');
    expect(focus.checks).toEqual([
      'Affected Product line and recorded gross amount',
      'Discounts allocated to that exact line',
      'Receipt or promotion evidence for the allocation',
      'Approved correction, fresh audit, and Store Day re-total',
    ]);
    expect(focus.detail).toContain('not proof of intent');
  });

  it.each(auditErrorGuidance)('shows the matching guidance for %s', (code, title) => {
    const focus = caseReviewFocus(code.replaceAll('_', ' '), [code]);
    render(<CaseReviewFocus focus={focus} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    expect(within(panel).getByText(title)).toBeInTheDocument();
    expect(within(panel).getByRole('list').querySelectorAll('li').length).toBeGreaterThan(0);
    expect(panel.textContent).not.toContain(focus.detail);
  });

  it.each([
    ['HIGH_VALUE_ORDER'],
    ['EXCESSIVE_VOIDS'],
    ['EXCESSIVE_REFUNDS'],
    ['EXCESSIVE_DISCOUNTS'],
  ])('shows evidence-first review guidance for configured risk code %s', (exceptionType) => {
    const caseType = 'Configured transaction rule';
    const focus = caseReviewFocus(caseType, [exceptionType]);
    render(<CaseReviewFocus focus={focus} />);

    expect(focus.title).toBe('Review the configured risk-pattern finding');
    expect(focus.detail).toContain('review signal, not proof of fraud or intent');
    expect(
      screen.getByRole('note', {
        name: 'Review signal only; it does not establish fraud or intent.',
      })
    ).toBeVisible();
    expect(focus.checks).toContain('Applied rule identity and available revision evidence');
    expect(focus.checks).toContain('Affected transactions and source records in scope');
    expect(focus.checks).toContain('Authorized human review and documented disposition');
  });

  it('keeps a missing paid-in/out reason unassigned while showing checks directly', () => {
    const focus = caseReviewFocus('Missing Paid-In/Out Reason', ['PAIDOUT_REASON_REQ']);
    render(<CaseReviewFocus focus={focus} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    focus.checks.forEach((check) => expect(within(panel).getByText(check)).toBeVisible());
    expect(panel.textContent).not.toContain(focus.detail);
  });

  it('contradicts a skipped-reference cause when the source row has a reference', () => {
    const focus = caseReviewFocus('Tender Reference Required', ['TENDER_REF_REQ']);

    expect(focus.detail).toContain(
      'contains the reference contradicts the claim that the cashier skipped it'
    );
    expect(focus.detail).toContain('rerun the audit against that row');
    expect(focus.detail).toContain('avoid copying the sensitive reference value');
    expect(focus.checks).toContain('Whether the source recorded a required reference');
    expect(focus.checks).toContain('Fresh audit result and receipt/processor match');
  });

  it('reruns reconciliation when a POS row arrives after orphan-payment detection', () => {
    const focus = caseReviewFocus('Orphan Payment', ['ORPHAN_PAYMENT']);

    expect(focus.detail).toContain('matching POS row arrived after case detection');
    expect(focus.detail).toContain('rerun reconciliation against the current source set');
    expect(focus.detail).toContain(
      'keep the case open for any missing customer or merchant evidence'
    );
    expect(focus.checks).toContain('Source receipt time and fresh reconciliation result');
    expect(focus.checks).toContain('Required customer/merchant evidence');
  });

  it('routes explicit connector credential expiry to an authorized owner and requires recovery evidence', () => {
    const focus = caseReviewFocus('Connector Timeout', ['CONNECTOR_TIMEOUT']);

    expect(focus.detail).toContain(
      'Attribute timeout or credential expiry only from a scoped connector log'
    );
    expect(focus.detail).toContain('route credential refresh to an authorized owner');
    expect(focus.detail).toContain('confirm a successful retry and delivery manifest');
    expect(focus.checks).toContain('Scoped connector failure and recovery status');
    expect(focus.checks).toContain('Successful retry and delivery manifest');
  });

  it('uses a strict quantity boundary for over-sold returns', () => {
    const focus = caseReviewFocus('Return Over Sold', ['RETURN_OVER_SOLD']);

    expect(focus.detail).toContain('Only a strict excess is over-sold');
    expect(focus.detail).toContain('equality is within the sold quantity');
    expect(focus.checks).toContain('Cumulative quantity across all linked returns');
    expect(focus.checks).toContain('Verified original-sale linkage');
  });

  it('requires explicit processor tip evidence before explaining an amount mismatch', () => {
    const focus = caseReviewFocus('Amount Mismatch', ['AMOUNT_MISMATCH']);

    expect(focus.detail).toContain('processor explicitly records it');
    expect(focus.detail).toContain(
      'captured amount reconciles to the base amount plus that tip/surcharge'
    );
    expect(focus.detail).toContain('Keep partial capture and keying error separate');
    expect(focus.checks).toContain('Processor base, tip/surcharge, capture amount, and currency');
  });

  it('routes ledger posting ownership to Finance and gives Sales Audit source checks', () => {
    const focus = caseReviewFocus('GL Variance', ['GL_VARIANCE']);

    expect(focus.title).toBe('Provide audited totals to Finance');
    expect(focus.detail).toContain(
      'Finance owns account mapping, posting status, and financial reconciliation'
    );
    expect(focus.checks).toContain('Audited totals export status and reference');
    expect(focus.checks).not.toContain('Expected and posted GL accounts');
  });

  it('routes missing GL postings to Finance with the audited export reference', () => {
    const focus = caseReviewFocus('Missing GL Posting', ['MISSING_GL_POSTING']);

    expect(focus.title).toBe('Provide audited totals to Finance');
    expect(focus.detail).toContain(
      'Finance owns posting, acknowledgment, and accounting-period reconciliation'
    );
    expect(focus.checks).toContain('Audited totals export status and reference');
  });

  it('keeps two separately paid possible-duplicate orders in totals for human review', () => {
    const focus = caseReviewFocus('Shopify Possible Duplicate Order', [
      'SHOPIFY_POSSIBLE_DUPLICATE_ORDER',
    ]);

    expect(focus.detail).toContain(
      'Two paid orders with separate payment references are two paid records'
    );
    expect(focus.detail).toContain('do not prove customer intent or a retry by themselves');
    expect(focus.checks).toContain('Checkout/session or processor evidence for intent vs retry');
    expect(focus.checks).toContain(
      'Keep both orders counted until a Sales Auditor confirms the duplicate'
    );
  });

  it('requires a complete matching fingerprint before classifying a Shopify re-import', () => {
    const focus = caseReviewFocus('Shopify Duplicate Order', ['SHOPIFY_DUPLICATE_ORDER']);

    expect(focus.detail).toContain('complete transaction fingerprint');
    expect(focus.detail).toContain(
      'Any difference or missing detail keeps the case in human review'
    );
    expect(focus.checks).toContain('Complete line, tax, tender, and amount fingerprint');
  });

  it('reruns a Shopify refund match when its order snapshot arrives after detection', () => {
    const focus = caseReviewFocus('Shopify Unmatched Refund', ['SHOPIFY_UNMATCHED_REFUND']);

    expect(focus.detail).toContain('matching order snapshot arrived after case detection');
    expect(focus.detail).toContain('supports late synchronization');
    expect(focus.detail).toContain(
      'contradicts deletion only while the current order snapshot exists'
    );
    expect(focus.detail).toContain('Keep manual refund review in place');
    expect(focus.checks).toContain('Order/refund event time and source receipt time');
  });

  it('keeps partial-refund causes inconclusive when the refund has no reason', () => {
    const focus = caseReviewFocus('Shopify Partial Refund', ['SHOPIFY_PARTIAL_REFUND']);

    expect(focus.detail).toContain('only from an explicit reason or corroborating line evidence');
    expect(focus.detail).toContain('the partial amount alone does not establish the cause');
    expect(focus.checks).toContain('Recorded refund reason or item availability evidence');
  });

  it('requires an exact settlement link before calling a missing deposit delayed', () => {
    const focus = caseReviewFocus('Missing Deposit', ['MISSING_DEPOSIT']);

    expect(focus.detail).toContain('settlement reference, amount, and currency match');
    expect(focus.detail).toContain('rerun bank reconciliation');
    expect(focus.detail).toContain('keep the schedule/account question open');
    expect(focus.detail).toContain('Do not create a balancing entry');
    expect(focus.checks).toContain('Deposit schedule and expected account');
  });

  it('keeps a processor fee provisional until the governed fee schedule is checked', () => {
    const focus = caseReviewFocus('Bank Variance', ['BANK_VARIANCE']);

    expect(focus.detail).toContain(
      'explicit processor fee explains the arithmetic only provisionally'
    );
    expect(focus.detail).toContain('verify it against the governed fee schedule');
    expect(focus.detail).toContain('Do not create a balancing entry');
    expect(focus.checks).toContain('Processor gross settlement, fees, chargebacks, and net amount');
    expect(focus.checks).toContain('Governed fee schedule and settlement disposition');
  });

  it('separates a rejected row from a truncated delivery using the count fields', () => {
    const focus = caseReviewFocus('Incomplete Feed', ['INCOMPLETE_FEED']);

    expect(focus.detail).toContain(
      'complete received count with an explicitly rejected record supports ingestion rejection'
    );
    expect(focus.detail).toContain('short received count supports truncation');
    expect(focus.detail).toContain('neither alone proves a register was offline');
    expect(focus.checks).toContain('Expected, received, and stored record counts');
    expect(focus.checks).toContain('Rejected or quarantined source rows and reasons');
  });
});

describe('Case review focus for sales audit mismatch branches', () => {
  it('shows prior exact-order decisions and keeps conflicts in human review', () => {
    const focus = caseReviewFocus('Shopify Refund Manual Review', ['SHOPIFY_REFUND_MANUAL_REVIEW']);

    expect(focus.detail).toContain('prior sales-audit decisions for this exact Shopify order');
    expect(focus.detail).toContain('duplicate or conflicting outcomes visible');
    expect(focus.detail).toContain('confirm or supersede an earlier decision');
    expect(focus.detail).toContain('do not initiate another refund');
    expect(focus.checks).toContain(
      'Prior decision for the exact Shopify order, including conflicts'
    );
  });

  it('keeps a missing rule as a coverage gap, not a failed value comparison', () => {
    const focus = caseReviewFocus('No Applicable Rule for Source Scope', [
      'CONFIGURED_RULE_VARIANCE',
    ]);

    expect(focus.title).toBe('Confirm whether an active audit rule covers this transaction');
    expect(focus.detail).toContain('coverage or configuration gap');
    expect(focus.detail).toContain('do not infer the expected value');
    expect(focus.detail).toContain('as a failed comparison');
  });

  it('keeps an incomplete rule evaluation from appearing as a pass or variance', () => {
    const focus = caseReviewFocus('Rule Evaluation Failed: Truncated Evidence', [
      'CONFIGURED_RULE_VARIANCE',
    ]);

    expect(focus.title).toBe('Resolve the incomplete rule evaluation before disposition');
    expect(focus.detail).toContain('unavailable, stale, or truncated');
    expect(focus.detail).toContain('do not treat the failure as a pass');
    expect(focus.detail).toContain('value mismatch, or a zero');
  });

  it('shows the POS-sent unknown item checks without the long rationale', () => {
    const focus = caseReviewFocus('Unknown Item', ['SKU_NOT_FOUND']);
    render(<CaseReviewFocus focus={focus} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    focus.checks.forEach((check) => expect(within(panel).getByText(check)).toBeVisible());
    expect(within(panel).getByRole('list').querySelectorAll('li')).toHaveLength(2);
    expect(panel.textContent).not.toContain(focus.detail);
  });

  it('shows source recovery and re-total checks for missing item detail', () => {
    const focus = caseReviewFocus('Item Detail Missing', ['ITEM_DETAIL_MISSING']);
    render(<CaseReviewFocus focus={focus} />);

    expect(focus.title).toBe('Recover the missing item detail');
    expect(focus.detail).toContain('never invent Product lines');
    expect(focus.checks).toContain('Original POS record and receipt');
    expect(focus.checks).toContain('Source-declared and loaded line counts, when provided');
    expect(focus.checks).toContain(
      'Complete source detail; otherwise mark partial completeness unverified'
    );
    expect(focus.checks).toContain('Re-audit result and current Store Day totals');
    const panel = screen.getByRole('region', { name: 'Review focus' });
    focus.checks.forEach((check) => expect(within(panel).getByText(check)).toBeVisible());
  });

  it('separates an absent return reference from a reference whose sale cannot be found', () => {
    const focus = caseReviewFocus('Return Ref Req', []);
    render(<CaseReviewFocus focus={focus} />);

    expect(focus.title).toBe('Recover the original-sale reference for this return');
    expect(focus.detail).toContain('does not prove that no original sale exists');
    expect(focus.detail).toContain('never guess or attach a candidate sale');
    const panel = screen.getByRole('region', { name: 'Review focus' });
    focus.checks.forEach((check) => expect(within(panel).getByText(check)).toBeVisible());
  });

  it('gives register and cashier findings exact reference and source checks', () => {
    const focus = caseReviewFocus('Register Audit', ['REGISTER_NOT_FOUND', 'CASHIER_NOT_FOUND']);
    render(<CaseReviewFocus focus={focus} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    expect(focus.title).toBe('Verify the POS register or cashier identifier');
    expect(focus.checks).toEqual([
      'POS transaction and source-record register/cashier IDs',
      'Active Register and Cashier references',
      'Source mapping or setup timing for the Store Day',
      'Fresh re-audit after an approved correction',
    ]);
    focus.checks.forEach((check) => expect(within(panel).getByText(check)).toBeVisible());
    expect(panel.textContent).not.toContain(focus.detail);
  });

  it('shows date-scoped tax checks without the long rationale', () => {
    const focus = caseReviewFocus('Tax Mismatch', ['TAX_MISMATCH']);
    render(<CaseReviewFocus focus={focus} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    focus.checks.forEach((check) => expect(within(panel).getByText(check)).toBeVisible());
    expect(within(panel).getByRole('list').querySelectorAll('li')).toHaveLength(
      focus.checks.length
    );
    expect(panel.textContent).not.toContain(focus.detail);
  });

  it('shows excess no-sale review checks without the long rationale', () => {
    const focus = caseReviewFocus('Excessive No-Sales', ['NOSALE_EXCESS']);
    render(<CaseReviewFocus focus={focus} />);

    const panel = screen.getByRole('region', { name: 'Review focus' });
    focus.checks.forEach((check) => expect(within(panel).getByText(check)).toBeVisible());
    expect(panel.textContent).not.toContain(focus.detail);
  });

  it('requires an exact earlier register match for a void and reruns after late arrival', () => {
    const focus = caseReviewFocus('Void without original', ['VOID_NO_ORIG']);

    expect(focus.detail).toContain('If the sale arrives in a later feed, rerun the exact match');
    expect(focus.detail).toContain('same-number sale from another register is only a candidate');
    expect(focus.detail).toContain('lookup is truncated or has no exact match');
    expect(focus.checks).toContain('Unique earlier sale match or documented source correction');
  });

  it('rechecks a current sequence after a late transaction arrives', () => {
    const focus = caseReviewFocus('Missing Transaction Number', ['MISSING_TRAN']);

    expect(focus.detail).toContain(
      'current observed sequence for the same store, business date, and register'
    );
    expect(focus.detail).toContain('If a late POS row now fills the gap, rerun the sequence audit');
    expect(focus.detail).toContain(
      'Do not close on a plausible explanation or unrelated later sale'
    );
    expect(focus.detail).toContain('a restoration makes the gap active again');
    expect(focus.detail).toContain('a dismissal does not establish feed completeness');
    expect(focus.checks).toContain('Fresh sequence scan after re-poll or documented gap decision');
    expect(focus.checks).toContain(
      'Prior gap dismissal or restoration, including actor and reason'
    );
  });

  it('does not apply a later tender reference retroactively to an earlier sale', async () => {
    render(
      <CaseReviewFocus focus={caseReviewFocus('Unknown Tender Type', ['TENDER_NOT_FOUND'])} />
    );

    const panel = screen.getByRole('region', { name: 'Review focus' });
    const focus = caseReviewFocus('Unknown Tender Type', ['TENDER_NOT_FOUND']);
    expect(panel.textContent).not.toContain(focus.detail);
    expect(
      within(panel).getByText('Reference status, update time, and effective date for the sale')
    ).toBeInTheDocument();
  });

  it('keeps a missing POS declaration unknown instead of deriving it from the calculation', async () => {
    render(
      <CaseReviewFocus
        focus={caseReviewFocus('Missing POS Declaration', ['MISSING_SOURCE_SIDE'])}
      />
    );

    const panel = screen.getByRole('region', { name: 'Review focus' });
    const focus = caseReviewFocus('Missing POS Declaration', ['MISSING_SOURCE_SIDE']);
    expect(panel.textContent).not.toContain(focus.detail);
    expect(
      within(panel).getByText('POS delivery boundary and control manifest')
    ).toBeInTheDocument();
  });

  it('keeps a missing calculated total separate from the POS declaration', () => {
    const focus = caseReviewFocus('Missing Calculated Total', ['MISSING_SOURCE_SIDE']);

    expect(focus.title).toBe('Find why the calculated total is missing');
    expect(focus.detail).toContain('active definition applies to this store and business date');
    expect(focus.detail).toContain('The POS declaration cannot stand in for a calculated value');
    expect(focus.detail).toContain('treat the missing result as unknown');
    expect(focus.checks).toContain('Calculation status and a fresh result from complete inputs');
  });

  it('requires explicit refund breakdown and complete history for an overage refund', () => {
    const focus = caseReviewFocus('Shopify Overage Refund', ['SHOPIFY_OVERAGE_REFUND']);

    expect(focus.detail).toContain('only when the refund breakdown explicitly records them');
    expect(focus.detail).toContain(
      'keep a multiple-refund hypothesis open until the related refund history is complete'
    );
    expect(focus.checks).toContain(
      'Explicit shipping/fee/discount breakdown and cumulative amount'
    );
  });

  it('separates an explicit refund cutoff from an unsupported processor-delay claim', () => {
    const focus = caseReviewFocus('Timing Difference', ['TIMING_DIFFERENCE']);

    expect(focus.detail).toContain(
      'A refund submitted after its recorded cutoff supports cutoff timing'
    );
    expect(focus.detail).toContain('do not label normal next-cycle settlement as processor delay');
    expect(focus.checks).toContain('Explicit cutoff and processor settlement status');
    expect(focus.checks).toContain('Next eligible settlement cycle');
  });
});
