// Business scenarios from Oracle ReSA. Each one describes a real store day: what the store sold, what the
// registers sent and what the auditor should see in the application.
import { sale, ret, tillDeclared, dayClose, paidOut, paidIn, postVoid, exchange, noSale, loan, pull, tillOpen, tillClose, aborted } from '../lib/rtlog.mjs';
import { total, totals, openCases, check } from '../lib/checks.mjs';

const shirt = { code: 'QA-SHIRT', price: 20 };
const tee = (qty = 1) => ({ code: 'QA-TEE', qty, price: 10 });
const jacket = { code: 'QA-JACKET', price: 50 };

// Three transactions: $40.00 and $50.00 of sales and a $10.00 return, $80.00 net, all cash.
const standardDay = (till = 80) => [
  sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(till), dayClose(),
];

const NONE = [];

export const scenarios = [
  {
    id: 'E2E-01',
    title: 'A normal day audits clean',
    story: 'Three sales and returns, the till counts $80.00, POS control, ERP and online orders all agree. The day closes by itself.',
    transactions: () => standardDay(),
    verify: (day) => [
      check('Store day status', 'Closed', day.store_day.status),
      check('Open cases', NONE, openCases(day)),
      check('Audit status', 'Sales Audit Complete', day.readiness.audit.overall_status),
      check('POS Net', 80, total(day, 'POS Net', 'Store') ?? total(day, 'POS Net', 'Register')),
      check('Cash (calculated)', 80, total(day, 'Configured: CASH')),
      check('Cash over/short', 0, total(day, 'Configured: CASHO')),
    ],
  },
  {
    id: 'E2E-02',
    title: 'The till is $10.00 short',
    story: 'The same sales, but the cashier counts only $70.00 in the till.',
    transactions: () => standardDay(70),
    verify: (day) => [
      check('Cash (calculated)', 80, total(day, 'Configured: CASH')),
      check('Cash over/short (positive is short)', 10, total(day, 'Configured: CASHO')),
    ],
  },
  {
    id: 'E2E-03',
    title: 'A transaction number is missing',
    story: 'The register sent transactions 1 and 3 but never 2.',
    transactions: standardDay, // the POS generated all three...
    sent: (all) => all.filter((t) => t.no !== 2), // ...but transaction 2 never reached us
    verify: (day) => [
      check('Open cases include', true, openCases(day).includes('Missing Transaction Number')),
      check('The control total flags the incomplete feed', true, openCases(day).includes('Incomplete Feed')),
    ],
  },
  {
    id: 'E2E-04',
    title: 'An item that is not in the item master',
    story: 'A sale rings up an item code the item master does not know.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [{ code: 'QA-NOITEM', price: 50 }]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Product not found'))],
  },
  {
    id: 'E2E-05',
    title: 'The tender does not cover the sale',
    story: 'A $50.00 jacket is paid with only $45.00 of cash.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket], { tenders: [{ amount: 45 }] }), ret(3, [tee()]), tillDeclared(75), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Transaction Out of Balance'))],
  },
  {
    id: 'E2E-06',
    title: 'A sale is post-voided',
    story: 'The $50.00 jacket sale is cancelled afterwards by a post void. The till holds $30.00.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), postVoid(4, 2), tillDeclared(30), dayClose()],
    verify: (day) => [
      check('Cash (calculated)', 30, total(day, 'Configured: CASH')),
      check('Cash over/short', 0, total(day, 'Configured: CASHO')),
      check('Open cases', NONE, openCases(day)),
    ],
  },
  {
    id: 'E2E-07',
    title: 'A post void names a transaction that is not on file',
    story: 'A post void cancels transaction 99, which the store never sent.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), postVoid(4, 99), tillDeclared(80), dayClose()],
    verify: (day) => [
      check('Open cases include', true, openCases(day).includes('Void Without Original Transaction')),
      check('Cash (calculated)', 80, total(day, 'Configured: CASH')),
    ],
  },
  {
    id: 'E2E-08',
    title: 'Cash paid out and paid in during the day',
    story: '$15.00 is paid out of the till for a delivery and $5.00 is paid in. The till holds $70.00.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), paidOut(4, 15), paidIn(5, 5), tillDeclared(70), dayClose()],
    verify: (day) => [
      check('Cash (calculated)', 70, total(day, 'Configured: CASH')),
      check('Cash over/short', 0, total(day, 'Configured: CASHO')),
    ],
  },
  {
    id: 'E2E-09',
    title: 'A paid out with no reason',
    story: '$5.00 is paid out of the till and the cashier gave no reason.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), paidOut(4, 5, ''), tillDeclared(75), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Missing Paid-In/Out Reason'))],
  },
  {
    id: 'E2E-10',
    title: 'A return that names a sale that is not on file',
    story: 'A return says it belongs to transaction 99, which does not exist.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()], { original: 99, originalRegister: '001' }), tillDeclared(80), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Return sale link unresolved'))],
  },
  {
    id: 'E2E-11',
    title: 'The same file is delivered twice',
    story: 'The POS retransmits the file it already sent. Nothing may be counted twice.',
    transactions: () => standardDay(),
    uploads: 2,
    verify: (day) => [
      check('Cash (calculated)', 80, total(day, 'Configured: CASH')),
      check('Open cases', NONE, openCases(day)),
    ],
  },
  {
    id: 'E2E-12',
    title: 'A sale paid by card',
    story: 'The $50.00 jacket is paid by card, so only $30.00 of net cash is expected in the till.',
    // The processor settles the card payment, and the POS declares $30.00 of cash and $50.00 on the card.
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket], { tenders: [{ group: 'CCARD', typeId: '3000', amount: 50 }] }), ret(3, [tee()]), tillDeclared(30), tillDeclared(50, 'VISAP'), dayClose()],
    captures: [{ no: 2, amount: 50 }],
    verify: (day) => [
      check('Cash (calculated)', 30, total(day, 'Configured: CASH')),
      check('Cash over/short', 0, total(day, 'Configured: CASHO')),
      check('Open cases', NONE, openCases(day)),
    ],
  },
  {
    id: 'E2E-13',
    title: 'A return that names its original sale',
    story: 'A customer returns one tee and the register records which sale it came from (transaction 1).',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()], { original: 1, originalRegister: '001' }), tillDeclared(80), dayClose()],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      check('Cash (calculated)', 80, total(day, 'Configured: CASH')),
    ],
  },
  {
    id: 'E2E-14',
    title: 'A return of more than was sold',
    story: 'Sale 1 sold two tees; a return against it takes back three.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee(3)], { original: 1, originalRegister: '001' }), tillDeclared(60), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Return Exceeds Original Sale'))],
  },
  {
    id: 'E2E-15',
    title: 'A late sale arrives after the day was audited',
    story: 'The day closes and audits clean. Later the POS sends a file with one more $50.00 jacket sale.',
    transactions: () => standardDay(),
    later: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), sale(4, [{ code: 'QA-JACKET', price: 50, qty: 1 }], { time: '110000' }), tillDeclared(80), dayClose()],
    verify: (day, first) => [
      check('Audited before the late file', 'Sales Audit Complete', first.readiness.audit.overall_status),
      check('Totals now need re-totalling', true, day.store_day.totals_stale),
      check('Audit status after the late file', 'Re-Totalling/Auditing Required', day.readiness.audit.resa_status),
    ],
  },
  // ---- Retail: promotions, tax, tenders, exchanges and till controls ----
  {
    id: 'E2E-16',
    title: 'A promotion discount',
    story: 'A $20.00 shirt is sold with a $5.00 promotion. The customer pays $15.00 and the till holds $95.00 for the day.',
    transactions: () => [sale(1, [{ ...shirt, discounts: [{ promotion: 'PROM1', type: 'PROMO', amount: 5 }] }, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(75), dayClose()],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      check('Cash (calculated)', 75, total(day, 'Configured: CASH')),
    ],
  },
  {
    id: 'E2E-17',
    title: 'A manual discount with no reason',
    story: 'The cashier gives a $5.00 manual discount and leaves the reason blank.',
    transactions: () => [sale(1, [{ ...shirt, discounts: [{ promotion: '', type: '', amount: 5 }] }, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(75), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Missing Discount Reason'))],
  },
  {
    id: 'E2E-18',
    title: 'A taxed sale with the right tax',
    story: 'A $100.00 item carries 5% tax ($5.00); the customer pays $105.00.',
    transactions: () => [sale(1, [{ code: 'QA-SHIRT', price: 100, tax: { rate: 5, amount: 5 } }]), tillDeclared(105), dayClose()],
    verify: (day) => [check('Open cases', NONE, openCases(day)), check('Cash (calculated)', 105, total(day, 'Configured: CASH'))],
  },
  {
    id: 'E2E-19',
    title: 'Tax that does not match the rate',
    story: 'A $100.00 item at 5% is charged $15.00 of tax.',
    transactions: () => [sale(1, [{ code: 'QA-SHIRT', price: 100, tax: { rate: 5, amount: 15 } }]), tillDeclared(115), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Tax Does Not Match Rate'))],
  },
  {
    id: 'E2E-20',
    title: 'A register that is not in the register list',
    story: 'A sale arrives from register 777, which the store has never been set up with.',
    transactions: () => [sale(1, [shirt, tee(2)], { register: '777' }), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Register not found'))],
  },
  {
    id: 'E2E-21',
    title: 'A cashier who is not in the cashier list',
    story: 'A sale is rung by cashier ZZ99, who is not set up.',
    transactions: () => [sale(1, [shirt, tee(2)], { cashier: 'ZZ99' }), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    verify: (day) => [check('Open cases include', true, openCases(day).includes('Cashier not found'))],
  },
  {
    id: 'E2E-22',
    title: 'An even exchange',
    story: 'A customer swaps a $50.00 jacket for another $50.00 jacket; no money changes hands.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), exchange(3, jacket, jacket), tillDeclared(90), dayClose()],
    control: { count: 4, total: 90 },
    verify: (day) => [check('Open cases', NONE, openCases(day)), check('Cash (calculated)', 90, total(day, 'Configured: CASH'))],
  },
  {
    id: 'E2E-23',
    title: 'No sale, loan and pull in the till',
    story: 'A drawer is opened with no sale, $100.00 is loaned in and $60.00 is pulled out to the safe.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), noSale(4), loan(5, 100), pull(6, 60), tillDeclared(80), dayClose()],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      check('Cash (calculated)', 80, total(day, 'Configured: CASH')),
      check('Cash over/short', 0, total(day, 'Configured: CASHO')),
    ],
  },
  {
    id: 'E2E-24',
    title: 'A day with no sales',
    story: 'The store traded nothing: the POS sends only the till total ($0.00) and Day Close.',
    transactions: () => [tillDeclared(0), dayClose()],
    control: { count: 0, total: 0 },
    verify: (day) => [
      check('Store day status', 'Closed', day.store_day.status),
      check('Open cases', NONE, openCases(day)),
      check('Cash (none calculated for an empty day)', 0, total(day, 'Configured: CASH') ?? 0),
    ],
  },
  {
    id: 'E2E-25',
    title: 'A sale split between cash and card',
    story: 'The $50.00 jacket is paid $20.00 in cash and $30.00 by card; the processor settles the $30.00.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket], { tenders: [{ amount: 20 }, { group: 'CCARD', typeId: '3000', amount: 30 }] }), ret(3, [tee()]), tillDeclared(50), tillDeclared(30, 'VISAP'), dayClose()],
    captures: [{ no: 2, amount: 30 }],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      check('Cash (calculated)', 50, total(day, 'Configured: CASH')),
      check('Cash over/short', 0, total(day, 'Configured: CASHO')),
    ],
  },
  // ---- Retail: customer orders, layaway and drop ship ----
  {
    id: 'E2E-26',
    title: 'A layaway is started with a deposit',
    story: 'A customer starts a layaway on a $50.00 jacket and pays the full amount in cash today.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [{ ...jacket, status: 'LIN' }]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    verify: (day) => [check('Open cases', NONE, openCases(day)), check('Cash (calculated)', 80, total(day, 'Configured: CASH'))],
  },
  {
    id: 'E2E-27',
    title: 'A customer order is taken',
    story: 'A customer orders a $50.00 jacket in store (status ORI) and pays today.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [{ ...jacket, status: 'ORI', reference1: 'ORD-1001' }]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    verify: (day) => [check('Open cases', NONE, openCases(day)), check('Cash (calculated)', 80, total(day, 'Configured: CASH'))],
  },
  {
    id: 'E2E-28',
    title: 'A drop-ship sale',
    story: 'A $50.00 jacket is sold and shipped to the customer directly by the supplier.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [{ ...jacket, dropShip: true }]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    verify: (day) => [check('Open cases', NONE, openCases(day)), check('Cash (calculated)', 80, total(day, 'Configured: CASH'))],
  },
  // ---- Totals and transaction natures ----
  {
    id: 'E2E-29',
    title: 'A mixed day: tax, a promotion, cash and card, a return, an exchange and till movements',
    story: 'Sale 1: two shirts and a tee with a $2.00 promotion, 10% tax ($4.80), $52.80 cash. Sale 2: a $50.00 jacket by card. A $10.00 cash return, a tee-for-tee exchange, $7.00 paid out and $3.00 paid in.',
    transactions: () => [
      sale(1, [{ code: 'QA-SHIRT', qty: 2, price: 20, tax: { rate: 10, amount: 4 } }, { code: 'QA-TEE', price: 10, discounts: [{ promotion: 'P1', type: 'PROMO', amount: 2 }], tax: { rate: 10, amount: 0.8 } }]),
      sale(2, [jacket], { tenders: [{ group: 'CCARD', typeId: '3000', amount: 50 }] }),
      ret(3, [tee()]), exchange(4, tee(), tee()), paidOut(5, 7), paidIn(6, 3),
      tillDeclared(38.8), tillDeclared(50, 'VISAP'), dayClose(),
    ],
    control: { count: 5, total: 92.8 },
    captures: [{ no: 2, amount: 50 }],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      ...totals(day, [
        ['SALES_POS', 112.8], ['RETURNS_POS', -20], ['OVRSHT_S', 92.8], ['TAX_POS', 4.8],
        ['TEND_CASH', 42.8], ['TEND_CARD', 50], ['CASH', 38.8], ['CASHO', 0], ['VISA', 50], ['VISAO', 0],
      ]),
    ],
  },
  {
    id: 'E2E-30',
    title: 'Every kind of register transaction in one day',
    story: 'Till open and close, sales, a return, an even exchange, an aborted sale, a sale that is post-voided, no-sale, a $100.00 loan, a $60.00 pull, $5.00 paid in and $3.00 paid out.',
    transactions: () => [
      tillOpen(1), sale(2, [shirt]), sale(3, [tee(2)]), sale(4, [jacket]), ret(5, [tee()]), exchange(6, tee(), tee()),
      aborted(7, [shirt]), postVoid(8, 4), noSale(9), loan(10, 100), pull(11, 60), paidIn(12, 5), paidOut(13, 3), tillClose(14),
      tillDeclared(32), dayClose(),
    ],
    control: { count: 5, total: 30 },
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      ...totals(day, [['SALES_POS', 50], ['RETURNS_POS', -20], ['OVRSHT_S', 30], ['TEND_CASH', 30], ['CASH', 32], ['CASHO', 0]]),
    ],
  },
  {
    id: 'E2E-31',
    title: 'A day where returns exceed sales',
    story: 'A $10.00 sale and returns of $30.00: the store gave back more than it took. The till holds -$20.00.',
    transactions: () => [sale(1, [tee()]), ret(2, [shirt]), ret(3, [tee()]), tillDeclared(-20), dayClose()],
    verify: (day) => [
      ...totals(day, [['SALES_POS', 10], ['RETURNS_POS', -30], ['OVRSHT_S', -20], ['CASH', -20]]),
    ],
  },
  {
    id: 'E2E-32',
    title: 'Two tax rates on one day',
    story: 'A $100.00 item taxed at 5% ($5.00) and a $100.00 item taxed at 10% ($10.00). The POS declares $15.00 of tax. Sales include tax, so they total $215.00.',
    transactions: () => [
      sale(1, [{ code: 'QA-SHIRT', price: 100, tax: { rate: 5, amount: 5 } }]),
      sale(2, [{ code: 'QA-JACKET', price: 100, tax: { rate: 10, amount: 10 } }]),
      tillDeclared(215), tillDeclared(15, 'SLSTAXACCO'), dayClose(),
    ],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      ...totals(day, [['SALES_POS', 215], ['TAX_POS', 15], ['SLSTAXACC', 15], ['CASH', 215], ['CASHO', 0]]),
    ],
  },
  {
    id: 'E2E-33',
    title: 'The POS declares less tax than was charged',
    story: 'Two sales carry $15.00 of tax but the POS declares only $3.00 of tax for the day.',
    transactions: () => [
      sale(1, [{ code: 'QA-SHIRT', price: 100, tax: { rate: 5, amount: 5 } }]),
      sale(2, [{ code: 'QA-JACKET', price: 100, tax: { rate: 10, amount: 10 } }]),
      tillDeclared(215), tillDeclared(3, 'SLSTAXACCO'), dayClose(),
    ],
    verify: (day) => [
      check('Open cases', ['Rule breach: Over/short SLSTAXACCO'], openCases(day)),
      ...totals(day, [['SLSTAXACC', 15], ['SLSTAXACCO', 12]]),
    ],
  },
  // ---- Registers, close and other retail situations ----
  {
    id: 'E2E-34',
    title: 'Two registers, each balanced to its own till',
    story: 'Register 001 sells $40.00 and the return and counts $30.00; register REG-1 sells the $50.00 jacket and counts $50.00. Both send Day Close.',
    transactions: () => [
      sale(1, [shirt, tee(2)]), ret(2, [tee()]), sale(1, [jacket], { register: 'REG-1' }),
      tillDeclared(30), tillDeclared(50, 'CASHP', 'REG-1'), dayClose(), { ...dayClose(), register: 'REG-1' },
    ],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      ...totals(day, [['CASH', 80], ['CASHO', 0]]),
    ],
  },
  {
    id: 'E2E-35',
    title: 'One register over and one short at the same store',
    story: 'Register 001 counts $35.00 against $30.00 (over $5.00) and register REG-1 counts $45.00 against $50.00 (short $5.00).',
    transactions: () => [
      sale(1, [shirt, tee(2)]), ret(2, [tee()]), sale(1, [jacket], { register: 'REG-1' }),
      tillDeclared(35), tillDeclared(45, 'CASHP', 'REG-1'), dayClose(), { ...dayClose(), register: 'REG-1' },
    ],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      ...totals(day, [['CASH', 80], ['CASHP', 80], ['CASHO', 0]]),
    ],
  },
  {
    id: 'E2E-36',
    title: 'The POS never sends Day Close',
    story: 'The business day is over and the sales have arrived, but the register never sent Day Close. The store day must stay open and tell the auditor what it is waiting for.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(80)],
    stayOpen: true,
    verify: (day) => [
      check('Store day is still open', true, day.store_day.status !== 'Closed'),
      check('Open cases', ['Store Day Not Ready'], openCases(day)),
      check('What it waits for', 'Required POS Day Close marker has not been received', day.readiness.source_boundary.detail),
    ],
  },
  {
    id: 'E2E-37',
    title: 'Two identical sales are both real sales',
    story: 'Transactions 2 and 3 are the same $50.00 jacket at the same minute, with different transaction numbers. Two customers can buy the same item, so both count.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), sale(3, [jacket]), ret(4, [tee()]), tillDeclared(130), dayClose()],
    verify: (day) => [
      check('Open cases', NONE, openCases(day)),
      ...totals(day, [['SALES_POS', 140], ['CASH', 130], ['CASHO', 0]]),
    ],
  },
  {
    id: 'E2E-38',
    title: 'A free item',
    story: 'A $0.00 promotional item is rung up with a paying item.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket, { code: 'QA-TEE', price: 0 }]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    verify: (day) => [check('Cash (calculated)', 80, total(day, 'Configured: CASH')), check('Open cases', NONE, openCases(day))],
  },
  {
    id: 'E2E-39',
    title: 'Day Close arrives late',
    story: 'The sales arrive without Day Close, so the day waits. Later the register sends the file again with Day Close and the day closes.',
    transactions: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(80)],
    stayOpen: true,
    later: () => [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()]), tillDeclared(80), dayClose()],
    settleAfterLate: true,
    verify: (day, first) => [
      check('Waiting before Day Close', true, first.store_day.status !== 'Closed'),
      check('Store day after Day Close', 'Closed', day.store_day.status),
      check('Open cases', NONE, openCases(day)),
    ],
  },
  // ---- Additional transaction integrity cases ----
  {
    id: 'E2E-41',
    title: 'A sale arrives without a tender record',
    story: 'The register sends a $50 sale with its item line but no payment tender.',
    transactions: () => [sale(1, [shirt, tee(2)]), { ...sale(2, [jacket]), tenders: [] }, ret(3, [tee()]), tillDeclared(30), dayClose()],
    verify: (day) => [
      check('Open cases include missing tender', true, openCases(day).includes('Missing Tender')),
    ],
  },
  {
    id: 'E2E-43',
    title: 'A sale uses an unknown tender type',
    story: 'A $50 jacket sale is tendered with a POS tender code that is absent from the active tender catalog.',
    transactions: () => [
      sale(1, [shirt, tee(2)]),
      sale(2, [jacket], { tenders: [{ group: 'OTHER', typeId: '9999', amount: 50 }] }),
      ret(3, [tee()]), tillDeclared(30), dayClose(),
    ],
    verify: (day) => [
      check('Open cases include unknown tender', true, openCases(day).includes('Unknown Tender Type')),
    ],
  },
];

