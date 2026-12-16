import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { ME, calls, renderAs } from '@/test/utils';
import { TransactionRules } from '@/components/settings/TransactionRules';

const APPROVED = {
  id: 'rule-north',
  name: 'North high-value sale',
  error_code: 'TEST_ERR',
  record_type: 'Sale',
  conditions: [{ field: 'signed_amount', operator: 'gt', value: '1000' }],
  start_date: '2026-11-01',
  end_date: '2026-11-30',
  match_mode: 'Match',
  evaluation_scope: 'Transaction',
  location_traits: ['North'],
  execution_order: 10,
  stop_processing: true,
  status: 'Active',
  revision: 1,
  ontology_release: 7,
};

it('shows the approved transaction rule and directs rule changes to Ontology Studio', async () => {
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [APPROVED],
  });

  expect(await screen.findByText('North high-value sale')).toBeInTheDocument();
  for (const heading of [
    'Rule and record',
    'Scope and locations',
    'Effective window',
    'Finding conditions',
    'Execution',
    'Approved release',
  ]) {
    expect(screen.getByRole('columnheader', { name: heading })).toBeInTheDocument();
  }
  const row = screen.getByRole('row', { name: /North high-value sale/ });
  for (const value of [
    'Sale',
    'Each transaction',
    'North',
    '2026-11-01 – 2026-11-30',
    'Test err',
    'Transaction amount is greater than 1000',
    'Order 10',
    'Stop later rules on breach',
    'Active',
    'Revision 1',
    'Release 7',
  ]) {
    expect(row.textContent).toContain(value);
  }
  expect(screen.getByRole('link', { name: 'Open Ontology Studio' })).toHaveAttribute(
    'href',
    'http://localhost:3050/?view=rules&ruleView=audit'
  );
  expect(
    screen.queryByRole('button', {
      name: /Create worksheet|Save worksheet|Submit|Approve|Disable|Preview|Import/,
    })
  ).not.toBeInTheDocument();
  expect(calls('post', '/api/transaction-audit-rules')).toHaveLength(0);
});

it('shows an approved Sale item price rule with business language and line scope', async () => {
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [
      {
        ...APPROVED,
        name: 'Negative selling price',
        error_code: 'NEGATIVE_SELLING_PRICE',
        evaluation_scope: 'TransactionLine',
        conditions: [{ field: 'unit_price', operator: 'lt', value: '0' }],
      },
    ],
  });

  const row = await screen.findByRole('row', { name: /Negative selling price/ });
  expect(row.textContent).toContain('Each Sale item line');
  expect(row.textContent).toContain('Selling price is less than 0');
  expect(row.textContent).not.toContain('unit_price');
});

it('describes the approved total-discount comparison in business language', async () => {
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [
      {
        ...APPROVED,
        name: 'Discount exceeds transaction amount',
        error_code: 'DISCOUNT_EXCEEDS_TRANSACTION',
        record_type: 'Sale',
        conditions: [{ field: 'discount_total', operator: 'gt_transaction_amount', value: null }],
      },
    ],
  });

  const row = await screen.findByRole('row', { name: /Discount exceeds transaction amount/ });
  expect(row.textContent).toContain('Total discounts is greater than the transaction amount');
  expect(row.textContent).not.toContain('gt_transaction_amount');
});

it('renders the Store-local future-date rule without machine field or operator keys', async () => {
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [
      {
        ...APPROVED,
        name: 'Future business date',
        error_code: 'FUTURE_DATED_TRANSACTION',
        conditions: [
          {
            field: 'business_date',
            operator: 'after_store_local_intake_date',
            value: null,
          },
        ],
      },
    ],
  });

  const row = await screen.findByRole('row', { name: /Future business date/ });
  expect(row.textContent).toContain("Business date is after the Store's local received date");
  expect(row.textContent).not.toContain('after_store_local_intake_date');
});

it('shows when a rule has no configured end dates', async () => {
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [{ ...APPROVED, start_date: null, end_date: null }],
  });

  expect(screen.getByRole('row', { name: /North high-value sale/ }).textContent).toContain(
    'Any date – Ongoing'
  );
});

it('shows a readable empty state when the approved release has no transaction rules', async () => {
  await renderAs(<TransactionRules />, ME('viewer'), {
    'GET /api/transaction-audit-rules': [],
  });

  expect(
    await screen.findByText('No transaction rules in the approved release')
  ).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open Ontology Studio' })).toBeInTheDocument();
});

it('flags Store Day absence rules that apply to all locations', async () => {
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [
      {
        ...APPROVED,
        id: 'rule-no-orders',
        name: 'Open store day with no orders',
        error_code: 'NO_ORDERS_DAY',
        record_type: 'Order',
        evaluation_scope: 'StoreDayAbsence',
        location_traits: [],
        conditions: [{ field: 'currency', operator: 'not_empty', value: null }],
      },
    ],
  });

  expect(
    await screen.findByText('Review Store Day absence rules with all-store scope')
  ).toBeInTheDocument();
  expect(
    screen.getByText(/A POS-only day may be flagged when no matching online order is expected/)
  ).toBeInTheDocument();
  expect(screen.getByText('Open store day with no orders · expects Order')).toBeInTheDocument();
});

it('does not warn on a Store Day absence rule scoped to selected location traits', async () => {
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [
      {
        ...APPROVED,
        id: 'rule-no-orders-online',
        name: 'Online store day with no orders',
        error_code: 'NO_ORDERS_DAY',
        evaluation_scope: 'StoreDayAbsence',
        location_traits: ['Online'],
      },
    ],
  });

  expect(await screen.findByText('Online store day with no orders')).toBeInTheDocument();
  expect(
    screen.queryByText('Review Store Day absence rules with all-store scope')
  ).not.toBeInTheDocument();
});

it('searches the approved rules and shows each rule’s description', async () => {
  const OTHER = {
    ...APPROVED,
    id: 'rule-line',
    name: 'Sale item without price',
    error_code: 'PRICE_MISSING',
    evaluation_scope: 'TransactionLine',
    description: 'Every sold item needs a selling price.',
  };
  await renderAs(<TransactionRules />, ME('finance', 'reviewer'), {
    'GET /api/transaction-audit-rules': [APPROVED, OTHER],
  });
  expect(await screen.findByText('Every sold item needs a selling price.')).toBeInTheDocument();
  expect(screen.getByText('2 of 2 rules')).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('Search transaction rules'), 'price_missing');
  expect(screen.getByText('1 of 2 rules')).toBeInTheDocument();
  expect(screen.queryByText('North high-value sale')).not.toBeInTheDocument();

  await userEvent.clear(screen.getByLabelText('Search transaction rules'));
  await userEvent.selectOptions(screen.getByLabelText('Filter by scope'), 'Transaction');
  expect(screen.getByText('1 of 2 rules')).toBeInTheDocument();
  expect(screen.queryByText('Sale item without price')).not.toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('Search transaction rules'), 'zzz');
  expect(screen.getByText('No transaction rules match this search')).toBeInTheDocument();
});
