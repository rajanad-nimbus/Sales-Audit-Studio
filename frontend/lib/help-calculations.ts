/**
 * How each business total is calculated, with worked examples.
 * Formulas follow the totals and cash-office calculations in the backend (apps/totals, apps/cash) and the
 * values asserted by the end-to-end suite (documents/E2E_BUSINESS_TESTS.md). Amounts are illustrative unless
 * the example names an end-to-end scenario.
 */

export interface CalcExample {
  title: string;
  /** Inputs, in order. */
  rows: Array<[label: string, value: string]>;
  /** The working, one line per step. */
  working: string[];
  result: string;
  /** End-to-end scenario that asserts these values, when there is one. */
  verifiedBy?: string;
}

export interface Calculation {
  id: string;
  group:
    | 'Sales and tender totals'
    | 'Tax'
    | 'Cash and till'
    | 'Balancing and Over/Short'
    | 'Checks and matching'
    | 'Source and bank reconciliation'
    | 'Store day timing'
    | 'Vouchers'
    | 'Tolerances';
  title: string;
  /** What it answers, in business words. */
  meaning: string;
  /** The formula with real numbers, on one line. */
  quick: string;
  /** The formula, one line each. */
  formula: string[];
  /** What each part means. */
  terms: Array<[term: string, meaning: string]>;
  examples: CalcExample[];
  /** How to read the result and what to do. */
  reading: string[];
  /** Screens where the figure appears. */
  paths: string[];
}

export const CALC_GROUPS: Calculation['group'][] = [
  'Sales and tender totals',
  'Tax',
  'Cash and till',
  'Balancing and Over/Short',
  'Checks and matching',
  'Source and bank reconciliation',
  'Store day timing',
  'Vouchers',
  'Tolerances',
];

export const SIGN_RULES = [
  'Sales are positive and returns are negative, so net sales are sales plus returns.',
  'Over/Short is always expected minus counted (accountable minus accounted). A positive result is SHORT. A negative result is OVER.',
  'Each amount is added in the currency of the Store Day. A day that mixes currencies cannot be totalled together.',
  'Only transactions that count in the audit are included. Exact duplicates and excluded transactions do not add to any total.',
];

