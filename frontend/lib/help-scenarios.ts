/**
 * Business scenarios and definitions for the User Guide.
 *
 * Scenarios are drawn from the end-to-end suite (e2e/scenarios/index.mjs, documented in
 * documents/E2E_BUSINESS_TESTS.md), so each situation and the case name Sales Audit Studio raises for it has been
 * exercised against the running application. Amounts are illustrative.
 */

export type ScenarioTheme =
  | 'Normal days and close'
  | 'Cash and till'
  | 'Missing or invalid data'
  | 'Returns and voids'
  | 'Tax and discounts'
  | 'Card and bank evidence'
  | 'Registers and timing';

export interface HelpScenario {
  id: string;
  theme: ScenarioTheme;
  title: string;
  /** What happened in the store, in business terms. */
  situation: string;
  /** What Sales Audit Studio shows. `case` is the exception name when one is raised. */
  outcome: string;
  case?: string;
  /** What the auditor or approver does next. */
  actions: string[];
  /** Screens involved, used to show the scenario inside the relevant screen guide. */
  paths: string[];
}

export const SCENARIO_THEMES: ScenarioTheme[] = [
  'Normal days and close',
  'Cash and till',
  'Missing or invalid data',
  'Returns and voids',
  'Tax and discounts',
  'Card and bank evidence',
  'Registers and timing',
];

