import { render, screen, waitFor, within } from '@testing-library/react';
import { Suspense } from 'react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import TransactionPage from '@/app/transactions/[id]/page';
import { ME, apiFailure, calls, mockApi, renderAs } from '@/test/utils';

const TX = '/api/transactions/t1';

it('distinguishes a temporary transaction load failure and lets the auditor retry', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  let attempts = 0;
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: () => (attempts++ === 0 ? apiFailure('Temporary outage', 503) : detail),
    }
  );

  expect(
    await screen.findByText('Could not load this transaction. Check your connection and retry.')
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText(/Source record/)).toBeInTheDocument();
  expect(attempts).toBe(2);
});

it('identifies a transaction the user is not allowed to view', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    { [`GET ${TX}`]: apiFailure('Forbidden', 403) }
  );

  expect(
    await screen.findByText('You do not have access to this transaction.')
  ).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
});

it('keeps the transaction ID visible in the header with a copy action', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: detail,
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );
  expect(await screen.findByRole('heading', { name: /t1/ })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Copy transaction ID' })).toBeInTheDocument();
  expect(screen.getByText('Source transaction number')).toBeInTheDocument();
  const sourceNumber = screen.getByText('Source transaction number').closest('.tx-source-number');
  expect(sourceNumber).toBeVisible();
  expect(sourceNumber).toHaveTextContent('Source transaction numberPOS-100');
  expect(sourceNumber?.querySelector('b')).toHaveTextContent('POS-100');
  const transactionStatus = screen.getByLabelText('Transaction status: Matched');
  expect(transactionStatus).toBeInTheDocument();
  expect(transactionStatus).toHaveTextContent('Transaction status · Matched');
  expect(screen.queryByRole('button', { name: 'Export details' })).not.toBeInTheDocument();
  expect(screen.getByText('Amount · USD')).toBeVisible();
  expect(screen.getByText('$100.00', { selector: '.tx-facts b' })).toBeInTheDocument();
  expect(
    screen.getByText('No item, tax, discount, or tender rows were received.')
  ).toBeInTheDocument();
  const unavailableFields = screen.getByRole('region', {
    name: 'Fields unavailable in transaction detail',
  });
  expect(within(unavailableFields).getByText('Quantity')).toBeInTheDocument();
  expect(screen.queryByText('0', { selector: '.tx-dl dd' })).not.toBeInTheDocument();
});

it('labels a non-sale posting under Transaction rather than Sale and payment', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: { ...detail, transaction_type: 'Posting', source_system: 'ERP' },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const transactionHeading = await screen.findByRole('heading', {
    level: 3,
    name: 'Transaction',
  });
  expect(transactionHeading).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Sale and payment' })).not.toBeInTheDocument();
  expect(within(transactionHeading.closest('section')!).getByText('Posting')).toBeVisible();
});

it('shows a source-reported cashier ID beside the transaction when cashier validation fails', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('finance', 'finance@example.test', {
      screens: [
        {
          key: 'cases',
          path: '/cases',
          label: 'Cases',
          group: 'Audit',
          allowed: true,
          roles: ['finance'],
        },
      ],
    }),
    {
      [`GET ${TX}`]: {
        ...detail,
        cashier_id: null,
        register_id: null,
        source: {
          source_system: 'POS',
          source_record_id: 'POS-RECORD-1',
          source_version: '1',
          delivery_id: 'delivery-1',
          status: 'Accepted',
          received_at: '2026-10-01T10:00:05Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'hash',
          quarantine_reason: null,
          payload: {
            text: '{"cashier_id":"CASHIER-UNKNOWN","register_id":"REGISTER-UNKNOWN"}',
            truncated: false,
          },
        },
        errors: [
          {
            id: 'error-1',
            code: 'CASHIER_NOT_FOUND',
            family: 'Validation',
            detection_origin: 'Rule',
            severity: 'Error',
            confidence: 'High',
            status: 'Open',
            close_impact: 'Blocks Store Day close',
            amount: '100.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
          {
            id: 'error-2',
            code: 'REGISTER_NOT_FOUND',
            family: 'Validation',
            detection_origin: 'Rule',
            severity: 'Error',
            confidence: 'High',
            status: 'Open',
            close_impact: 'Blocks Store Day close',
            amount: '100.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(
    await screen.findByText('Source-reported cashier ID: CASHIER-UNKNOWN')
  ).toBeInTheDocument();
  expect(screen.getByText('Source-reported register ID: REGISTER-UNKNOWN')).toBeInTheDocument();
  expect(await screen.findByTitle('What CASHIER_NOT_FOUND means')).toBeInTheDocument();
  expect(screen.getByTitle('What REGISTER_NOT_FOUND means')).toBeInTheDocument();
  expect(screen.queryByText('Cashier CASHIER-UNKNOWN')).not.toBeInTheDocument();
});

it('explains that internal amount checks do not mean an unmatched transaction has a source match', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: { ...detail, reconciliation_status: 'Unmatched' },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByLabelText('Transaction status: Unmatched')).toBeInTheDocument();
  expect(screen.getByRole('note')).toHaveTextContent(
    'Amount checks within this record are separate from source matching. This transaction has not been matched to a source counterpart.'
  );
});

it('shows a missing source transaction number explicitly while keeping the system ID visible', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: { ...detail, transaction_number: null },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByRole('heading', { name: /t1/ })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Copy transaction ID' })).toBeInTheDocument();
  expect(screen.getByText('Source transaction number')).toBeInTheDocument();
  const sourceNumber = screen.getByText('Source transaction number').closest('.tx-source-number');
  expect(sourceNumber).toHaveTextContent('Source transaction numberNot provided');
  expect(sourceNumber?.querySelector('b')).toHaveTextContent('Not provided');
});

it('separates balanced tenders from unverified item totals when item lines are absent', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          status: 'Balanced',
          tender_count: 3,
          tender_variance: '0.00',
          tenders: [
            { id: 'card', tender_type: 'Card', amount: '10.00', reference: null },
            { id: 'voucher', tender_type: 'Voucher', amount: '2.00', reference: null },
            { id: 'cash', tender_type: 'Cash', amount: '1.00', reference: null },
          ],
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(
    await screen.findByText(
      'Tender total matches the transaction amount. Item total is unverified because no item lines were sent.'
    )
  ).toBeVisible();
});