// Additional clean-day business variations. These keep each receipt shape distinct while
// asserting the same essential control: tendered sales and declared till balance reconcile.
const additionalCleanDays = [
  ['A basket with three merchandise lines', [sale(1, [shirt, tee(2), jacket]), tillDeclared(90), dayClose()], 90],
  ['Four of the same item in one sale', [sale(1, [tee(4)]), tillDeclared(40), dayClose()], 40],
  ['Two returns against separate original sales', [sale(1, [shirt]), sale(2, [jacket]), ret(3, [shirt], { original: 1, originalRegister: '001' }), ret(4, [jacket], { original: 2, originalRegister: '001' }), tillDeclared(0), dayClose()], 0],
  ['A return followed by a replacement purchase', [sale(1, [shirt]), ret(2, [shirt], { original: 1, originalRegister: '001' }), sale(3, [jacket]), tillDeclared(50), dayClose()], 50],
  ['A reasoned paid out with a balanced till', [sale(1, [jacket]), paidOut(2, 10, 'DELIVERY'), tillDeclared(40), dayClose()], 40],
  ['Two paid outs for separate store expenses', [sale(1, [jacket]), paidOut(2, 5, 'SUPPLIES'), paidOut(3, 7, 'DELIVERY'), tillDeclared(38), dayClose()], 38],
  ['Two paid ins for separate cash receipts', [sale(1, [shirt]), paidIn(2, 5, 'FLOAT'), paidIn(3, 7, 'MISC'), tillDeclared(32), dayClose()], 32],
  ['A register loan and pull with no merchandise sale', [loan(1, 50), pull(2, 50), tillDeclared(0), dayClose()], 0],
  ['A till opens and closes around a sale', [tillOpen(1), sale(2, [shirt]), tillClose(3), tillDeclared(20), dayClose()], 20],
  ['A post void is followed by a corrected sale', [sale(1, [jacket]), postVoid(2, 1), sale(3, [shirt]), tillDeclared(20), dayClose()], 20],
  ['An aborted transaction is followed by a completed sale', [aborted(1, [jacket]), sale(2, [shirt]), tillDeclared(20), dayClose()], 20],
  ['A card sale and a cash sale settle separately', [sale(1, [shirt]), sale(2, [jacket], { tenders: [{ group: 'CCARD', typeId: '3000', amount: 50 }] }), tillDeclared(20), tillDeclared(50, 'VISAP'), dayClose()], 20],
    ['A cash sale of two tees and one linked unit return', [sale(1, [tee(2)]), ret(2, [tee()], { original: 1, originalRegister: '001' }), tillDeclared(10), dayClose()], 10],
  ['A discounted shirt and full price jacket', [sale(1, [{ ...shirt, discounts: [{ promotion: 'PROM2', type: 'PROMO', amount: 2 }] }]), sale(2, [jacket]), tillDeclared(68), dayClose()], 68],
  ['A taxable item and an untaxed item', [sale(1, [{ ...shirt, tax: { rate: 5, amount: 1 } }, tee()]), tillDeclared(31), dayClose()], 31],
  ['Two taxed items in one receipt', [sale(1, [{ ...shirt, tax: { rate: 5, amount: 1 } }, { ...jacket, tax: { rate: 5, amount: 2.5 } }]), tillDeclared(73.5), dayClose()], 73.5],
  ['A single item sale by the secondary register', [sale(1, [jacket], { register: 'REG-1' }), tillDeclared(50, 'CASHP', 'REG-1'), { ...dayClose(), register: 'REG-1' }], 50],
  ['Two registers each send a sale and close marker', [sale(1, [shirt]), sale(1, [jacket], { register: 'REG-1' }), tillDeclared(20), tillDeclared(50, 'CASHP', 'REG-1'), dayClose(), { ...dayClose(), register: 'REG-1' }], 70],
    ['A return is followed by paid-in float', [sale(1, [shirt, tee(2)]), ret(2, [tee()], { original: 1, originalRegister: '001' }), paidIn(3, 5, 'FLOAT'), tillDeclared(35), dayClose()], 35],
    ['A mixed basket with two separate promotion discounts', [sale(1, [{ ...shirt, discounts: [{ promotion: 'PROM3', type: 'PROMO', amount: 2 }] }, { ...tee(), discounts: [{ promotion: 'PROM4', type: 'PROMO', amount: 1 }] }, jacket]), tillDeclared(77), dayClose()], 77],
];