export const GUIDE_SCENARIOS: HelpScenario[] = [
  // ── Normal days and close ─────────────────────────────────────────────
  {
    id: 'clean-day',
    theme: 'Normal days and close',
    title: 'A normal day audits clean',
    situation:
      'Three sales and returns net to $80.00 in cash. The till counts $80.00 and the POS control, ERP and online totals all agree.',
    outcome:
      'The Store Day closes on its own, shows no open cases, and is marked Audited. Cash over/short is $0.00.',
    actions: [
      'No action is needed. Confirm the day appears as Audited in Store Days.',
      'Check Exports if the audited totals should already have been delivered to Finance.',
    ],
    paths: ['/store-days', '/exports'],
  },
  {
    id: 'no-sales',
    theme: 'Normal days and close',
    title: 'A day with no sales',
    situation: 'The store traded nothing. The POS sends only a $0.00 till total and Day Close.',
    outcome:
      'The day closes and audits clean with zero totals. A quiet day is valid, not a missing feed.',
    actions: ['Confirm the Day Close marker arrived. No correction is needed.'],
    paths: ['/store-days'],
  },
  {
    id: 'mixed-day',
    theme: 'Normal days and close',
    title: 'A busy mixed day',
    situation:
      'Taxed sales with a promotion, cash and card tenders, a return, an even exchange, a $7.00 paid out and a $3.00 paid in.',
    outcome:
      'Every item reconciles into one set of Store Day totals and the day audits clean, because each movement is recorded with its reason.',
    actions: [
      'Review the Store Day totals by tender and type to see how each movement contributes.',
      'Open Register Events to see the till movements behind the cash figure.',
    ],
    paths: ['/store-days', '/register-events', '/totals'],
  },
  {
    id: 'late-sale-after-audit',
    theme: 'Normal days and close',
    title: 'A late sale arrives after the day was audited',
    situation:
      'The day closed and audited clean. Later the POS sends a file with one more $50.00 jacket sale for the same business date.',
    outcome:
      'The day’s totals become stale and the day returns to Re-Totalling / Auditing Required. The business date does not change.',
    actions: [
      'Recalculate the day so totals include the late sale.',
      'Review any new audit errors, then confirm the day returns to Audited.',
      'If the day had already been delivered, check Exports for the updated version.',
    ],
    paths: ['/store-days', '/imports', '/exports'],
  },
  {
    id: 'file-twice',
    theme: 'Normal days and close',
    title: 'The same file is delivered twice',
    situation: 'The POS retransmits a file it already sent.',
    outcome:
      'Nothing is counted twice. The repeated records are reported as duplicates in the batch run.',
    actions: [
      'Open the batch run in Imports and check that the duplicate count matches the resend.',
      'No correction is needed; duplicates from a resend are expected.',
    ],
    paths: ['/imports'],
  },
  {
    id: 'two-identical-sales',
    theme: 'Normal days and close',
    title: 'Two identical sales are both real',
    situation:
      'Two transactions are the same $50.00 jacket at the same minute, with different transaction numbers.',
    outcome:
      'Both count. Two customers can buy the same item, so Sales Audit Studio does not treat different transaction numbers as a duplicate.',
    actions: [
      'No action. Only an exact resend of the same transaction is excluded as a duplicate.',
    ],
    paths: ['/transactions', '/audit-errors'],
  },

  // ── Cash and till ─────────────────────────────────────────────────────
  {
    id: 'till-short',
    theme: 'Cash and till',
    title: 'The till is $10.00 short',
    situation: 'Calculated cash is $80.00 but the cashier counts only $70.00.',
    outcome:
      'Cash over/short shows $10.00 (positive is short). Depending on your threshold rules, a rule breach case may be raised.',
    actions: [
      'Open Cash Office and filter Over / Short to the store and date to find the register and cashier.',
      'Compare the declaration with register events such as paid outs, loans and pulls.',
      'Record a reasoned adjustment, or explain the variance on the Store Day.',
    ],
    paths: ['/cash-office', '/store-days', '/register-events'],
  },
  {
    id: 'register-over-short',
    theme: 'Cash and till',
    title: 'One register over and one short at the same store',
    situation:
      'Register 001 counts $5.00 over; register REG-1 counts $5.00 short. The store as a whole nets to zero.',
    outcome:
      'Each register is balanced to its own till, so both variances stay visible even though the store total looks clean.',
    actions: [
      'Review Over / Short by register, not only by store.',
      'Look for a transaction rung at the wrong register, or a misattributed paid in or out.',
    ],
    paths: ['/cash-office', '/register-events'],
  },
  {
    id: 'paid-out-reason',
    theme: 'Cash and till',
    title: 'A paid out with no reason',
    situation: '$5.00 is paid out of the till and the cashier gave no reason.',
    outcome: 'Sales Audit Studio raises Missing Paid-In/Out Reason.',
    case: 'Missing Paid-In/Out Reason',
    actions: [
      'Open the case and find the paid out in the transaction detail.',
      'Obtain the reason from the store (receipt or expense note) and submit a correction with that evidence, or request an override if policy allows.',
    ],
    paths: ['/audit-errors', '/cases', '/corrections'],
  },
  {
    id: 'loan-pull',
    theme: 'Cash and till',
    title: 'A loan to the till and a pull to the safe',
    situation:
      'A drawer is opened with no sale, $100.00 is loaned in and $60.00 is pulled out to the safe.',
    outcome:
      'These are till movements, not sales. Calculated cash reflects them and the day audits clean.',
    actions: [
      'Use Register Events to confirm each loan and pull is recorded against the right register.',
    ],
    paths: ['/register-events', '/cash-office'],
  },

  // ── Missing or invalid data ───────────────────────────────────────────
  {
    id: 'missing-txn',
    theme: 'Missing or invalid data',
    title: 'A transaction number is missing',
    situation: 'The register sent transactions 1 and 3 but never 2.',
    outcome:
      'Sales Audit Studio raises Missing Transaction Number, and the control total also flags an Incomplete Feed.',
    case: 'Missing Transaction Number',
    actions: [
      'Open the Store Day and review the register sequence and source context.',
      'Ask the store or IT whether transaction 2 was resent or was never a real sale.',
      'If it is a real sale, submit a correction proposal with receipt evidence (items, line tax, discounts, split tenders). Finance approves it, then re-total the day.',
    ],
    paths: ['/store-days', '/corrections/new', '/corrections'],
  },
  {
    id: 'unknown-product',
    theme: 'Missing or invalid data',
    title: 'A sale includes a Product absent from synced Product data',
    situation: 'A sale rings up a Product code that is not in the ERP-synced Product table.',
    outcome: 'Sales Audit Studio raises Product not found.',
    case: 'Product not found',
    actions: [
      'Check whether the Product is new in the ERP and has not yet been synced.',
      'Fix it at the source, apply the sync in Foundation Data, then refresh audit errors for the day.',
      'Do not edit Product records in Sales Audit Studio; they are ERP-owned.',
    ],
    paths: ['/foundation', '/audit-errors'],
  },
  {
    id: 'unknown-register',
    theme: 'Missing or invalid data',
    title: 'A register that is not in the register list',
    situation: 'A sale arrives from register 777, which the store has never been set up with.',
    outcome: 'Sales Audit Studio raises Register not found.',
    case: 'Register not found',
    actions: [
      'Confirm whether register 777 is real. If so, ask for it to be added to the ERP register data.',
      'Apply the synced reference data and refresh audit errors.',
    ],
    paths: ['/foundation', '/audit-errors'],
  },
  {
    id: 'unknown-cashier',
    theme: 'Missing or invalid data',
    title: 'A cashier who is not in the cashier list',
    situation: 'A sale is rung by cashier ZZ99, who is not set up.',
    outcome: 'Sales Audit Studio raises Cashier not found.',
    case: 'Cashier not found',
    actions: [
      'Check whether this is a new employee, a typo, or a shared login.',
      'Fix the ERP cashier data and apply the sync, or propose an employee correction on the transaction.',
    ],
    paths: ['/foundation', '/corrections'],
  },
  {
    id: 'missing-tender',
    theme: 'Missing or invalid data',
    title: 'A sale arrives without a tender record',
    situation: 'The register sends a $50 sale with its item line but no payment tender.',
    outcome: 'Sales Audit Studio raises Missing Tender.',
    case: 'Missing Tender',
    actions: [
      'Do not assume it was cash. The missing row does not prove how the customer paid.',
      'Find source evidence (card slip, till record) before proposing a tender correction.',
      'After approval, re-audit the transaction.',
    ],
    paths: ['/transactions', '/corrections/new'],
  },
  {
    id: 'unknown-tender',
    theme: 'Missing or invalid data',
    title: 'A sale uses an unknown tender type',
    situation:
      'A $50 jacket is tendered with a POS tender code that is not in the active tender catalog.',
    outcome: 'Sales Audit Studio raises Unknown Tender Type.',
    case: 'Unknown Tender Type',
    actions: [
      'Check Tender types in Settings. The code may need mapping in the ERP.',
      'Once mapped and synced, refresh audit errors so the tender is classified.',
    ],
    paths: ['/settings/tenders', '/foundation'],
  },
  {
    id: 'tender-short',
    theme: 'Missing or invalid data',
    title: 'The tender does not cover the sale',
    situation: 'A $50.00 jacket is paid with only $45.00 of cash.',
    outcome: 'Sales Audit Studio raises Transaction Out of Balance.',
    case: 'Transaction Out of Balance',
    actions: [
      'Compare the sale total with its tender rows in transaction detail.',
      'Propose a correction with evidence for the missing $5.00, or confirm with the store that the receipt was wrong.',
    ],
    paths: ['/transactions', '/corrections/new'],
  },
  {
    id: 'two-findings',
    theme: 'Missing or invalid data',
    title: 'One transaction, two independent problems',
    situation: 'A single $50 sale uses an unknown Product and records only $45 of tender.',
    outcome:
      'Both Product not found and Transaction Out of Balance remain visible. Fixing one does not hide the other.',
    actions: ['Resolve each finding with its own evidence, then refresh audit errors.'],
    paths: ['/audit-errors', '/transactions'],
  },
  {
    id: 'pos-before-file',
    theme: 'Missing or invalid data',
    title: 'POS control totals arrive before the POS file',
    situation:
      'The POS control declares three transactions and $80.00. ERP and online totals arrive, but the POS sales file and Day Close have not.',
    outcome:
      'The Store Day stays open and tells you what it is waiting for (the sales file and Day Close). Nothing is wrong yet.',
    actions: [
      'Check Imports and System Health for the delivery. Wait for the file or chase the store.',
    ],
    paths: ['/imports', '/diagnostics/health', '/store-days'],
  },

  // ── Returns and voids ─────────────────────────────────────────────────
  {
    id: 'linked-return',
    theme: 'Returns and voids',
    title: 'A return that names its original sale',
    situation:
      'A customer returns one tee and the register records the sale it came from (transaction 1).',
    outcome: 'The return links to its original sale and the day audits clean.',
    actions: ['Use the original-sale link in transaction detail to confirm the returned quantity.'],
    paths: ['/transactions'],
  },
  {
    id: 'unlinked-return',
    theme: 'Returns and voids',
    title: 'A return that names a sale that is not on file',
    situation: 'A return says it belongs to transaction 99, which does not exist.',
    outcome: 'Sales Audit Studio raises Return sale link unresolved.',
    case: 'Return sale link unresolved',
    actions: [
      'Treat it as a request for evidence or policy review, not proof of fraud or an invalid return.',
      'Check whether the sale happened in another store or on another date, and whether cross-store matching is enabled by Finance.',
    ],
    paths: ['/transactions', '/cases'],
  },
  {
    id: 'over-return',
    theme: 'Returns and voids',
    title: 'A return of more than was sold',
    situation: 'Sale 1 sold two tees; a return against it takes back three.',
    outcome: 'Sales Audit Studio raises Return Exceeds Original Sale.',
    case: 'Return Exceeds Original Sale',
    actions: [
      'Compare the returned and sold quantities in transaction detail.',
      'Propose a correction if the return was keyed wrongly, or request an override with a rationale if it was authorised.',
    ],
    paths: ['/transactions', '/cases', '/corrections/new'],
  },
  {
    id: 'post-void-missing',
    theme: 'Returns and voids',
    title: 'A post void names a transaction that is not on file',
    situation: 'A post void cancels transaction 99, which the store never sent.',
    outcome: 'Sales Audit Studio raises Void Without Original Transaction.',
    case: 'Void Without Original Transaction',
    actions: ['Ask the store for the missing original or confirm the void was keyed in error.'],
    paths: ['/cases', '/transactions'],
  },
  {
    id: 'post-void-ok',
    theme: 'Returns and voids',
    title: 'A sale is post-voided',
    situation:
      'The $50.00 jacket sale is cancelled afterwards by a post void. The till holds $30.00.',
    outcome: 'The sale and its void net out and the day audits clean.',
    actions: ['Open the voided transaction to see the post void that cancelled it.'],
    paths: ['/transactions'],
  },

  // ── Tax and discounts ─────────────────────────────────────────────────
  {
    id: 'promo',
    theme: 'Tax and discounts',
    title: 'A promotion discount',
    situation: 'A $20.00 shirt is sold with a $5.00 promotion. The customer pays $15.00.',
    outcome: 'The discount is recorded with its promotion and the day audits clean.',
    actions: ['Review discounts in transaction detail when reconciling promotion cost.'],
    paths: ['/transactions'],
  },
  {
    id: 'manual-discount',
    theme: 'Tax and discounts',
    title: 'A manual discount with no reason',
    situation: 'The cashier gives a $5.00 manual discount and leaves the reason blank.',
    outcome: 'Sales Audit Studio raises Missing Discount Reason.',
    case: 'Missing Discount Reason',
    actions: [
      'Ask the store why the discount was given.',
      'Submit a discount correction with the reason and evidence. Finance approval recalculates the transaction balance and invalidates store-day totals.',
    ],
    paths: ['/cases', '/corrections/new'],
  },
  {
    id: 'wrong-tax',
    theme: 'Tax and discounts',
    title: 'Tax that does not match the rate',
    situation: 'A $100.00 item at 5% is charged $15.00 of tax.',
    outcome: 'Sales Audit Studio raises Tax Does Not Match Rate.',
    case: 'Tax Does Not Match Rate',
    actions: [
      'Review the tax row’s code, rate, taxable amount and tax amount together.',
      'Propose a tax or line-tax correction. Compare with the Tax report after approval.',
    ],
    paths: ['/corrections/new', '/reports/tax', '/reports/tax-corrections'],
  },
  {
    id: 'two-tax-rates',
    theme: 'Tax and discounts',
    title: 'Two tax rates on one day',
    situation:
      'One $100.00 item is taxed at 5% and another at 10%. The POS declares $15.00 of tax.',
    outcome: 'Tax is totaled by code and the declared tax agrees, so no exception is raised.',
    actions: ['Use the Tax report to review tax by code and store.'],
    paths: ['/reports/tax'],
  },
  {
    id: 'tax-declared-less',
    theme: 'Tax and discounts',
    title: 'The POS declares less tax than was charged',
    situation: 'Two sales carry $15.00 of tax but the POS declares only $3.00 for the day.',
    outcome:
      'The tax declaration is $12.00 short of the tax charged, so Sales Audit Studio raises a rule breach on the tax Over/short total.',
    case: 'Rule breach: tax over/short',
    actions: [
      'Find which tax rows account for the difference.',
      'Determine whether the declaration or the transactions are wrong, then correct the right side with evidence.',
    ],
    paths: ['/store-days', '/reports/tax'],
  },

  // ── Card and bank evidence ────────────────────────────────────────────
  {
    id: 'card-underpaid',
    theme: 'Card and bank evidence',
    title: 'A card payment is captured for a different amount than the POS tender',
    situation: 'The POS records a $50 card tender but the processor capture is $49 (or $51).',
    outcome: 'Sales Audit Studio raises Amount Mismatch, whether the capture is lower or higher.',
    case: 'Amount Mismatch',
    actions: [
      'Open the case and compare the POS tender with the processor evidence.',
      'Follow the recommendation: confirm the shortfall with the processor, or propose a correction.',
    ],
    paths: ['/cases', '/ach'],
  },
  {
    id: 'card-no-capture',
    theme: 'Card and bank evidence',
    title: 'A card payment has no processor capture',
    situation:
      'The POS records a $50 card tender but no capture arrives for the payment reference.',
    outcome: 'Sales Audit Studio raises Unmatched Sale.',
    case: 'Unmatched Sale',
    actions: [
      'Check whether processor settlement is simply late; settlement date often differs from business date.',
      'If it never arrives, record the decision on the case with the evidence and follow up with the processor.',
    ],
    paths: ['/cases', '/ach', '/imports'],
  },
  {
    id: 'pos-control-diff',
    theme: 'Card and bank evidence',
    title: 'POS control total differs from the received sales',
    situation: 'All sales and returns arrive and net to $80, but the POS declares $90 (or $70).',
    outcome: 'Sales Audit Studio raises Balancing Variance.',
    case: 'Balancing Variance',
    actions: [
      'Compare the declaration with the received journal for the store and date.',
      'Check for a missing transaction, a late file, or a keying error on the declaration.',
      'Explain the variance on the Store Day once understood.',
    ],
    paths: ['/store-days', '/cash-office'],
  },

  // ── Registers and timing ──────────────────────────────────────────────
  {
    id: 'no-day-close',
    theme: 'Registers and timing',
    title: 'The POS never sends Day Close',
    situation:
      'The business day is over and the sales have arrived, but a register never sent Day Close.',
    outcome:
      'The Store Day stays open and shows what it is waiting for. It does not close on guesswork.',
    actions: [
      'Check which register is missing in the readiness panel.',
      'Ask the store to resend, or IT to check the feed. Once Day Close arrives the day closes.',
    ],
    paths: ['/store-days', '/imports'],
  },
  {
    id: 'late-day-close',
    theme: 'Registers and timing',
    title: 'Day Close arrives late',
    situation:
      'Sales arrive without Day Close, so the day waits. Later the register resends with Day Close.',
    outcome: 'The day closes as soon as the boundary is met and totals are current.',
    actions: ['No action beyond confirming the closed status.'],
    paths: ['/store-days'],
  },
  {
    id: 'two-registers',
    theme: 'Registers and timing',
    title: 'Two registers, each balanced to its own till',
    situation: 'Register 001 and REG-1 each count their own till and each send Day Close.',
    outcome: 'Both registers reconcile separately and the store totals are their sum.',
    actions: ['Review totals by register in Store Day to localise any variance.'],
    paths: ['/store-days', '/cash-office'],
  },
];