it('shows an unrecognized tender code and its case without changing balanced amounts', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        amount: '10.00',
        reconciliation_status: 'Exception',
        detail: {
          ...detail.detail,
          status: 'Balanced',
          tender_count: 1,
          tender_variance: '0.00',
          tenders: [
            { id: 'tender-wallet', tender_type: 'LocalWallet', amount: '10.00', reference: null },
          ],
        },
        errors: [
          {
            id: 'tender-not-found',
            code: 'TENDER_NOT_FOUND',
            family: 'Tender',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '10.00',
            case_id: 'case-tender-not-found',
            case_number: 'CASE-TENDER-NOT-FOUND',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Tender not found' })).toBeVisible();
  const tenderRow = screen
    .getAllByRole('row')
    .find((row) => within(row).queryByText('LocalWallet'));
  expect(tenderRow).toBeDefined();
  expect(tenderRow).toHaveTextContent('$10.00');
  expect(screen.getByText(/Tender total matches the transaction amount/)).toBeVisible();
  const amountCheck = screen.getByRole('heading', { name: /Amount check/ });
  expect(within(amountCheck).getByText('Balanced')).toBeVisible();
});

it('shows independent Product and tender findings together on one transaction', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('finance', 'finance@example.test', {
      screens: [
        {
          key: 'cases',
          path: '/cases',
          label: 'Cases',
          group: 'Audit',
          allowed: true,
          roles: ['finance'],
        },
      ],
    }),
    {
      [`GET ${TX}`]: {
        ...detail,
        reconciliation_status: 'Exception',
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [
            {
              line_no: 1,
              item_code: 'UNKNOWN-SKU',
              description: 'Unrecognized product',
              quantity: 1,
              unit_price: '100.00',
              original_unit_price: null,
              price_override_reason: null,
              source_attributes: null,
              gross_amount: '100.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0.00',
              discount_amount: '0.00',
              return_reason: null,
            },
          ],
        },
        errors: [
          {
            id: 'product-finding',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '100.00',
            case_id: 'case-product',
            case_number: 'CASE-PRODUCT',
            case_status: 'Open',
          },
          {
            id: 'tender-finding',
            code: 'TENDER_NOT_FOUND',
            family: 'Tender',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '100.00',
            case_id: 'case-tender',
            case_number: 'CASE-TENDER',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Product not found' })).toBeVisible();
  expect(within(flagged).getByRole('link', { name: 'Tender not found' })).toBeVisible();
  expect(within(flagged).getByRole('link', { name: 'Open case CASE-PRODUCT' })).toHaveAttribute(
    'href',
    '/cases/case-product'
  );
  expect(within(flagged).getByRole('link', { name: 'Open case CASE-TENDER' })).toHaveAttribute(
    'href',
    '/cases/case-tender'
  );
});

it('shows the case link and audit facts without redundant case-explanation copy', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        errors: [
          {
            id: 'error-1',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '100.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(
    await screen.findByRole('heading', { name: 'Why this transaction is flagged' })
  ).toBeInTheDocument();
  expect(screen.getByText('Open case CASE-1')).toBeInTheDocument();
  expect(
    screen.queryByText(/Each error belongs to a case; a case can cover other transactions/)
  ).not.toBeInTheDocument();
});

it('shows missing tax separately from a balanced transaction amount', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const line = {
    line_no: 1,
    item_code: 'SKU-TAXABLE',
    description: 'Taxable item',
    quantity: '1',
    unit_price: '100.00',
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: '100.00',
    tax_code: 'TX',
    tax_rate: '0.1000',
    tax_amount: '0.00',
    discount_amount: '0.00',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [line],
          tender_count: 1,
          tenders: [{ id: 'cash-1', tender_type: 'Cash', amount: '100.00', reference: null }],
          totals: {
            gross: '100.00',
            discounts: '0.00',
            tax: '0.00',
            net: '100.00',
            expected_total: '100.00',
            tendered: '100.00',
          },
          total_variance: '0.00',
          tender_variance: '0.00',
        },
        errors: [
          {
            id: 'error-tax-missing',
            code: 'TAX_MISMATCH',
            family: 'Tax',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '10.00',
            case_id: 'case-tax-missing',
            case_number: 'CASE-TAX-MISSING',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const findings = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(findings).getByRole('link', { name: 'Tax mismatch' })).toBeVisible();
  expect(within(findings).getByText('Open case CASE-TAX-MISSING')).toBeVisible();
  expect(screen.getByText('No tax was charged.')).toBeVisible();
  const amountCheck = document.querySelector('.tx-totals');
  expect(amountCheck).not.toBeNull();
  expect(
    within(amountCheck as HTMLElement).getByText('Item tax', { selector: 'dt' }).nextElementSibling
  ).toHaveTextContent('$0.00');
  expect(
    within(amountCheck as HTMLElement).getByText('Items vs amount', { selector: 'dt' })
      .nextElementSibling
  ).toHaveTextContent('Matches');
  expect(
    within(amountCheck as HTMLElement).getByText('Paid vs amount', { selector: 'dt' })
      .nextElementSibling
  ).toHaveTextContent('Matches');
});

it('shows an incorrect tax amount as a finding while transaction and tender totals still balance', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const line = {
    line_no: 1,
    item_code: 'SKU-TAXABLE',
    description: 'Taxable item',
    quantity: '1',
    unit_price: '100.00',
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: '100.00',
    tax_code: 'TX',
    tax_rate: '0.1000',
    tax_amount: '5.00',
    discount_amount: '0.00',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        amount: '105.00',
        reconciliation_status: 'Exception',
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [line],
          tax_count: 1,
          taxes: [
            {
              id: 'tax-line-1',
              tax_code: 'TX',
              tax_name: 'Sales tax',
              rate: '0.1000',
              taxable_amount: '100.00',
              tax_amount: '5.00',
            },
          ],
          tender_count: 1,
          tenders: [{ id: 'cash-1', tender_type: 'Cash', amount: '105.00', reference: null }],
          totals: {
            gross: '100.00',
            discounts: '0.00',
            tax: '5.00',
            net: '105.00',
            expected_total: '105.00',
            tendered: '105.00',
          },
          total_variance: '0.00',
          tender_variance: '0.00',
        },
        errors: [
          {
            id: 'tax-amount-error',
            code: 'TAX_MISMATCH',
            family: 'Tax',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '5.00',
            case_id: 'case-tax-amount',
            case_number: 'CASE-TAX-AMOUNT',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/lines`]: {
        items: [
          {
            ...line,
            discount_amount: '0.00',
          },
        ],
        total: 1,
        counts: { all: 1, discounted: 0, price_override: 0, returned: 0 },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const findings = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(findings).getByRole('link', { name: 'Tax mismatch' })).toBeVisible();
  expect(within(findings).getByText('Open case CASE-TAX-AMOUNT')).toBeVisible();
  expect(within(findings).getByText('$5.00')).toBeVisible();
  const amountCheck = document.querySelector('.tx-totals');
  expect(amountCheck).not.toBeNull();
  expect(
    within(amountCheck as HTMLElement).getByText('Item tax', { selector: 'dt' }).nextElementSibling
  ).toHaveTextContent('$5.00');
  expect(
    within(amountCheck as HTMLElement).getByText('Paid vs amount', { selector: 'dt' })
      .nextElementSibling
  ).toHaveTextContent('Matches');
  const taxHeading = screen.getByRole('heading', { name: 'Transaction tax detail' });
  const taxSection = taxHeading.closest('section');
  expect(taxSection).not.toBeNull();
  expect(within(taxSection as HTMLElement).getByText('Sales tax')).toBeVisible();
});

it('keeps an unrelated open finding visible after another transaction finding is resolved', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        reconciliation_status: 'Exception',
        errors: [
          {
            id: 'product-error',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '12.00',
            case_id: 'case-product',
            case_number: 'CASE-PRODUCT',
            case_status: 'Resolved',
          },
          {
            id: 'tender-error',
            code: 'TENDER_NOT_FOUND',
            family: 'Tender',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '12.00',
            case_id: 'case-tender',
            case_number: 'CASE-TENDER',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Product not found' })).toBeVisible();
  expect(within(flagged).getByRole('link', { name: 'Tender not found' })).toBeVisible();
  expect(within(flagged).getByText('Case CASE-PRODUCT (resolved)')).toBeVisible();
  expect(within(flagged).getByText('Open case CASE-TENDER')).toBeVisible();
  expect(within(flagged).getAllByText(/Holds audit completion/)).toHaveLength(2);
  expect(screen.getByLabelText('Transaction status: Exception')).toHaveTextContent(
    'Transaction status · Exception'
  );
});

it('names a POS-suppressed Product code from complete source evidence', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [
            {
              line_no: 1,
              item_code: '',
              description: null,
              quantity: 1,
              unit_price: '8.00',
              original_unit_price: null,
              price_override_reason: null,
              source_attributes: null,
              gross_amount: '8.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0',
              discount_amount: '0',
              return_reason: null,
            },
          ],
        },
        source: {
          source_system: 'POS',
          source_record_id: 'source-1',
          source_version: '1',
          delivery_id: 'delivery-1',
          status: 'Processed',
          received_at: '2026-10-01T10:00:00Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'hash-1',
          quarantine_reason: null,
          payload: {
            text: JSON.stringify({
              item_status: 'NOT_FOR_SALE',
              item_status_effect: 'Product code omitted from the normalized transaction',
            }),
            truncated: false,
          },
        },
        errors: [
          {
            id: 'error-1',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '8.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
      [`GET ${TX}/lines`]: {
        items: [
          {
            line_no: 1,
            item_code: '',
            description: null,
            quantity: 1,
            unit_price: '8.00',
            original_unit_price: null,
            price_override_reason: null,
            source_attributes: null,
            gross_amount: '8.00',
            tax_code: null,
            tax_rate: '0',
            tax_amount: '0',
            discount_amount: '0',
            return_reason: null,
          },
        ],
        total: 1,
        counts: { all: 1, discounted: 0, price_override: 0, returned: 0 },
      },
    }
  );

  expect(await screen.findByText('Product code omitted by POS status')).toBeVisible();
  expect(await screen.findByText('Missing product code')).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Correct tax on line 1' })).not.toBeInTheDocument();
  expect(screen.queryByText('Product not found')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Propose correction' }));
  const correctionMenu = screen.getByRole('menu');
  for (const itemAction of ['Add item', 'Correct item quantity', 'Correct item details']) {
    expect(
      within(correctionMenu).queryByRole('menuitem', { name: itemAction })
    ).not.toBeInTheDocument();
  }
});

it('surfaces a POS-to-transaction Product code mismatch before remediation', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const line = {
    line_no: 1,
    item_code: 'ERP-SKU-17',
    description: 'Product',
    quantity: 1,
    unit_price: '8.00',
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: '8.00',
    tax_code: null,
    tax_rate: '0',
    tax_amount: '0',
    discount_amount: '0',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: { ...detail.detail, line_count: 1, lines: [line] },
        source: {
          source_system: 'POS',
          source_record_id: 'source-1',
          source_version: '1',
          delivery_id: 'delivery-1',
          status: 'Processed',
          received_at: '2026-10-01T10:00:00Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'hash-1',
          quarantine_reason: null,
          payload: {
            text: JSON.stringify({ lines: [{ item_code: 'POS-SKU-17' }] }),
            truncated: false,
          },
        },
        errors: [
          {
            id: 'error-1',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '8.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByText(/POS and transaction Product codes differ/)).toBeVisible();
  expect(within(flagged).getByText(/POS line 1: POS-SKU-17/)).toBeVisible();
  expect(within(flagged).getByText(/transaction line 1: ERP-SKU-17/)).toBeVisible();
  expect(
    within(flagged).getByText(/Confirm the receipt and approved source mapping/)
  ).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Propose correction' }));
  const correctionMenu = screen.getByRole('menu');
  for (const itemAction of ['Add item', 'Correct item quantity', 'Correct item details']) {
    expect(
      within(correctionMenu).queryByRole('menuitem', { name: itemAction })
    ).not.toBeInTheDocument();
  }
  expect(within(correctionMenu).getByRole('menuitem', { name: 'Add tender' })).toBeVisible();
});

it('compares a top-level POS Product code when the transaction has one complete line', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const line = {
    line_no: 1,
    item_code: 'ERP-SKU-17',
    description: 'Product',
    quantity: 1,
    unit_price: '8.00',
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: '8.00',
    tax_code: null,
    tax_rate: '0',
    tax_amount: '0',
    discount_amount: '0',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: { ...detail.detail, line_count: 1, lines: [line] },
        source: {
          source_system: 'POS',
          source_record_id: 'source-1',
          source_version: '1',
          delivery_id: 'delivery-1',
          status: 'Processed',
          received_at: '2026-10-01T10:00:00Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'hash-1',
          quarantine_reason: null,
          payload: {
            text: JSON.stringify({ receipt_id: 'receipt-1', item_code: 'POS-SKU-17' }),
            truncated: false,
          },
        },
        errors: [
          {
            id: 'error-1',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '8.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByText(/POS and transaction Product codes differ/)).toBeVisible();
  expect(within(flagged).getByText(/POS line 1: POS-SKU-17/)).toBeVisible();
  expect(within(flagged).getByText(/transaction line 1: ERP-SKU-17/)).toBeVisible();
  expect(within(flagged).queryByText(/could not be compared/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Propose correction' }));
  const correctionMenu = screen.getByRole('menu');
  for (const itemAction of ['Add item', 'Correct item quantity', 'Correct item details']) {
    expect(
      within(correctionMenu).queryByRole('menuitem', { name: itemAction })
    ).not.toBeInTheDocument();
  }
});

it('does not flag matching POS and transaction Product codes', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const line = {
    line_no: 1,
    item_code: 'SKU-17',
    description: 'Product',
    quantity: 1,
    unit_price: '8.00',
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: '8.00',
    tax_code: null,
    tax_rate: '0',
    tax_amount: '0',
    discount_amount: '0',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: { ...detail.detail, line_count: 1, lines: [line] },
        source: {
          source_system: 'POS',
          source_record_id: 'source-1',
          source_version: '1',
          delivery_id: 'delivery-1',
          status: 'Processed',
          received_at: '2026-10-01T10:00:00Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'hash-1',
          quarantine_reason: null,
          payload: { text: JSON.stringify({ lines: [{ item_code: 'sku-17' }] }), truncated: false },
        },
        errors: [
          {
            id: 'error-1',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '8.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(
    await screen.findByRole('region', { name: 'Why this transaction is flagged' })
  ).toBeVisible();
  expect(screen.queryByText(/POS and transaction Product codes differ/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Propose correction' }));
  expect(screen.getByRole('menuitem', { name: 'Correct item details' })).toBeVisible();
});

it('withholds item corrections when source Product code evidence is unavailable', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          line_count: 1,
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-17',
              description: 'Product',
              quantity: 1,
              unit_price: '8.00',
              original_unit_price: null,
              price_override_reason: null,
              source_attributes: null,
              gross_amount: '8.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0',
              discount_amount: '0',
              return_reason: null,
            },
          ],
        },
        errors: [
          {
            id: 'error-1',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '8.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(
    within(flagged).getByText(
      /original source and complete transaction detail could not be compared/
    )
  ).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Propose correction' }));
  const correctionMenu = screen.getByRole('menu');
  for (const itemAction of ['Add item', 'Correct item quantity', 'Correct item details']) {
    expect(
      within(correctionMenu).queryByRole('menuitem', { name: itemAction })
    ).not.toBeInTheDocument();
  }
});

it('labels unassessed rule details clearly and neutrally', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        errors: [
          {
            id: 'error-unassessed',
            code: 'TRAN_OUT_BAL',
            family: 'Transaction',
            detection_origin: 'Sales audit',
            severity: 'Not assessed',
            confidence: 'Not assessed',
            close_impact: 'Not assessed',
            amount: '10.00',
            case_id: 'case-1',
            case_number: 'CASE-1',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(
    await screen.findByRole('link', { name: 'Transaction out of balance' })
  ).toBeInTheDocument();
  expect(
    screen.getByText(/Audit impact not assessed · Confidence not assessed · Sales audit/)
  ).toBeInTheDocument();
  const exceptionAmount = screen.getByText('Exception amount').parentElement;
  expect(exceptionAmount).toHaveTextContent('$10.00');
  expect(screen.getByText('Severity not assessed')).toHaveClass('badge-secondary');
});

it('lets auditors page through every detail section without downloading files', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const line = {
    line_no: 1,
    item_code: 'SKU-1',
    description: 'Sample item',
    quantity: '1',
    unit_price: '100.00',
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: '100.00',
    tax_code: null,
    tax_rate: '0',
    tax_amount: '0',
    discount_amount: '0',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [line],
          discount_count: 2,
          discounts_truncated: true,
          discounts: [
            {
              id: 'discount-1',
              kind: 'Coupon',
              code: 'COUPON-1',
              description: null,
              line_no: null,
              amount: '2.00',
            },
          ],
          tax_count: 2,
          taxes_truncated: true,
          taxes: [
            {
              id: 'tax-1',
              tax_code: 'ST',
              tax_name: 'State Tax',
              rate: '0.05',
              taxable_amount: '100.00',
              tax_amount: '5.00',
            },
          ],
          tender_count: 2,
          tenders_truncated: true,
          tenders: [
            {
              id: 'tender-1',
              tender_type: 'Card',
              amount: '100.00',
              reference: null,
              authorization: null,
              source_attributes: null,
            },
          ],
          totals: {
            gross: '100.00',
            discounts: '2.00',
            tax: '5.00',
            net: '103.00',
            expected_total: '103.00',
            tendered: '100.00',
          },
          total_variance: '3.00',
          tender_variance: '-3.00',
        },
      },
      [`GET ${TX}/lines`]: { items: [line], total: 1, counts: { all: 1 } },
      [`GET ${TX}/discount-lines`]: {
        items: [
          {
            id: 'discount-2',
            kind: 'Promotion',
            code: 'COUPON-2',
            description: null,
            line_no: 1,
            amount: '1.00',
          },
        ],
      },
      [`GET ${TX}/tax-lines`]: {
        items: [
          {
            id: 'tax-2',
            tax_code: 'CT',
            tax_name: 'County Tax',
            rate: '0.02',
            taxable_amount: '100.00',
            tax_amount: '2.00',
          },
        ],
      },
      [`GET ${TX}/tender-lines`]: {
        items: [
          {
            id: 'tender-2',
            tender_type: 'Voucher',
            amount: '3.00',
            reference: null,
            authorization: null,
            source_attributes: null,
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  await screen.findByText('SKU-1');
  expect(
    screen.getByText(/Calculated checks include all rows\. Item lines are paged/)
  ).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Export details' })).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: 'Load next 1 discounts' }));
  await userEvent.click(screen.getByRole('button', { name: 'Load next 1 taxes' }));
  await userEvent.click(screen.getByRole('button', { name: 'Load next 1 tenders' }));

  expect(await screen.findByText('COUPON-2')).toBeInTheDocument();
  expect(await screen.findByText('County Tax')).toBeInTheDocument();
  expect(await screen.findByText('Voucher')).toBeInTheDocument();
  expect(calls('get', `${TX}/discount-lines`)[0][1].params).toEqual({ offset: 1, limit: 100 });
  expect(calls('get', `${TX}/tax-lines`)[0][1].params).toEqual({ offset: 1, limit: 100 });
  expect(calls('get', `${TX}/tender-lines`)[0][1].params).toEqual({ offset: 1, limit: 100 });
});

it('preserves transaction audit errors when loading the next page fails, then retries it', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const firstError = {
    id: 'error-1',
    code: 'CASHIER_NOT_FOUND',
    family: 'Validation',
    detection_origin: 'Rule',
    severity: 'Error',
    confidence: 'High',
    status: 'Open',
    close_impact: 'Blocks Store Day close',
    amount: '100.00',
    case_id: 'case-1',
    case_number: 'CASE-1',
    case_status: 'Open',
  };
  const nextError = { ...firstError, id: 'error-2', code: 'REGISTER_NOT_FOUND' };
  let attempts = 0;
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: { ...detail, errors: [firstError], errors_truncated: true },
      [`GET ${TX}/errors`]: () =>
        attempts++ === 0
          ? apiFailure('Temporary outage', 503)
          : { items: [nextError], has_more: false },
    }
  );

  expect(await screen.findByTitle('What CASHIER_NOT_FOUND means')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Load more errors' }));
  expect(
    await screen.findByText('Could not load more transaction audit errors.')
  ).toBeInTheDocument();
  expect(screen.getByTitle('What CASHIER_NOT_FOUND means')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: 'Load more errors' }));
  expect(await screen.findByTitle('What REGISTER_NOT_FOUND means')).toBeInTheDocument();
  expect(screen.getByTitle('What CASHIER_NOT_FOUND means')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Load more errors' })).not.toBeInTheDocument();
  expect(calls('get', `${TX}/errors`).map(([, config]) => config.params)).toEqual([
    { offset: 1 },
    { offset: 1 },
  ]);
  expect(attempts).toBe(2);
});

it('labels item tax separately from transaction tax detail when the values disagree', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        amount: '107.50',
        detail: {
          ...detail.detail,
          status: 'Unbalanced',
          line_count: 1,
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-TAX',
              quantity: '1',
              unit_price: '100.00',
              gross_amount: '100.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0.00',
              discount_amount: '0.00',
            },
          ],
          tax_count: 1,
          taxes: [
            {
              id: 'tax-1',
              tax_code: 'TX',
              tax_name: null,
              rate: '0.075',
              taxable_amount: '100.00',
              tax_amount: '7.50',
            },
          ],
          totals: {
            gross: '100.00',
            discounts: '0.00',
            tax: '0.00',
            net: '100.00',
            expected_total: '100.00',
            tendered: '0.00',
          },
          total_variance: '-7.50',
          tender_count: 0,
        },
      },
    }
  );

  const itemTax = await screen.findByText('Item tax');
  expect(itemTax.nextElementSibling).toHaveTextContent('$0.00');
  const taxRow = screen
    .getAllByRole('row')
    .find((row) => row.textContent?.includes('TX') && row.textContent?.includes('7.50%'));
  expect(taxRow).toBeTruthy();
  expect(taxRow).toHaveTextContent('TX');
  expect(taxRow).toHaveTextContent('7.50%');
  expect(taxRow).toHaveTextContent('$7.50');
  expect(screen.getByRole('heading', { name: 'Transaction tax detail' })).toBeInTheDocument();
});

it('shows a missing-tender case alongside empty tender evidence for a nonzero sale', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('finance', 'finance@example.test', {
      screens: [
        {
          key: 'cases',
          path: '/cases',
          label: 'Cases',
          group: 'Audit',
          allowed: true,
          roles: ['finance'],
        },
      ],
    }),
    {
      [`GET ${TX}`]: {
        ...detail,
        reconciliation_status: 'Exception',
        source_record_id: 'POS-RECEIPT-MISSING-TENDER',
        source: {
          source_system: 'POS',
          source_record_id: 'POS-RECEIPT-MISSING-TENDER',
          source_version: '1',
          delivery_id: 'delivery-missing-tender',
          status: 'Accepted',
          received_at: '2026-10-01T10:00:05Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'missing-tender-hash',
          quarantine_reason: null,
          payload: { text: '{"transaction_id":"POS-100","tenders":[]}' },
        },
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-1',
              description: null,
              quantity: 1,
              unit_price: '100.00',
              original_unit_price: null,
              price_override_reason: null,
              source_attributes: null,
              gross_amount: '100.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0',
              discount_amount: '0',
              return_reason: null,
            },
          ],
          totals: {
            gross: '100.00',
            discounts: '0.00',
            tax: '0.00',
            net: '100.00',
            expected_total: '100.00',
            tendered: '0.00',
          },
          total_variance: '0.00',
          tender_variance: null,
        },
        errors: [
          {
            id: 'tender-missing',
            code: 'TENDER_MISSING',
            family: 'Tender',
            detection_origin: 'Sales audit',
            severity: 'Error',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '100.00',
            case_id: 'case-tender-missing',
            case_number: 'CASE-TENDER-MISSING',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByText('Tender detail missing', { selector: '.badge' })).toHaveClass(
    'badge-warning'
  );
  expect(screen.getByText('No tenders were sent.')).toBeInTheDocument();
  expect(screen.getByText('Matches')).toBeInTheDocument();
  expect(screen.getByText('POS-RECEIPT-MISSING-TENDER')).toBeVisible();
  const flagged = screen.getByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Missing tender detail' })).toBeVisible();
  expect(
    within(flagged).getByRole('link', { name: 'Open case CASE-TENDER-MISSING' })
  ).toHaveAttribute('href', '/cases/case-tender-missing');
});

it('shows a fully discounted zero-value sale as balanced without a missing-tender warning', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        amount: '0.00',
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [
            {
              line_no: 1,
              item_code: 'ZERO-COST',
              description: null,
              quantity: 1,
              unit_price: '10.00',
              original_unit_price: null,
              price_override_reason: null,
              source_attributes: null,
              gross_amount: '10.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0.00',
              discount_amount: '10.00',
              return_reason: null,
            },
          ],
          discount_count: 1,
          discounts: [
            {
              id: 'discount-1',
              kind: 'Coupon',
              code: 'FULL-WAIVER',
              description: 'Full value coupon',
              line_no: 1,
              amount: '10.00',
            },
          ],
          totals: {
            gross: '10.00',
            discounts: '10.00',
            tax: '0.00',
            net: '0.00',
            expected_total: '0.00',
            tendered: '0.00',
          },
          total_variance: '0.00',
          tender_variance: null,
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByText('Matches')).toBeInTheDocument();
  expect(screen.queryByText('Tender detail missing')).not.toBeInTheDocument();
  expect(screen.getByText('No tenders were sent.')).toBeInTheDocument();
  expect(screen.getByText('Discounts').nextElementSibling).toHaveTextContent('$10.00');
  const discountTable = screen.getByRole('table', { name: 'Discounts, coupons and vouchers' });
  expect(
    within(discountTable).getByRole('row', {
      name: /Coupon FULL-WAIVER Full value coupon Line 1 \$10\.00/,
    })
  ).toBeVisible();
});

it('flags header-only sales while keeping balanced tender evidence separate', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 0,
          lines: [],
          tender_count: 1,
          tender_variance: '0.00',
          tenders: [{ id: 'cash', tender_type: 'Cash', amount: '100.00', reference: 'R-1' }],
        },
        errors: [
          {
            id: 'missing-detail',
            code: 'ITEM_DETAIL_MISSING',
            family: 'Item',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '100.00',
            case_id: 'case-missing-detail',
            case_number: 'CASE-MISSING-DETAIL',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Item detail missing' })).toBeVisible();
  expect(within(flagged).getByText('Open case CASE-MISSING-DETAIL')).toBeVisible();
  expect(
    await screen.findByText(
      'Tender total matches the transaction amount. Item total is unverified because no item lines were sent.'
    )
  ).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Product not found' })).not.toBeInTheDocument();
});

it('shows an explicit source-versus-loaded line count when item detail is partial', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const line = {
    line_no: 1,
    item_code: 'SKU-LOADED-1',
    description: 'Loaded receipt line',
    quantity: '1',
    unit_price: '40.00',
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: '40.00',
    tax_code: null,
    tax_rate: '0',
    tax_amount: '0.00',
    discount_amount: '0.00',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        source: {
          source_system: 'POS',
          source_record_id: 'POS-RECORD-PARTIAL',
          source_version: '1',
          delivery_id: 'delivery-partial',
          status: 'Processed',
          received_at: '2026-10-01T10:00:00Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'hash-partial',
          quarantine_reason: null,
          payload: { text: JSON.stringify({ expected_line_count: 2 }), truncated: false },
        },
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [line],
          tender_count: 1,
          tenders: [{ id: 'cash-partial', tender_type: 'Cash', amount: '100.00', reference: null }],
          totals: {
            gross: '40.00',
            discounts: '0.00',
            tax: '0.00',
            net: '40.00',
            expected_total: '40.00',
            tendered: '100.00',
          },
          total_variance: '-60.00',
          tender_variance: '0.00',
        },
        errors: [
          {
            id: 'partial-detail-error',
            code: 'ITEM_DETAIL_MISSING',
            family: 'Item',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '100.00',
            case_id: 'case-partial-detail',
            case_number: 'CASE-PARTIAL-DETAIL',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/lines`]: {
        items: [line],
        total: 1,
        counts: { all: 1, discounted: 0, price_override: 0, returned: 0 },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Item detail missing' })).toBeVisible();
  expect(within(flagged).getByText('Open case CASE-PARTIAL-DETAIL')).toBeVisible();
  expect(
    screen.getByText(
      /POS declares 2 item lines; 1 loaded\. Keep line totals unverified until complete source detail is synchronized, then re-audit\./
    )
  ).toBeVisible();
  const amountCheck = screen.getByRole('heading', { name: /Amount check/ }).closest('.tx-split');
  expect(amountCheck).toHaveTextContent('Incomplete item detail');
  expect(amountCheck).toHaveTextContent('Loaded items');
  expect(amountCheck).toHaveTextContent('Loaded calculated total');
  expect(amountCheck).toHaveTextContent('Unverified · 1/2');
  expect(amountCheck).toHaveTextContent('Paid vs amount');
  expect(amountCheck).toHaveTextContent('Matches');
  const loadedLine = await screen.findByText('SKU-LOADED-1');
  expect(loadedLine.closest('tr')).toHaveTextContent('Loaded receipt line');
  expect(screen.queryByRole('link', { name: 'Product not found' })).not.toBeInTheDocument();
});

it('does not claim an expected item-line count from a truncated source payload', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        source: {
          source_system: 'POS',
          source_record_id: 'POS-RECORD-TRUNCATED',
          source_version: '1',
          delivery_id: 'delivery-truncated',
          status: 'Processed',
          received_at: '2026-10-01T10:00:00Z',
          source_event_time: '2026-10-01T10:00:00Z',
          payload_hash: 'hash-truncated',
          quarantine_reason: null,
          payload: { text: JSON.stringify({ expected_line_count: 2 }), truncated: true },
        },
        errors: [
          {
            id: 'partial-detail-error',
            code: 'ITEM_DETAIL_MISSING',
            family: 'Item',
            detection_origin: 'Sales audit',
            severity: 'High',
            confidence: 'Not assessed',
            close_impact: 'Yes',
            amount: '100.00',
            case_id: 'case-partial-detail',
            case_number: 'CASE-PARTIAL-DETAIL',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByRole('link', { name: 'Item detail missing' })).toBeVisible();
  expect(screen.queryByText(/declares \d+ item lines/)).not.toBeInTheDocument();
});

it('offers receipt detail additions from the transaction correction menu', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: { ...detail.detail, status: 'Balanced', line_count: 1 },
        reference_field_definitions: [
          { code: 'COLOR_CODE', name: 'Color', level: 'Item' },
          { code: 'PAYMENT_KIND', name: 'Payment kind', level: 'Tender' },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );
  await userEvent.click(await screen.findByRole('button', { name: 'Propose correction' }));
  expect(screen.getByRole('menuitem', { name: 'Add item' })).toBeInTheDocument();
  expect(screen.getByRole('menuitem', { name: 'Correct item details' })).toBeInTheDocument();
  expect(screen.getByRole('menuitem', { name: 'Add tender' })).toBeInTheDocument();
  expect(screen.getByRole('menuitem', { name: 'Item reference fields' })).toBeInTheDocument();
  expect(screen.getByRole('menuitem', { name: 'Tender reference fields' })).toBeInTheDocument();
});

it('offers governed correction proposals to Sales Auditors', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('analyst'),
    {
      [`GET ${TX}`]: detail,
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );
  await userEvent.click(await screen.findByRole('button', { name: 'Propose correction' }));
  expect(screen.getByRole('menuitem', { name: 'Employee details' })).toBeInTheDocument();
});

it('offers governed correction proposals to admins, matching the API permission', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('admin'),
    {
      [`GET ${TX}`]: detail,
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );
  expect(await screen.findByRole('button', { name: 'Propose correction' })).toBeInTheDocument();
});

it('shows configured transaction reference names on the receipt', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        user_references: { LOYALTY_ID: 'L-456' },
        reference_field_definitions: [
          { code: 'LOYALTY_ID', name: 'Loyalty number', level: 'Transaction' },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByText(/Loyalty number: L-456/)).toBeInTheDocument();
});

