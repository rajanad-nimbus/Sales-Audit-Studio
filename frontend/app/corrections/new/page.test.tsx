import { act, cleanup, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import NewCorrectionPage from '@/app/corrections/new/page';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';
import type { Routes } from '@/test/utils';

const TX = '11111111-1111-4111-8111-111111111111';
const requestedQuery = vi.hoisted(() => ({ current: '' }));
const testRouter = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  back: vi.fn(),
  refresh: vi.fn(),
}));
vi.mock('next/navigation', () => ({
  useRouter: () => testRouter,
  usePathname: () => '/corrections/new',
  useSearchParams: () => new URLSearchParams(requestedQuery.current),
}));
const detailPath = `/api/transaction-adjustments/transactions/${TX}`;
const tx = {
  id: TX,
  business_date: '2026-10-01',
  transaction_type: 'Sale',
  signed_amount: '10.00',
  currency: 'USD',
  store_id: 'S1',
  tender_type: 'Cash',
  payment_reference: 'PAY-1',
  customer_id: 'C-1',
  customer_identification_type: 'Loyalty',
  cashier_id: 'E-1',
  salesperson_id: 'E-2',
  customer_attributes: { loyalty_tier: 'Gold' },
  customer_details: {
    name: 'Tom',
    work_phone: '716-298-1822',
    home_phone: '517-324-3585',
    email: 'tom@example.test',
    birthdate: '1978-09-15',
    address_line_1: '1246 Everett Avenue',
  },
  user_references: { reference_1: 'REF-1' },
  paid_out_details: { vendor_number: 'V-1' },
  reconciliation_status: 'Balanced',
};
const base: Routes = {
  'GET /api/transaction-adjustments/transactions/facets': {
    stores: ['S1'],
    tenders: ['Cash', 'Card'],
    transaction_types: ['Sale', 'Return', 'Refund'],
  },
  'GET /api/tender-types': {
    items: [
      { code: 'Cash', name: 'Cash', active: true, tender_group: 'Cash' },
      { code: 'Card', name: 'Card', active: true, tender_group: 'Card' },
    ],
  },
  [`GET /api/transactions/${TX}/tender-lines`]: { items: [] },
  [`GET /api/transactions/${TX}/item-lines`]: { items: [] },
  [`GET /api/transactions/${TX}/tax-lines`]: { items: [] },
  'GET /api/system-options/default-chain': { chain_id: 'CHAIN-7' },
  'GET /api/transaction-adjustments/stores/S1/context': {
    store_id: 'S1',
    business_date: '2026-10-01',
    chain_id: 'CHAIN-7',
    banner_id: '1001',
  },
  [`GET ${detailPath}`]: tx,
  'GET /api/transaction-adjustments/items/search': [],
  'GET /api/stores': ['S1'],
};
const open = async (routes: Routes = {}, query = `?transaction_id=${TX}`) => {
  requestedQuery.current = query.startsWith('?') ? query.slice(1) : query;
  window.history.replaceState(null, '', `/corrections/new${query}`);
  await renderAs(<NewCorrectionPage />, ME('finance'), {
    ...base,
    ...routes,
  });
  await screen.findByRole('heading', { name: 'New correction' });
  const caseId = new URLSearchParams(query).get('case_id');
  await screen.findByRole('link', {
    name: caseId ? '← Back to case' : '← All corrections',
  });
};

it('blocks read-only users from the direct proposal route without loading correction data', async () => {
  await renderAs(<NewCorrectionPage />, ME('viewer'), {});

  expect(
    await screen.findByText(/This account has read-only access/)
  ).toBeVisible();
  expect(screen.getByRole('link', { name: '← All corrections' })).toHaveAttribute(
    'href',
    '/corrections'
  );
  expect(screen.queryByRole('heading', { name: 'New correction' })).not.toBeInTheDocument();
  expect(calls('get', '/api/transaction-adjustments/transactions/facets')).toHaveLength(0);
  expect(calls('get', '/api/system-options/default-chain')).toHaveLength(0);
  expect(calls('post', '/api/transaction-adjustments')).toHaveLength(0);
});

it('keeps the correction type chooser concise while preserving evidence requirements', async () => {
  await open();

  expect(
    screen.getByText('Propose an evidence-backed correction. The source record stays unchanged.')
  ).toBeInTheDocument();
  const productCorrection = screen.getByRole('button', { name: 'Product code' });
  const correctionTypes = screen.getByRole('group', { name: 'Correction type' });
  expect(correctionTypes.querySelectorAll('button')).toHaveLength(21);
  expect(correctionTypes).toHaveClass('corr-kind-grid');
  expect(productCorrection).toHaveAttribute('aria-describedby', 'correction-kind-help-Item');
  expect(productCorrection).toHaveAttribute(
    'title',
    'Replace a Product code using receipt or source evidence.'
  );
  expect(screen.getByText('Replace a Product code using receipt or source evidence.')).toHaveClass(
    'sr-only'
  );
  expect(screen.getByRole('button', { name: 'Delete transaction' })).toHaveAttribute(
    'aria-describedby',
    'correction-kind-help-DeleteTransaction'
  );
});

it('carries the Shopify revision source record into the correction rationale', async () => {
  await open({}, `?transaction_id=${TX}&source_record_id=revision-record-1`);
  expect(field('Evidence and rationale')).toHaveValue(
    'Shopify financial revision review; quarantined source record: revision-record-1. '
  );
});

it('shows the exact proposed values in the correction summary without expanding a panel', async () => {
  await open({}, `?kind=Amount&transaction_id=${TX}`);
  await userEvent.clear(field('Adjustment amount'));
  await userEvent.type(field('Adjustment amount'), '-3.50');

  const submittedValues = await screen.findByRole('region', {
    name: 'Values that will be submitted',
  });
  expect(submittedValues).toHaveTextContent('Amount delta');
  expect(submittedValues).toHaveTextContent('-3.5');
});

it('prefills a missing transaction correction from a Store Day sequence gap', async () => {
  await open(
    {},
    '?kind=MissingTransaction&store=S1&date=2026-10-01&register=R1&transaction_number=4'
  );

  expect(field('Store')).toHaveValue('S1');
  expect(field('Business date')).toHaveValue('2026-10-01');
  expect(field('Register')).toHaveValue('R1');
  expect(field('Missing transaction number')).toHaveValue('4');
});

it('returns to its originating case after a Product correction proposal', async () => {
  const caseId = 'acdf4586-e206-4da0-b64c-efbb1f5dec3b';
  testRouter.push.mockClear();
  await open(
    {
      [`GET /api/transactions/${TX}/item-lines`]: {
        items: [{ line_no: 1, item_code: 'UNKNOWN', description: null }],
      },
      'GET /api/transaction-adjustments/items/search': {
        items: [{ code: 'SKU-17', name: 'Confirmed Product' }],
      },
      'POST /api/transaction-adjustments': { id: 'item-correction' },
    },
    `?kind=Item&transaction_id=${TX}&case_id=${caseId}`
  );

  expect(screen.getByRole('link', { name: '← Back to case' })).toHaveAttribute(
    'href',
    `/cases/${caseId}`
  );
  await userEvent.type(screen.getByRole('combobox', { name: 'Replacement Product' }), 'SKU-17');
  await userEvent.click(await screen.findByRole('option', { name: 'SKU-17 · Confirmed Product' }));
  await submit();

  expect(testRouter.push).toHaveBeenCalledWith(`/cases/${caseId}`);
});