export interface HelpDefinition {
  term: string;
  meaning: string;
  /** A concrete business example. */
  example?: string;
}

export interface HelpDefinitionGroup {
  title: string;
  terms: HelpDefinition[];
}

/** Business definitions grouped by area. Mirrors CONTEXT.md in plain language. */
export const GUIDE_DEFINITION_GROUPS: HelpDefinitionGroup[] = [
  {
    title: 'Store days and close',
    terms: [
      {
        term: 'Store Day',
        meaning:
          'One store, or one online source, on one business date. It is the unit of totals, audit and close.',
        example: 'Store 9753 on 6 Dec 2026.',
      },
      {
        term: 'Business date',
        meaning:
          'The trading day the source assigns to a transaction. It never changes after receipt; moving a sale to another day is a reversal plus a new transaction.',
        example: 'A sale rung at 00:10 on 7 Dec can still belong to business date 6 Dec.',
      },
      {
        term: 'Data status',
        meaning:
          'Whether the day’s feeds are complete, derived from received transactions, source control totals and unresolved feed gaps.',
      },
      {
        term: 'Audit status',
        meaning:
          'Where the day is in audit: re-totalling required, errors pending, totaled, or Audited. A day becomes Audited automatically when data is complete, totals are current and nothing is open; there is no auditor sign-off.',
      },
      {
        term: 'Operational close',
        meaning:
          'The source day is finished: required POS register Day Close events have arrived (or an online source’s cutoff has passed) and current totals exist. Open errors and reconciliation findings do not block it.',
      },
      {
        term: 'Day Close',
        meaning: 'The marker a POS register sends to say it has finished trading for the day.',
      },
      {
        term: 'Online cutoff',
        meaning:
          'A local time and timezone that ends the business day for an online source, which has no register Day Close.',
        example: 'Online orders for 6 Dec are cut off at 23:59 in the store’s timezone.',
      },
      {
        term: 'Expected register roster',
        meaning:
          'An optional ERP-synced list of registers for a store. When set, every listed register must send Day Close, even if it had no sales.',
      },
      {
        term: 'Financial close approval',
        meaning:
          'A separate Finance decision signing off the audited financial result after operational close. It is not the same event as source reconciliation.',
      },
      {
        term: 'Stale totals',
        meaning:
          'Totals that no longer reflect the data, for example after an approved correction or a control change. The day must be re-totaled.',
      },
    ],
  },
  {
    title: 'Exceptions and approvals',
    terms: [
      {
        term: 'Audit error',
        meaning: 'A finding raised when an audit rule fails on a transaction or day.',
        example: 'Missing Tender, Product not found.',
      },
      {
        term: 'Case',
        meaning:
          'A group of related exceptions with the evidence and decision needed to resolve them. Reruns update the open case rather than creating a new one.',
      },
      {
        term: 'Evidence',
        meaning:
          'Links to the source records that explain an exception. A case is ready for decision when all required evidence is found and nothing contradicts it.',
      },
      {
        term: 'Override',
        meaning:
          'A reasoned request to accept an audit error as it stands. A different Finance user must approve it; you cannot approve your own request.',
      },
      {
        term: 'Correction',
        meaning:
          'A governed proposal to change a transaction or one of its detail rows. The source record is preserved; approval marks the day’s totals stale.',
      },
      {
        term: 'Independent approval',
        meaning:
          'The rule that whoever proposes a correction, override, or control change cannot be the one who approves it.',
      },
      {
        term: 'Audit trail',
        meaning: 'An append-only history of who changed what, when and why. It cannot be edited.',
      },
      {
        term: 'Agent',
        meaning:
          'An automated assistant that gathers evidence, proposes a resolution, or, for narrow safe cases such as an exact duplicate, acts. Agents never override an error and always leave an audit event.',
      },
    ],
  },
  {
    title: 'Cash, tender and banking',
    terms: [
      {
        term: 'Tender',
        meaning: 'How a customer paid: cash, card, voucher and so on.',
      },
      {
        term: 'Missing tender vs unknown tender',
        meaning:
          'Missing tender: a nonzero sale has no tender rows at all. Unknown tender type: a tender row exists but its code has no active mapping.',
      },
      {
        term: 'Over / Short',
        meaning:
          'Declared cash minus calculated cash. Positive means the till is short; negative means over.',
        example: 'Calculated $80, counted $70 → short $10.',
      },
      {
        term: 'Declaration',
        meaning: 'The amount a cashier or register reports as counted in the till.',
      },
      {
        term: 'Paid in / Paid out',
        meaning:
          'Cash put into or taken out of the till outside a sale, such as a delivery payment. A reason is required.',
      },
      {
        term: 'Loan and pull',
        meaning: 'Cash lent into a drawer, or pulled from it to the safe.',
      },
      {
        term: 'Settlement',
        meaning:
          'When a processor pays out card sales. The settlement date often differs from the business date, so it is reconciled separately.',
      },
      {
        term: 'Voucher / escheat',
        meaning:
          'A voucher is a stored-value tender. Escheat is returning long-unclaimed voucher value to the relevant jurisdiction; Finance confirms it.',
      },
    ],
  },
  {
    title: 'Returns, voids and discounts',
    terms: [
      {
        term: 'Return-to-sale link',
        meaning:
          'An exact-reference match between a return and its original sale, used to check the returned quantity.',
      },
      {
        term: 'Post void',
        meaning: 'A later cancellation of a completed transaction.',
      },
      {
        term: 'Aborted transaction',
        meaning: 'A sale started and abandoned at the register without completing.',
      },
      {
        term: 'Exchange',
        meaning: 'A return and a sale handled together, such as swapping like for like.',
      },
      {
        term: 'Line tax / tax summary',
        meaning:
          'Line tax is the tax recorded on one item line. A tax summary row groups tax by code and rate for the transaction. They are separate evidence.',
      },
    ],
  },
  {
    title: 'Controls and configuration',
    terms: [
      {
        term: 'Total definition',
        meaning:
          'A governed recipe that sums or counts chosen transaction fields to produce a Store Day total.',
      },
      {
        term: 'Total type',
        meaning:
          'Whether a total is standalone (Miscellaneous) or feeds Over/Short. Separate from its reporting category.',
      },
      {
        term: 'Worksheet',
        meaning:
          'A draft control change that does nothing until a different authorized person approves it.',
      },
      {
        term: 'Threshold rule',
        meaning:
          'Compares a total with a limit at store, register or cashier level and raises a finding when breached.',
      },
      {
        term: 'Transaction rule',
        meaning:
          'A condition on record fields that raises an assigned error when a transaction matches (or fails to match).',
      },
      {
        term: 'Foundation data',
        meaning:
          'ERP-owned reference records (products, stores, registers, cashiers, calendars, tenders, tax). Source-controlled: you review and apply synced uploads, not edit rows.',
      },
      {
        term: 'Business calendar entry',
        meaning:
          'An explicit open or closed status for a business date. A store entry overrides a company-wide entry.',
      },
      {
        term: 'Delivery mode',
        meaning:
          'How a source sends sales: end-of-day (one or a few deliveries) or trickle polling (many small deliveries during the day).',
      },
      {
        term: 'Quarantine',
        meaning:
          'Incoming records that failed validation and were held back, with the reason recorded.',
      },
    ],
  },
];