it('shows recorded loyalty redemption attributes without implying balance authorization', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        customer_attributes: {
          LOYALTY_POINTS_REDEEMED: '250',
          LOYALTY_VALUE_APPLIED: '5.00',
        },
        reference_field_definitions: [
          { code: 'LOYALTY_POINTS_REDEEMED', name: 'Points redeemed', level: 'Customer' },
          { code: 'LOYALTY_VALUE_APPLIED', name: 'Loyalty value applied', level: 'Customer' },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByText('Points redeemed')).toBeVisible();
  expect(screen.getByText('250')).toBeVisible();
  expect(screen.getByText('Loyalty value applied')).toBeVisible();
  expect(screen.getByText('5.00')).toBeVisible();
  expect(screen.queryByText(/loyalty balance (?:verified|authorized)/i)).not.toBeInTheDocument();
});

it('reports which transactions were checked by audit refresh', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const openTenderFinding = {
    id: 'open-tender-finding',
    code: 'TENDER_NOT_FOUND',
    family: 'Tender',
    detection_origin: 'Sales audit',
    severity: 'High',
    confidence: 'High',
    status: 'Open',
    close_impact: 'Yes',
    amount: '100.00',
    case_id: 'case-tender-open',
    case_number: 'CASE-TENDER-OPEN',
    case_status: 'Open',
  };
  let refreshAttempts = 0;
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('finance', 'finance@example.test', {
      screens: [
        {
          key: 'cases',
          path: '/cases',
          label: 'Cases',
          group: 'Audit',
          allowed: true,
          roles: ['finance'],
        },
      ],
    }),
    {
      [`GET ${TX}`]: { ...detail, errors: [openTenderFinding] },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
      'POST /api/reconcile/refresh-errors': () =>
        ++refreshAttempts === 1
          ? apiFailure('Audit refresh service is temporarily unavailable.', 503)
          : {
              transactions_examined: 0,
              exception_details_examined: 1,
              cases_created: 0,
              new_exception_detail_cases: 1,
              returns_linked: 1,
              transactions_not_reaudited_by_status: { Exception: 1 },
            },
    }
  );
  const refresh = await screen.findByRole('button', { name: 'Refresh audit errors' });
  expect(screen.getByRole('link', { name: 'Open case CASE-TENDER-OPEN' })).toBeInTheDocument();
  await userEvent.click(refresh);
  expect(
    await screen.findByText('Audit refresh service is temporarily unavailable.')
  ).toBeVisible();
  expect(refresh).toBeEnabled();
  expect(screen.queryByText(/Reconciled 0 unmatched transaction/)).toBeNull();

  await userEvent.click(refresh);
  expect(await screen.findByText(/Audit refreshed: 0 unmatched transactions/)).toHaveTextContent(
    'Audit refreshed: 0 unmatched transactions; 1 exception transaction checked; 1 new case created. 1 return reference linked.'
  );
  expect(
    screen.getByText(/Existing transactions were not re-reconciled: 1 Exception/)
  ).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Tender not found' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open case CASE-TENDER-OPEN' })).toBeInTheDocument();
  expect(
    calls('post', '/api/reconcile/refresh-errors').map(([, , config]) => config.params)
  ).toEqual([
    { business_date: '2026-10-01', store_id: 'S1' },
    { business_date: '2026-10-01', store_id: 'S1' },
  ]);
  expect(refreshAttempts).toBe(2);
});