it('submits the exact Shopify revision source with the correction proposal', async () => {
  await open(
    { 'POST /api/transaction-adjustments': { id: 'revision-adjustment' } },
    `?transaction_id=${TX}&source_record_id=revision-record-1`
  );
  await userEvent.clear(field('Adjustment amount'));
  await userEvent.type(field('Adjustment amount'), '-10.00');
  const payload = await submit();
  expect(payload).toMatchObject({
    transaction_id: TX,
    source_record_id: 'revision-record-1',
    adjustment_type: 'Amount',
    proposed_values: { amount_delta: -10 },
  });
});

it('allows Sales Auditors to prepare correction proposals', async () => {
  requestedQuery.current = `transaction_id=${TX}`;
  window.history.replaceState(null, '', `/corrections/new?transaction_id=${TX}`);
  await renderAs(<NewCorrectionPage />, ME('analyst'), base);
  expect(await screen.findByRole('heading', { name: 'New correction' })).toBeInTheDocument();
  expect(calls('get', '/api/transaction-adjustments/transactions/facets')).toHaveLength(1);
});
const kindTitle = (kind: string) =>
  ({
    Amount: 'Amount',
    Tender: 'Tender',
    TenderAmount: 'Tender amount',
    TenderAddition: 'Add tender',
    Tax: 'Tax',
    TaxDetail: 'Tax detail',
    TaxLine: 'Line tax',
    Discount: 'Discount',
    Reference: 'Reference',
    Item: 'Product code',
    ItemDetails: 'Item details',
    ItemAddition: 'Add item',
    Customer: 'Customer',
    Employee: 'Employee details',
    CustomerAttribute: 'Customer attribute',
    UserReference: 'Retailer reference',
    DetailReference: 'Item or tender reference',
    ItemQuantity: 'Item quantity',
    PaidOutDetail: 'Paid-out details',
    MissingTransaction: 'Missing transaction',
  })[kind] ?? kind;
const selectKind = async (kind: string) => {
  const tile = screen
    .getAllByRole('button')
    .find((button) => button.querySelector('b')?.textContent === kindTitle(kind));
  if (!tile) throw new Error(`Correction tile not found: ${kind}`);
  await userEvent.click(tile);
};
const field = (name: string) => {
  const label = screen.getAllByText(name, { selector: 'label' }).at(-1)!;
  const control = label.querySelector('input, select, textarea');
  if (!control) throw new Error(`Control not found for ${name}`);
  return control as HTMLInputElement;
};
const submit = async () => {
  await userEvent.type(field('Evidence and rationale'), 'Receipt evidence');
  await userEvent.click(screen.getByRole('button', { name: 'Submit for Finance review' }));
  await waitFor(() => expect(calls('post', '/api/transaction-adjustments')).toHaveLength(1));
  return calls('post', '/api/transaction-adjustments')[0][1] as Record<string, any>;
};
const check = (name: string) => screen.getByText(name).closest('label')!.querySelector('input')!;

beforeEach(() => window.history.replaceState(null, '', '/'));