for (const [index, [title, transactions, cash]] of additionalCleanDays.entries()) {
  const id = `E2E-${String(index + 44).padStart(2, '0')}`;
  scenarios.push({
    id,
    title,
    story: `${title}; the expected calculated cash is $${cash.toFixed(2)}, with the POS Day Close present.`,
    transactions: () => transactions,
    ...(id === 'E2E-55' ? { captures: [{ no: 2, amount: 50 }] } : {}),
    verify: (day) => [
      check('Cash (calculated)', cash, total(day, 'Configured: CASH') ?? 0),
      check('Open cases', NONE, openCases(day)),
    ],
  });
}

const merchandiseDays = [
  ['One shirt and one tee in a receipt', [sale(1, [shirt, tee()]), tillDeclared(30), dayClose()], 30],
  ['Three shirts in a single receipt', [sale(1, [{ ...shirt, qty: 3 }]), tillDeclared(60), dayClose()], 60],
  ['Five tees in one receipt', [sale(1, [tee(5)]), tillDeclared(50), dayClose()], 50],
  ['Two jackets in a single receipt', [sale(1, [{ ...jacket, qty: 2 }]), tillDeclared(100), dayClose()], 100],
  ['Two transactions with the same merchandise item', [sale(1, [shirt]), sale(2, [shirt]), tillDeclared(40), dayClose()], 40],
  ['Three separate tee transactions', [sale(1, [tee()]), sale(2, [tee()]), sale(3, [tee()]), tillDeclared(30), dayClose()], 30],
  ['A jacket and two shirts in separate transactions', [sale(1, [jacket]), sale(2, [{ ...shirt, qty: 2 }]), tillDeclared(90), dayClose()], 90],
  ['Two items and a linked tee return', [sale(1, [shirt, tee(2)]), ret(2, [tee()], { original: 1, originalRegister: '001' }), tillDeclared(30), dayClose()], 30],
  ['A linked full jacket return with another sale retained', [sale(1, [jacket]), sale(2, [shirt]), ret(3, [jacket], { original: 1, originalRegister: '001' }), tillDeclared(20), dayClose()], 20],
  ['A linked return from the second sale', [sale(1, [shirt]), sale(2, [jacket]), ret(3, [jacket], { original: 2, originalRegister: '001' }), tillDeclared(20), dayClose()], 20],
  ['A linked return and two completed sales', [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()], { original: 1, originalRegister: '001' }), tillDeclared(80), dayClose()], 80],
  ['A return of one unit from a two-unit tee purchase', [sale(1, [tee(2)]), ret(2, [tee()], { original: 1, originalRegister: '001' }), tillDeclared(10), dayClose()], 10],
  ['A return of one shirt after two different sales', [sale(1, [shirt]), sale(2, [jacket]), ret(3, [shirt], { original: 1, originalRegister: '001' }), tillDeclared(50), dayClose()], 50],
  ['A jacket purchase followed by a tee purchase and return', [sale(1, [jacket]), sale(2, [tee(2)]), ret(3, [tee()], { original: 2, originalRegister: '001' }), tillDeclared(60), dayClose()], 60],
  ['A three-line basket with one linked return', [sale(1, [shirt, tee(2), jacket]), ret(2, [shirt], { original: 1, originalRegister: '001' }), tillDeclared(70), dayClose()], 70],
  ['Two tees and a shirt followed by a partial return', [sale(1, [shirt, tee(2)]), ret(2, [tee()], { original: 1, originalRegister: '001' }), sale(3, [jacket]), tillDeclared(80), dayClose()], 80],
  ['A jacket and tee returned from separate receipts', [sale(1, [jacket]), sale(2, [tee()]), ret(3, [jacket], { original: 1, originalRegister: '001' }), tillDeclared(10), dayClose()], 10],
  ['Two jacket receipts with one fully returned', [sale(1, [jacket]), sale(2, [jacket]), ret(3, [jacket], { original: 1, originalRegister: '001' }), tillDeclared(50), dayClose()], 50],
  ['A shirt purchase and a partial multi-item return', [sale(1, [shirt, tee(2)]), sale(2, [jacket]), ret(3, [tee()], { original: 1, originalRegister: '001' }), tillDeclared(80), dayClose()], 80],
  ['Two-item purchase with a linked return and replacement', [sale(1, [shirt]), ret(2, [shirt], { original: 1, originalRegister: '001' }), sale(3, [tee(2)]), tillDeclared(20), dayClose()], 20],
];