it('holds audit refresh until the Store Day is operationally closed', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('finance'),
    {
      [`GET ${TX}`]: { ...detail, store_day_status: 'Auditing' },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByRole('button', { name: 'Refresh audit errors' })).toBeDisabled();
  expect(screen.getByText('Available after the Store Day is operationally closed.')).toBeVisible();
  expect(calls('post', '/api/reconcile/refresh-errors')).toHaveLength(0);
});

it('routes to Store Days when no Store Day exists for the transaction', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    ME('finance'),
    {
      [`GET ${TX}`]: { ...detail, store_day_status: null },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByRole('button', { name: 'Refresh audit errors' })).toBeDisabled();
  const reviewLink = screen.getByRole('link', { name: 'Review this Store Day' });
  expect(reviewLink.parentElement).toHaveTextContent(/No Store Day record was found/);
  expect(reviewLink).toHaveAttribute(
    'href',
    '/store-days?tab=days&store_id=S1&date_from=2026-10-01&date_to=2026-10-01'
  );
  expect(calls('post', '/api/reconcile/refresh-errors')).toHaveLength(0);
});

it('shows customer contact and address details when the transaction includes them', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        customer_details: {
          name: 'Tom',
          work_phone: '716-298-1822',
          email: 'tom@example.test',
          birthdate: '1978-09-15',
          address_line_1: '1246 Everett Avenue',
          city: 'Louisville',
          state: 'KY',
          postal_code: '40204',
          country: 'US',
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );
  expect(await screen.findByText('Tom')).toBeInTheDocument();
  expect(screen.getByText('tom@example.test')).toBeInTheDocument();
  expect(screen.getByText('1246 Everett Avenue')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Propose correction' }));
  expect(screen.getByRole('menuitem', { name: 'Customer details' })).toBeInTheDocument();
});