export const GUIDE_CALCULATIONS: Calculation[] = [
  {
    id: 'sales-returns-net',
    quick: 'Net sales = 112.80 + (−20.00) = 92.80',
    group: 'Sales and tender totals',
    title: 'Sales, returns and net sales',
    meaning:
      'How much the store sold, how much it gave back, and what is left. These three figures are the base of every Store Day.',
    formula: [
      'Sales = sum of the amounts of all Sale transactions',
      'Returns = sum of the amounts of all Return transactions (a negative number)',
      'Net sales = Sales + Returns',
    ],
    terms: [
      [
        'Sale',
        'A completed sale from the store register. Online orders are counted separately as e-commerce sales.',
      ],
      ['Return', 'A customer return. Its amount is negative, so adding it reduces net sales.'],
      ['Net sales', 'What the day should hold after returns.'],
    ],
    examples: [
      {
        title: 'A mixed day',
        rows: [
          ['Sales', '$112.80'],
          ['Returns', '−$20.00'],
        ],
        working: ['Net sales = 112.80 + (−20.00) = 92.80'],
        result: 'Net sales = $92.80',
        verifiedBy: 'E2E-29',
      },
      {
        title: 'Returns larger than sales',
        rows: [
          ['Sales', '$10.00'],
          ['Returns', '−$30.00'],
        ],
        working: ['Net sales = 10.00 + (−30.00) = −20.00'],
        result:
          'Net sales = −$20.00. A negative net is valid; it means more was returned than sold that day.',
        verifiedBy: 'E2E-31',
      },
    ],
    reading: [
      'Online orders and refunds are totalled separately as e-commerce sales and e-commerce returns, so store and online figures never mix.',
      'If net sales look wrong, open Transactions for the Store Day and check for a missing transaction number or a late file before correcting anything.',
    ],
    paths: ['/totals', '/store-days'],
  },
  {
    id: 'tender-totals',
    quick: 'Cash tender = 50.00 + (−20.00) = 30.00',
    group: 'Sales and tender totals',
    title: 'Tender totals',
    meaning: 'How much of the day was paid or refunded by each payment method.',
    formula: [
      'Tender total = sum of the amounts for that tender type across the day',
      'Net by tender = payments (positive) + refunds (negative)',
    ],
    terms: [
      ['Tender type', 'Cash, Card, Voucher, Gift card or Store credit.'],
      ['Refund', 'A return paid back on a tender is negative for that tender.'],
    ],
    examples: [
      {
        title: 'One cash sale and one cash return',
        rows: [
          ['Cash sale', '$50.00'],
          ['Cash return', '−$20.00'],
        ],
        working: ['Cash tender = 50.00 + (−20.00) = 30.00'],
        result: 'Cash tender = $30.00, matching net sales of $30.00 for the day.',
        verifiedBy: 'E2E-30',
      },
    ],
    reading: [
      'The tender totals added together should equal net sales. A gap means a sale was not fully paid (Transaction Out of Balance) or a tender is missing.',
    ],
    paths: ['/totals', '/transactions'],
  },
  {
    id: 'combined-totals',
    quick: 'Combined total = 80.00 − 15.00 = 65.00',
    group: 'Sales and tender totals',
    title: 'Combined totals',
    meaning: 'A total built from other totals, added or subtracted in a set order.',
    formula: [
      'Combined total = ± Total A ± Total B ± Total C …',
      'Each operand is added (+) or subtracted (−) as configured. Between 2 and 20 different totals are allowed.',
    ],
    terms: [
      ['Operand', 'Another configured total used as an input.'],
      ['Operator', '+ adds the operand and − takes it away.'],
    ],
    examples: [
      {
        title: 'A combined total with one subtraction',
        rows: [
          ['Total A', '$80.00'],
          ['Total B', '$15.00'],
        ],
        working: ['A − B = 80.00 − 15.00 = 65.00'],
        result: 'Combined total = $65.00',
      },
    ],
    reading: [
      'A combined total cannot refer to itself or mix totals calculated at different levels. If a definition is invalid the total is not calculated and an error is shown instead of a number.',
      'Open the total in Totals Review to see which totals it uses.',
    ],
    paths: ['/totals', '/settings/controls'],
  },
  {
    id: 'tax-reported',
    quick: 'Tax = 5.00 + 10.00 = 15.00',
    group: 'Tax',
    title: 'Tax on store transactions',
    meaning: 'The tax recorded on the day’s sales and returns.',
    formula: [
      'Tax = sum of the tax recorded on each Sale and Return',
      'Tax by code = sum of tax for that tax code',
    ],
    terms: [
      [
        'Recorded tax',
        'The tax the register already put on the transaction. The system adds it up; it does not recalculate it.',
      ],
      ['Tax code', 'Each tax rate is totalled separately, so mixed rates on one day stay visible.'],
    ],
    examples: [
      {
        title: 'Two tax rates on one day',
        rows: [
          ['$100.00 item at 5%', '$5.00 tax'],
          ['$100.00 item at 10%', '$10.00 tax'],
        ],
        working: ['Tax = 5.00 + 10.00 = 15.00', 'Sales = 100.00 + 100.00 + 15.00 = 215.00'],
        result: 'Tax = $15.00 and sales = $215.00',
        verifiedBy: 'E2E-32',
      },
    ],
    reading: [
      'A Tax Does Not Match Rate case compares the tax charged on a line with the rate that should apply. The tax total itself is only the sum of what was recorded.',
    ],
    paths: ['/totals', '/reports/tax'],
  },
  {
    id: 'tax-declared',
    quick: 'Difference = 15.00 − 3.00 = 12.00',
    group: 'Tax',
    title: 'Tax declared by the POS compared with tax charged',
    meaning: 'Whether the tax the register says it collected matches the tax on the transactions.',
    formula: [
      'Difference = tax charged − tax declared',
      'Tax charged = sum of tax on the day’s transactions',
      'Tax declared = the tax total the register reports at close',
    ],
    terms: [
      ['Tax charged', 'Added up from the transactions received.'],
      ['Tax declared', 'The store’s own tax total reported by the register.'],
    ],
    examples: [
      {
        title: 'The POS declares less tax than was charged',
        rows: [
          ['Tax on two sales', '$15.00'],
          ['Tax declared by the POS', '$3.00'],
        ],
        working: ['Difference = 15.00 − 3.00 = 12.00'],
        result:
          'The declaration is $12.00 short of the tax charged, so a tax over/short rule breach case is raised.',
        verifiedBy: 'E2E-33',
      },
    ],
    reading: [
      'Find which sale or register carries the difference before correcting tax. Tax liability can be understated when the declared figure is lower.',
    ],
    paths: ['/totals', '/reports/tax', '/reports/tax-corrections'],
  },
  {
    id: 'cash-expected',
    quick: 'Over/short = (80.00 + 0.00) − (70.00 + 0.00 + 0.00) = 10.00 short',
    group: 'Cash and till',
    title: 'Expected cash and the till count',
    meaning: 'What the till should hold compared with what the cashier counted.',
    formula: [
      'Expected cash = cash tender (sales − returns) + cash paid in',
      'Accounted for = counted cash + paid outs + safe drops',
      'Over/short = Expected cash − Accounted for',
    ],
    terms: [
      ['Cash tender', 'Cash received on sales minus cash given back on returns.'],
      ['Paid in', 'Cash put into the till without a sale, reported by the POS.'],
      [
        'Paid out',
        'Cash taken out for an expense, reported by the POS. It is accounted for because the cash left legitimately.',
      ],
      ['Safe drop', 'Cash moved from the till to the safe, counted as accounted for.'],
      ['Counted cash', 'What the cashier declares in Cash Office.'],
    ],
    examples: [
      {
        title: 'The till is $10.00 short',
        rows: [
          ['Cash tender (sales and returns)', '$80.00'],
          ['Counted cash', '$70.00'],
          ['Paid outs and safe drops', '$0.00'],
        ],
        working: [
          'Expected = 80.00 + 0.00 = 80.00',
          'Accounted for = 70.00 + 0.00 + 0.00 = 70.00',
          'Over/short = 80.00 − 70.00 = 10.00',
        ],
        result: 'Over/short = +$10.00, so the till is SHORT by $10.00.',
        verifiedBy: 'E2E-02',
      },
      {
        title: 'A paid out explains part of the gap',
        rows: [
          ['Cash tender', '$80.00'],
          ['Counted cash', '$65.00'],
          ['Paid out', '$5.00'],
        ],
        working: [
          'Accounted for = 65.00 + 5.00 + 0.00 = 70.00',
          'Over/short = 80.00 − 70.00 = 10.00',
        ],
        result:
          'Still $10.00 short. The $5.00 paid out is accounted for, so the unexplained gap is the full $10.00, not $15.00.',
      },
      {
        title: 'The till is over',
        rows: [
          ['Cash tender', '$80.00'],
          ['Counted cash', '$85.00'],
        ],
        working: ['Over/short = 80.00 − 85.00 = −5.00'],
        result: 'Over/short = −$5.00, so the till is OVER by $5.00.',
      },
    ],
    reading: [
      'A result of zero is Balanced. Anything else is marked Over/Short.',
      'When the POS reports paid ins and paid outs, those figures are used instead of what the cashier typed.',
      'Over and short are reported separately, so an over at one register never hides a short at another.',
    ],
    paths: ['/cash-office', '/register-events'],
  },
  {
    id: 'cash-which-count',
    quick: 'Counted cash = latest count = 80.00 (the 70.00 count is replaced)',
    group: 'Cash and till',
    title: 'Which declaration counts',
    meaning: 'When several counts exist for the same day, which one is used.',
    formula: [
      'Use the latest count for each register or cashier (a recount replaces the earlier one)',
      'If a store-wide count exists, use only that',
      'Otherwise use each register’s count, adding cashier counts for registers with none',
    ],
    terms: [['Scope', 'A count can cover the whole store, one register, or one cashier.']],
    examples: [
      {
        title: 'A recount replaces the first count',
        rows: [
          ['Register 001 first count', '$70.00'],
          ['Register 001 recount', '$80.00'],
        ],
        working: ['Only the latest count for the register is used.'],
        result: 'Counted cash for register 001 = $80.00',
      },
    ],
    reading: ['Counts never double up: a store-wide count already covers every register under it.'],
    paths: ['/cash-office'],
  },
  {
    id: 'bank-deposit',
    quick: 'Variance = (150.00 + 50.00) − 195.00 = 5.00 short',
    group: 'Cash and till',
    title: 'Bank deposit variance',
    meaning: 'Whether the cash banked matches the cash that should have been banked.',
    formula: [
      'Expected deposit = counted cash + safe drops (from the declarations that count)',
      'Deposit variance = Expected deposit − Deposited amount',
    ],
    terms: [
      ['Expected deposit', 'Counted cash plus safe drops, taken from the declarations that count.'],
      ['Deposited amount', 'What the bank deposit record shows.'],
    ],
    examples: [
      {
        title: 'Deposit $5.00 below expected',
        rows: [
          ['Counted cash', '$150.00'],
          ['Safe drops', '$50.00'],
          ['Deposited amount', '$195.00'],
        ],
        working: [
          'Expected deposit = 150.00 + 50.00 = 200.00',
          'Variance = 200.00 − 195.00 = 5.00',
        ],
        result: 'Deposit variance = +$5.00, so the deposit is SHORT by $5.00.',
      },
    ],
    reading: [
      'A deposit recorded before a recount is recalculated automatically while the day is still open.',
    ],
    paths: ['/cash-office'],
  },
  {
    id: 'over-short-total',
    quick: 'Over/Short = 80.00 − 90.00 = −10.00 (over)',
    group: 'Balancing and Over/Short',
    title: 'The Over/Short total for a store',
    meaning:
      'The overall difference between what the store was accountable for and what it can account for.',
    formula: [
      'Accountable for = sum of the totals in the “Accountable For” group, each added or subtracted as configured',
      'Accounted for = sum of the totals in the “Accounted For” group, each added or subtracted as configured',
      'Over/Short = Accountable for − Accounted for',
    ],
    terms: [
      [
        'Accountable For',
        'What the store should hold, for example tender totals calculated from the transactions.',
      ],
      [
        'Accounted For',
        'What the store shows it holds, for example what the POS declared at close.',
      ],
      ['Operator', 'Each total either adds to its group (+) or takes away from it (−).'],
    ],
    examples: [
      {
        title: 'Cash and card both agree',
        rows: [
          ['Accountable: cash $80.00 + card $50.00', '$130.00'],
          ['Accounted: cash declared $80.00 + card declared $50.00', '$130.00'],
        ],
        working: ['Over/Short = 130.00 − 130.00 = 0.00'],
        result: 'Over/Short = $0.00: balanced.',
      },
      {
        title: 'The POS declares more than was received',
        rows: [
          ['Accountable: sales and returns received', '$80.00'],
          ['Accounted: total the POS declared', '$90.00'],
        ],
        working: ['Over/Short = 80.00 − 90.00 = −10.00'],
        result:
          'Over/Short = −$10.00: OVER by $10.00. If the POS had declared $70.00 the result would be +$10.00 (short). Either direction raises a Balancing Variance.',
        verifiedBy: 'E2E-87 and E2E-88',
      },
    ],
    reading: [
      'If nothing is defined for the Accounted For side, no day can show an Over/Short of zero. Finance must configure it before this total is meaningful.',
    ],
    paths: ['/totals', '/settings/controls'],
  },
  {
    id: 'register-balancing',
    quick: 'Store net = −5.00 + 5.00 = 0.00',
    group: 'Balancing and Over/Short',
    title: 'Balancing a register tender by tender',
    meaning:
      'Each register is checked against its own declared totals, one tender at a time, so differences are not averaged away.',
    formula: [
      'For each tender with a declared total: Difference = Calculated − Declared',
      'Register over/short = sum of the differences across its tenders',
    ],
    terms: [
      ['Calculated', 'The total built from the register’s own transactions.'],
      [
        'Declared',
        'The matching total the register reports. For example, the declared cash total matches the calculated cash total.',
      ],
    ],
    examples: [
      {
        title: 'One register over and one short at the same store',
        rows: [
          ['Register 001: counted $5.00 over', '−$5.00'],
          ['Register REG-1: counted $5.00 short', '+$5.00'],
        ],
        working: ['Store net = −5.00 + 5.00 = 0.00'],
        result: 'The store nets to $0.00 but both register variances stay visible.',
        verifiedBy: 'E2E-35',
      },
    ],
    reading: [
      'A tender with no declared total adds nothing, because it has nothing to balance against.',
      'Each tender is counted once, even where an aggregate total such as all cash repeats a tender.',
    ],
    paths: ['/totals', '/cash-office'],
  },
  {
    id: 'tax-rate-check',
    quick: 'Highest expected tax = 100.00 × 5% = 5.00; charged 15.00 → flagged by 10.00',
    group: 'Checks and matching',
    title: 'Tax rate check on a transaction',
    meaning: 'Whether the tax charged on a transaction is possible given the rates on its lines.',
    formula: [
      'Highest expected tax = sum of (line gross amount × line tax rate)',
      'Rounding allowance = $0.01 × (number of lines + 1)',
      'Lowest expected tax = Highest expected tax − (highest rate × discounts), not below 0, then − rounding allowance',
      'Flag when tax charged > Highest expected tax + rounding allowance, or when tax charged < Lowest expected tax',
    ],
    terms: [
      ['Gross amount', 'The line amount before any discount.'],
      [
        'Rounding allowance',
        'A cent for each line, plus one, so normal rounding never raises a case.',
      ],
      [
        'Discounts',
        'Discounts on the transaction lower the tax that can be charged, down to the lowest expected tax.',
      ],
    ],
    examples: [
      {
        title: 'Tax that does not match the rate',
        rows: [
          ['One line, gross amount', '$100.00'],
          ['Tax rate', '5%'],
          ['Tax charged', '$15.00'],
        ],
        working: [
          'Highest expected tax = 100.00 × 0.05 = 5.00',
          'Rounding allowance = 0.01 × (1 + 1) = 0.02',
          'Limit = 5.00 + 0.02 = 5.02',
          '15.00 > 5.02, so the tax is flagged by 15.00 − 5.00 = 10.00',
        ],
        result: 'A Tax Does Not Match Rate case is raised for $10.00 of excess tax.',
        verifiedBy: 'E2E-19',
      },
      {
        title: 'Too little tax after a discount',
        rows: [
          ['One line, gross amount', '$100.00'],
          ['Tax rate', '5%'],
          ['Discount', '$10.00'],
          ['Tax charged', '$4.00'],
        ],
        working: [
          'Highest expected tax = 100.00 × 0.05 = 5.00',
          'Lowest expected tax = (5.00 − 0.05 × 10.00) − 0.02 = 4.48',
          '4.00 < 4.48, so the tax is flagged by 4.48 − 4.00 = 0.48',
        ],
        result: 'A Tax Does Not Match Rate case is raised for $0.48 of missing tax.',
      },
    ],
    reading: [
      'A line with tax but no rate cannot be checked, so it is skipped.',
      'This checks the tax on one transaction. The total tax for the day and the POS declaration are checked separately.',
    ],
    paths: ['/transactions', '/audit-errors'],
  },
  {
    id: 'card-match',
    quick: 'Amount difference = |49.00 − 50.00| = 1.00 → Amount Mismatch',
    group: 'Checks and matching',
    title: 'Matching a card sale to the processor',
    meaning:
      'Whether the money the card processor captured agrees with the card tender the POS recorded.',
    formula: [
      'Match on: store, currency, payment reference and type (Capture for a sale, Refund for a return)',
      'Amount difference = |processor amount − card tender amount|',
      'Accepted when Amount difference ≤ configured amount tolerance',
      'Settlement delay (days) = settlement date − business date; flagged when it is more than the settlement-day tolerance',
    ],
    terms: [
      [
        'Amount tolerance',
        'A difference the business accepts without raising a case. It is zero unless Finance sets one, and it applies only in the currency it is set for.',
      ],
      [
        'Settlement-day tolerance',
        'How many days after the business date the processor may settle.',
      ],
      ['Payment reference', 'The key that ties the POS card tender to the processor record.'],
    ],
    examples: [
      {
        title: 'Captured for less than the tender',
        rows: [
          ['POS card tender', '$50.00'],
          ['Processor capture', '$49.00'],
          ['Amount tolerance', '$0.00'],
        ],
        working: ['Amount difference = |49.00 − 50.00| = 1.00', '1.00 > 0.00'],
        result:
          'An Amount Mismatch case is raised for $1.00. A capture of $51.00 gives the same $1.00 difference.',
        verifiedBy: 'E2E-84 and E2E-86',
      },
      {
        title: 'A small difference within tolerance',
        rows: [
          ['POS card tender', '$50.00'],
          ['Processor capture', '$49.70'],
          ['Amount tolerance', '$0.50'],
        ],
        working: ['Amount difference = |49.70 − 50.00| = 0.30', '0.30 ≤ 0.50'],
        result:
          'Accepted. The match is recorded with a note that the difference was within tolerance.',
      },
      {
        title: 'Settles later than allowed',
        rows: [
          ['Business date', '6 Dec'],
          ['Settlement date', '9 Dec'],
          ['Settlement-day tolerance', '2 days'],
        ],
        working: ['Settlement delay = 9 Dec − 6 Dec = 3 days', '3 > 2'],
        result: 'A Timing Difference case is raised for the sale amount.',
      },
    ],
    reading: [
      'No processor record for the reference raises Unmatched Sale. For a return it raises Missing Refund.',
      'A card tender of zero matches itself and needs no processor record.',
    ],
    paths: ['/ach', '/transactions', '/cases'],
  },
  {
    id: 'returns-over-sold',
    quick: 'Returned so far = 3 > sold 2 → flagged',
    group: 'Checks and matching',
    title: 'Returns over the quantity sold',
    meaning: 'Whether customers have been given back more of an item than was sold.',
    formula: [
      'For each item, in time order: Returned so far = sum of quantities returned or refunded',
      'Flag the return that makes Returned so far > Quantity sold on the sale',
    ],
    terms: [
      ['Quantity sold', 'What the original sale carried for that item.'],
      [
        'Returned so far',
        'All returns and refunds for the item, counted across every return, not each on its own.',
      ],
    ],
    examples: [
      {
        title: 'One return takes back too many',
        rows: [
          ['Quantity sold (tees)', '2'],
          ['Quantity returned', '3'],
        ],
        working: ['Returned so far = 3', '3 > 2'],
        result: 'A Return Exceeds Original Sale case is raised for the amount of that return.',
        verifiedBy: 'E2E-14',
      },
      {
        title: 'Two returns that add up to too many',
        rows: [
          ['Quantity sold', '2'],
          ['First return', '1'],
          ['Second return', '2'],
        ],
        working: ['After the first return: 1 ≤ 2', 'After the second return: 1 + 2 = 3 > 2'],
        result:
          'Only the second return is flagged, because it is the one that pushes the total over.',
      },
    ],
    reading: [
      'Returns are counted in the order they happened, so the later return is the one raised.',
    ],
    paths: ['/transactions', '/cases'],
  },
  {
    id: 'variance-outcome',
    quick: '|−5.00| = 5.00 → above 1.00, up to 10.00 → Needs reason',
    group: 'Tolerances',
    title: 'Variance tolerance outcome',
    meaning: 'Whether a total’s variance is acceptable, needs a reason, or needs a case.',
    formula: [
      'Size = |variance| (over and short are treated the same)',
      'Size = 0 → Balanced',
      'Size ≤ Within amount → Within tolerance',
      'Size > Case amount → Needs case',
      'Otherwise (above Within amount, up to the Case amount) → Needs reason',
    ],
    terms: [
      ['Within amount', 'The variance the business accepts without any action.'],
      [
        'Case amount',
        'The size above which a variance cannot be explained by a note and needs a case or a correction.',
      ],
      ['Needs reason', 'A short written reason on the Store Day resolves it.'],
      ['Needs case', 'It is only resolved once a case or a correction is linked to it.'],
    ],
    examples: [
      {
        title: 'A rule that accepts $1.00 and needs a case above $10.00',
        rows: [
          ['Variance $0.00', 'Balanced'],
          ['Variance $0.50 short', 'Within tolerance'],
          ['Variance $5.00 over', 'Needs reason'],
          ['Variance $10.00 short', 'Needs reason (the Case amount itself is still a reason)'],
          ['Variance $12.00 short', 'Needs case'],
        ],
        working: [
          '|0.50| = 0.50 ≤ 1.00 → Within tolerance',
          '|−5.00| = 5.00 > 1.00 and ≤ 10.00 → Needs reason',
          '|12.00| = 12.00 > 10.00 → Needs case',
        ],
        result:
          'Only the $12.00 variance needs a case. The $5.00 one is closed by recording a reason.',
      },
      {
        title: 'No tolerance configured',
        rows: [
          ['Within amount', '$0.00'],
          ['Case amount', '$0.00'],
          ['Variance', '$0.01'],
        ],
        working: ['|0.01| = 0.01 > 0.00 → above the Case amount'],
        result: 'Needs case. With no rule, every cent of variance needs a case.',
      },
    ],
    reading: [
      'A Needs reason variance is resolved once a non-empty reason is recorded. A Needs case variance is resolved only when a case or a correction is linked.',
      'Outcomes are worked out when you open the day, so changing a rule changes every open Store Day at once.',
    ],
    paths: ['/reports/variances', '/settings/close', '/store-days'],
  },
  {
    id: 'variance-rule-choice',
    quick: 'Cash over/short: rule B (1.00 / 10.00) beats rule A (5.00 / 20.00)',
    group: 'Tolerances',
    title: 'Which tolerance rule applies',
    meaning: 'When several tolerance rules could apply to a total at a store, which one is used.',
    formula: [
      'Candidates = active rules for this total (or for all totals) whose location trait the store has (or that have no trait)',
      'Prefer, in order: a rule for this specific total, then a rule for the store’s trait',
      'On a tie, use the tighter rule: smaller Within amount, then smaller Case amount',
      'No candidate → Within amount 0 and Case amount 0',
    ],
    terms: [
      [
        'Location trait',
        'A label on stores, for example a store type, used to give some stores different limits.',
      ],
      ['Specific rule', 'A rule that names one total beats a rule that covers all totals.'],
    ],
    examples: [
      {
        title: 'A total-specific rule beats a general one',
        rows: [
          ['Rule A: all totals', 'Within $5.00, Case $20.00'],
          ['Rule B: cash over/short only', 'Within $1.00, Case $10.00'],
        ],
        working: [
          'For cash over/short, both rules apply.',
          'Rule B names the total, so it is chosen.',
        ],
        result: 'Cash over/short uses Within $1.00 and Case $10.00. Every other total uses Rule A.',
      },
    ],
    reading: [
      'Only active rules count. A store with no usable reference has no traits, so only rules without a trait apply to it.',
    ],
    paths: ['/settings/close', '/reports/variances'],
  },
  {
    id: 'control-total',
    quick: 'Balancing Variance = |80.00 − 90.00| = 10.00',
    group: 'Source and bank reconciliation',
    title: 'POS control total compared with received transactions',
    meaning:
      'Whether everything the register says it sent actually arrived, and arrived at the same value.',
    formula: [
      'Received count = number of counted transactions from that source for the store, currency and business date (exact duplicates left out)',
      'Received total = sum of those transactions’ corrected amounts',
      'Received count < Declared count → Incomplete Feed, for |Declared total − Received total|',
      'Also a large gap when Declared count − Received count ≥ the larger of the minimum gap count (default 10) and Declared count × the gap share (default 10%)',
      'Received count ≥ Declared count but the counts or totals differ → Balancing Variance, for |Received total − Declared total|',
    ],
    terms: [
      ['Control total', 'The count and amount the source declares it sent for the store day.'],
      [
        'Minimum gap count and gap share',
        'Policy settings that decide when missing transactions are a large gap. The defaults are 10 transactions and 10%.',
      ],
    ],
    examples: [
      {
        title: 'The POS declares $90 but $80 was received',
        rows: [
          ['Declared: 3 transactions', '$90.00'],
          ['Received: 3 transactions', '$80.00'],
        ],
        working: [
          'Counts are equal, so it is not missing data.',
          'Totals differ → Balancing Variance of |80.00 − 90.00| = 10.00',
        ],
        result: 'A Balancing Variance case for $10.00. Declaring $70.00 instead also gives $10.00.',
        verifiedBy: 'E2E-87 and E2E-88',
      },
      {
        title: 'A transaction number is missing',
        rows: [
          ['Declared: 3 transactions', '$80.00'],
          ['Received: 2 transactions', '$50.00'],
        ],
        working: [
          'Received count 2 < declared count 3 → Incomplete Feed',
          'Amount = |80.00 − 50.00| = 30.00',
          'Missing 1 is below max(10, 3 × 10%) = 10, so no large-gap finding',
        ],
        result: 'An Incomplete Feed finding for $30.00.',
        verifiedBy: 'E2E-03',
      },
      {
        title: 'A large gap in a busy store',
        rows: [
          ['Declared transactions', '200'],
          ['Received transactions', '175'],
        ],
        working: [
          'Missing = 200 − 175 = 25',
          'Large-gap limit = max(10, 200 × 0.10) = 20',
          '25 ≥ 20',
        ],
        result: 'Both Incomplete Feed and the large-gap missing-transactions finding are raised.',
      },
    ],
    reading: [
      'More transactions received than declared is not an incomplete feed. It is a Balancing Variance.',
      'The Store Day waits for the missing data rather than closing on a guess.',
    ],
    paths: ['/store-days', '/imports', '/cases'],
  },
  {
    id: 'bank-settlement',
    quick: 'Variance = 1,250.00 − 1,240.00 = 10.00 → Bank Variance',
    group: 'Source and bank reconciliation',
    title: 'Processor settlement compared with the bank deposit',
    meaning: 'Whether the money the card processor settled is the money that reached the bank.',
    formula: [
      'Expected = sum of matched processor settlements for the same store, currency, settlement date and settlement reference',
      'Actual = sum of bank deposits for the same store, currency, settlement date and settlement reference',
      'Variance = Expected − Actual',
      'Flag when |Variance| > amount tolerance; it is Missing Deposit when there is no bank deposit for that reference, otherwise Bank Variance',
    ],
    terms: [
      ['Settlement reference', 'The key shared by the processor settlement and the bank deposit.'],
      [
        'Amount tolerance',
        'The difference accepted without a case, applied only in the currency it is set for. It is zero unless Finance sets one.',
      ],
    ],
    examples: [
      {
        title: 'The bank received $10.00 less',
        rows: [
          ['Processor settlement', '$1,250.00'],
          ['Bank deposit', '$1,240.00'],
          ['Amount tolerance', '$0.00'],
        ],
        working: ['Variance = 1,250.00 − 1,240.00 = 10.00', '10.00 > 0.00'],
        result: 'A Bank Variance case for $10.00.',
      },
      {
        title: 'No deposit arrived',
        rows: [
          ['Processor settlement', '$1,250.00'],
          ['Bank deposit', 'none'],
        ],
        working: ['Actual = 0.00', 'Variance = 1,250.00 − 0.00 = 1,250.00'],
        result: 'A Missing Deposit case for $1,250.00.',
      },
    ],
    reading: [
      'Totals with no reference are compared by store, currency and date instead. A feed with no matching total is also flagged when the expected amount is not zero.',
      'A matched comparison closes the settlement rows; a difference leaves them awaiting review.',
    ],
    paths: ['/ach', '/cases'],
  },
  {
    id: 'store-day-cutoff',
    quick: 'Cutoff moment = 7 Dec 06:00 (New York) for business date 6 Dec',
    group: 'Store day timing',
    title: 'When a store day ends: cutoffs and Day Close',
    meaning: 'The moment after which a source’s business date counts as finished.',
    formula: [
      'POS store with Day Close: finished when Day Close has arrived from every register that must send it',
      'POS store with a cutoff: Cutoff moment = business date (+ 1 day if the cutoff day is “next”) at the cutoff time, in the cutoff timezone',
      'Online source: Cutoff moment = business date at the online cutoff time, in the online cutoff timezone',
      'Ready when Now ≥ Cutoff moment',
    ],
    terms: [
      [
        'Cutoff day',
        '“Same” means the cutoff falls on the business date. “Next” means the day after, for a store that trades past midnight.',
      ],
      ['Cutoff timezone', 'The timezone the cutoff time is read in, for example America/New_York.'],
      [
        'Day Close',
        'The marker a register sends when it has finished trading. A store with a POS cutoff never needs one.',
      ],
    ],
    examples: [
      {
        title: 'A POS cutoff the next morning',
        rows: [
          ['Business date', '6 Dec'],
          ['Cutoff', '06:00, day after the business date, America/New_York'],
        ],
        working: [
          'Cutoff moment = 7 Dec 06:00 New York time',
          'Before then: waiting for the POS cutoff',
          'From then on: the POS boundary is reached',
        ],
        result: 'The 6 Dec store day can close once it is 06:00 on 7 Dec in New York.',
      },
      {
        title: 'An online source cut off on the business date',
        rows: [
          ['Business date', '6 Dec'],
          ['Online cutoff', '23:59, America/New_York'],
        ],
        working: ['Cutoff moment = 6 Dec 23:59 New York time'],
        result:
          'Online orders for 6 Dec are cut off at 23:59 in the store’s timezone. A cutoff is the boundary even for a day with no sales.',
      },
    ],
    reading: [
      'The day always also counts as finished once the business date has ended and POS data has been received for it.',
      'Open errors and reconciliation findings do not hold this boundary. They raise cases after close.',
      'An online source with no cutoff configured keeps its day waiting and asks for one to be set.',
    ],
    paths: ['/store-days', '/settings/close', '/settings/integrations'],
  },
  {
    id: 'voucher-expiry-escheat',
    quick: 'Escheat due = 1 Mar 2026 + 365 days = 1 Mar 2027',
    group: 'Vouchers',
    title: 'Voucher expiry and when escheat is due',
    meaning:
      'When an unredeemed voucher reads as expired, and the date it becomes eligible to escheat.',
    formula: [
      'Shows as Expired when status is Issued and Expiry date < the date you are looking at',
      'Escheat due date = Issue date + escheat days for its tender, when a tender policy exists',
      'Otherwise Escheat due date = Expiry date + 1 day',
      'Eligible to escheat when status is Issued and Escheat due date ≤ the as-of date',
    ],
    terms: [
      ['Escheat days', 'A per-tender window, in days from issue, set by the retailer.'],
      [
        'Tender policy',
        'When one exists for the voucher’s tender it decides the due date; otherwise the expiry date does.',
      ],
      [
        'As-of date',
        'The date the screen is evaluated for. Escheat eligibility changes as it moves forward.',
      ],
    ],
    examples: [
      {
        title: 'A tender with a 365-day escheat window',
        rows: [
          ['Issue date', '1 Mar 2026'],
          ['Escheat days (tender policy)', '365'],
        ],
        working: [
          'Escheat due date = 1 Mar 2026 + 365 days = 1 Mar 2027',
          'On 28 Feb 2027: due date is later than the as-of date',
          'On 1 Mar 2027: due date ≤ as-of date',
        ],
        result: 'The voucher is eligible to escheat from 1 Mar 2027.',
      },
      {
        title: 'No tender policy: expiry decides',
        rows: [
          ['Expiry date', '31 Dec 2026'],
          ['As-of date', '1 Jan 2027'],
        ],
        working: [
          'Shows as Expired: 31 Dec 2026 < 1 Jan 2027',
          'Escheat due date = 31 Dec 2026 + 1 day = 1 Jan 2027',
          '1 Jan 2027 ≤ 1 Jan 2027',
        ],
        result: 'The voucher reads Expired and is eligible to escheat on 1 Jan 2027.',
      },
    ],
    reading: [
      'Expired is how an Issued voucher reads once its expiry has passed. Escheat is a separate Finance action that records the decision.',
      'Only Issued vouchers are eligible; a Redeemed or already Escheated voucher never is.',
    ],
    paths: ['/cash-office', '/exports'],
  },
  {
    id: 'voucher-purge',
    quick: 'Purge cutoff = 1 Jun 2027 − 365 days = 1 Jun 2026',
    group: 'Vouchers',
    title: 'When a settled voucher can be purged',
    meaning: 'Which finished vouchers can be archived and removed after their retention window.',
    formula: [
      'Purge cutoff date = today − purge days for the tender',
      'Candidate when Issue date ≤ Purge cutoff date and the voucher is finished:',
      'Redeemed (with a redemption date up to today), or Escheated with its escheatment invoice delivered to Finance',
    ],
    terms: [
      [
        'Purge days',
        'How long after issue a finished voucher is kept. A tender with no purge window cannot be purged.',
      ],
      ['Finished', 'Redeemed, or Escheated and delivered. An Issued voucher is never purged.'],
    ],
    examples: [
      {
        title: 'A redeemed voucher past its retention window',
        rows: [
          ['Today', '1 Jun 2027'],
          ['Purge days', '365'],
          ['Voucher issued', '1 Mar 2026, redeemed 10 Apr 2026'],
        ],
        working: [
          'Purge cutoff date = 1 Jun 2027 − 365 days = 1 Jun 2026',
          '1 Mar 2026 ≤ 1 Jun 2026',
          'Status is Redeemed',
        ],
        result: 'The voucher is a purge candidate. One issued on 1 Aug 2026 would not be yet.',
      },
    ],
    reading: [
      'The system previews candidates first, then archives them before purging, so identities stay reserved.',
    ],
    paths: ['/settings/retention'],
  },
];