describe('New correction: proposal payloads', () => {
  it('loads a pasted transaction ID before enabling a delete proposal', async () => {
    await open({ 'POST /api/transaction-adjustments': { id: 'delete-1', status: 'Proposed' } }, '');
    await userEvent.click(screen.getByRole('button', { name: /Delete transaction/ }));
    await userEvent.click(screen.getByText('Already have the ID? Paste it'));
    await userEvent.type(screen.getByPlaceholderText('Paste an ID'), TX);
    await waitFor(() => expect(calls('get', detailPath).length).toBeGreaterThan(0));
    await userEvent.type(field('Evidence and rationale'), 'Duplicate receipt verified');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeEnabled();
  });
  it('submits a whole-transaction deletion proposal with explicit confirmation and evidence', async () => {
    await open(
      {
        'GET /api/transaction-adjustments/transactions/search': [tx],
        'POST /api/transaction-adjustments': { id: 'delete-1', status: 'Proposed' },
      },
      ''
    );
    await userEvent.type(screen.getByRole('textbox', { name: 'Search transactions' }), 'PAY-1');
    await userEvent.click(screen.getByRole('button', { name: 'Search' }));
    await userEvent.click(await screen.findByText('PAY-1'));
    await userEvent.click(screen.getByRole('button', { name: /Delete transaction/ }));
    expect(
      screen.getByText(/Finance approval removes this transaction from current audit calculations/)
    ).toBeInTheDocument();
    expect(screen.getByText('S1 · 2026-10-01')).toBeInTheDocument();
    await userEvent.type(field('Evidence and rationale'), 'Duplicate receipt verified');
    const submitButton = screen.getByRole('button', { name: 'Submit for Finance review' });
    expect(submitButton).toBeEnabled();
    await userEvent.click(submitButton);
    await waitFor(() => expect(calls('post', '/api/transaction-adjustments')).toHaveLength(1));
    expect(calls('post', '/api/transaction-adjustments')[0][1]).toMatchObject({
      transaction_id: TX,
      adjustment_type: 'DeleteTransaction',
      proposed_values: { confirmation: 'DELETE' },
      rationale: 'Duplicate receipt verified',
    });
  });

  it('blocks an item addition when the selected receipt cannot be loaded', async () => {
    await open(
      { [`GET ${detailPath}`]: new Error('unavailable') },
      `?kind=ItemAddition&transaction_id=${TX}`
    );
    await userEvent.type(field('Item code'), 'SKU-1');
    await userEvent.type(field('Unit price'), '10.00');
    await userEvent.type(field('Evidence and rationale'), 'Receipt evidence');
    expect(await screen.findByText('Transaction details could not be loaded.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();
    expect(calls('post', '/api/transaction-adjustments')).toHaveLength(0);
  });
  it('blocks an item addition until current detail loads, then offers a retry', async () => {
    let attempts = 0;
    await open(
      {
        [`GET /api/transactions/${TX}/item-lines`]: () =>
          ++attempts === 1
            ? apiFailure('Item detail lookup failed')
            : {
                items: [
                  {
                    line_no: 1,
                    item_code: 'SKU-1',
                    quantity: '1',
                    unit_price: '8.00',
                    tax_amount: '0.00',
                  },
                ],
              },
      },
      `?kind=ItemAddition&transaction_id=${TX}`
    );
    await screen.findByText('Item detail lookup failed');
    await userEvent.type(field('Item code'), 'SKU-2');
    await userEvent.type(field('Unit price'), '2.00');
    await userEvent.type(field('Evidence and rationale'), 'Receipt evidence');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Retry item detail lookup' }));
    await waitFor(() => expect(attempts).toBe(2));
    expect(
      await screen.findByRole('region', { name: 'Item addition impact preview' })
    ).toHaveTextContent('Item detail lines1 → 2');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeEnabled();
  });
  it.each([
    ['ItemAddition', 'Item code'],
    ['TenderAddition', 'Tender amount'],
  ])('restores %s and its transaction from a detail link', async (kind, label) => {
    await open({}, `?kind=${kind}&transaction_id=${TX}`);
    await waitFor(() => expect(field(label)).toBeInTheDocument());
    await waitFor(() => expect(calls('get', detailPath)).toHaveLength(1));
  });
  it('requires and submits a tax summary treatment for a taxed item', async () => {
    await open({
      'POST /api/transaction-adjustments': { id: 'new' },
      [`GET /api/transactions/${TX}/tax-lines`]: {
        items: [
          {
            id: 'tax-1',
            tax_code: 'TAX',
            tax_name: 'Sales tax',
            rate: '0.1000',
            taxable_amount: '10.00',
            tax_amount: '1.00',
          },
        ],
      },
    });
    await selectKind('ItemAddition');
    await userEvent.type(field('Item code'), 'SKU-1');
    await userEvent.type(field('Unit price'), '10.00');
    await userEvent.type(field('Tax code'), 'TAX');
    await userEvent.clear(field('Tax rate (%)'));
    await userEvent.type(field('Tax rate (%)'), '10');
    await userEvent.type(field('Evidence and rationale'), 'Receipt evidence');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();
    await userEvent.selectOptions(field('Tax summary treatment'), 'included');
    expect(await screen.findByText(/Matching tax summary row verified/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Submit for Finance review' }));
    await waitFor(() => expect(calls('post', '/api/transaction-adjustments')).toHaveLength(1));
    expect(calls('post', '/api/transaction-adjustments')[0][1]).toMatchObject({
      proposed_values: { tax_code: 'TAX', tax_rate: '0.1', tax_summary_treatment: 'included' },
    });
  });
  it('blocks “included” tax treatment when no matching summary row exists', async () => {
    await open({}, `?kind=ItemAddition&transaction_id=${TX}`);
    await userEvent.type(field('Item code'), 'SKU-1');
    await userEvent.type(field('Unit price'), '10.00');
    await userEvent.type(field('Tax code'), 'TAX');
    await userEvent.clear(field('Tax rate (%)'));
    await userEvent.type(field('Tax rate (%)'), '10');
    await userEvent.type(field('Evidence and rationale'), 'Receipt evidence');
    await userEvent.selectOptions(field('Tax summary treatment'), 'included');
    expect(
      await screen.findByText(/No tax summary row matches this code and rate/)
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();

    await userEvent.selectOptions(field('Tax summary treatment'), 'add');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeEnabled();
  });
  it('does not require a tax summary match after the proposed tax rate becomes zero', async () => {
    await open({}, `?kind=ItemAddition&transaction_id=${TX}`);
    await userEvent.type(field('Item code'), 'SKU-1');
    await userEvent.type(field('Unit price'), '10.00');
    await userEvent.type(field('Tax code'), 'TAX');
    await userEvent.clear(field('Tax rate (%)'));
    await userEvent.type(field('Tax rate (%)'), '10');
    await userEvent.type(field('Evidence and rationale'), 'Receipt confirms non-taxable sale');
    await userEvent.selectOptions(field('Tax summary treatment'), 'included');
    await screen.findByText(/No tax summary row matches this code and rate/);
    await userEvent.clear(field('Tax rate (%)'));
    await userEvent.type(field('Tax rate (%)'), '0');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeEnabled();
  });
  it('proposes a missing item on an existing transaction', async () => {
    await open({ 'POST /api/transaction-adjustments': { id: 'new' } });
    await selectKind('ItemAddition');
    await userEvent.type(field('Item code'), 'SKU-1');
    await userEvent.type(field('Unit price'), '10.00');
    await userEvent.type(field('Description'), 'Weighted coffee');
    await userEvent.type(field('Item type'), 'FOOD');
    await userEvent.type(field('Department'), 'FUEL');
    await userEvent.selectOptions(field('Item status'), 'Sale');
    await userEvent.type(field('Selling UOM'), 'KG');
    await userEvent.type(field('UOM quantity'), '0.500');
    const impactPreview = screen.getByRole('region', { name: 'Item addition impact preview' });
    expect(impactPreview).toHaveTextContent('Transaction amount$10.00 → $10.00 · unchanged');
    expect(impactPreview).toHaveTextContent('Item detail lines0 → 1');
    expect(impactPreview).toHaveTextContent('Item gross subtotal$0.00 → $10.00');
    expect(impactPreview).toHaveTextContent('Added line tax$0.00 · no tax');
    const payload = await submit();
    expect(payload).toMatchObject({
      transaction_id: TX,
      adjustment_type: 'ItemAddition',
      proposed_values: {
        item_code: 'SKU-1',
        quantity: '1',
        unit_price: '10.00',
        tax_rate: '0',
        description: 'Weighted coffee',
        source_attributes: {
          item_type: 'FOOD',
          department: 'FUEL',
          item_status: 'Sale',
          selling_uom: 'KG',
          uom_quantity: 0.5,
        },
      },
    });
  });
  it('shows the signed added item and tax for a return and blocks fractional-cent tax', async () => {
    await open(
      {
        [`GET ${detailPath}`]: {
          ...tx,
          transaction_type: 'Return',
          signed_amount: '-10.00',
        },
      },
      `?kind=ItemAddition&transaction_id=${TX}`
    );
    await userEvent.type(field('Item code'), 'SKU-RETURN');
    await userEvent.clear(field('Unit price'));
    await userEvent.type(field('Unit price'), '10.00');
    await userEvent.clear(field('Tax rate (%)'));
    await userEvent.type(field('Tax rate (%)'), '10');
    await userEvent.selectOptions(field('Tax summary treatment'), 'add');
    const impactPreview = screen.getByRole('region', { name: 'Item addition impact preview' });
    expect(impactPreview).toHaveTextContent('Added item lineSKU-RETURN · 1 × $10.00 = -$10.00');
    expect(impactPreview).toHaveTextContent('Added line tax-$1.00 · add to tax summary');

    await userEvent.clear(field('Unit price'));
    await userEvent.type(field('Unit price'), '0.05');
    await expect(screen.findByText(/fraction of a cent/)).resolves.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();
  });
  it('blocks an item quantity and price whose extended gross contains a fractional cent', async () => {
    await open({}, `?kind=ItemAddition&transaction_id=${TX}`);
    await userEvent.type(field('Item code'), 'SKU-WEIGHTED');
    await userEvent.clear(field('Quantity'));
    await userEvent.type(field('Quantity'), '0.333');
    await userEvent.type(field('Unit price'), '1.00');
    await userEvent.type(field('Evidence and rationale'), 'Receipt confirms weighted quantity');

    expect(await screen.findByText(/fraction of a cent/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();
  });
  it('proposes reviewed changes to an existing item price, return reason, and order details', async () => {
    await open({
      'POST /api/transaction-adjustments': { id: 'new' },
      [`GET /api/transactions/${TX}/item-lines`]: {
        items: [
          {
            line_no: 1,
            item_code: 'SKU-1',
            description: 'Blue shirt',
            quantity: '2.000',
            unit_price: '10.00',
            original_unit_price: null,
            price_override_reason: null,
            return_reason: null,
            source_attributes: { department: '12', sales_type: 'Delivery' },
            tax_code: 'VAT',
            tax_rate: '0.10',
            tax_amount: '2.00',
          },
        ],
      },
    });
    await selectKind('ItemDetails');
    await waitFor(() => expect(field('New unit price')).toHaveValue(10));
    await userEvent.clear(field('New unit price'));
    await userEvent.type(field('New unit price'), '12.50');
    await userEvent.type(field('Original unit price'), '15.00');
    await userEvent.type(field('Price override reason'), 'Shelf label mismatch');
    await userEvent.type(field('Return reason code'), 'Wrong size');
    await userEvent.type(field('Customer order number'), 'CO-12');
    await userEvent.clear(field('Sales type'));
    await userEvent.type(field('Sales type'), 'Pickup');
    await userEvent.selectOptions(field('Return without inventory'), 'true');

    const payload = await submit();
    expect(payload).toMatchObject({
      transaction_id: TX,
      adjustment_type: 'ItemDetails',
      proposed_values: {
        line_no: 1,
        fields: {
          unit_price: '12.5',
          original_unit_price: '15',
          price_override_reason: 'Shelf label mismatch',
          return_reason: 'Wrong size',
          source_attributes: {
            customer_order_no: 'CO-12',
            sales_type: 'Pickup',
            return_without_inventory: true,
          },
        },
      },
    });
  });
  it('proposes a missing tender on an existing transaction', async () => {
    await open({ 'POST /api/transaction-adjustments': { id: 'new' } });
    await selectKind('TenderAddition');
    await userEvent.selectOptions(field('Tender type group'), 'Cash');
    await userEvent.selectOptions(field('Tender type'), 'Cash');
    await userEvent.clear(field('Tender amount'));
    await userEvent.type(field('Tender amount'), '10.00');
    const balancePreview = screen.getByRole('region', { name: 'Tender balance preview' });
    expect(balancePreview).toHaveTextContent('Transaction total$10.00');
    expect(balancePreview).toHaveTextContent('Existing tenders$0.00');
    expect(balancePreview).toHaveTextContent('Proposed tender$10.00');
    expect(balancePreview).toHaveTextContent('Balanced after proposed tender.');
    await userEvent.selectOptions(field('Client tender code'), 'CASH');
    await userEvent.type(field('Tender reference'), 'TENDER-123');
    await userEvent.selectOptions(field('Tender type group'), 'Card');
    await userEvent.selectOptions(field('Tender type'), 'Card');
    await userEvent.type(field('Authorization No.'), 'AUTH-7');
    await userEvent.type(field('Authorization Source'), 'Electronic');
    await userEvent.type(field('Verification Type'), 'PIN Entered');
    await userEvent.type(field('Mode of Entry'), 'Magnetic Stripe One Read');
    await userEvent.type(field('Special Condition'), 'Electronic-secured');
    const payload = await submit();
    expect(payload).toMatchObject({
      transaction_id: TX,
      adjustment_type: 'TenderAddition',
      proposed_values: {
        tender_type: 'Card',
        amount: '10.00',
        client_tender_code: 'CASH',
        reference: 'TENDER-123',
        authorization: 'AUTH-7',
        source_attributes: {
          authorization_source: 'Electronic',
          verification_type: 'PIN Entered',
          mode_of_entry: 'Magnetic Stripe One Read',
          special_condition: 'Electronic-secured',
        },
      },
    });
  });
  it('requires a successful tender lookup before proposing and retries a failed lookup', async () => {
    let attempts = 0;
    await open(
      {
        [`GET /api/transactions/${TX}/tender-lines`]: () =>
          ++attempts === 1
            ? apiFailure('Tender lookup failed')
            : { items: [{ id: 't1', tender_type: 'Cash', amount: '3.00', reference: null }] },
      },
      `?kind=TenderAddition&transaction_id=${TX}`
    );
    await screen.findByText('Tender lookup failed');
    await userEvent.selectOptions(field('Tender type group'), 'Cash');
    await userEvent.selectOptions(field('Tender type'), 'Cash');
    await userEvent.type(field('Tender amount'), '7.00');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Retry tender lookup' }));
    await waitFor(() => expect(attempts).toBe(2));
    const balancePreview = await screen.findByRole('region', { name: 'Tender balance preview' });
    expect(balancePreview).toHaveTextContent('Existing tenders$3.00');
    expect(balancePreview).toHaveTextContent('Proposed tender$7.00');
    expect(balancePreview).toHaveTextContent('Balanced after proposed tender.');
  });
  it.each([
    ['5.00', 'Tender short by $3.00.'],
    ['9.00', 'Tender exceeds transaction by $1.00.'],
  ])('explains an unbalanced tender proposal of %s', async (proposed, expected) => {
    await open(
      {
        [`GET /api/transactions/${TX}/tender-lines`]: {
          items: [{ id: 't1', tender_type: 'Cash', amount: '2.00', reference: null }],
        },
      },
      `?kind=TenderAddition&transaction_id=${TX}`
    );
    await userEvent.selectOptions(field('Tender type group'), 'Cash');
    await userEvent.selectOptions(field('Tender type'), 'Cash');
    await userEvent.type(field('Tender amount'), proposed);

    expect(
      within(screen.getByRole('region', { name: 'Tender balance preview' })).getByText(expected)
    ).toBeInTheDocument();
  });
  it('signs an added refund tender to match a return transaction', async () => {
    await open(
      {
        [`GET ${detailPath}`]: {
          ...tx,
          transaction_type: 'Return',
          signed_amount: '-10.00',
        },
      },
      `?kind=TenderAddition&transaction_id=${TX}`
    );
    await userEvent.selectOptions(field('Tender type group'), 'Cash');
    await userEvent.selectOptions(field('Tender type'), 'Cash');
    await userEvent.type(field('Tender amount'), '10.00');
    const balancePreview = screen.getByRole('region', { name: 'Tender balance preview' });
    expect(balancePreview).toHaveTextContent('Transaction total-$10.00');
    expect(balancePreview).toHaveTextContent('Proposed tender-$10.00');
    expect(balancePreview).toHaveTextContent('Balanced after proposed tender.');
  });
  it('proposes customer contact updates or a full customer-detail clear', async () => {
    await open(
      { 'POST /api/transaction-adjustments': { id: 'new' } },
      `?kind=Customer&transaction_id=${TX}`
    );
    await waitFor(() => expect(field('Customer name')).toHaveValue('Tom'));
    await userEvent.clear(field('Email'));
    await userEvent.type(field('Email'), 'new@example.test');
    const payload = await submit();
    expect(payload.proposed_values).toMatchObject({
      customer_details: {
        name: 'Tom',
        email: 'new@example.test',
        address_line_1: '1246 Everett Avenue',
      },
    });

    cleanup();
    let resolveCustomerLookup!: (value: typeof tx) => void;
    const customerLookup = new Promise<typeof tx>((resolve) => {
      resolveCustomerLookup = resolve;
    });
    await open(
      {
        'POST /api/transaction-adjustments': { id: 'clear' },
        [`GET ${detailPath}`]: () => customerLookup,
      },
      `?kind=Customer&transaction_id=${TX}`
    );
    await userEvent.type(field('Email'), 'new@example.test');
    expect(field('Email')).toHaveValue('new@example.test');
    await act(async () => resolveCustomerLookup(tx));
    expect(field('Email')).toHaveValue('new@example.test');
    await userEvent.click(screen.getByLabelText('Clear all customer contact and address details'));
    expect(screen.getByLabelText('Clear all customer contact and address details')).toBeChecked();
    expect(field('Email')).toHaveValue('');
    const clearPayload = await submit();
    expect(clearPayload.proposed_values).toMatchObject({
      customer_details: {},
      clear_customer_details: true,
    });
  });
  it('filters tender choices by group and only asks card authorization for card tenders', async () => {
    await open({}, `?kind=TenderAddition&transaction_id=${TX}`);
    await userEvent.selectOptions(field('Tender type group'), 'Cash');
    expect(screen.getByRole('option', { name: 'Cash · Cash' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Card · Card' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Authorization No.')).not.toBeInTheDocument();

    await userEvent.selectOptions(field('Tender type group'), 'Card');
    expect(screen.getByRole('option', { name: 'Card · Card' })).toBeInTheDocument();
    expect(screen.getByLabelText('Authorization No.')).toBeInTheDocument();
    await userEvent.type(field('Authorization No.'), 'AUTH-9');
    await userEvent.type(field('Authorization Source'), 'Electronic');
    await userEvent.type(field('Verification Type'), 'PIN Entered');
    await userEvent.type(field('Mode of Entry'), 'Magnetic Stripe One Read');
    await userEvent.type(field('Special Condition'), 'Electronic-secured');
    await userEvent.selectOptions(field('Tender type group'), 'Cash');
    expect(screen.queryByLabelText('Authorization No.')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Authorization Source')).not.toBeInTheDocument();
    await userEvent.selectOptions(field('Tender type group'), 'Card');
    expect(field('Authorization No.')).toHaveValue('');
    expect(field('Authorization Source')).toHaveValue('');
    expect(field('Verification Type')).toHaveValue('');
    expect(field('Mode of Entry')).toHaveValue('');
    expect(field('Special Condition')).toHaveValue('');
  });
  it('does not offer old item rows while a new correction lookup is pending', async () => {
    let resolveSecond!: (value: unknown) => void;
    let requests = 0;
    const line = {
      line_no: 1,
      item_code: 'OLD',
      description: null,
      tax_code: null,
      tax_rate: '0',
      tax_amount: '0',
    };
    await open({
      [`GET /api/transactions/${TX}/item-lines`]: () =>
        ++requests === 1
          ? { items: [line] }
          : new Promise((resolve) => {
              resolveSecond = resolve;
            }),
    });
    await selectKind('Item');
    await screen.findByText(/Line 1 · OLD/);
    await selectKind('TaxLine');
    await waitFor(() => expect(requests).toBe(2));
    expect(screen.getByText('No item lines found')).toBeInTheDocument();
    await act(async () => resolveSecond({ items: [{ ...line, item_code: 'NEW' }] }));
    expect(await screen.findByText(/Line 1 · NEW/)).toBeInTheDocument();
  });
  it('preserves the discount selected by an incoming correction link', async () => {
    await open(
      {
        [`GET /api/transactions/${TX}/item-lines`]: { items: [] },
        [`GET /api/transactions/${TX}/discount-lines`]: {
          items: [
            {
              id: 'd1',
              kind: 'Promotion',
              code: 'FIRST',
              description: null,
              line_no: null,
              amount: '1.00',
            },
            {
              id: 'd2',
              kind: 'Coupon',
              code: 'SECOND',
              description: null,
              line_no: null,
              amount: '2.00',
            },
          ],
        },
      },
      `?transaction_id=${TX}&kind=Discount&discount_id=d2`
    );
    await waitFor(() => expect(field('Discount entry')).toHaveValue('d2'));
    expect(await submit()).toMatchObject({
      proposed_values: { operation: 'update', discount_id: 'd2' },
    });
  });
  it('preserves the item line selected by an incoming correction link', async () => {
    await open(
      {
        [`GET /api/transactions/${TX}/item-lines`]: {
          items: [
            {
              line_no: 1,
              item_code: 'FIRST',
              description: null,
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0',
            },
            {
              line_no: 2,
              item_code: 'SECOND',
              description: null,
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0',
            },
          ],
        },
      },
      `?transaction_id=${TX}&kind=Item&line_no=2`
    );
    await waitFor(() => expect(field('Product line to correct')).toHaveValue('2'));
  });
  it('blocks reference submission if tender rows cannot be loaded', async () => {
    await open({
      [`GET /api/transactions/${TX}/tender-lines`]: apiFailure('Tender lookup failed'),
    });
    await selectKind('Reference');
    expect(await screen.findByText('Tender lookup failed')).toBeInTheDocument();
    await userEvent.type(field('Correct reference'), 'new-ref');
    await userEvent.type(field('Evidence and rationale'), 'Receipt evidence');
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();
    expect(screen.queryByText(/No tender entry is recorded/)).not.toBeInTheDocument();
  });
  it('retries a failed tender lookup and permits a supported reference proposal', async () => {
    let attempts = 0;
    await open({
      [`GET /api/transactions/${TX}/tender-lines`]: () =>
        ++attempts === 1
          ? apiFailure('Tender lookup failed')
          : { items: [{ id: 't1', tender_type: 'Cash', amount: '10.00', reference: 'old' }] },
    });
    await selectKind('Reference');
    await screen.findByText('Tender lookup failed');
    await userEvent.click(screen.getByRole('button', { name: 'Retry tender lookup' }));
    await waitFor(() => expect(attempts).toBe(2));
    await userEvent.type(field('Correct reference'), 'new-ref');
    expect(await submit()).toMatchObject({
      proposed_values: { reference: 'new-ref', tender_id: 't1' },
    });
  });
  it('allows a canonical transaction ID to be typed in full', async () => {
    await open({}, '');
    await userEvent.click(screen.getByText('Already have the ID? Paste it'));
    await userEvent.type(screen.getByPlaceholderText('Paste an ID'), TX);
    expect(screen.getAllByText(TX).length).toBeGreaterThan(0);
    await userEvent.type(field('Evidence and rationale'), 'Receipt evidence');
    await userEvent.click(screen.getByRole('button', { name: 'Submit for Finance review' }));
    await waitFor(() => expect(calls('post', '/api/transaction-adjustments')).toHaveLength(1));
    expect(calls('post', '/api/transaction-adjustments')[0][1]).toMatchObject({
      transaction_id: TX,
    });
  });
  it('submits signed amount and tax adjustments', async () => {
    await open();
    await userEvent.clear(field('Adjustment amount'));
    await userEvent.type(field('Adjustment amount'), '-1.25');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Amount',
      proposed_values: { amount_delta: -1.25 },
    });
  });

  it('submits a tax delta', async () => {
    await open();
    await selectKind('Tax');
    await userEvent.clear(field('Adjustment amount'));
    await userEvent.type(field('Adjustment amount'), '0.75');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Tax',
      proposed_values: { tax_delta: 0.75 },
    });
  });

  it('submits a tender reclassification with its selected tender row', async () => {
    await open({
      [`GET /api/transactions/${TX}/tender-lines`]: {
        items: [
          { id: 't1', tender_type: 'Cash', amount: '10.00', reference: null },
          { id: 't2', tender_type: 'Card', amount: '2.00', reference: 'old' },
        ],
      },
    });
    await selectKind('Tender');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/tender-lines`).length).toBeGreaterThan(0)
    );
    await screen.findByText('Tender entry to correct');
    await userEvent.selectOptions(field('Tender entry to correct'), 't2');
    await userEvent.click(screen.getByRole('combobox', { name: 'Correct tender' }));
    await userEvent.click(screen.getByRole('option', { name: 'Cash' }));
    expect(await submit()).toMatchObject({
      adjustment_type: 'Tender',
      proposed_values: { tender_type: 'Cash', tender_id: 't2' },
    });
  });

  it('selects the exact tender row and identifies it when only one exists', async () => {
    await open(
      {
        [`GET /api/transactions/${TX}/tender-lines`]: {
          items: [
            { id: 't1', tender_type: 'Cash', amount: '10.00', reference: null },
            { id: 't2', tender_type: 'Card', amount: '2.00', reference: 'old' },
          ],
        },
        'POST /api/transaction-adjustments': { id: 'tender-amount-correction' },
      },
      `?kind=TenderAmount&transaction_id=${TX}`
    );

    const tenderSelect = await screen.findByLabelText('Tender entry to correct');
    await userEvent.selectOptions(tenderSelect, 't2');
    expect(await screen.findByLabelText('Current tender amount')).toHaveValue('2.00');
    expect(screen.getByLabelText('Corrected tender amount')).toHaveValue('2.00');
    await userEvent.selectOptions(tenderSelect, 't1');
    expect(screen.getByLabelText('Corrected tender amount')).toHaveValue('10.00');
    await userEvent.selectOptions(tenderSelect, 't2');
    expect(screen.getByLabelText('Corrected tender amount')).toHaveValue('2.00');
    await userEvent.clear(screen.getByLabelText('Corrected tender amount'));
    await userEvent.type(screen.getByLabelText('Corrected tender amount'), '8.00');
    const impact = screen.getByRole('region', { name: 'Tender amount impact preview' });
    expect(impact).toHaveTextContent('Transaction total$10.00');
    expect(impact).toHaveTextContent('Current tender total$12.00');
    expect(impact).toHaveTextContent('Tender total after correction$18.00');
    expect(impact).toHaveTextContent('Tender exceeds transaction by $8.00.');
    const submitted = await submit();

    expect(submitted).toMatchObject({
      adjustment_type: 'TenderAmount',
      proposed_values: { tender_id: 't2', amount: 8, before_amount: '2.00' },
    });

    cleanup();
    await open(
      {
        [`GET /api/transactions/${TX}/tender-lines`]: {
          items: [{ id: 'only-row', tender_type: 'Card', amount: '10.00', reference: 'CAP-7' }],
        },
      },
      `?kind=TenderAmount&transaction_id=${TX}`
    );
    expect(await screen.findByLabelText('Tender entry to correct')).toHaveValue('Card · $10.00');
    expect(
      screen.queryByRole('combobox', { name: 'Tender entry to correct' })
    ).not.toBeInTheDocument();
  });

  it('shows existing tender amounts in the selected transaction currency', async () => {
    await open({
      [`GET ${detailPath}`]: { ...tx, currency: 'EUR' },
      [`GET /api/transactions/${TX}/tender-lines`]: {
        items: [
          { id: 't1', tender_type: 'Cash', amount: '10.00', reference: null },
          { id: 't2', tender_type: 'Card', amount: '2.00', reference: 'old' },
        ],
      },
    });
    await selectKind('Tender');
    expect(await screen.findByRole('option', { name: /Cash · €10\.00/ })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /Card · €2\.00/ })).toBeInTheDocument();
  });

  it('submits a line item replacement using transaction line data', async () => {
    await open({
      [`GET /api/transactions/${TX}/item-lines`]: {
        items: [
          {
            line_no: 1,
            item_code: 'OLD',
            description: 'Old item',
            tax_code: 'VAT',
            tax_rate: '0.2',
            tax_amount: '2.00',
          },
        ],
      },
      'GET /api/transaction-adjustments/items/search': {
        items: [{ code: 'NEW', name: 'New Product', active: true }],
      },
    });
    await selectKind('Item');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/item-lines`).length).toBeGreaterThan(0)
    );
    await screen.findByText(/OLD/);
    await userEvent.click(screen.getByRole('combobox', { name: 'Replacement Product' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Replacement Product' }), 'NEW');
    await userEvent.click(await screen.findByRole('option', { name: 'NEW · New Product' }));
    const impact = screen.getByRole('region', { name: 'Correction impact preview' });
    expect(within(impact).getByRole('row', { name: /Line 1 Product code/ })).toHaveTextContent(
      /OLD.*NEW/
    );
    expect(within(impact).getByText('Current Product')).toBeVisible();
    expect(within(impact).getByText('Proposed Product')).toBeVisible();
    expect(within(impact).getByText('OLD', { selector: 'code' })).toBeVisible();
    expect(within(impact).getByText('NEW', { selector: 'code' })).toBeVisible();
    expect(within(impact).getByRole('row', { name: /Transaction amount/ })).toHaveTextContent(
      '$10.00'
    );
    expect(
      within(impact).getByText(
        'After approval, re-audit the transaction and re-total its Store Day. Product attribution and audit rules update on re-audit.'
      )
    ).toBeInTheDocument();
    expect(within(impact).getByRole('link', { name: 'Review affected Store Day' })).toHaveAttribute(
      'href',
      '/store-days/S1/2026-10-01'
    );
    expect(await submit()).toMatchObject({
      adjustment_type: 'Item',
      proposed_values: { item: 'NEW', line_no: 1 },
    });
  });

  it('blocks a Product correction until transaction amount and Store Day context load', async () => {
    await open(
      {
        [`GET ${detailPath}`]: apiFailure('unavailable', 503),
        [`GET /api/transactions/${TX}/item-lines`]: {
          items: [{ line_no: 1, item_code: 'OLD', description: 'Old item' }],
        },
        'GET /api/transaction-adjustments/items/search': {
          items: [{ code: 'NEW', name: 'New Product', active: true }],
        },
      },
      `?kind=Item&transaction_id=${TX}`
    );
    await screen
      .findByRole('alert')
      .then((alert) => expect(alert).toHaveTextContent('unavailable'));
    await userEvent.click(screen.getByRole('combobox', { name: 'Replacement Product' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Replacement Product' }), 'NEW');
    await userEvent.click(await screen.findByRole('option', { name: 'NEW · New Product' }));
    await userEvent.type(
      field('Evidence and rationale'),
      'Receipt confirms the replacement Product'
    );

    expect(
      screen.getByText(
        /Transaction details are required to confirm the amount and affected Store Day/
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();
    expect(calls('post', '/api/transaction-adjustments')).toHaveLength(0);
  });

  it('does not render NaN or allow submission when transaction context is incomplete', async () => {
    await open(
      {
        [`GET ${detailPath}`]: { id: TX, signed_amount: null, store_id: '', business_date: '' },
        [`GET /api/transactions/${TX}/item-lines`]: {
          items: [{ line_no: 1, item_code: 'OLD', description: 'Old item' }],
        },
        'GET /api/transaction-adjustments/items/search': {
          items: [{ code: 'NEW', name: 'New Product', active: true }],
        },
      },
      `?kind=Item&transaction_id=${TX}`
    );
    await userEvent.click(screen.getByRole('combobox', { name: 'Replacement Product' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Replacement Product' }), 'NEW');
    await userEvent.click(await screen.findByRole('option', { name: 'NEW · New Product' }));
    await userEvent.type(
      field('Evidence and rationale'),
      'Receipt confirms the replacement Product'
    );

    expect(
      screen.getByText(/Transaction amount, currency, Store, or business date is incomplete/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/NaN/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit for Finance review' })).toBeDisabled();
    expect(calls('post', '/api/transaction-adjustments')).toHaveLength(0);
  });

  it('does not allow an unlisted code to replace a transaction item', async () => {
    await open({
      [`GET /api/transactions/${TX}/item-lines`]: {
        items: [{ line_no: 1, item_code: 'UNKNOWN', description: null }],
      },
      'GET /api/transaction-adjustments/items/search': { items: [] },
    });
    await selectKind('Item');
    const replacement = screen.getByRole('combobox', { name: 'Replacement Product' });
    await userEvent.type(replacement, 'NOT-IN-CATALOG');

    expect(screen.queryByRole('option', { name: 'Use "NOT-IN-CATALOG"' })).not.toBeInTheDocument();
    expect(
      screen.getByText(
        /Choose an active Product\. If it is missing, have the Product steward create it/
      )
    ).toBeInTheDocument();
  });

  it('submits an existing item quantity correction against a selected transaction line', async () => {
    await open({
      [`GET /api/transactions/${TX}/item-lines`]: {
        items: [
          {
            line_no: 1,
            item_code: 'SKU-1',
            quantity: '1.000',
            unit_price: '10.00',
            description: 'Item',
            tax_code: 'VAT',
            tax_rate: '0.1000',
            tax_amount: '1.00',
          },
        ],
      },
    });
    await selectKind('ItemQuantity');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/item-lines`).length).toBeGreaterThan(0)
    );
    await screen.findByRole('option', { name: 'Line 1 · SKU-1 · quantity 1.000' });
    await userEvent.clear(field('Corrected quantity'));
    await userEvent.type(field('Corrected quantity'), '2.5');
    expect(await submit()).toMatchObject({
      adjustment_type: 'ItemQuantity',
      proposed_values: { line_no: 1, quantity: '2.5' },
    });
  });

  it('submits customer identity corrections', async () => {
    await open();
    await selectKind('Customer');
    await userEvent.type(field('Customer identifier'), 'C-2');
    await userEvent.type(field('Identification type'), 'Loyalty');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Customer',
      proposed_values: { customer_id: 'C-2', customer_identification_type: 'Loyalty' },
    });
  });

  it('supports setting and clearing employee identifiers', async () => {
    await open();
    await selectKind('Employee');
    await userEvent.click(check('Clear cashier ID'));
    await userEvent.type(field('Corrected salesperson ID'), 'E-3');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Employee',
      proposed_values: { cashier_id: null, salesperson_id: 'E-3' },
    });
  });

  it('supports setting and clearing a retailer-defined customer attribute', async () => {
    await open();
    await selectKind('CustomerAttribute');
    await userEvent.type(field('Attribute name'), 'loyalty_tier');
    await userEvent.click(check('Clear this attribute'));
    expect(await submit()).toMatchObject({
      adjustment_type: 'CustomerAttribute',
      proposed_values: { attribute_type: 'loyalty_tier', value: '' },
    });
  });

  it('supports setting and clearing retailer transaction reference fields', async () => {
    await open();
    await selectKind('UserReference');
    await userEvent.selectOptions(field('Reference field'), 'reference_3');
    await userEvent.click(check('Clear this reference field'));
    expect(await submit()).toMatchObject({
      adjustment_type: 'UserReference',
      proposed_values: { reference_field: 'reference_3', value: '' },
    });
  });

  it('lets Finance correct a configured transaction reference by its configured name', async () => {
    await open(
      {
        [`GET ${detailPath}`]: {
          ...tx,
          user_references: { LOYALTY_ID: 'L-456' },
          reference_field_definitions: [
            { code: 'LOYALTY_ID', name: 'Loyalty number', level: 'Transaction' },
          ],
        },
      },
      `?kind=UserReference&transaction_id=${TX}`
    );
    await screen.findByRole('option', { name: 'Loyalty number' });
    await userEvent.selectOptions(field('Reference field'), 'LOYALTY_ID');
    await userEvent.type(field('Corrected reference value'), 'L-789');

    expect(await submit()).toMatchObject({
      adjustment_type: 'UserReference',
      proposed_values: { reference_field: 'LOYALTY_ID', value: 'L-789' },
    });
  });

  it('submits an item-level reference correction against a selected item line', async () => {
    await open(
      {
        [`GET ${detailPath}`]: {
          ...tx,
          reference_field_definitions: [{ code: 'COLOR_CODE', name: 'Color', level: 'Item' }],
        },
        [`GET /api/transactions/${TX}/item-lines`]: {
          items: [
            {
              id: 'line-1',
              line_no: 1,
              item_code: 'SKU-1',
              description: 'Shirt',
              source_attributes: { COLOR_CODE: 'Blue' },
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0',
            },
          ],
          truncated: false,
        },
      },
      `?kind=DetailReference&transaction_id=${TX}&level=Item`
    );
    await screen.findByRole('option', { name: 'Color' });
    await userEvent.selectOptions(field('Reference field'), 'COLOR_CODE');
    await userEvent.type(field('Corrected reference value'), 'Red');

    expect(await submit()).toMatchObject({
      adjustment_type: 'DetailReference',
      proposed_values: {
        level: 'Item',
        reference_field: 'COLOR_CODE',
        line_no: 1,
        value: 'Red',
      },
    });
  });

  it('supports clearing a configured tender-level reference', async () => {
    await open(
      {
        [`GET ${detailPath}`]: {
          ...tx,
          reference_field_definitions: [
            { code: 'PAYMENT_KIND', name: 'Payment kind', level: 'Tender' },
          ],
        },
        [`GET /api/transactions/${TX}/tender-lines`]: {
          items: [
            {
              id: 'tender-1',
              tender_type: 'Card',
              amount: '10.00',
              reference: 'PAY-1',
              source_attributes: { PAYMENT_KIND: 'Credit' },
            },
          ],
          truncated: false,
        },
      },
      `?kind=DetailReference&transaction_id=${TX}&level=Tender`
    );
    await screen.findByRole('option', { name: 'Payment kind' });
    await userEvent.selectOptions(field('Reference field'), 'PAYMENT_KIND');
    await userEvent.click(check('Clear this reference field'));

    expect(await submit()).toMatchObject({
      adjustment_type: 'DetailReference',
      proposed_values: {
        level: 'Tender',
        reference_field: 'PAYMENT_KIND',
        tender_id: 'tender-1',
        value: '',
      },
    });
  });

  it('submits paid-out reference corrections', async () => {
    await open();
    await selectKind('PaidOutDetail');
    await userEvent.selectOptions(field('Paid-out field'), 'vendor_invoice_number');
    await userEvent.type(field('Corrected value'), 'INV-2');
    expect(await submit()).toMatchObject({
      adjustment_type: 'PaidOutDetail',
      proposed_values: { field: 'vendor_invoice_number', value: 'INV-2' },
    });
  });

  it('submits a tender reference correction', async () => {
    await open({
      [`GET /api/transactions/${TX}/tender-lines`]: {
        items: [{ id: 't1', tender_type: 'Cash', amount: '10.00', reference: 'old' }],
      },
    });
    await selectKind('Reference');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/tender-lines`).length).toBeGreaterThan(0)
    );
    await userEvent.type(field('Correct reference'), 'new-ref');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Reference',
      proposed_values: { reference: 'new-ref', tender_id: 't1' },
    });
  });

  it('submits a tax detail row correction with percent converted to a rate fraction', async () => {
    await open({
      [`GET /api/transactions/${TX}/tax-lines`]: {
        items: [
          {
            id: 'tax1',
            tax_code: 'VAT',
            tax_name: 'Value added tax',
            rate: '0.2',
            taxable_amount: '10.00',
            tax_amount: '2.00',
          },
        ],
      },
    });
    await selectKind('TaxDetail');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/tax-lines`).length).toBeGreaterThan(0)
    );
    await screen.findByText('Tax row');
    expect(await submit()).toMatchObject({
      adjustment_type: 'TaxDetail',
      proposed_values: { tax_id: 'tax1', rate: '0.2', taxable_amount: '10.00', tax_amount: '2.00' },
    });
  });

  it('submits line tax correction from the selected item row', async () => {
    await open({
      [`GET /api/transactions/${TX}/item-lines`]: {
        items: [
          {
            line_no: 1,
            item_code: 'SKU-1',
            description: 'Item',
            tax_code: 'VAT',
            tax_rate: '0.2',
            tax_amount: '2.00',
          },
        ],
      },
    });
    await selectKind('TaxLine');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/item-lines`).length).toBeGreaterThan(0)
    );
    await screen.findAllByText('Tax code');
    expect(await submit()).toMatchObject({
      adjustment_type: 'TaxLine',
      proposed_values: { line_no: 1, tax_code: 'VAT', rate: '0.2', tax_amount: '2.00' },
    });
  });

  it('supports discount addition, update, and deletion', async () => {
    const discountRoutes = {
      [`GET /api/transactions/${TX}/item-lines`]: {
        items: [
          {
            line_no: 1,
            item_code: 'SKU-1',
            description: 'Item',
            tax_code: 'VAT',
            tax_rate: '0.2',
            tax_amount: '2.00',
          },
        ],
      },
      [`GET /api/transactions/${TX}/discount-lines`]: {
        items: [
          {
            id: 'd1',
            kind: 'Promotion',
            code: 'OLD',
            description: 'Old promo',
            line_no: 1,
            amount: '-1.00',
          },
        ],
      },
    };
    cleanup();
    await open(discountRoutes);
    await selectKind('Discount');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/discount-lines`).length).toBeGreaterThan(0)
    );
    await waitFor(() => expect(calls('get', detailPath).length).toBeGreaterThan(0));
    await screen.findByText('Correction action');
    await userEvent.selectOptions(field('Correction action'), 'add');
    await userEvent.type(field('Discount code'), 'NEW');
    await userEvent.type(field('Corrected amount'), '2.00');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Discount',
      proposed_values: { operation: 'add', code: 'NEW', amount: '2' },
    });

    cleanup();
    await open(discountRoutes);
    await selectKind('Discount');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/discount-lines`).length).toBeGreaterThan(0)
    );
    await screen.findByText('Correction action');
    await userEvent.clear(field('Corrected amount'));
    await userEvent.type(field('Corrected amount'), '-1.50');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Discount',
      proposed_values: { operation: 'update', discount_id: 'd1', amount: '-1.5' },
    });

    cleanup();
    await open(discountRoutes);
    await selectKind('Discount');
    await waitFor(() =>
      expect(calls('get', `/api/transactions/${TX}/discount-lines`).length).toBeGreaterThan(0)
    );
    await screen.findByText('Correction action');
    await userEvent.selectOptions(field('Correction action'), 'delete');
    expect(await submit()).toMatchObject({
      adjustment_type: 'Discount',
      proposed_values: { operation: 'delete', discount_id: 'd1' },
    });
  });

  it('creates a missing transaction with exact local time and receipt item/tender details', async () => {
    await open(
      {
        'GET /api/transaction-adjustments/transactions/facets': {
          stores: ['S1'],
          tenders: ['Cash'],
          transaction_types: ['Sale'],
          reference_fields: [{ code: 'LOYALTY_ID', name: 'Loyalty number', level: 'Transaction' }],
        },
      },
      ''
    );
    await selectKind('MissingTransaction');
    await userEvent.click(field('Store'));
    await userEvent.type(field('Store'), 'S1');
    await userEvent.click(screen.getByRole('option', { name: 'S1' }));
    await waitFor(() => expect(field('Chain')).toHaveValue('CHAIN-7'));
    expect(field('Banner')).toHaveValue('1001');
    expect(
      screen.getByText("Uses the selected store's configured banner mapping.")
    ).toBeInTheDocument();
    expect(screen.queryByText(/Oracle/i)).not.toBeInTheDocument();
    await userEvent.type(field('Amount'), '12.00');
    await userEvent.type(field('Missing transaction number'), 'TX-9');
    await waitFor(() => expect(field('Chain')).toHaveValue('CHAIN-7'));
    await userEvent.type(field('Loyalty number'), 'L-789');
    await userEvent.type(field('Transaction date and time'), '2026-10-01T09:30');
    await userEvent.selectOptions(field('UTC offset at transaction time'), '345');
    await userEvent.click(screen.getAllByRole('button', { name: /^Add item$/ })[1]);
    await userEvent.click(screen.getByRole('combobox', { name: 'Item 1' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Item 1' }), 'SKU-1');
    await userEvent.click(screen.getByRole('option', { name: 'Use "SKU-1"' }));
    await waitFor(() =>
      expect(calls('get', '/api/transaction-adjustments/items/search')).not.toHaveLength(0)
    );
    expect(calls('get', '/api/transaction-adjustments/items/search').at(-1)?.[1]).toMatchObject({
      params: { q: 'SKU-1', limit: 50 },
    });
    await userEvent.type(field('Unit price'), '10.00');
    await userEvent.clear(field('Tax %'));
    await userEvent.type(field('Tax %'), '20');
    await userEvent.type(field('Tax code'), 'VAT');
    await userEvent.click(screen.getByText('Customer order attributes'));
    await userEvent.type(field('Customer order number'), 'CO-778');
    await userEvent.type(field('Customer order line number'), '2');
    await userEvent.type(field('Customer order date'), '2026-09-30');
    await userEvent.type(field('Media ID'), 'MEDIA-9');
    await userEvent.type(field('Selling item'), 'STYLE-4');
    await userEvent.type(field('Sales type'), 'DIRECT');
    await userEvent.type(field('Fulfillment order number'), 'FO-882');
    await userEvent.type(field('Return warehouse'), 'WH-2');
    await userEvent.selectOptions(field('Return without inventory'), 'true');
    await userEvent.type(field('Return disposition'), 'DAMAGED');
    await userEvent.click(screen.getAllByRole('button', { name: /^Add tender$/ })[1]);
    await userEvent.type(
      screen.getAllByText('Amount', { selector: 'label' })[1].querySelector('input')!,
      '12.00'
    );
    await userEvent.type(
      screen.getAllByText('Reference', { selector: 'label' }).at(-1)!.querySelector('input')!,
      'PAY-9'
    );
    const payload = await submit();
    expect(payload).toMatchObject({
      transaction_id: null,
      adjustment_type: 'MissingTransaction',
      proposed_values: {
        store_id: 'S1',
        chain_id: 'CHAIN-7',
        banner_id: '1001',
        transaction_number: 'TX-9',
        amount: 12,
        event_timestamp: '2026-10-01T09:30:00+05:45',
        source_system: 'POS',
        user_references: [{ field: 'LOYALTY_ID', value: 'L-789' }],
        lines: [
          {
            item_code: 'SKU-1',
            quantity: 1,
            unit_price: 10,
            gross_amount: 10,
            tax_rate: 0.2,
            tax_amount: 2,
            tax_code: 'VAT',
            source_attributes: {
              customer_order_no: 'CO-778',
              customer_order_line_no: '2',
              customer_order_date: '2026-09-30',
              media_id: 'MEDIA-9',
              selling_item: 'STYLE-4',
              sales_type: 'DIRECT',
              fulfillment_order_no: 'FO-882',
              return_warehouse: 'WH-2',
              return_without_inventory: true,
              return_disposition: 'DAMAGED',
            },
          },
        ],
        tenders: [{ tender_type: 'Cash', amount: 12, reference: 'PAY-9' }],
      },
    });
  }, 15000);

  it('submits a missing OMS transaction with OMS source lineage', async () => {
    await open({}, '');
    await selectKind('MissingTransaction');
    await userEvent.click(field('Store'));
    await userEvent.type(field('Store'), 'S1');
    await userEvent.click(screen.getByRole('option', { name: 'S1' }));
    await userEvent.clear(field('Amount'));
    await userEvent.type(field('Amount'), '8.50');
    await userEvent.selectOptions(field('Source system'), 'OMS');

    const payload = await submit();

    expect(payload).toMatchObject({
      transaction_id: null,
      adjustment_type: 'MissingTransaction',
      proposed_values: {
        store_id: 'S1',
        amount: 8.5,
        transaction_type: 'Sale',
        source_system: 'OMS',
      },
    });
  });
});