const detail = {
  id: 't1',
  transaction_number: 'POS-100',
  business_date: '2026-10-01',
  store_day_status: 'Closed',
  store_id: 'S1',
  source_system: 'POS',
  transaction_type: 'Sale',
  amount: '100.00',
  reconciliation_status: 'Matched',
  payment_reference: 'REF-1',
  detail: {
    status: 'No detail',
    line_count: 0,
    lines_truncated: false,
    lines: [],
    discount_count: 0,
    discounts_truncated: false,
    discounts: [],
    tax_count: 0,
    taxes_truncated: false,
    taxes: [],
    tender_count: 0,
    tenders_truncated: false,
    tenders: [],
    totals: null,
    total_variance: null,
    tender_variance: null,
  },
  returns: null,
  event_timestamp: '2026-10-01T10:00:00Z',
  processing_timestamp: '2026-10-01T10:00:05Z',
  register_id: 'R1',
  tender_type: 'Card',
  currency: 'USD',
  settlement_reference: null,
  settlement_date: '2026-10-01',
  transaction_subtype: null,
  channel_id: 'store',
  quantity: null,
  source_lineage: 'pos-map-v1',
  disposition: 'Closed',
  source_record_id: null,
  source: null,
  cases: [],
  cases_truncated: false,
  errors: [],
  errors_truncated: false,
  linked_transactions: [],
  adjustments: [],
  adjustments_truncated: false,
};

it('shows the Sale and Return sides of a source exchange with their tenders and lineage', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        transaction_type: 'Return',
        exchange_group: {
          source_transaction_group_id: 'source-event-44',
          components: [
            {
              id: 't1',
              transaction_type: 'Return',
              amount: '-10.00',
              currency: 'USD',
              source_record_id: 'POS-EVENT-44-R',
              tenders: [{ type: 'StoreCredit', amount: '-10.00' }],
            },
            {
              id: 'exchange-S',
              transaction_type: 'Sale',
              amount: '15.00',
              currency: 'USD',
              source_record_id: 'POS-EVENT-44-S',
              tenders: [
                { type: 'StoreCredit', amount: '10.00' },
                { type: 'Cash', amount: '5.00' },
              ],
            },
          ],
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const exchangeTable = await screen.findByRole('table', { name: 'Exchange components' });
  expect(screen.getByText(/source-event-44/)).toBeInTheDocument();
  expect(
    within(exchangeTable).getByRole('link', { name: /Sale · transaction exchange-S/ })
  ).toHaveAttribute('href', '/transactions/exchange-S');
  expect(within(exchangeTable).getByText('POS-EVENT-44-R')).toBeInTheDocument();
  expect(within(exchangeTable).getByText('POS-EVENT-44-S')).toBeInTheDocument();
  expect(
    within(exchangeTable).getByText(/StoreCredit.*\$10\.00.*Cash.*\$5\.00/)
  ).toBeInTheDocument();
});

it.each([
  {
    testCase: 'keeps tender shortfall separate from balanced item total',
    calculatedTotal: '100.00',
    tendered: '97.00',
    totalVariance: '0.00',
    tenderVariance: '-3.00',
    calculatedDisplay: '$100.00',
    transactionDisplay: '$100.00',
    itemsCheck: 'Matches',
    paidCheck: '$3.00 short',
  },
  {
    testCase: 'keeps header/detail overage separate from balanced tender total',
    calculatedTotal: '103.00',
    tendered: '100.00',
    totalVariance: '3.00',
    tenderVariance: '0.00',
    calculatedDisplay: '$103.00',
    transactionDisplay: '$100.00',
    itemsCheck: '$3.00',
    paidCheck: 'Matches',
  },
])('$testCase', async (scenario) => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const amount = '100.00';
  const line = {
    line_no: 1,
    item_code: 'SKU-1',
    description: 'Sample item',
    quantity: '1',
    unit_price: scenario.calculatedTotal,
    original_unit_price: null,
    price_override_reason: null,
    source_attributes: null,
    gross_amount: scenario.calculatedTotal,
    tax_code: null,
    tax_rate: '0',
    tax_amount: '0.00',
    discount_amount: '0.00',
    return_reason: null,
  };
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        amount,
        reconciliation_status: 'Exception',
        detail: {
          ...detail.detail,
          status: 'Unbalanced',
          line_count: 1,
          lines: [line],
          tender_count: 1,
          tenders: [
            { id: 'cash-1', tender_type: 'Cash', amount: scenario.tendered, reference: null },
          ],
          totals: {
            gross: scenario.calculatedTotal,
            discounts: '0.00',
            tax: '0.00',
            net: scenario.calculatedTotal,
            expected_total: scenario.calculatedTotal,
            tendered: scenario.tendered,
          },
          total_variance: scenario.totalVariance,
          tender_variance: scenario.tenderVariance,
        },
        errors: [
          {
            id: 'out-of-balance',
            code: 'TRAN_OUT_BAL',
            family: 'Transaction',
            detection_origin: 'Sales audit',
            severity: 'Error',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '3.00',
            case_id: 'case-out-of-balance',
            case_number: 'CASE-OUT-OF-BALANCE',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByRole('link', { name: 'Transaction out of balance' })).toBeVisible();
  expect(screen.getByText('Calculated total').nextElementSibling).toHaveTextContent(
    scenario.calculatedDisplay
  );
  expect(screen.getByText('Transaction amount').nextElementSibling).toHaveTextContent(
    scenario.transactionDisplay
  );
  expect(screen.getByText('Items vs amount').nextElementSibling).toHaveTextContent(
    scenario.itemsCheck
  );
  expect(screen.getByText('Paid vs amount').nextElementSibling).toHaveTextContent(
    scenario.paidCheck
  );
});

it('pages through a return comparison and retains the all-item over-return finding', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const initialItems = Array.from({ length: 100 }, (_, index) => ({
    item_code: `SKU-${String(index).padStart(3, '0')}`,
    description: `Product ${index}`,
    returned_qty: '1',
    sold_qty: '1',
    already_returned_qty: '0',
    reason: null,
    over_returned: index === 99,
  }));
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        transaction_type: 'Return',
        returns: {
          is_return: true,
          original_reference: 'SALE-1',
          original: {
            id: 'sale-1',
            business_date: '2026-09-30',
            amount: '100.00',
            currency: 'USD',
            source_record_id: 'SALE-1',
          },
          items: initialItems,
          items_total: 101,
          items_truncated: true,
          over_returned: true,
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
      [`GET ${TX}/return-items`]: {
        items: [
          {
            item_code: 'SKU-100',
            description: 'Product 100',
            returned_qty: '1',
            sold_qty: '0',
            already_returned_qty: '0',
            reason: 'Receipt required',
            over_returned: true,
          },
        ],
        total: 101,
        has_more: false,
        over_returned: true,
      },
    }
  );

  expect(await screen.findByRole('heading', { name: /^Return/ })).toBeVisible();
  const originalSale = screen.getByRole('link', { name: 'transaction sale-1' });
  expect(originalSale).toHaveAttribute('href', '/transactions/sale-1');
  expect(
    screen.getByText(
      (_, element) =>
        element?.tagName === 'SMALL' && element.textContent === 'Source record: SALE-1'
    )
  ).toBeVisible();
  expect(screen.getByText('Returns more than was sold')).toBeVisible();
  expect(screen.getByText(/Showing 100 of 101 item codes/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Load next 1 return items' }));
  expect(await screen.findByText('SKU-100')).toBeVisible();
  expect(screen.getAllByText('Over-returned')).toHaveLength(2);
  expect(calls('get', `${TX}/return-items`)[0][1].params).toEqual({ offset: 100, limit: 100 });
});

it('pages through item lines for a return linked from its original sale', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const initialItems = Array.from({ length: 100 }, (_, index) => ({
    item_code: `SKU-${String(index).padStart(3, '0')}`,
    quantity: '1',
  }));
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        returns: {
          is_return: false,
          returns: [
            {
              id: 'return-1',
              business_date: '2026-10-02',
              amount: '-101.00',
              currency: 'USD',
              reason: null,
              status: 'Exception',
              items: initialItems,
              items_truncated: true,
              item_count: 101,
            },
          ],
          returns_truncated: true,
          returns_total: 2,
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
      [`GET ${TX}/return-items`]: {
        items: [{ item_code: 'SKU-100', quantity: '1' }],
        total: 101,
        has_more: false,
      },
      [`GET ${TX}/returns`]: {
        items: [
          {
            id: 'return-2',
            business_date: '2026-10-03',
            amount: '-1.00',
            currency: 'USD',
            reason: 'Customer request',
            status: 'Matched',
            items: [{ item_code: 'SKU-200', quantity: '1' }],
            items_truncated: false,
            item_count: 1,
          },
        ],
        total: 2,
        has_more: false,
      },
    }
  );

  expect(await screen.findByText(/Showing 100 of 101 item lines/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Load next 1 return items' }));
  expect(await screen.findByText(/1 × SKU-100/)).toBeVisible();
  expect(calls('get', `${TX}/return-items`)[0][1].params).toEqual({
    offset: 100,
    limit: 100,
    return_id: 'return-1',
  });
  await userEvent.click(screen.getByRole('button', { name: 'Load more returns' }));
  expect(await screen.findByRole('link', { name: 'Return on 2026-10-03' })).toBeVisible();
  expect(calls('get', `${TX}/returns`)[0][1].params).toEqual({ offset: 1, limit: 100 });
});

