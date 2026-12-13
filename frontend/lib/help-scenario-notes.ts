/**
 * Extra explanation for each business scenario: why it matters and how you know it is resolved.
 * Keyed by scenario id (lib/help-scenarios.ts). Kept separate so the scenario data stays short.
 */
export interface ScenarioNote {
  /** Why this situation matters to the business and how to reason about it. */
  why: string;
  /** How you know the situation is finished. */
  resolved: string;
}

const AUDITED = 'The Store Day shows Audited with no open cases.';

export const SCENARIO_NOTES: Record<string, ScenarioNote> = {
  'clean-day': {
    why: 'Most days should look like this. A day is Audited automatically when its data is complete, its totals are current and nothing is open, so there is no auditor sign-off to wait for.',
    resolved: `${AUDITED} Finance can receive the audited totals from Exports.`,
  },
  'no-sales': {
    why: 'A closed store or a very quiet day is normal. A zero till total with Day Close is evidence the store reported, which is different from a feed that never arrived.',
    resolved:
      'The day is Audited with zero totals. If it stays open, check that Day Close arrived.',
  },
  'mixed-day': {
    why: 'Real days mix sales, tax, promotions, returns, exchanges and till movements. Seeing how each one feeds the same totals helps you trust the numbers and find which movement explains a difference.',
    resolved: `${AUDITED} Totals by tender and type add up to the till.`,
  },
  'late-sale-after-audit': {
    why: 'Audited does not mean frozen. Late data changes the facts, so the totals are marked stale rather than silently changed, and the day is re-audited on the new figures.',
    resolved:
      'After recalculation the day returns to Audited with current totals, and any export shows the new version.',
  },
  'file-twice': {
    why: 'Source systems retransmit files. Counting a resend twice would overstate sales, so exact repeats are set aside and counted as duplicates.',
    resolved:
      'Totals are unchanged and the batch run shows the duplicate count. No case is needed.',
  },
  'two-identical-sales': {
    why: 'Matching on item and time alone would wrongly drop real sales. Only an exact resend of the same transaction is a duplicate, so different transaction numbers are kept.',
    resolved: 'Both sales stay in the totals. There is nothing to correct.',
  },
  'till-short': {
    why: 'Cash over/short is the difference between what the system calculates and what the cashier counts. Small variances can be normal; the thresholds you set decide when one becomes a case.',
    resolved:
      'The variance is explained (a register event, a counting error) or recorded as a reasoned adjustment, and the case is closed.',
  },
  'register-over-short': {
    why: 'Each register is balanced to its own till. Netting registers together would hide a problem at both, so Sales Audit Studio keeps them separate.',
    resolved: 'Each register variance is explained or adjusted on its own.',
  },
  'paid-out-reason': {
    why: 'Money leaving the till without a reason is a control gap even when the amount is small. The reason is what lets a reviewer accept the movement.',
    resolved:
      'The reason is supplied through the source or a recorded correction, and the case closes.',
  },
  'loan-pull': {
    why: 'Loans and pulls move cash without a sale. If they were treated as sales, calculated cash and sales would both be wrong.',
    resolved: 'Calculated cash reflects the movements and the day audits clean.',
  },
  'missing-txn': {
    why: 'A gap in the transaction sequence can mean a lost sale. The control total confirms whether the feed is incomplete, so look at both before concluding anything.',
    resolved:
      'The missing transaction arrives from the source and the day is recalculated, or the gap is explained and the case closed.',
  },
  'unknown-product': {
    why: 'Products are owned by the ERP. Editing them here would put the two systems out of step, so the fix is in the ERP data and the next sync.',
    resolved:
      'The Product is added in the ERP, synced to Foundation Data, and the error clears when the day is recalculated.',
  },
  'unknown-register': {
    why: 'A sale from an unlisted register may be a setup gap or a wrong store code. Reference data is owned upstream, so it is not guessed.',
    resolved:
      'The register is added to the upstream list and synced, or the sale is traced to the right store.',
  },
  'unknown-cashier': {
    why: 'Cashier attribution matters for cash accountability. An unknown cashier is usually a setup or onboarding delay.',
    resolved:
      'The cashier is added in the owning system and synced, then the error clears on recalculation.',
  },
  'missing-tender': {
    why: 'The missing row does not prove how the customer paid. Assuming cash would be a guess that could hide a card or voucher problem.',
    resolved:
      'The tender is supplied by the source or corrected with evidence, and the case is closed.',
  },
  'unknown-tender': {
    why: 'Tender codes must exist in the tender catalog so payments are grouped correctly for reconciliation and bank matching.',
    resolved:
      'The code is added or mapped in Settings, Tenders, or the source is corrected, and the error clears.',
  },
  'tender-short': {
    why: 'A sale that is not fully paid is a real difference: a lost tender row, a partial payment or a keying error. It affects till and bank matching.',
    resolved:
      'The tender is corrected with evidence or the source resends the full record. The transaction balances.',
  },
  'two-findings': {
    why: 'Problems on one transaction are independent. Fixing one must not hide the other, so each stays visible until it is resolved on its own.',
    resolved: 'Both errors are resolved separately. The transaction is clean when neither remains.',
  },
  'pos-before-file': {
    why: 'The system waits for its source boundary rather than closing on partial data. Waiting is the safe behaviour, and it tells you exactly what is outstanding.',
    resolved: 'The sales file and Day Close arrive. The day closes and totals are current.',
  },
  'linked-return': {
    why: 'A return that names its original sale can be checked against it for quantity and amount, which is the basis for catching over-returns.',
    resolved: 'No action. The return links to the sale and the day audits clean.',
  },
  'unlinked-return': {
    why: 'A return with no matching sale cannot be validated. It may be a keying error or a sale from another store or period.',
    resolved:
      'The correct original is identified and linked by correction, or the source is fixed, and the case closes.',
  },
  'over-return': {
    why: 'Returning more than was sold is a refund-fraud or keying risk and a direct revenue effect.',
    resolved:
      'The return is corrected to the sold quantity with evidence, or the exception is explained and approved.',
  },
  'post-void-missing': {
    why: 'A void that cancels nothing on file cannot be verified, so it is flagged rather than trusted.',
    resolved: 'The original transaction arrives or the void is corrected, and the case closes.',
  },
  'post-void-ok': {
    why: 'A valid post void cancels the sale, so the sale and void net out. The till should hold only the net effect.',
    resolved: 'No action. The day audits clean.',
  },
  promo: {
    why: 'Promotions reduce the price legitimately when recorded with their promotion. This shows the normal case to compare against a manual discount.',
    resolved: 'No action. The day audits clean.',
  },
  'manual-discount': {
    why: 'A discount applied by hand needs a reason because it is a common leakage point. The reason is what separates an approved concession from a problem.',
    resolved: 'The reason is supplied through the source or correction, and the case closes.',
  },
  'wrong-tax': {
    why: 'Tax that does not match the rate can mean a wrong tax code or a pricing setup issue, and it affects the amounts owed to the tax authority.',
    resolved:
      'The tax code or amount is corrected with evidence, or the rate setup is fixed, and the error clears.',
  },
  'two-tax-rates': {
    why: 'Stores often sell items at different rates on the same day. Totals are kept by tax code, so mixed rates are fine when the declaration agrees.',
    resolved: 'No action. Declared tax agrees with tax charged and no exception is raised.',
  },
  'tax-declared-less': {
    why: 'When the POS declares less tax than it charged, the tax liability could be understated. The difference needs an explanation before the day is relied on.',
    resolved: 'The difference is explained or corrected, and the rule breach case is closed.',
  },
  'card-underpaid': {
    why: 'The processor capture is independent evidence of what the customer paid. A different amount means the POS tender or the capture is wrong.',
    resolved:
      'The right figure is established from processor evidence and corrected, and the mismatch clears.',
  },
  'card-no-capture': {
    why: 'A card sale with no capture may be an uncollected payment, a timing delay or a missing feed. The timing matters before acting.',
    resolved:
      'The capture arrives and matches, or the sale is investigated and corrected, and the case closes.',
  },
  'pos-control-diff': {
    why: 'The POS control total is the store’s own declaration. If received sales differ, either transactions are missing or the declaration is wrong.',
    resolved: 'The difference is explained by late data or corrected, and the variance clears.',
  },
  'no-day-close': {
    why: 'Without Day Close the system cannot know the day is complete, so it waits instead of closing on a guess.',
    resolved: 'Day Close arrives, or the store is contacted to resend. The day then closes.',
  },
  'late-day-close': {
    why: 'Late data is common. Once the boundary is met the day should close on its own without manual work.',
    resolved: 'The day closes automatically and totals are current.',
  },
  'two-registers': {
    why: 'Each register is reconciled to its own till first. Store totals are the sum, so a problem at one register stays traceable to it.',
    resolved: 'Both registers reconcile and the store totals equal their sum.',
  },
};