for (const [index, [title, transactions, cash]] of merchandiseDays.entries()) {
  const id = `E2E-${String(index + 64).padStart(2, '0')}`;
  scenarios.push({
    id,
    title,
    story: `${title}; the POS sends the receipt details and Day Close, and the till declares $${cash.toFixed(2)}.`,
    transactions: () => transactions,
    verify: (day) => [
      check('Store day status', 'Closed', day.store_day.status),
      check('Cash (calculated)', cash, total(day, 'Configured: CASH')),
      check('Open cases', NONE, openCases(day)),
    ],
  });
}

scenarios.push(
  {
    id: 'E2E-84',
    title: 'A card payment is captured for less than the POS tender',
    story: 'The POS records a $50 card tender, but the processor capture is only $49.',
    transactions: () => [sale(1, [jacket], { tenders: [{ group: 'CCARD', typeId: '3000', amount: 50 }] }), tillDeclared(0), tillDeclared(50, 'VISAP'), dayClose()],
    captures: [{ no: 1, amount: 49 }],
    verify: (day) => [check('Open cases include amount mismatch', true, openCases(day).includes('Amount Mismatch'))],
  },
  {
    id: 'E2E-85',
    title: 'A card payment has no processor capture',
    story: 'The POS records a $50 card tender, but no processor capture arrives for the payment reference.',
    transactions: () => [sale(1, [jacket], { tenders: [{ group: 'CCARD', typeId: '3000', amount: 50 }] }), tillDeclared(0), tillDeclared(50, 'VISAP'), dayClose()],
    verify: (day) => [check('Open cases include unmatched sale', true, openCases(day).includes('Unmatched Sale'))],
  },
  {
    id: 'E2E-86',
    title: 'A card payment is captured for more than the POS tender',
    story: 'The POS records a $50 card tender, but the processor capture is $51.',
    transactions: () => [sale(1, [jacket], { tenders: [{ group: 'CCARD', typeId: '3000', amount: 50 }] }), tillDeclared(0), tillDeclared(50, 'VISAP'), dayClose()],
    captures: [{ no: 1, amount: 51 }],
    verify: (day) => [check('Open cases include amount mismatch', true, openCases(day).includes('Amount Mismatch'))],
  },
  {
    id: 'E2E-87',
    title: 'POS control total is greater than the received sales',
    story: 'All three sales and returns arrive, but the POS declares $90 instead of the $80 recorded in the journal.',
    transactions: () => standardDay(),
    control: { count: 3, total: 90 },
    verify: (day) => [check('Open cases include balancing variance', true, openCases(day).includes('Balancing Variance'))],
  },
  {
    id: 'E2E-88',
    title: 'POS control total is less than the received sales',
    story: 'All three sales and returns arrive, but the POS declares $70 instead of the $80 recorded in the journal.',
    transactions: () => standardDay(),
    control: { count: 3, total: 70 },
    verify: (day) => [check('Open cases include balancing variance', true, openCases(day).includes('Balancing Variance'))],
  },
);