it('explains a missing original sale without exposing a product brand', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        transaction_type: 'Return',
        returns: {
          is_return: true,
          original_reference: 'SALE-MISSING',
          cross_store_candidates: [
            {
              id: 'sale-at-other-store',
              store_id: 'S1',
              business_date: '2026-09-30',
              amount: '56.50',
              currency: 'USD',
              source_record_id: 'SALE-MISSING',
            },
          ],
          over_returned: false,
          items: [
            {
              item_code: 'P-100',
              returned_qty: '1',
              sold_qty: null,
              already_returned_qty: '0',
              over_returned: false,
            },
          ],
          items_total: 1,
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByText('SALE-MISSING')).toBeVisible();
  expect(screen.getByText(/was found for this Store/)).toBeVisible();
  expect(screen.getAllByText(/cross-store return policy/)).toHaveLength(2);
  expect(screen.getByText(/Sold quantity cannot be verified/)).toBeVisible();
  const crossStoreTable = screen.getByRole('region', { name: 'Cross-store sale candidates' });
  expect(within(crossStoreTable).getByText('S1')).toBeVisible();
  expect(
    within(crossStoreTable).getByRole('link', { name: 'sale-at-other-store' })
  ).toHaveAttribute('href', '/transactions/sale-at-other-store');
  expect(within(crossStoreTable).getByText(/not linked/)).toBeVisible();
  expect(screen.queryByText('Returns more than was sold')).not.toBeInTheDocument();
  expect(screen.queryByText(/Nimbus|Oracle/i)).not.toBeInTheDocument();
});

it('shows every same-reference cross-Store candidate without linking an ambiguous return', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        transaction_type: 'Return',
        returns: {
          is_return: true,
          original_reference: 'SALE-AMBIGUOUS',
          original: null,
          cross_store_candidates: [
            {
              id: 'sale-candidate-1',
              store_id: 'S1',
              business_date: '2026-09-30',
              amount: '56.50',
              currency: 'USD',
              source_record_id: 'SALE-AMBIGUOUS',
            },
            {
              id: 'sale-candidate-2',
              store_id: 'S3',
              business_date: '2026-09-29',
              amount: '56.50',
              currency: 'USD',
              source_record_id: 'SALE-AMBIGUOUS',
            },
          ],
          cross_store_candidates_truncated: false,
          over_returned: false,
          items: [
            {
              item_code: 'SKU-200',
              returned_qty: '1',
              sold_qty: null,
              already_returned_qty: '0',
              over_returned: false,
            },
          ],
          items_total: 1,
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const candidates = await screen.findByRole('region', { name: 'Cross-store sale candidates' });
  expect(within(candidates).getByRole('link', { name: 'sale-candidate-1' })).toHaveAttribute(
    'href',
    '/transactions/sale-candidate-1'
  );
  expect(within(candidates).getByRole('link', { name: 'sale-candidate-2' })).toHaveAttribute(
    'href',
    '/transactions/sale-candidate-2'
  );
  expect(within(candidates).getAllByRole('row')).toHaveLength(3);
  expect(within(candidates).getByText(/These sales are not linked/)).toBeVisible();
  expect(screen.getByText(/Sold quantity cannot be verified/)).toBeVisible();
  expect(screen.queryByText('Cross-Store link')).not.toBeInTheDocument();
  expect(screen.queryByText('Returns more than was sold')).not.toBeInTheDocument();
});

it('identifies a linked cross-Store return and names the original Store', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        store_id: 'S2',
        transaction_type: 'Return',
        returns: {
          is_return: true,
          original_reference: 'SALE-100',
          original: {
            id: 'sale-at-S1',
            store_id: 'S1',
            business_date: '2026-09-30',
            amount: '56.50',
            currency: 'USD',
            source_record_id: 'POS-SALE-100',
          },
          items: [],
          items_total: 0,
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByText('Cross-Store link')).toBeVisible();
  expect(screen.getByText(/at Store S1/)).toBeVisible();
  expect(screen.getByText(/POS-SALE-100/)).toBeVisible();
});

it('hides a linked cross-Store sale when its Store is outside the user scope', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        transaction_type: 'Return',
        returns: {
          is_return: true,
          original_reference: 'SALE-100',
          original_restricted: true,
          original: null,
          cross_store_candidates: [],
          items: [],
          items_total: 0,
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(
    await screen.findByText(/original sale is linked but is outside your Store access/i)
  ).toBeVisible();
  expect(
    screen.queryByRole('region', { name: 'Cross-store sale candidates' })
  ).not.toBeInTheDocument();
});

it('distinguishes a return without a receipt reference from a missing sale lookup', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        transaction_type: 'Return',
        returns: { is_return: true, original_reference: null, items: [], items_total: 0 },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  expect(await screen.findByText(/No original sale was referenced/)).toBeVisible();
  expect(screen.getByText(/return without a receipt/)).toBeVisible();
  expect(screen.queryByText('SALE-MISSING')).not.toBeInTheDocument();
});

async function renderTransactionWithTenders(tenderTypes: string[]) {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  const tendered = tenderTypes.map((tender_type, index) => ({
    id: `tender-${index + 1}`,
    tender_type,
    amount: tender_type === 'Cash' ? '60.00' : '40.00',
    reference: null,
    authorization: null,
    source_attributes: null,
  }));
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          status: 'Balanced',
          tender_count: tendered.length,
          tenders: tendered,
          totals: {
            gross: '100.00',
            discounts: '0.00',
            tax: '0.00',
            net: '100.00',
            expected_total: '100.00',
            tendered: '100.00',
          },
          tender_variance: '0.00',
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );
}

it('does not show card processor guidance for a cash-only transaction', async () => {
  const guidance = /Processor settlement is compared with card tenders only/;

  await renderTransactionWithTenders(['Cash']);
  expect(screen.queryByText(guidance)).not.toBeInTheDocument();
});

it('shows card processor guidance when card is one part of a split tender', async () => {
  const guidance = /Processor settlement is compared with card tenders only/;
  await renderTransactionWithTenders(['Cash', 'Card']);
  expect(await screen.findByText('Paid with')).toBeInTheDocument();
  expect(await screen.findByText(guidance)).toBeInTheDocument();
  const tenderTable = screen.getByRole('table', { name: 'Paid with' });
  expect(tenderTable.closest('.tx-financial-overview')).not.toBeNull();
  expect(tenderTable).toHaveClass('data-table');
  expect(within(tenderTable).getByRole('columnheader', { name: 'Authorization' })).toBeVisible();
  expect(within(tenderTable).getByRole('row', { name: /Cash.*\$60\.00/ })).toBeVisible();
  expect(within(tenderTable).getByRole('row', { name: /Card.*\$40\.00/ })).toBeVisible();
  expect(screen.getByRole('heading', { name: /Amount check/ })).toHaveTextContent('Balanced');
  expect(screen.getByText(/Tender total matches the transaction amount/)).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Why this transaction is flagged' })).toBeNull();
});

it('shows a configured Gift Card tender reference and includes its amount in the balance', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        detail: {
          ...detail.detail,
          status: 'Balanced',
          tender_count: 1,
          tender_variance: '0.00',
          tenders: [
            {
              id: 'gift-card-tender',
              tender_type: 'GiftCard',
              amount: '100.00',
              reference: 'GC-2048',
              authorization: 'AUTH-77',
            },
          ],
        },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const tenderTable = screen.getByRole('table', { name: 'Paid with' });
  const tenderRow = within(tenderTable).getByRole('row', {
    name: /Gift Card GC-2048 AUTH-77 \$100\.00/,
  });
  expect(tenderRow).toBeVisible();
  expect(screen.getByRole('heading', { name: /Amount check/ })).toHaveTextContent('Balanced');
  expect(screen.getByText(/Tender total matches the transaction amount/)).toBeVisible();
  expect(screen.queryByText(/gift card balance was authorized/i)).not.toBeInTheDocument();
});

it('shows the configured over-discount finding beside the affected item and coupon', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        amount: '0.01',
        reconciliation_status: 'Exception',
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [
            {
              line_no: 1,
              item_code: 'SKU-OVER',
              description: 'Sample item',
              quantity: '1',
              unit_price: '10.00',
              gross_amount: '10.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0.00',
            },
          ],
          discount_count: 1,
          discounts: [
            {
              id: 'discount-over',
              kind: 'Coupon',
              code: 'COUPON-OVER',
              description: 'Business rule boundary case',
              line_no: 1,
              amount: '10.01',
            },
          ],
        },
        errors: [
          {
            id: 'discount-over-error',
            code: 'DISCOUNT_EXCEEDS_ITEM_PRICE',
            family: 'Item',
            detection_origin: 'Sales audit',
            severity: 'Medium',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '0.01',
            case_id: 'case-discount-over',
            case_number: 'CASE-DISCOUNT-OVER',
            case_status: 'Open',
          },
        ],
      },
      'GET /api/transactions/t1/lines': {
        items: [
          {
            line_no: 1,
            item_code: 'SKU-OVER',
            description: 'Sample item',
            quantity: '1',
            unit_price: '10.00',
            original_unit_price: null,
            price_override_reason: null,
            source_attributes: null,
            gross_amount: '10.00',
            tax_code: null,
            tax_rate: '0',
            tax_amount: '0.00',
            discount_amount: '10.01',
            return_reason: null,
          },
        ],
        total: 1,
        counts: { all: 1, discounted: 1, price_override: 0, returned: 0 },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Discount exceeds item price' })).toBeVisible();
  await screen.findByText('SKU-OVER');
  const itemRow = screen.getAllByRole('row').find((row) => row.textContent?.includes('SKU-OVER'));
  expect(itemRow).toHaveTextContent('$10.00');
  const discountTable = screen.getByRole('table', { name: 'Discounts, coupons and vouchers' });
  expect(
    within(discountTable).getByRole('row', {
      name: /Coupon COUPON-OVER Business rule boundary case Line 1 \$10\.01/,
    })
  ).toBeVisible();
});

it('shows a configured whole-sale coupon overage separately from the recorded transaction and coupon amounts', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        reconciliation_status: 'Exception',
        detail: {
          ...detail.detail,
          status: 'Balanced',
          discount_count: 1,
          discounts: [
            {
              id: 'whole-sale-coupon',
              kind: 'Coupon',
              code: 'COUPON-OVER-SALE',
              description: 'Whole-sale coupon',
              line_no: null,
              amount: '125.01',
            },
          ],
        },
        errors: [
          {
            id: 'transaction-discount-error',
            code: 'DISCOUNT_EXCEEDS_TRANSACTION',
            family: 'Transaction',
            detection_origin: 'Sales audit',
            severity: 'Medium',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '25.01',
            case_id: 'case-transaction-discount',
            case_number: 'CASE-TRANSACTION-DISCOUNT',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(
    within(flagged).getByRole('link', { name: 'Discount exceeds transaction amount' })
  ).toBeVisible();
  expect(within(flagged).getByText('$25.01')).toBeVisible();
  expect(screen.getByText('$100.00', { selector: '.tx-facts b' })).toBeVisible();
  const discountTable = screen.getByRole('table', { name: 'Discounts, coupons and vouchers' });
  expect(
    within(discountTable).getByRole('row', {
      name: /Coupon COUPON-OVER-SALE Whole-sale coupon Whole sale \$125\.01/,
    })
  ).toBeVisible();
});

it('shows the negative Sale line and its configured finding together', async () => {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>,
    undefined,
    {
      [`GET ${TX}`]: {
        ...detail,
        reconciliation_status: 'Exception',
        detail: {
          ...detail.detail,
          status: 'Balanced',
          line_count: 1,
          lines: [
            {
              line_no: 2,
              item_code: 'SKU-NEG-1',
              description: 'Sale line with a negative unit price',
              quantity: '1',
              unit_price: '-5.00',
              gross_amount: '-5.00',
              tax_code: null,
              tax_rate: '0',
              tax_amount: '0.00',
            },
          ],
        },
        errors: [
          {
            id: 'negative-sale-price-error',
            code: 'NEGATIVE_SELLING_PRICE',
            family: 'Transaction Audit',
            detection_origin: 'Sales audit',
            severity: 'Medium',
            confidence: 'High',
            close_impact: 'Yes',
            amount: '5.00',
            case_id: 'case-negative-price',
            case_number: 'CASE-NEGATIVE-PRICE',
            case_status: 'Open',
          },
        ],
      },
      [`GET ${TX}/lines`]: {
        items: [
          {
            line_no: 2,
            item_code: 'SKU-NEG-1',
            description: 'Sale line with a negative unit price',
            quantity: '1',
            unit_price: '-5.00',
            original_unit_price: null,
            price_override_reason: null,
            source_attributes: null,
            gross_amount: '-5.00',
            tax_code: null,
            tax_rate: '0',
            tax_amount: '0.00',
            discount_amount: '0.00',
            return_reason: null,
          },
        ],
        total: 1,
        counts: { all: 1, discounted: 0, price_override: 0, returned: 0 },
      },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
    }
  );

  const flagged = await screen.findByRole('region', { name: 'Why this transaction is flagged' });
  expect(within(flagged).getByRole('link', { name: 'Negative selling price' })).toBeVisible();
  expect(within(flagged).getByText('$5.00')).toBeVisible();
  const line = await screen.findByText('SKU-NEG-1');
  expect(line.closest('tr')).toHaveTextContent(/-\$5\.00/);
});

const change = (over: Record<string, unknown>) => ({
  id: 'a1',
  field: 'Amount',
  before: '100.00',
  after: '95.00',
  change: '-5.00',
  status: 'Approved',
  applied: true,
  rationale: 'Keying error',
  proposed_by: 'clerk',
  proposed_at: '2026-10-02T09:00:00Z',
  reviewed_by: 'approver',
  reviewed_at: '2026-10-02T10:00:00Z',
  ...over,
});

function open(changes: object) {
  const value = { id: 't1' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  mockApi({
    [`GET ${TX}`]: detail,
    [`GET ${TX}/changes`]: changes,
    [`GET ${TX}/comments`]: { items: [], has_more: false },
    [`GET ${TX}/errors`]: { items: [] },
    [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
  });
  render(
    <Suspense fallback="loading">
      <TransactionPage params={params} />
    </Suspense>
  );
}

describe('Transaction page: change history', () => {
  it('does not apply a previous transaction history response after navigating to another transaction', async () => {
    let finish!: (value: unknown) => void;
    const paramsFor = (id: string) => {
      const value = { id };
      return Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    };
    const view = await renderAs(
      <Suspense fallback="loading">
        <TransactionPage params={paramsFor('t1')} />
      </Suspense>,
      undefined,
      {
        [`GET ${TX}`]: detail,
        [`GET ${TX}/changes`]: {
          currency: 'USD',
          truncated: false,
          changes: [change({ rationale: 'Old transaction correction' })],
        },
        'GET /api/transactions/t1/comments': { items: [], has_more: false },
        'GET /api/transactions/t1/errors': { items: [] },
        'GET /api/transactions/t1/audit-trail': {
          items: [],
          total: 0,
          page: 1,
          page_size: 25,
          pages: 0,
        },
        'GET /api/transactions/t2': { ...detail, id: 't2', payment_reference: 'REF-2' },
        'GET /api/transactions/t2/changes': () =>
          new Promise((resolve) => {
            finish = resolve;
          }),
        'GET /api/transactions/t2/comments': { items: [], has_more: false },
        'GET /api/transactions/t2/errors': { items: [] },
        'GET /api/transactions/t2/audit-trail': {
          items: [],
          total: 0,
          page: 1,
          page_size: 25,
          pages: 0,
        },
      }
    );

    expect(await screen.findByText('Old transaction correction')).toBeInTheDocument();
    view.rerender(
      <Suspense fallback="loading">
        <TransactionPage params={paramsFor('t2')} />
      </Suspense>
    );
    expect(await screen.findByText('REF-2')).toBeInTheDocument();
    expect(screen.queryByText('Old transaction correction')).not.toBeInTheDocument();

    finish({
      currency: 'USD',
      truncated: false,
      changes: [change({ rationale: 'New transaction correction' })],
    });
    expect(await screen.findByText('New transaction correction')).toBeInTheDocument();
  });

  it('shows each correction with the value before and after it, and who approved it', async () => {
    open({
      currency: 'USD',
      truncated: false,
      changes: [
        change({}),
        change({
          id: 'a2',
          field: 'Tender',
          before: 'Card',
          after: 'Cash',
          change: null,
          rationale: 'Paid in cash',
        }),
      ],
    });

    expect(await screen.findByRole('heading', { name: 'Change history' })).toBeInTheDocument();
    const amount = screen.getByText('Keying error').closest('tr') as HTMLElement;
    expect(within(amount).getByText('$100.00')).toBeInTheDocument();
    expect(within(amount).getByText('$95.00')).toBeInTheDocument();
    expect(within(amount).getByText(/approved by approver/)).toBeInTheDocument();

    const tender = screen.getByText('Paid in cash').closest('tr') as HTMLElement;
    expect(within(tender).getByText('Card')).toBeInTheDocument();
    expect(within(tender).getByText('Cash')).toBeInTheDocument();
  });

  it('marks a pending or rejected correction as not applied', async () => {
    open({
      currency: 'USD',
      truncated: false,
      changes: [
        change({
          id: 'p',
          status: 'Proposed',
          applied: false,
          reviewed_by: null,
          reviewed_at: null,
        }),
        change({ id: 'r', status: 'Rejected', applied: false, rationale: 'Not valid' }),
      ],
    });
    expect(await screen.findByText('Proposed · not applied')).toBeInTheDocument();
    expect(screen.getByText('Rejected · not applied')).toBeInTheDocument();
  });

  it('flags a correction whose stored value cannot be used', async () => {
    open({
      currency: 'USD',
      truncated: false,
      changes: [change({ after: null, change: null, invalid: true })],
    });
    expect(await screen.findByText('Invalid value')).toBeInTheDocument();
  });

  it('shows no history card for a transaction that was never corrected', async () => {
    open({ currency: 'USD', truncated: false, changes: [] });
    await screen.findByText(/Source record/);
    expect(screen.queryByRole('heading', { name: 'Change history' })).not.toBeInTheDocument();
  });

  it('still shows the transaction when the history cannot be loaded', async () => {
    open(apiFailure('Forbidden', 403));
    expect(await screen.findByText(/Source record/)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Change history' })).not.toBeInTheDocument();
  });

  it('says when only the first corrections are listed', async () => {
    open({ currency: 'USD', truncated: true, changes: [change({})] });
    expect(await screen.findByText(/Showing the first 200 corrections/)).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Review all changes in the audit trail' })
    ).toHaveAttribute('href', '#transaction-audit-trail');
  });
});

describe('Transaction page: audit refresh', () => {
  it('lets a Sales Auditor refresh audit errors on a closed Store Day', async () => {
    const value = { id: 't1' };
    const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    await renderAs(
      <Suspense fallback="loading">
        <TransactionPage params={params} />
      </Suspense>,
      ME('analyst', 'sales-auditor@example.test'),
      {
        [`GET ${TX}`]: detail,
        [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
        [`GET ${TX}/comments`]: { items: [], has_more: false },
        [`GET ${TX}/errors`]: { items: [] },
        [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
        'POST /api/reconcile/refresh-errors': {
          transactions_examined: 1,
          exception_details_examined: 0,
          cases_created: 0,
          new_exception_detail_cases: 0,
        },
      }
    );

    await userEvent.click(await screen.findByRole('button', { name: 'Refresh audit errors' }));
    expect(await screen.findByText(/Audit refreshed: 1 unmatched transaction/)).toBeInTheDocument();
    expect(calls('post', '/api/reconcile/refresh-errors')[0][2]?.params).toEqual({
      business_date: '2026-10-01',
      store_id: 'S1',
    });
  });

  it('does not apply an audit refresh started for a transaction that is no longer open', async () => {
    let finishRefresh!: (value: unknown) => void;
    const paramsFor = (id: string) => {
      const value = { id };
      return Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    };
    const view = await renderAs(
      <Suspense fallback="loading">
        <TransactionPage params={paramsFor('t1')} />
      </Suspense>,
      ME('finance', 'finance.one'),
      {
        [`GET ${TX}`]: detail,
        [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
        [`GET ${TX}/comments`]: { items: [], has_more: false },
        [`GET ${TX}/errors`]: { items: [] },
        [`GET ${TX}/audit-trail`]: { items: [], total: 0, page: 1, page_size: 25, pages: 0 },
        [`GET /api/transactions/t2`]: {
          ...detail,
          id: 't2',
          payment_reference: 'REF-2',
        },
        [`GET /api/transactions/t2/changes`]: { currency: 'USD', truncated: false, changes: [] },
        [`GET /api/transactions/t2/comments`]: { items: [], has_more: false },
        [`GET /api/transactions/t2/errors`]: { items: [] },
        [`GET /api/transactions/t2/audit-trail`]: {
          items: [],
          total: 0,
          page: 1,
          page_size: 25,
          pages: 0,
        },
        'POST /api/reconcile/refresh-errors': () =>
          new Promise((resolve) => {
            finishRefresh = () =>
              resolve({
                transactions_examined: 1,
                exception_details_examined: 0,
                cases_created: 0,
                new_exception_detail_cases: 0,
              });
          }),
      }
    );

    await userEvent.click(await screen.findByRole('button', { name: 'Refresh audit errors' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refreshing…' })).toBeDisabled());
    view.rerender(
      <Suspense fallback="loading">
        <TransactionPage params={paramsFor('t2')} />
      </Suspense>
    );
    expect(await screen.findByText('REF-2')).toBeInTheDocument();

    finishRefresh({});
    await waitFor(() => expect(calls('get', TX)).toHaveLength(1));
    expect(screen.getByText('REF-2')).toBeInTheDocument();
    expect(screen.queryByText('REF-1')).not.toBeInTheDocument();
    expect(screen.queryByText(/Reconciled 1 unmatched transaction/)).not.toBeInTheDocument();
  });
});

describe('Transaction page: layout', () => {
  function openWith(
    over: Record<string, unknown>,
    auditItems: Record<string, unknown>[] = [],
    linkedPage?: Record<string, unknown>
  ) {
    const value = { id: 't1' };
    const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
    mockApi({
      [`GET ${TX}`]: { ...detail, ...over },
      [`GET ${TX}/changes`]: { currency: 'USD', truncated: false, changes: [] },
      [`GET ${TX}/comments`]: { items: [], has_more: false },
      [`GET ${TX}/errors`]: { items: [] },
      [`GET ${TX}/audit-trail`]: {
        items: auditItems,
        total: auditItems.length,
        page: 1,
        page_size: 25,
        pages: Math.max(1, auditItems.length),
      },
      ...(linkedPage ? { [`GET ${TX}/linked-transactions`]: linkedPage } : {}),
    });
    render(
      <Suspense fallback="loading">
        <TransactionPage params={params} />
      </Suspense>
    );
  }

  it('honors the related-section anchor used by the Transactions queue', async () => {
    const scrollIntoView = vi.fn();
    const originalScroll = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollIntoView');
    Object.defineProperty(Element.prototype, 'scrollIntoView', {
      configurable: true,
      value: scrollIntoView,
    });
    window.history.replaceState(null, '', '/transactions/t1#transaction-related');
    try {
      openWith({});
      await screen.findByRole('heading', { name: /t1/ });
      await waitFor(() =>
        expect(
          scrollIntoView.mock.contexts.some(
            (element) => (element as HTMLElement).id === 'transaction-related'
          )
        ).toBe(true)
      );
    } finally {
      if (originalScroll) {
        Object.defineProperty(Element.prototype, 'scrollIntoView', originalScroll);
      } else {
        delete (Element.prototype as unknown as { scrollIntoView?: unknown }).scrollIntoView;
      }
      window.history.replaceState(null, '', '/transactions');
    }
  });

  it('keeps transaction review sections visible and lists related records in a sidebar', async () => {
    openWith(
      {
        linked_transactions: [
          {
            id: 't2',
            business_date: '2026-10-01',
            store_id: 'S1',
            source_system: 'PAYMENT',
            transaction_type: 'Sale',
            amount: '100.00',
            currency: 'EUR',
            reconciliation_status: 'Matched',
            payment_reference: 'REF-1',
            link_type: 'settlement',
          },
        ],
        linked_transactions_truncated: true,
      },
      [],
      {
        items: [
          {
            id: 't3',
            business_date: '2026-10-01',
            store_id: 'S1',
            source_system: 'POS',
            transaction_type: 'Sale',
            amount: '100.00',
            currency: 'USD',
            reconciliation_status: 'Unmatched',
            payment_reference: 'REF-1',
            link_type: 'payment',
          },
        ],
        has_more: false,
      }
    );
    const related = await screen.findByRole('complementary', { name: 'Related' });
    expect(within(related).getByText('€100.00')).toBeInTheDocument();
    expect(within(related).getByText(/Settlement ref/)).toBeVisible();
    expect(within(related).getByText('Loaded 1 linked transaction')).toBeVisible();
    expect(within(related).getByText('1+')).toBeVisible();
    expect(within(related).getByRole('link', { name: /sale/i })).toHaveAttribute(
      'href',
      '/transactions/t2'
    );
    expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('href', '#overview');
    expect(screen.getByRole('link', { name: 'Details and source' })).toHaveAttribute(
      'href',
      '#details'
    );
    expect(screen.getByRole('region', { name: 'Overview' })).toBeVisible();
    expect(screen.getByRole('region', { name: 'Details and source' })).toBeVisible();
    expect(screen.queryByRole('tab')).not.toBeInTheDocument();
    // Comments remain below the transaction and source details.
    expect(document.getElementById('transaction-comments')).toBeInTheDocument();
    expect(
      await within(related).findByRole('heading', { name: 'Audit trail' })
    ).toBeInTheDocument();
    await userEvent.click(
      within(related).getByRole('button', { name: 'Load more linked transactions' })
    );
    expect(await within(related).findByRole('link', { name: /pos sale/i })).toHaveAttribute(
      'href',
      '/transactions/t3'
    );
    expect(calls('get', `${TX}/linked-transactions`)[0]?.[1]?.params).toEqual({
      offset: 1,
      limit: 20,
    });
    expect(
      within(related).queryByRole('button', { name: 'Load more linked transactions' })
    ).not.toBeInTheDocument();
  });

  it('separates transaction cases from Store Day context and links to the full case list', async () => {
    openWith({
      store_id: 'STORE 014',
      business_date: '2026-10-01',
      cases: [
        {
          id: 'case-transaction',
          case_number: 'SA-100',
          case_type: 'TAX_MISMATCH',
          status: 'Open',
          link: 'raised from this transaction',
        },
        {
          id: 'case-day-1',
          case_number: 'SA-101',
          case_type: 'Tender variance',
          status: 'Open',
          link: 'same store and day',
        },
        {
          id: 'case-day-2',
          case_number: 'SA-102',
          case_type: 'Missing transaction',
          status: 'Resolved',
          link: 'same store and day',
        },
      ],
    });

    const related = await screen.findByRole('complementary', { name: 'Related' });
    expect(within(related).getByText('SA-100')).toBeInTheDocument();
    expect(
      within(related).getByText('Tax mismatch · raised from this transaction')
    ).toBeInTheDocument();
    expect(within(related).queryByText('SA-101')).not.toBeInTheDocument();
    expect(within(related).queryByText('SA-102')).not.toBeInTheDocument();
    expect(within(related).getByText('2 other cases are on this Store Day.')).toBeInTheDocument();
    expect(within(related).getByRole('link', { name: 'Review Store Day cases' })).toHaveAttribute(
      'href',
      '/store-days/STORE%20014/2026-10-01?tab=cases'
    );
  });

  it('explains an accepted card difference in the transaction audit trail', async () => {
    openWith({}, [
      {
        id: 'event-1',
        seq: 44,
        event_type: 'CARD_TOLERANCE_MATCHED',
        actor: 'reconciliation-engine',
        object_type: 'CanonicalTransaction',
        object_id: 't1',
        case_id: null,
        description: 'Card processor amount difference accepted within configured tolerance',
        before: null,
        after: {
          sales_transaction_id: 'CARD-POS-1',
          sales_source_lineage: 'pos-map-v1',
          processor_transaction_id: 'CARD-PROCESSOR-9',
          currency: 'USD',
          expected_card_amount: '100.00',
          processor_amount: '96.58',
          difference: '-3.42',
          tolerance: '5',
          tolerance_currency: 'USD',
        },
        created_at: '2026-10-01T11:00:00Z',
      },
    ]);
    const card = await screen.findByRole('heading', { name: 'Audit trail' });
    const section = card.closest('section');
    expect(section).not.toBeNull();
    const trail = within(section!);
    expect(await trail.findByText('Card tolerance matched')).toBeInTheDocument();
    expect(trail.getByRole('region', { name: 'Recorded change' })).toBeInTheDocument();
    expect(trail.getByText('CARD-POS-1')).toBeInTheDocument();
    expect(trail.getByText('CARD-PROCESSOR-9')).toBeInTheDocument();
    expect(trail.getByText('-3.42')).toBeInTheDocument();
    expect(trail.getByText('5')).toBeInTheDocument();
    expect(trail.getAllByText('USD')).toHaveLength(2);
  });

  it('lists unavailable transaction fields without claiming the source omitted them', async () => {
    openWith({});

    const missingFields = await screen.findByRole('region', {
      name: 'Fields unavailable in transaction detail',
    });
    expect(missingFields).toBeVisible();
    expect(
      screen.getByRole('heading', { name: /Fields unavailable in transaction detail/ })
    ).toBeVisible();
    expect(
      screen.queryByText('No transaction-level value is available for these fields.')
    ).not.toBeInTheDocument();
    const missingFieldList = within(missingFields);
    expect(missingFieldList.getByText('Chain')).toBeVisible();
    expect(missingFieldList.getByText('Banner')).toBeVisible();
    expect(missingFieldList.getByText('Cashier')).toBeVisible();
    expect(screen.getByText('Transaction tender type')).toBeVisible();
    expect(screen.queryByText(/Not sent by the feed/)).not.toBeInTheDocument();
  });

  it('opens the original payload in a drawer instead of an inline expander', async () => {
    openWith({
      source: {
        source_system: 'POS',
        source_record_id: 'r1',
        source_version: '1',
        delivery_id: 'd1',
        status: 'Accepted',
        received_at: '2026-10-01T10:00:00Z',
        source_event_time: '2026-10-01T10:00:00Z',
        payload_hash: 'abcdef0123456789abcdef',
        quarantine_reason: null,
        payload: { text: 'RAW-LINE-1', truncated: false },
      },
    });
    const button = await screen.findByRole('button', { name: 'View original payload' });
    expect(document.getElementById('transaction-source-record')).toBeInTheDocument();
    expect(screen.queryByText('RAW-LINE-1')).not.toBeInTheDocument();
    button.click();
    expect(
      await screen.findByRole('dialog', { name: 'Original payload as received' })
    ).toHaveTextContent('RAW-LINE-1');
  });
});
